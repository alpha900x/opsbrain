"""Command line entry point: `python -m opsbrain.cli <command>`.

Sprint 0 ships only `migrate`. Later sprints add commands (sync-once, eval, digest-now, ...).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence


def _cmd_migrate(_: argparse.Namespace) -> int:
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    return 0


# --- Sprint 2: embed-smoke ---
def _cmd_embed_smoke(args: argparse.Namespace) -> int:
    from opsbrain.ingest.embeddings import embed_query

    result = embed_query(args.text)
    if not result.ok:
        print(f"{result.error.code}: {result.error.message}", file=sys.stderr)
        return 1
    print(len(result.value))
    return 0


def _cmd_search_demo(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from opsbrain.config import get_settings
    from opsbrain.db.session import StorageError, get_engine
    from opsbrain.db.tables import Chunk, Document
    from opsbrain.ingest.embeddings import embed_query, embed_texts
    from opsbrain.repo.retrieval import hybrid_search

    samples = [
        ("Freight Claims", "To file a freight claim, email the carrier within 9 days."),
        ("Damage Forms", "Form FC-104 is required for damaged pallets."),
        ("PTO Policy", "Drivers accrue vacation days every month."),
        ("Dock Safety", "Chock trailer wheels before loading at the dock."),
    ]
    settings = get_settings()
    query = embed_query(args.query)
    if not query.ok:
        print(query.error.message, file=sys.stderr)
        return 1
    try:
        with get_engine().connect() as conn:
            outer = conn.begin()
            with Session(bind=conn, join_transaction_mode="create_savepoint") as session:
                if session.query(Chunk.id).first() is None:
                    print("Index is empty: using temporary sample rows (rolled back).")
                    vectors = embed_texts([body for _, body in samples])
                    if not vectors.ok:
                        print(vectors.error.message, file=sys.stderr)
                        return 1
                    pairs = zip(samples, vectors.value, strict=True)
                    for i, ((title, body), vector) in enumerate(pairs):
                        doc = Document(
                            source="gdoc",
                            source_id=f"search-demo-{i}",
                            title=title,
                            url="https://example.invalid/demo",
                            content_hash="demo",
                            source_modified_at=datetime.now(UTC),
                        )
                        session.add(doc)
                        session.flush()
                        session.add(
                            Chunk(
                                document_id=doc.id,
                                ordinal=0,
                                text=body,
                                section_header=title,
                                heading_path=[title],
                                deep_url=doc.url,
                                token_count=len(body.split()),
                                embedding=vector,
                            )
                        )
                    session.flush()
                hits = hybrid_search(
                    session,
                    args.query,
                    query.value,
                    k_each=settings.retrieval_k_each,
                    k_final=settings.retrieval_k_final,
                    rrf_k=settings.rrf_k,
                )
            outer.rollback()
    except (StorageError, SQLAlchemyError) as exc:
        print(f"database error: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"Query: {args.query}")
    print("rank  fused    vector  keyword  document > section")
    for rank, hit in enumerate(hits, start=1):
        vector = "-" if hit.vector_similarity is None else f"{hit.vector_similarity:.3f}"
        keyword = "-" if hit.keyword_rank is None else f"{hit.keyword_rank:.3f}"
        print(
            f"{rank:<6}{hit.fused_score:.4f}   {vector:<8}{keyword:<9}"
            f"{hit.doc_title} > {hit.section_header}"
        )
    return 0


def _cmd_drive_list(args: argparse.Namespace) -> int:
    from collections import Counter

    from opsbrain.config import get_settings
    from opsbrain.ingest.clients import build_clients
    from opsbrain.ingest.sources.gdrive import list_drive_files

    settings = get_settings()
    listing = list_drive_files(
        build_clients(settings).drive,
        settings.gdrive_root_folder_id,
        excluded_prefixes=settings.excluded_folder_prefixes,
        excluded_markers=settings.excluded_title_markers,
    )
    for ref in sorted(listing.files, key=lambda f: (f.folder_path, f.title)):
        path = "/".join([*ref.folder_path, ref.title])
        print(f"{ref.source.value:7} {ref.source_id}  {path}")
    counts = Counter(f.source.value for f in listing.files)
    print(
        f"gdoc={counts['gdoc']} gsheet={counts['gsheet']} gpdf={counts['gpdf']} "
        f"excluded={listing.excluded_count} complete={listing.complete}"
    )
    for warning in listing.warnings:
        print(f"warning: {warning}")
    return 0 if listing.complete else 1


def _parse_one(file_id: str, kind: str) -> int:
    from opsbrain.config import get_settings
    from opsbrain.ingest.clients import build_clients
    from opsbrain.ingest.sources.gdocs import parse_google_doc
    from opsbrain.ingest.sources.gdrive import get_file_ref
    from opsbrain.ingest.sources.gsheets import parse_google_sheet

    settings = get_settings()
    clients = build_clients(settings)
    found = get_file_ref(clients.drive, file_id)
    if not found.ok:
        print(f"{found.error.code}: {found.error.message}", file=sys.stderr)
        return 1
    ref = found.value
    if ref.source.value != kind:
        print(f"{ref.title} is a {ref.source.value}, expected {kind}", file=sys.stderr)
        return 1
    if kind == "gdoc":
        result = parse_google_doc(clients.docs, ref)
    else:
        result = parse_google_sheet(
            clients.sheets, ref, rows_per_chunk=settings.sheet_rows_per_chunk
        )
    if not result.ok:
        print(f"{result.error.code}: {result.error.message}", file=sys.stderr)
        return 1
    for section in result.value.sections:
        name = " > ".join(section.heading_path) or section.locator or ref.title
        print(f"\n== {name}\n{section.anchor_url}")
        if section.prefix:
            print(section.prefix)
        print(section.text)
    print(f"\nsections={len(result.value.sections)}")
    for warning in result.value.warnings:
        print(f"warning: {warning}")
    return 0


def _cmd_parse_doc(args: argparse.Namespace) -> int:
    return _parse_one(args.file_id, "gdoc")


def _cmd_parse_sheet(args: argparse.Namespace) -> int:
    return _parse_one(args.file_id, "gsheet")


def _cmd_parse_pdf(args: argparse.Namespace) -> int:
    """parse-pdf <drive-file-id | local .pdf path>: per-page text/ocr, confidence, warnings."""
    import os
    from datetime import UTC, datetime

    from opsbrain.config import get_settings
    from opsbrain.ingest.clients import build_clients
    from opsbrain.ingest.sources.gdrive import download_file_bytes, get_file_ref
    from opsbrain.ingest.sources.pdf import parse_pdf_with_pages
    from opsbrain.models import SourceFileRef, SourceType

    settings = get_settings()
    clients = build_clients(settings)
    if os.path.isfile(args.target):
        with open(args.target, "rb") as fh:
            data = fh.read()
        ref = SourceFileRef(
            source=SourceType.GPDF,
            source_id=args.target,
            title=os.path.basename(args.target),
            url=f"file://{os.path.abspath(args.target)}",
            modified_at=datetime.now(UTC),
            mime_type="application/pdf",
        )
    else:
        if clients.drive is None:
            print("Google credentials missing or invalid", file=sys.stderr)
            return 1
        r = get_file_ref(clients.drive, args.target)
        if not r.ok:
            print(f"error: {r.error.code}: {r.error.message}", file=sys.stderr)
            return 1
        ref = r.value
        d = download_file_bytes(clients.drive, args.target)
        if not d.ok:
            print(f"error: {d.error.code}: {d.error.message}", file=sys.stderr)
            return 1
        data = d.value
    if clients.ocr is None:
        print("note: OCR unavailable (disabled or Tesseract missing)", file=sys.stderr)
    res, infos = parse_pdf_with_pages(
        data,
        ref,
        min_chars_per_page=settings.pdf_min_chars_per_page,
        ocr=clients.ocr,
        min_ocr_confidence=settings.ocr_min_confidence,
    )
    for i in infos:
        conf = "-" if i.confidence is None else f"{i.confidence:.0f}"
        print(f"page {i.page}: method={i.method} chars={i.chars} confidence={conf}")
        for w in i.warnings:
            print(f"    warning: {w}")
    if not res.ok:
        print(f"error: {res.error.code}: {res.error.message}", file=sys.stderr)
        return 1
    for s in res.value.sections:
        print(f"--- {s.locator} -> {s.anchor_url}")
        print(s.text[:600])
    print(
        f"hash={res.value.content_hash[:12]} sections={len(res.value.sections)} "
        f"warnings={len(res.value.warnings)}"
    )
    return 0


def _cmd_sync_once(args) -> int:
    from opsbrain.ingest.sync import run_sync

    report = run_sync(trigger="manual", allow_large_purge=args.allow_large_purge)
    stats = report.per_source.get("drive")
    print(f"status: {report.status}")
    if stats:
        print(
            f"listed={stats.listed} excluded={stats.excluded} "
            f"inserted={stats.inserted} updated={stats.updated} unchanged={stats.unchanged} "
            f"purged={stats.purged} failed={stats.failed} listing_complete={stats.listing_complete}"
        )
    for err in report.errors:
        print(f"  [{err.code}] {err.message}")
    return 0 if report.status in ("success", "partial") else 1


def _cmd_ask(args: argparse.Namespace) -> int:
    from opsbrain.logging_setup import configure_logging
    from opsbrain.qa.answer import answer_question

    configure_logging("WARNING")
    ans = answer_question(args.question)
    print(f"status: {ans.status}" + (f" ({ans.reason})" if ans.reason else ""))
    if ans.top_vector_similarity is not None:
        print(f"top similarity: {ans.top_vector_similarity:.3f}")
    if ans.status == "answered":
        print(f"\n{ans.answer_text}\n\nSources:")
        for c in ans.citations:
            print(f"- {c.doc_title} > {c.section} | {c.url} | modified {c.last_modified:%Y-%m-%d}")
    print(f"latency: {ans.latency_ms} ms")
    return 1 if ans.status == "error" else 0


def _cmd_eval(args: argparse.Namespace) -> int:
    import importlib.util
    from pathlib import Path

    from opsbrain.logging_setup import configure_logging

    configure_logging("WARNING")
    path = Path(__file__).resolve().parents[1] / "eval" / "run_eval.py"
    spec = importlib.util.spec_from_file_location("opsbrain_run_eval", path)
    if spec is None or spec.loader is None:
        print("eval/run_eval.py not found")
        return 1
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.main([args.file] if args.file else [])


def _cmd_slack_run(args: argparse.Namespace) -> int:
    from opsbrain.main import main as run_main

    run_main()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsbrain", description="OpsBrain admin commands")
    sub = parser.add_subparsers(dest="command", required=True)
    migrate = sub.add_parser("migrate", help="apply Alembic migrations (upgrade head)")
    migrate.set_defaults(func=_cmd_migrate)
    # --- Sprint 2: embed-smoke ---
    smoke = sub.add_parser("embed-smoke", help="embed a string and print the vector size")
    smoke.add_argument("text")
    smoke.set_defaults(func=_cmd_embed_smoke)
    p = sub.add_parser("search-demo", help="Run hybrid search and print ranked rows")
    p.add_argument("query", nargs="?", default="How do I file a freight claim?")
    p.set_defaults(func=_cmd_search_demo)
    p = sub.add_parser("drive-list", help="List in-scope Drive files")
    p.set_defaults(func=_cmd_drive_list)
    p = sub.add_parser("parse-doc", help="Parse one Google Doc")
    p.add_argument("file_id")
    p.set_defaults(func=_cmd_parse_doc)
    p = sub.add_parser("parse-sheet", help="Parse one Google Sheet")
    p.add_argument("file_id")
    p.set_defaults(func=_cmd_parse_sheet)
    p = sub.add_parser("parse-pdf", help="Parse a Drive PDF id or local PDF path (OCR fallback)")
    p.add_argument("target")
    p.set_defaults(func=_cmd_parse_pdf)
    p = sub.add_parser("sync-once", help="run one Drive sync")
    p.add_argument(
        "--allow-large-purge", action="store_true", dest="allow_large_purge", default=False
    )
    p.set_defaults(func=_cmd_sync_once)
    p = sub.add_parser("ask", help="Ask a question against the index")
    p.add_argument("question")
    p.set_defaults(func=_cmd_ask)
    p = sub.add_parser("eval", help="Run labelled questions and print metrics")
    p.add_argument("--file", default=None, help="questions.jsonl (default eval/questions.jsonl)")
    p.set_defaults(func=_cmd_eval)
    p = sub.add_parser("slack-run", help="Run the Slack bot (Socket Mode, blocking)")
    p.set_defaults(func=_cmd_slack_run)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
