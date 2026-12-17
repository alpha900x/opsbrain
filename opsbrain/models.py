"""ALL shared Pydantic shapes (ARCHITECTURE s4). Other modules import from here."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, Field

T = TypeVar("T")


# ---------- result / errors ----------
class ErrorInfo(BaseModel):
    code: str  # snake_case, e.g. "drive_list_failed"
    message: str
    retryable: bool = False
    context: dict[str, Any] = Field(default_factory=dict)


class Result(BaseModel, Generic[T]):
    ok: bool
    value: T | None = None
    error: ErrorInfo | None = None
    warnings: list[str] = Field(default_factory=list)


def ok(value: T, warnings: list[str] | None = None) -> Result[T]:
    """Successful result carrying `value` (and optional warnings)."""
    return Result(ok=True, value=value, warnings=list(warnings or []))


def fail(code: str, message: str, *, retryable: bool = False, **context: Any) -> Result[Any]:
    """Failed result with a snake_case `code`; extra keyword args go into error.context."""
    return Result(
        ok=False,
        error=ErrorInfo(code=code, message=message, retryable=retryable, context=dict(context)),
    )


# ---------- sources / parsing ----------
class SourceType(str, Enum):
    GDOC = "gdoc"
    GSHEET = "gsheet"
    GPDF = "gpdf"
    NOTION = "notion"


class SourceFileRef(BaseModel):
    source: SourceType
    source_id: str  # Drive file id or Notion page id
    title: str
    url: str  # canonical link to the file/page
    modified_at: datetime  # tz-aware UTC
    mime_type: str | None = None
    folder_path: list[str] = []  # ancestor folder/page titles


class Listing(BaseModel):
    files: list[SourceFileRef]  # in-scope only (exclusions already applied)
    complete: bool  # True only if the whole traversal succeeded. Purge is allowed ONLY if True
    excluded_count: int = 0
    warnings: list[str] = []


class ParsedSection(BaseModel):
    heading_path: list[str]  # e.g. ["Freight Claims", "Filing a claim"]; [] if none
    text: str
    prefix: str = ""  # repeated at the top of every chunk made from this section
    anchor_url: str | None = None  # deep link to this section, else None (fall back to doc url)
    locator: str | None = None  # "Tab: PTO US" / "Page 3" / None


class ParsedDocument(BaseModel):
    ref: SourceFileRef
    sections: list[ParsedSection]
    content_hash: str  # sha256 of normalized section text
    warnings: list[str] = []  # e.g. "page 2 OCR confidence 54"


class ChunkDraft(BaseModel):
    ordinal: int
    text: str  # includes prefix + "Doc > H1 > H2" context line; embedded and searched
    section_header: str  # last element of heading_path, or tab name, or "Page N", or doc title
    heading_path: list[str]
    deep_url: str
    locator: str | None
    token_count: int


# ---------- storage ----------
class DocumentIndexEntry(BaseModel):
    document_id: UUID
    source_id: str
    source_modified_at: datetime
    content_hash: str
    status: Literal["ok", "parse_failed"]


class UpsertOutcome(BaseModel):
    document_id: UUID
    action: Literal["inserted", "updated", "unchanged"]
    chunk_count: int


class StaleDoc(BaseModel):
    document_id: UUID
    title: str
    url: str
    source: SourceType
    source_modified_at: datetime
    days_stale: int


# ---------- retrieval / answering ----------
class RetrievedChunk(BaseModel):
    chunk_id: UUID
    document_id: UUID
    text: str
    doc_title: str
    section_header: str
    deep_url: str
    source_modified_at: datetime
    vector_similarity: float | None = None  # cosine similarity 0..1, None if not in vector hits
    keyword_rank: float | None = None
    fused_score: float


class Citation(BaseModel):
    doc_title: str
    url: str
    section: str
    last_modified: datetime


class GroundedAnswer(BaseModel):
    status: Literal["answered", "unanswerable", "error"]
    answer_text: str | None = None  # Slack mrkdwn-safe plain text, no citations inline
    citations: list[Citation] = []
    retrieved_chunk_ids: list[UUID] = []
    top_vector_similarity: float | None = None
    reason: str | None = None  # why unanswerable/error (for logs + triage)
    model: str | None = None
    latency_ms: int = 0


# ---------- sync ----------
class SourceSyncStats(BaseModel):
    listed: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    purged: int = 0
    failed: int = 0
    excluded: int = 0
    listing_complete: bool = False


class SyncReport(BaseModel):
    run_id: UUID | None
    trigger: Literal["scheduled", "manual"]
    status: Literal["success", "partial", "failed", "skipped_locked"]
    started_at: datetime
    finished_at: datetime
    per_source: dict[str, SourceSyncStats]
    errors: list[ErrorInfo] = []


class SyncStatus(BaseModel):
    last_run: SyncReport | None
    running: bool
    document_count: int
    chunk_count: int


class ForceSyncResult(BaseModel):
    started: bool
    reason: Literal["started", "already_running"]


# ---------- triage ----------
class InteractionRecord(BaseModel):
    id: UUID
    user_id: str
    channel_id: str
    thread_ts: str
    message_ts: str
    question_text: str
    status: Literal["answered", "unanswerable", "error"]
    created_at: datetime


class TriageTicketView(BaseModel):
    id: UUID
    kind: Literal["unanswered", "downvoted"]
    status: Literal["open", "drafted", "resolved"]
    cluster_id: UUID
    topic_label: str
    question_text: str
    slack_user_id: str
    slack_channel_id: str
    thread_permalink: str | None
    created_at: datetime
    notes: list[str] = []
    drafted_snippet: str | None = None


class ClusterView(BaseModel):
    cluster_id: UUID
    topic_label: str
    count: int
    latest_at: datetime
    status_counts: dict[str, int]
    tickets: list[TriageTicketView]


class FeedbackOutcome(BaseModel):
    recorded: bool  # False if duplicate vote with same value
    ticket_created: bool


class TargetSection(BaseModel):
    document_id: UUID
    doc_title: str
    section_header: str
    url: str
    similarity: float


class DraftedSnippet(BaseModel):
    snippet_text: str  # exactly one paragraph
    targets: list[TargetSection]  # best first, up to 3


# ---------- digest / auth ----------
class GapItem(BaseModel):
    topic_label: str
    count: int


class DigestPayload(BaseModel):
    week_start: datetime
    week_end: datetime
    total_questions: int
    answered: int
    deflection_rate: float  # answered_without_downvote / total (see O-8); 0.0 when total == 0
    downvotes: int
    top_gaps: list[GapItem]  # max 5
    stale_docs: list[StaleDoc]


class SlackIdentity(BaseModel):
    user_id: str
    team_id: str
    name: str | None = None
