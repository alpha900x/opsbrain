"""ingest/sync.py — Sprint 6: safe full re-index.

Algorithm (ARCHITECTURE s7): lock (else skipped_locked) -> list -> per file
skip if modified_at unchanged and status ok -> parse -> chunk -> embed ->
upsert. Then purge via plan_purge -> write sync_runs.

Failure rules (protect existing data):
1. Listing incomplete: purge nothing (listing_incomplete). Not overridable.
2. Listing has zero files while the index is not empty: purge nothing
   (empty_listing). Not overridable.
3. Purge set above SYNC_MAX_PURGE_FRACTION: purge nothing
   (purge_aborted_safety_valve) unless allow_large_purge.
4. Retryable fetch error, or embedding failure: keep the old version,
   count as failed.
5. Non-retryable parse error, or zero chunks: mark_parse_failed.
6. Any blocked purge or failed file: status partial.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import UTC, datetime

from opsbrain.config import get_settings
from opsbrain.db.session import StorageError, get_engine, session_scope
from opsbrain.db.tables import SyncRun
from opsbrain.ingest.chunker import chunk_sections
from opsbrain.ingest.clients import build_clients
from opsbrain.ingest.embeddings import embed_texts
from opsbrain.ingest.locks import sync_lock
from opsbrain.ingest.sources.gdocs import parse_google_doc
from opsbrain.ingest.sources.gdrive import download_file_bytes, list_drive_files
from opsbrain.ingest.sources.gsheets import parse_google_sheet
from opsbrain.ingest.sources.pdf import parse_pdf
from opsbrain.models import (
    ErrorInfo,
    ForceSyncResult,
    SourceSyncStats,
    SourceType,
    SyncReport,
)
from opsbrain.repo.documents import (
    delete_documents,
    get_document_index,
    mark_parse_failed,
    upsert_document,
)

logger = logging.getLogger(__name__)

_ALL_SOURCES = (SourceType.GDOC, SourceType.GSHEET, SourceType.GPDF)


def plan_purge(
    indexed_ids: set,
    listed_ids: set,
    *,
    listing_complete: bool,
    max_fraction: float,
    allow_large: bool = False,
) -> tuple:
    """Pure. Returns (ids_to_purge, blocked_reason)."""
    if not listing_complete:
        return set(), "listing_incomplete"
    if not listed_ids and indexed_ids:
        return set(), "empty_listing"
    to_purge = indexed_ids - listed_ids
    fraction = (len(to_purge) / len(indexed_ids)) if indexed_ids else 0.0
    if fraction > max_fraction and not allow_large:
        return set(), "purge_aborted_safety_valve"
    return to_purge, None


def _record_run(report: SyncReport) -> None:
    """Write one sync_runs row. Never raises (a logging failure must not fail the sync)."""
    try:
        with session_scope() as session:
            session.add(
                SyncRun(
                    id=report.run_id,
                    trigger=report.trigger,
                    status=report.status,
                    started_at=report.started_at,
                    finished_at=report.finished_at,
                    stats={k: v.model_dump(mode="json") for k, v in report.per_source.items()},
                    errors=[e.model_dump(mode="json") for e in report.errors],
                )
            )
    except Exception:
        logger.exception("could not write sync_runs row")


def _dispatch_parse(ref, clients, settings):
    """Returns Result[ParsedDocument]."""
    if ref.source == SourceType.GDOC:
        return parse_google_doc(clients.docs, ref)
    if ref.source == SourceType.GSHEET:
        return parse_google_sheet(clients.sheets, ref, rows_per_chunk=settings.sheet_rows_per_chunk)
    if ref.source == SourceType.GPDF:
        blob_result = download_file_bytes(clients.drive, ref.source_id)
        if not blob_result.ok:
            return blob_result
        return parse_pdf(
            blob_result.value,
            ref,
            min_chars_per_page=settings.pdf_min_chars_per_page,
            ocr=clients.ocr,
            min_ocr_confidence=settings.ocr_min_confidence,
        )
    raise ValueError(f"unknown source type: {ref.source}")  # pragma: no cover


def _process_one(session, ref, index_by_source, clients, settings, stats, errors):
    """Process a single listed file: skip/parse/chunk/embed/upsert. Mutates
    stats and errors in place.
    """
    existing = index_by_source.get(ref.source, {}).get(ref.source_id)
    if (
        existing is not None
        and existing.source_modified_at == ref.modified_at
        and existing.status == "ok"
    ):
        stats.unchanged += 1
        return

    parse_result = _dispatch_parse(ref, clients, settings)
    if not parse_result.ok:
        err = parse_result.error
        errors.append(err)
        if err.retryable:
            stats.failed += 1  # keep old version
            return
        mark_parse_failed(session, ref, [err.message])
        stats.failed += 1
        return

    parsed = parse_result.value
    chunks = chunk_sections(
        parsed, max_tokens=settings.chunk_max_tokens, overlap_tokens=settings.chunk_overlap_tokens
    )
    if not chunks:
        mark_parse_failed(session, ref, list(parsed.warnings) + ["no chunks produced"])
        stats.failed += 1
        return

    emb_result = embed_texts([c.text for c in chunks], embedder=clients.embedder)
    if not emb_result.ok:
        errors.append(emb_result.error)
        stats.failed += 1  # keep old version
        return

    outcome = upsert_document(session, parsed, chunks, emb_result.value)
    if outcome.action == "inserted":
        stats.inserted += 1
    elif outcome.action == "updated":
        stats.updated += 1
    else:
        stats.unchanged += 1


def _run_sync_body(trigger, settings, clients, allow_large_purge) -> SyncReport:
    """Everything run_sync does except acquiring the lock. Caller must
    already hold the sync lock. Raises StorageError on a DB failure so the
    caller can report status='failed'; everything else is captured in the
    returned SyncReport.
    """
    started_at = datetime.now(UTC)
    run_id = uuid.uuid4()
    stats = SourceSyncStats()
    errors: list[ErrorInfo] = []

    clients = clients or build_clients(settings)

    listing = list_drive_files(
        clients.drive,
        settings.gdrive_root_folder_id,
        excluded_prefixes=settings.excluded_folder_prefixes,
        excluded_markers=settings.excluded_title_markers,
    )
    stats.listed = len(listing.files)
    stats.excluded = listing.excluded_count
    stats.listing_complete = listing.complete
    errors.extend(ErrorInfo(code="listing_warning", message=w) for w in listing.warnings)

    with session_scope() as session:
        index_by_source = {src: get_document_index(session, src) for src in _ALL_SOURCES}
        listed_by_source: dict = {src: set() for src in _ALL_SOURCES}

        for ref in listing.files:
            listed_by_source[ref.source].add(ref.source_id)
            _process_one(session, ref, index_by_source, clients, settings, stats, errors)

        indexed_ids = set()
        listed_ids = set()
        for src in _ALL_SOURCES:
            indexed_ids |= {f"{src.value}:{sid}" for sid in index_by_source[src]}
            listed_ids |= {f"{src.value}:{sid}" for sid in listed_by_source[src]}

        to_purge, blocked_reason = plan_purge(
            indexed_ids,
            listed_ids,
            listing_complete=listing.complete,
            max_fraction=settings.sync_max_purge_fraction,
            allow_large=allow_large_purge,
        )

        if to_purge:
            by_src: dict = {src: [] for src in _ALL_SOURCES}
            for key in to_purge:
                src_val, sid = key.split(":", 1)
                by_src[SourceType(src_val)].append(sid)
            for src, ids in by_src.items():
                if ids:
                    stats.purged += delete_documents(session, src, ids)

        if blocked_reason:
            errors.append(
                ErrorInfo(code=blocked_reason, message="purge blocked: " + blocked_reason)
            )

    if not listing.complete or stats.failed > 0 or blocked_reason is not None:
        status = "partial"
    else:
        status = "success"

    report = SyncReport(
        run_id=run_id,
        trigger=trigger,
        status=status,
        started_at=started_at,
        finished_at=datetime.now(UTC),
        per_source={"drive": stats},
        errors=errors,
    )
    _record_run(report)
    return report


def run_sync(
    trigger="manual", *, settings=None, clients=None, allow_large_purge: bool = False
) -> SyncReport:
    """Never raises."""
    settings = settings or get_settings()
    started_at = datetime.now(UTC)
    run_id = uuid.uuid4()

    engine = get_engine()
    with sync_lock(engine) as acquired:
        if not acquired:
            return SyncReport(
                run_id=run_id,
                trigger=trigger,
                status="skipped_locked",
                started_at=started_at,
                finished_at=datetime.now(UTC),
                per_source={"drive": SourceSyncStats()},
                errors=[],
            )
        try:
            return _run_sync_body(trigger, settings, clients, allow_large_purge)
        except StorageError as exc:
            report = SyncReport(
                run_id=run_id,
                trigger=trigger,
                status="failed",
                started_at=started_at,
                finished_at=datetime.now(UTC),
                per_source={"drive": SourceSyncStats()},
                errors=[ErrorInfo(code="storage_error", message=str(exc), retryable=True)],
            )
            _record_run(report)
            return report
        except Exception as exc:  # pragma: no cover - last-resort guard; never raise
            logger.exception("run_sync failed unexpectedly")
            report = SyncReport(
                run_id=run_id,
                trigger=trigger,
                status="failed",
                started_at=started_at,
                finished_at=datetime.now(UTC),
                per_source={"drive": SourceSyncStats()},
                errors=[ErrorInfo(code="sync_failed", message=str(exc))],
            )
            _record_run(report)
            return report


def request_sync(on_done, *, allow_large_purge: bool = False, settings=None) -> ForceSyncResult:
    """Non-blocking. The spawned thread itself acquires the lock, so there
    is no check-then-start race: it signals via a threading.Event once it
    knows whether it got the lock, and this function waits on that (short)
    handshake before returning.
    """
    settings = settings or get_settings()
    handshake = threading.Event()
    outcome = {"got_lock": None}

    def _runner():
        engine = get_engine()
        with sync_lock(engine) as acquired:
            outcome["got_lock"] = acquired
            handshake.set()
            if not acquired:
                return
            try:
                report = _run_sync_body("manual", settings, None, allow_large_purge)
            except (
                Exception
            ) as exc:  # pragma: no cover - defensive; run_sync's own guard mirrors this
                logger.exception("request_sync body failed unexpectedly")
                report = SyncReport(
                    run_id=uuid.uuid4(),
                    trigger="manual",
                    status="failed",
                    started_at=datetime.now(UTC),
                    finished_at=datetime.now(UTC),
                    per_source={"drive": SourceSyncStats()},
                    errors=[ErrorInfo(code="sync_failed", message=str(exc))],
                )
                _record_run(report)
            try:
                on_done(report)
            except Exception:
                logger.exception("request_sync on_done callback raised")

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    handshake.wait(timeout=5)
    got_lock = outcome["got_lock"]
    if got_lock is False:
        return ForceSyncResult(started=False, reason="already_running")
    return ForceSyncResult(started=True, reason="started")
