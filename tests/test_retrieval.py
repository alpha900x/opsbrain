from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from opsbrain.db.tables import Chunk, Document
from opsbrain.models import RetrievedChunk
from opsbrain.repo.retrieval import hybrid_search, keyword_search, rrf_fuse, vector_search

WHEN = datetime(2026, 1, 2, tzinfo=UTC)


def vec(*head: float) -> list[float]:
    return list(head) + [0.0] * (384 - len(head))


@pytest.fixture
def session(engine):
    with engine.connect() as conn:
        outer = conn.begin()
        with Session(bind=conn, join_transaction_mode="create_savepoint") as s:
            s.execute(delete(Document))  # rolled back below
            yield s
        outer.rollback()


def add(session, body: str, embedding: list[float]) -> UUID:
    doc = Document(
        source="gdoc", source_id=str(uuid4()), title=f"Title {body[:10]}", url="https://x/d",
        source_modified_at=WHEN, content_hash="h",
    )
    session.add(doc)
    session.flush()
    chunk = Chunk(
        document_id=doc.id, ordinal=0, text=body, section_header="S", heading_path=["S"],
        deep_url="https://x/d#s", token_count=5, embedding=embedding,
    )
    session.add(chunk)
    session.flush()
    return chunk.id


@pytest.fixture
def corpus(session):
    return {
        "code": add(session, "Form FC-104 is required for damaged pallets.", vec(0, 1)),
        "freight": add(session, "To file a freight claim, email the carrier.", vec(1, 0)),
        "pto": add(session, "Drivers accrue vacation days monthly.", vec(0.6, 0.8)),
    }


def test_keyword_only_hit_on_code(session, corpus):
    hits = keyword_search(session, "FC-104")
    assert [h.chunk_id for h in hits] == [corpus["code"]]
    assert hits[0].keyword_rank > 0 and hits[0].vector_similarity is None
    assert hits[0].doc_title.startswith("Title") and hits[0].source_modified_at == WHEN
    assert hits[0].deep_url == "https://x/d#s"


def test_semantic_only_hit(session, corpus):
    hits = hybrid_search(session, "zebra", vec(0.6, 0.8))
    assert hits[0].chunk_id == corpus["pto"]
    assert hits[0].keyword_rank is None
    assert hits[0].vector_similarity == pytest.approx(1.0, abs=1e-5)


def test_natural_question_gets_keyword_hits(session, corpus):
    hits = keyword_search(session, "How do I file a freight claim for my shipment?")
    assert hits[0].chunk_id == corpus["freight"]


@pytest.mark.parametrize("query", ["", "   ", "the of and", "?!", "\x00"])
def test_empty_query(session, corpus, query):
    assert keyword_search(session, query) == []


@pytest.mark.parametrize("query", ["driver's (claim) & | ! :*", r"C:\ops\claim 'x", "a<->b"])
def test_hostile_query_does_not_error(session, corpus, query):
    keyword_search(session, query)


def test_similarity_clamped_and_ordered(session, corpus):
    hits = vector_search(session, vec(-1, 0))
    assert len(hits) == 3
    assert all(0.0 <= h.vector_similarity <= 1.0 for h in hits)
    ordered = vector_search(session, vec(1, 0))
    assert [h.chunk_id for h in ordered] == [corpus[n] for n in ("freight", "pto", "code")]
    assert [h.vector_similarity for h in ordered] == pytest.approx([1.0, 0.6, 0.0], abs=1e-5)


def test_zero_vector_gives_zero_similarity(session, corpus):
    assert all(h.vector_similarity == 0.0 for h in vector_search(session, vec()))


def test_hybrid_merges_scores_and_limits(session, corpus):
    hits = hybrid_search(session, "freight claim", vec(1, 0), k_final=2)
    assert len(hits) == 2 and hits[0].chunk_id == corpus["freight"]
    assert hits[0].keyword_rank is not None and hits[0].vector_similarity is not None
    assert hits[0].fused_score == pytest.approx(2 / 61)


def test_empty_index(session):
    assert hybrid_search(session, "claim", vec(1)) == []


def mk(chunk_id: UUID, **scores) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id, document_id=uuid4(), text="t", doc_title="d", section_header="s",
        deep_url="u", source_modified_at=WHEN, fused_score=0, **scores,
    )


def test_rrf_order_and_scores():
    a, b, c = uuid4(), uuid4(), uuid4()
    out = rrf_fuse(
        [mk(a, vector_similarity=0.9), mk(b, vector_similarity=0.8)],
        [mk(b, keyword_rank=0.5), mk(c, keyword_rank=0.4)],
    )
    assert [h.chunk_id for h in out] == [b, a, c]
    assert out[0].fused_score == pytest.approx(1 / 62 + 1 / 61)
    assert (out[0].vector_similarity, out[0].keyword_rank) == (0.8, 0.5)


def test_rrf_edges():
    a = uuid4()
    assert rrf_fuse([], []) == []
    assert rrf_fuse([mk(a)], [], limit=0) == []
    assert rrf_fuse([mk(a), mk(a)], [])[0].fused_score == pytest.approx(1 / 61)
