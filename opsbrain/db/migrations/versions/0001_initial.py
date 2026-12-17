"""initial schema: pgvector extension, all tables, HNSW + GIN indexes

Revision ID: 0001
Revises:
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql as pg

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UUID_PK = dict(server_default=sa.text("gen_random_uuid()"))
NOW = sa.text("now()")


def _ts(name: str, **kw) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=NOW, nullable=False, **kw)


def _jsonb(name: str, literal: str) -> sa.Column:
    return sa.Column(
        name, pg.JSONB(), nullable=False, server_default=sa.text(f"'{literal}'::jsonb")
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "documents",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        _jsonb("folder_path", "[]"),
        sa.Column("mime_type", sa.Text()),
        sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="ok"),
        _jsonb("parse_warnings", "[]"),
        _ts("last_synced_at"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.UniqueConstraint("source", "source_id", name="uq_documents_source_source_id"),
        sa.CheckConstraint("status in ('ok', 'parse_failed')", name="ck_documents_status"),
    )

    op.create_table(
        "chunks",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column(
            "document_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("section_header", sa.Text(), nullable=False),
        _jsonb("heading_path", "[]"),
        sa.Column("deep_url", sa.Text(), nullable=False),
        sa.Column("locator", sa.Text()),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column(
            "tsv",
            pg.TSVECTOR(),
            sa.Computed("to_tsvector('english', text)", persisted=True),
        ),
        sa.UniqueConstraint("document_id", "ordinal", name="uq_chunks_document_id_ordinal"),
    )
    op.create_index("ix_chunks_document_id", "chunks", ["document_id"])
    op.create_index(
        "ix_chunks_embedding_hnsw",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")

    op.create_table(
        "sync_runs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        _jsonb("stats", "{}"),
        _jsonb("errors", "[]"),
    )

    op.create_table(
        "interactions",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column("thread_ts", sa.Text(), nullable=False),
        sa.Column("message_ts", sa.Text(), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("question_embedding", Vector(384), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("answer_text", sa.Text()),
        _jsonb("citations", "[]"),
        _jsonb("retrieved_chunk_ids", "[]"),
        sa.Column("top_vector_similarity", sa.Float()),
        sa.Column("reason", sa.Text()),
        sa.Column("model", sa.Text()),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("bot_message_ts", sa.Text()),
        _ts("created_at"),
        sa.UniqueConstraint("channel_id", "message_ts", name="uq_interactions_channel_message_ts"),
        sa.CheckConstraint(
            "status in ('answered', 'unanswerable', 'error')", name="ck_interactions_status"
        ),
    )

    op.create_table(
        "feedback",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column(
            "interaction_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("interactions.id"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("interaction_id", "user_id", name="uq_feedback_interaction_user"),
        sa.CheckConstraint("value in ('up', 'down')", name="ck_feedback_value"),
    )

    op.create_table(
        "triage_tickets",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column(
            "interaction_id",
            pg.UUID(as_uuid=True),
            sa.ForeignKey("interactions.id"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("cluster_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("topic_label", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default="open"),
        _jsonb("notes", "[]"),
        sa.Column("drafted_snippet", sa.Text()),
        _jsonb("target_suggestions", "[]"),
        sa.Column("resolved_by", sa.Text()),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("slack_notified_at", sa.DateTime(timezone=True)),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("interaction_id", "kind", name="uq_triage_tickets_interaction_kind"),
        sa.CheckConstraint("kind in ('unanswered', 'downvoted')", name="ck_triage_tickets_kind"),
        sa.CheckConstraint(
            "status in ('open', 'drafted', 'resolved')", name="ck_triage_tickets_status"
        ),
    )

    op.create_table(
        "admin_users",
        sa.Column("slack_user_id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        _ts("created_at"),
    )

    op.create_table(
        "digest_runs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True, **UUID_PK),
        sa.Column("week_start", sa.Date(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        _jsonb("payload", "{}"),
        sa.Column("slack_ts", sa.Text()),
        _ts("created_at"),
        sa.UniqueConstraint("week_start", name="uq_digest_runs_week_start"),
        sa.CheckConstraint("status in ('posted', 'failed')", name="ck_digest_runs_status"),
    )


def downgrade() -> None:
    for table in (
        "digest_runs",
        "admin_users",
        "triage_tickets",
        "feedback",
        "interactions",
        "sync_runs",
        "chunks",
        "documents",
    ):
        op.drop_table(table)
    op.execute("DROP EXTENSION IF EXISTS vector")
