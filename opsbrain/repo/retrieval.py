"""Hybrid retrieval: pgvector cosine + Postgres full-text search, fused by RRF (ADR-2)."""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import cast, func, literal, select, text
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from opsbrain.db.session import StorageError
from opsbrain.db.tables import Chunk, Document
from opsbrain.models import RetrievedChunk

# Builds 'lex1' | 'lex2' | ... from the question's own lexemes (stemmed, stop words removed).
# It is cast with ::tsquery, not to_tsquery(), so lexemes are not stemmed a second time.
_OR_QUERY_SQL = text(
    r"""
    SELECT string_agg(
        '''' || replace(replace(lexeme, '\', '\\'), '''', '''''') || '''', ' | ')
    FROM unnest(to_tsvector('english', :q))
    """
)

_COLUMNS = (
    Chunk.id.label("chunk_id"),
    Chunk.document_id,
    Chunk.text,
    Chunk.section_header,
    Chunk.deep_url,
    Document.title.label("doc_title"),
    Document.source_modified_at,
)


def _to_chunk(row: Any, position: int, **scores: float) -> RetrievedChunk:
    """Row -> model. fused_score is the single-list RRF score until rrf_fuse overwrites it."""
    return RetrievedChunk(
        chunk_id=row.chunk_id,
        document_id=row.document_id,
        text=row.text,
        doc_title=row.doc_title,
        section_header=row.section_header,
        deep_url=row.deep_url,
        source_modified_at=row.source_modified_at,
        fused_score=1.0 / (60 + position),
        **scores,
    )


def rrf_fuse(
    vector_hits: list[RetrievedChunk],
    keyword_hits: list[RetrievedChunk],
    *,
    k: int = 60,
    limit: int = 6,
) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion: score = sum of 1 / (k + rank), rank starting at 1. Pure."""
    merged: dict[Any, RetrievedChunk] = {}
    scores: dict[Any, float] = {}
    for hits in (vector_hits, keyword_hits):
        seen: set[Any] = set()
        for hit in hits:
            key = hit.chunk_id
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (max(k, 0) + len(seen))
            previous = merged.get(key)
            if previous is None:
                merged[key] = hit
                continue
            update = {
                name: getattr(hit, name)
                for name in ("vector_similarity", "keyword_rank")
                if getattr(previous, name) is None
            }
            merged[key] = previous.model_copy(update=update)
    ordered = sorted(
        merged,
        key=lambda key: (-scores[key], -(merged[key].vector_similarity or 0.0), str(key)),
    )
    return [
        merged[key].model_copy(update={"fused_score": scores[key]})
        for key in ordered[: max(limit, 0)]
    ]


def vector_search(
    session: Session, query_embedding: list[float], k: int = 20
) -> list[RetrievedChunk]:
    """Nearest chunks by cosine distance; similarity = 1 - distance, clamped to 0..1."""
    if k <= 0:
        return []
    distance = Chunk.embedding.cosine_distance(query_embedding)
    statement = (
        select(*_COLUMNS, distance.label("distance"))
        .join(Document, Document.id == Chunk.document_id)
        .order_by(distance)
        .limit(k)
    )
    try:
        rows = session.execute(statement).all()
    except SQLAlchemyError as exc:
        raise StorageError(str(exc)) from exc
    hits = []
    for position, row in enumerate(rows, start=1):
        similarity = 1.0 - float(row.distance)
        # a zero vector gives a NaN distance
        similarity = 0.0 if math.isnan(similarity) else min(1.0, max(0.0, similarity))
        hits.append(_to_chunk(row, position, vector_similarity=similarity))
    return hits


def keyword_search(session: Session, query_text: str, k: int = 20) -> list[RetrievedChunk]:
    """Full-text hits matching ANY query lexeme, best ts_rank first. keyword_rank is that score."""
    cleaned = query_text.replace("\x00", " ").strip()
    if not cleaned or k <= 0:
        return []
    try:
        or_query = session.execute(_OR_QUERY_SQL, {"q": cleaned}).scalar()
        if not or_query:  # only stop words or punctuation
            return []
        tsquery = cast(literal(or_query), TSQUERY)
        score = func.ts_rank(Chunk.tsv, tsquery, 1)
        statement = (
            select(*_COLUMNS, score.label("score"))
            .join(Document, Document.id == Chunk.document_id)
            .where(Chunk.tsv.op("@@")(tsquery))
            .order_by(score.desc(), Chunk.id)
            .limit(k)
        )
        rows = session.execute(statement).all()
    except SQLAlchemyError as exc:
        raise StorageError(str(exc)) from exc
    return [
        _to_chunk(row, position, keyword_rank=float(row.score))
        for position, row in enumerate(rows, start=1)
    ]


def hybrid_search(
    session: Session,
    query_text: str,
    query_embedding: list[float],
    *,
    k_each: int = 20,
    k_final: int = 6,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """Run both searches and fuse them."""
    return rrf_fuse(
        vector_search(session, query_embedding, k_each),
        keyword_search(session, query_text, k_each),
        k=rrf_k,
        limit=k_final,
    )
