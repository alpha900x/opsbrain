from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from opsbrain.db.session import StorageError
from opsbrain.db.tables import Chunk, Document
from opsbrain.models import ChunkDraft, ParsedDocument, SourceFileRef, SourceType
from opsbrain.repo import documents as repo


@pytest.fixture()
def session(engine):
    """Everything is rolled back after each test."""
    with engine.connect() as conn:
        outer = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            yield s
        outer.rollback()


def _ref(source_id="d1", title="PTO Policy"):
    return SourceFileRef(
        source=SourceType.GDOC,
        source_id=source_id,
        title=title,
        url=f"https://example.test/{source_id}",
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        folder_path=["Ops_SOPs"],
    )


def _doc(content_hash="h1", **ref):
    return ParsedDocument(ref=_ref(**ref), sections=[], content_hash=content_hash)


def _chunks(*texts):
    drafts = [
        ChunkDraft(
            ordinal=i,
            text=t,
            section_header="S",
            heading_path=["S"],
            deep_url="https://example.test/d1",
            locator=None,
            token_count=1,
        )
        for i, t in enumerate(texts)
    ]
    return drafts, [[1.0] + [0.0] * 383 for _ in texts]


def _texts(session):
    return list(session.scalars(select(Chunk.text).order_by(Chunk.ordinal)))


def test_insert_unchanged_update(session):
    first = repo.upsert_document(session, _doc(), *_chunks("a", "b"))
    assert (first.action, first.chunk_count) == ("inserted", 2)

    same = repo.upsert_document(session, _doc(title="Renamed"), *_chunks("ignored"))
    assert (same.action, same.chunk_count) == ("unchanged", 2)
    assert same.document_id == first.document_id
    assert _texts(session) == ["a", "b"]
    assert session.scalar(select(Document.title)) == "Renamed"

    changed = repo.upsert_document(session, _doc("h2"), *_chunks("c"))
    assert (changed.action, changed.chunk_count) == ("updated", 1)
    assert _texts(session) == ["c"]

    entry = repo.get_document_index(session, SourceType.GDOC)["d1"]
    assert (entry.content_hash, entry.status) == ("h2", "ok")


def test_failed_replace_keeps_old_chunks(session):
    repo.upsert_document(session, _doc(), *_chunks("a", "b"))
    drafts, _ = _chunks("new")
    with pytest.raises(StorageError):
        repo.upsert_document(session, _doc("h2"), drafts, [[1.0, 2.0]])  # wrong dimension
    assert _texts(session) == ["a", "b"]
    assert repo.get_document_index(session, SourceType.GDOC)["d1"].content_hash == "h1"


def test_count_mismatch_rejected(session):
    drafts, _ = _chunks("a")
    with pytest.raises(StorageError):
        repo.upsert_document(session, _doc(), drafts, [])
    assert repo.get_document_counts(session) == (0, 0)


def test_parse_failed_has_no_chunks_and_recovers(session):
    repo.upsert_document(session, _doc(), *_chunks("a"))
    repo.mark_parse_failed(session, _ref(), ["bad file"])
    assert repo.get_document_counts(session) == (1, 0)
    assert repo.get_document_index(session, SourceType.GDOC)["d1"].status == "parse_failed"

    again = repo.upsert_document(session, _doc(), *_chunks("a"))
    assert (again.action, again.chunk_count) == ("updated", 1)


def test_parse_failed_new_file(session):
    repo.mark_parse_failed(session, _ref(), ["bad file"])
    assert repo.get_document_counts(session) == (1, 0)


def test_delete_cascades(session):
    repo.upsert_document(session, _doc(), *_chunks("a"))
    repo.upsert_document(session, _doc(source_id="d2"), *_chunks("b"))
    assert repo.delete_documents(session, SourceType.GDOC, []) == 0
    assert repo.delete_documents(session, SourceType.GSHEET, ["d1"]) == 0
    assert repo.delete_documents(session, SourceType.GDOC, ["d1", "missing"]) == 1
    assert repo.get_document_counts(session) == (1, 1)
