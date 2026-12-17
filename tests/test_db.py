from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text

from opsbrain.db.session import StorageError, session_scope
from opsbrain.db.tables import Base, Chunk, Document

EXPECTED_TABLES = {
    "documents",
    "chunks",
    "sync_runs",
    "interactions",
    "feedback",
    "triage_tickets",
    "admin_users",
    "digest_runs",
}


def _vec(first: float = 1.0, dim: int = 384) -> list[float]:
    return [first] + [0.0] * (dim - 1)


def _doc(**kw) -> Document:
    return Document(
        source="gdoc",
        source_id=kw.pop("source_id", uuid.uuid4().hex),
        title="Freight Claims SOP",
        url="https://example.test/doc",
        source_modified_at=datetime(2026, 1, 1, tzinfo=UTC),
        content_hash="h",
        **kw,
    )


def test_migration_creates_every_table(engine):
    names = set(inspect(engine).get_table_names())
    assert EXPECTED_TABLES <= names


def test_vector_extension_and_indexes(engine):
    with engine.connect() as conn:
        assert conn.execute(text("select 1 from pg_extension where extname='vector'")).scalar()
        idx = dict(
            conn.execute(
                text("select indexname, indexdef from pg_indexes where tablename='chunks'")
            ).all()
        )
    assert (
        "hnsw" in idx["ix_chunks_embedding_hnsw"]
        and "vector_cosine_ops" in idx["ix_chunks_embedding_hnsw"]
    )
    assert "gin" in idx["ix_chunks_tsv"].lower()
    assert "ix_chunks_document_id" in idx


def test_orm_matches_migration(engine):
    """The ORM metadata and the hand-written migration must not drift."""
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        diffs = compare_metadata(ctx, Base.metadata)
    assert diffs == []


def test_chunk_round_trips_vector_and_generated_tsv(engine):
    doc_id = None
    with session_scope() as s:
        doc = _doc()
        s.add(doc)
        s.flush()
        doc_id = doc.id
        s.add(
            Chunk(
                document_id=doc.id,
                ordinal=0,
                text="How to file a freight claim for damaged pallets",
                section_header="Filing a claim",
                deep_url="https://example.test/doc#heading=h.1",
                token_count=10,
                embedding=_vec(0.25),
            )
        )
    with session_scope() as s:
        chunk = s.scalars(select(Chunk).where(Chunk.document_id == doc_id)).one()
        assert len(chunk.embedding) == 384
        assert float(chunk.embedding[0]) == pytest.approx(0.25)
        assert float(chunk.embedding[1]) == 0.0
        assert "freight" in chunk.tsv and "claim" in chunk.tsv
        assert s.execute(
            select(Chunk.id).where(Chunk.tsv.op("@@")(text("to_tsquery('english', 'pallet')")))
        ).first()
        # cosine distance of a vector with itself is 0
        dist = s.execute(
            select(Chunk.embedding.cosine_distance(_vec(0.25))).where(Chunk.id == chunk.id)
        ).scalar_one()
        assert dist == pytest.approx(0.0, abs=1e-6)


def test_wrong_dimension_is_rejected(engine):
    with pytest.raises(StorageError):
        with session_scope() as s:
            doc = _doc()
            s.add(doc)
            s.flush()
            s.add(
                Chunk(
                    document_id=doc.id,
                    ordinal=0,
                    text="x",
                    section_header="h",
                    deep_url="u",
                    token_count=1,
                    embedding=_vec(1.0, dim=10),
                )
            )


def test_session_scope_rolls_back_on_error(engine):
    sid = uuid.uuid4().hex
    with pytest.raises(RuntimeError):
        with session_scope() as s:
            s.add(_doc(source_id=sid))
            s.flush()
            raise RuntimeError("boom")
    with session_scope() as s:
        assert s.scalars(select(Document).where(Document.source_id == sid)).first() is None


def test_session_scope_wraps_db_errors_in_storage_error(engine):
    sid = uuid.uuid4().hex
    with session_scope() as s:
        s.add(_doc(source_id=sid))
    with pytest.raises(StorageError):  # UNIQUE(source, source_id)
        with session_scope() as s:
            s.add(_doc(source_id=sid))
    with session_scope() as s:  # and the failed attempt left nothing behind
        assert len(s.scalars(select(Document).where(Document.source_id == sid)).all()) == 1


def test_deleting_document_cascades_chunks(engine):
    with session_scope() as s:
        doc = _doc()
        s.add(doc)
        s.flush()
        s.add(
            Chunk(
                document_id=doc.id,
                ordinal=0,
                text="x",
                section_header="h",
                deep_url="u",
                token_count=1,
                embedding=_vec(),
            )
        )
        doc_id = doc.id
    with session_scope() as s:
        s.execute(text("delete from documents where id = :i"), {"i": doc_id})
    with session_scope() as s:
        assert s.scalars(select(Chunk).where(Chunk.document_id == doc_id)).first() is None


def test_chunk_ordinal_unique_per_document(engine):
    with pytest.raises(StorageError):
        with session_scope() as s:
            doc = _doc()
            s.add(doc)
            s.flush()
            for _ in range(2):
                s.add(
                    Chunk(
                        document_id=doc.id,
                        ordinal=0,
                        text="x",
                        section_header="h",
                        deep_url="u",
                        token_count=1,
                        embedding=_vec(),
                    )
                )
