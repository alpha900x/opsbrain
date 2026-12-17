"""SQLAlchemy ORM tables (ARCHITECTURE s5). Embeddings are fixed at 384 dims (D-7)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    pass


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _now() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


def _jsonb_default(literal: str) -> Mapped[Any]:
    return mapped_column(JSONB, nullable=False, server_default=text(f"'{literal}'::jsonb"))


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_documents_source_source_id"),
        CheckConstraint("status in ('ok', 'parse_failed')", name="ck_documents_status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    folder_path: Mapped[Any] = _jsonb_default("[]")
    mime_type: Mapped[str | None] = mapped_column(Text)
    source_modified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="ok")
    parse_warnings: Mapped[Any] = _jsonb_default("[]")
    last_synced_at: Mapped[datetime] = _now()
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_chunks_document_id_ordinal"),
        Index("ix_chunks_document_id", "document_id"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    document_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    section_header: Mapped[str] = mapped_column(Text, nullable=False)
    heading_path: Mapped[Any] = _jsonb_default("[]")
    deep_url: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[str | None] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    tsv: Mapped[Any] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[uuid.UUID] = _uuid_pk()
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[Any] = _jsonb_default("{}")  # per_source
    errors: Mapped[Any] = _jsonb_default("[]")


class Interaction(Base):
    __tablename__ = "interactions"
    __table_args__ = (
        UniqueConstraint("channel_id", "message_ts", name="uq_interactions_channel_message_ts"),
        CheckConstraint(
            "status in ('answered', 'unanswerable', 'error')", name="ck_interactions_status"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    channel_id: Mapped[str] = mapped_column(Text, nullable=False)
    thread_ts: Mapped[str] = mapped_column(Text, nullable=False)
    message_ts: Mapped[str] = mapped_column(Text, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    question_embedding: Mapped[Any] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    answer_text: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[Any] = _jsonb_default("[]")
    retrieved_chunk_ids: Mapped[Any] = _jsonb_default("[]")
    top_vector_similarity: Mapped[float | None] = mapped_column(Float)
    reason: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    bot_message_ts: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("interaction_id", "user_id", name="uq_feedback_interaction_user"),
        CheckConstraint("value in ('up', 'down')", name="ck_feedback_value"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    interaction_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("interactions.id"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class TriageTicket(Base):
    __tablename__ = "triage_tickets"
    __table_args__ = (
        UniqueConstraint("interaction_id", "kind", name="uq_triage_tickets_interaction_kind"),
        CheckConstraint("kind in ('unanswered', 'downvoted')", name="ck_triage_tickets_kind"),
        CheckConstraint(
            "status in ('open', 'drafted', 'resolved')", name="ck_triage_tickets_status"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    interaction_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("interactions.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    cluster_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    topic_label: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    notes: Mapped[Any] = _jsonb_default("[]")
    drafted_snippet: Mapped[str | None] = mapped_column(Text)
    target_suggestions: Mapped[Any] = _jsonb_default("[]")
    resolved_by: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    slack_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    updated_at: Mapped[datetime] = _now()


class AdminUser(Base):
    __tablename__ = "admin_users"

    slack_user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = _now()


class DigestRun(Base):
    __tablename__ = "digest_runs"
    __table_args__ = (
        UniqueConstraint("week_start", name="uq_digest_runs_week_start"),
        CheckConstraint("status in ('posted', 'failed')", name="ck_digest_runs_status"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[Any] = _jsonb_default("{}")
    slack_ts: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now()
