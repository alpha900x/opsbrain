from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from opsbrain.config import Settings
from opsbrain.db.session import get_engine, session_scope
from opsbrain.db.tables import SyncRun
from opsbrain.ingest import sync as sync_mod
from opsbrain.ingest.clients import SourceClients
from opsbrain.ingest.locks import sync_lock
from opsbrain.ingest.sync import plan_purge, run_sync
from opsbrain.models import (
    Listing,
    ParsedDocument,
    ParsedSection,
    SourceFileRef,
    SourceType,
    fail,
    ok,
)
from opsbrain.repo.documents import get_document_index

try:
    from tests.fakes import FakeEmbedder
except ImportError:  # pragma: no cover
    from fakes import FakeEmbedder

T0 = datetime(2026, 1, 1, tzinfo=UTC)
T1 = datetime(2026, 2, 1, tzinfo=UTC)


def make_ref(source, source_id, title, modified_at):
    return SourceFileRef(
        source=source,
        source_id=source_id,
        title=title,
        url=f"http://x/{source_id}",
        modified_at=modified_at,
    )


def _settings():
    return Settings(gdrive_root_folder_id="root-id", sync_max_purge_fraction=0.30)


def _clients(embedder=None):
    return SourceClients(embedder=embedder or FakeEmbedder())


class World:
    """Patches the Drive/parse boundary of opsbrain.ingest.sync."""

    def __init__(self, monkeypatch, engine):
        self.listing = Listing(files=[], complete=True)
        self.sections: dict[str, list[ParsedSection]] = {}
        self.blobs: dict[str, object] = {}  # id -> bytes or Result (failure)
        monkeypatch.setattr(sync_mod, "list_drive_files", lambda *a, **k: self.listing)
        monkeypatch.setattr(sync_mod, "parse_google_doc", self._parse)
        monkeypatch.setattr(sync_mod, "parse_google_sheet", self._parse)
        monkeypatch.setattr(sync_mod, "download_file_bytes", self._download)
        monkeypatch.setattr(sync_mod, "parse_pdf", self._parse_pdf)

    def _doc(self, ref, sections):
        return ok(ParsedDocument(ref=ref, sections=sections, content_hash=repr(sections)))

    def _parse(self, client, ref, **kw):
        if ref.source_id not in self.sections:
            return fail("parse_failed", "no such file", retryable=False)
        return self._doc(ref, self.sections[ref.source_id])

    def _download(self, drive, file_id):
        value = self.blobs[file_id]
        return value if hasattr(value, "ok") else ok(value)

    def _parse_pdf(self, data, ref, **kw):
        return self._doc(ref, [ParsedSection(heading_path=[], text=data.decode())])

    def set(self, *refs, complete=True):
        self.listing = Listing(files=list(refs), complete=complete)


@pytest.fixture()
def world(monkeypatch, engine):
    return World(monkeypatch, engine)


def _sec(text):
    return [ParsedSection(heading_path=["H1"], text=text)]


# ---------------------------------------------------------------- plan_purge (pure)


def test_plan_purge_listing_incomplete_blocks():
    ids, reason = plan_purge({"a"}, set(), listing_complete=False, max_fraction=0.3)
    assert ids == set() and reason == "listing_incomplete"


def test_plan_purge_empty_listing_blocks():
    ids, reason = plan_purge({"a", "b"}, set(), listing_complete=True, max_fraction=0.3)
    assert ids == set() and reason == "empty_listing"


def test_plan_purge_safety_valve_blocks_and_override():
    indexed = {"a", "b", "c"}
    listed = {"a"}  # purging b, c = 2/3 = 67% > 30%
    ids, reason = plan_purge(
        indexed, listed, listing_complete=True, max_fraction=0.3, allow_large=False
    )
    assert ids == set() and reason == "purge_aborted_safety_valve"
    ids, reason = plan_purge(
        indexed, listed, listing_complete=True, max_fraction=0.3, allow_large=True
    )
    assert ids == {"b", "c"} and reason is None


def test_plan_purge_allow_large_does_not_override_listing_incomplete():
    ids, reason = plan_purge(
        {"a"}, set(), listing_complete=False, max_fraction=0.3, allow_large=True
    )
    assert ids == set() and reason == "listing_incomplete"


def test_plan_purge_allow_large_does_not_override_empty_listing():
    ids, reason = plan_purge(
        {"a", "b"}, set(), listing_complete=True, max_fraction=0.3, allow_large=True
    )
    assert ids == set() and reason == "empty_listing"


def test_plan_purge_small_purge_within_fraction():
    ids, reason = plan_purge(
        {"a", "b", "c", "d"}, {"a", "b", "c"}, listing_complete=True, max_fraction=0.3
    )
    assert ids == {"d"} and reason is None  # 1/4 = 25% <= 30%


# ---------------------------------------------------------------- run_sync integration


def test_insert_then_unchanged_no_reembed(world):
    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T0))
    world.sections["doc1"] = _sec("hello world")
    embedder = FakeEmbedder()
    clients = _clients(embedder)
    settings = _settings()

    report1 = run_sync(settings=settings, clients=clients)
    stats1 = report1.per_source["drive"]
    assert report1.status == "success"
    assert stats1.inserted == 1 and stats1.unchanged == 0
    calls_after_first = len(embedder.calls)
    assert calls_after_first >= 1

    report2 = run_sync(settings=settings, clients=clients)
    stats2 = report2.per_source["drive"]
    assert report2.status == "success"
    assert stats2.unchanged == 1 and stats2.inserted == 0
    assert len(embedder.calls) == calls_after_first  # skipped before parse/embed


def test_sync_runs_row_written(world):
    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T0))
    world.sections["doc1"] = _sec("hello world")
    report = run_sync(settings=_settings(), clients=_clients())
    with session_scope() as session:
        row = session.scalars(select(SyncRun)).one()
        assert row.id == report.run_id
        assert row.status == "success" and row.trigger == "manual"
        assert row.finished_at is not None
        assert row.stats["drive"]["inserted"] == 1
        assert row.errors == []


def test_skipped_locked_writes_no_row(world):
    with sync_lock(get_engine()) as acquired:
        assert acquired is True
        report = run_sync(settings=_settings(), clients=_clients())
    assert report.status == "skipped_locked"
    with session_scope() as session:
        assert session.scalars(select(SyncRun)).first() is None


def test_edit_updates(world):
    settings = _settings()
    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T0))
    world.sections["doc1"] = _sec("version one")
    run_sync(settings=settings, clients=_clients())

    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T1))
    world.sections["doc1"] = _sec("version two, edited")
    report = run_sync(settings=settings, clients=_clients())
    assert report.per_source["drive"].updated == 1


def test_delete_move_rename_purges(world):
    settings = _settings()
    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T0))
    world.sections["doc1"] = _sec("hello world")
    run_sync(settings=settings, clients=_clients())

    world.set()  # empty listing while index has 1 doc -> "empty_listing", not a purge
    report = run_sync(settings=settings, clients=_clients())
    assert report.per_source["drive"].purged == 0
    assert any(e.code == "empty_listing" for e in report.errors)

    world.set(make_ref(SourceType.GDOC, "doc2", "Other", T0))
    world.sections["doc2"] = _sec("hello world")
    # purging the sole indexed doc is 100% > the 30% safety valve: exercise the override
    report2 = run_sync(settings=settings, clients=_clients(), allow_large_purge=True)
    assert report2.per_source["drive"].purged == 1
    with session_scope() as session:
        index = get_document_index(session, SourceType.GDOC)
        assert "doc1" not in index
        assert "doc2" in index


def test_download_failure_retryable_keeps_old_version(world):
    settings = _settings()
    world.set(make_ref(SourceType.GPDF, "pdf1", "Scan", T0))
    world.blobs["pdf1"] = b"hello pdf text"
    report1 = run_sync(settings=settings, clients=_clients())
    assert report1.per_source["drive"].inserted == 1

    world.set(make_ref(SourceType.GPDF, "pdf1", "Scan", T1))  # modified -> re-fetch
    world.blobs["pdf1"] = fail("drive_download_failed", "HTTP 500", retryable=True)
    report2 = run_sync(settings=settings, clients=_clients())
    assert report2.per_source["drive"].failed == 1
    assert report2.status == "partial"
    with session_scope() as session:
        index = get_document_index(session, SourceType.GPDF)
        assert index["pdf1"].status == "ok"  # old version kept
        assert index["pdf1"].source_modified_at == T0  # not refreshed to T1


def test_embed_failure_keeps_old_version(world):
    settings = _settings()
    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T0))
    world.sections["doc1"] = _sec("hello world")
    run_sync(settings=settings, clients=_clients())

    world.set(make_ref(SourceType.GDOC, "doc1", "Policy", T1))
    world.sections["doc1"] = _sec("changed text")
    report = run_sync(settings=settings, clients=_clients(FakeEmbedder(fail_on_call=1)))
    assert report.per_source["drive"].failed == 1
    with session_scope() as session:
        index = get_document_index(session, SourceType.GDOC)
        assert index["doc1"].source_modified_at == T0


def test_one_bad_file_does_not_stop_others(world):
    world.set(
        make_ref(SourceType.GDOC, "doc1", "Good", T0),
        make_ref(SourceType.GSHEET, "sheet1", "Bad", T0),
    )
    world.sections["doc1"] = _sec("fine")  # no entry for sheet1 -> non-retryable parse failure
    report = run_sync(settings=_settings(), clients=_clients())
    stats = report.per_source["drive"]
    assert stats.inserted == 1 and stats.failed == 1
    assert report.status == "partial"
    with session_scope() as session:
        assert get_document_index(session, SourceType.GDOC)["doc1"].status == "ok"
        assert get_document_index(session, SourceType.GSHEET)["sheet1"].status == "parse_failed"


def test_second_run_while_locked_is_rejected(world):
    with sync_lock(get_engine()) as acquired:
        assert acquired is True
        report = run_sync(settings=_settings(), clients=_clients())
        assert report.status == "skipped_locked"
