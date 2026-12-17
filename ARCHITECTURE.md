# OpsBrain v1 (reduced scope): ARCHITECTURE

> Build sessions receive ONLY `ARCHITECTURE.md`, `ROADMAP.md`, `PROJECT_STATE.md`. This file replaces the earlier ARCHITECTURE.md. Section 0 is the authoritative requirements digest.

Local build (Docker Compose: Postgres + app). Synthetic documents only. LLM: Groq `openai/gpt-oss-120b`. Embeddings: local. Budget: about $2,000 to 2,500.

## 0. Requirements digest (authoritative)

**Source (only one):** Google Drive folder `Ops_SOPs`: Google Docs, PDFs (OCR for scanned safety forms), multi-tab Google Sheets.

- R-1 Exclude folders whose name starts with `_Archive` or `Manager_`, at any depth, with their whole subtree. Case-insensitive.
- R-2 Exclude files whose title contains `[OLD]` or `DEPRECATED`. Case-insensitive.
- R-3 Docs keep H1 to H3 structure. Sheets: all tabs; every chunk repeats tab name and column headers. PDFs: text first, Tesseract OCR for sparse pages, warnings for illegible scans.
- R-4 Slack: `@OpsBrain` mentions in channels, and every DM. Always reply in-thread.
- R-5 Zero hallucination: answer only from retrieved Drive content, otherwise refuse.
- R-6 Every answer has a clickable source document link, section or tab header, and last-modified date.
- R-7 Uncovered question: reply "I don't have a verified SOP on that yet. Please check with an Ops Lead." (wording to confirm, O-30).
- R-8 `/sync` slash command re-indexes. Only approved Ops Lead Slack IDs may run it. One sync at a time.
- R-9 Partial API errors never wipe existing docs. Deleted, trashed, excluded or renamed-to-excluded docs are purged by the next successful sync.
- C-1 Secrets only in git-ignored `.env`. C-2 One Postgres 16 + pgvector. C-3 No LangChain/LlamaIndex.

**Removed from earlier scope:** Notion, web dashboard and login, 15-minute poller, triage queue and `#ops-bot-triage`, 👍/👎 feedback, snippet drafting, weekly digest.

**Consequence:** the index changes only when a lead runs `/sync`. Until then an edited or deleted policy can still be cited.

## 1. Stack and decisions

Python 3.12, `slack-bolt` (Socket Mode), PostgreSQL 16 + pgvector, SQLAlchemy 2 (sync) + Alembic + psycopg3, Pydantic v2, `openai` SDK pointed at Groq, `fastembed` `BAAI/bge-small-en-v1.5` (384 dims), `google-api-python-client` + `google-auth` (service account, read-only), `pypdf`, `pypdfium2`, `pytesseract`, `tiktoken`, pytest, ruff.

- ADR-1 One process: Slack Socket Mode handler; sync runs in a background thread. No web server, queue or scheduler.
- ADR-2 Hybrid search = pgvector cosine + Postgres FTS, fused by Reciprocal Rank Fusion (k=60). Not literal BM25.
- ADR-3 Fully synchronous code.
- ADR-4 Citations are built from DB metadata, never from LLM text.
- ADR-5 Code already built in Sprints 0 and 1 is not refactored. Unused models, tables and settings stay dormant; removing them costs budget and risks green tests.

## 2. Environment variables (dummy values)

```
LOG_LEVEL=INFO
DATABASE_URL=postgresql+psycopg://opsbrain:opsbrain@localhost:5432/opsbrain
GROQ_API_KEY=gsk-dummy
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=openai/gpt-oss-120b
EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
EMBEDDING_DIM=384
SLACK_BOT_TOKEN=xoxb-dummy
SLACK_APP_TOKEN=xapp-dummy
ADMIN_SLACK_USER_IDS=U0000000001,U0000000002   # the approved Ops Leads for /sync
GOOGLE_SERVICE_ACCOUNT_JSON={"type":"service_account","client_email":"dummy@dummy.iam.gserviceaccount.com","private_key":"dummy"}
GDRIVE_ROOT_FOLDER_ID=1AbCdEfDummyFolderId
OCR_ENABLED=true
EXCLUDED_FOLDER_PREFIXES=_Archive,Manager_
EXCLUDED_TITLE_MARKERS=[OLD],DEPRECATED
SYNC_MAX_PURGE_FRACTION=0.30
CHUNK_MAX_TOKENS=500
CHUNK_OVERLAP_TOKENS=50
SHEET_ROWS_PER_CHUNK=15
PDF_MIN_CHARS_PER_PAGE=40
OCR_MIN_CONFIDENCE=80
RETRIEVAL_K_EACH=20
RETRIEVAL_K_FINAL=6
RRF_K=60
MIN_VECTOR_SIMILARITY=0.35     # placeholder, calibrated in Sprint 8
```
`Settings` fields are the lower-cased names; comma lists are `list[str]`; secrets default to `""`, so check they are non-empty at first use. Other fields exist in `config.py` and are unused.

## 3. Directory structure

```
opsbrain/
  config.py models.py logging_setup.py      (built)
  util/tokens.py hashing.py                 (built)
  db/tables.py session.py migrations/       (built)
  ingest/filters.py chunker.py              (built)
  ingest/embeddings.py clients.py locks.py sync.py
  ingest/sources/gdrive.py gdocs.py gsheets.py pdf.py
  repo/documents.py retrieval.py
  qa/prompts.py answer.py
  slack/blocks.py handlers.py commands.py app.py
  main.py cli.py
tests/   fakes.py fakes_google.py conftest.py test_*.py fixtures/
eval/    questions.jsonl run_eval.py
demo_data/   docs/SETUP_AND_RUNBOOK.md   Dockerfile   docker-compose.yml
```

## 4. HTTP routes

None. Slack uses Socket Mode, including the `/sync` command.

## 5. Shared models (`opsbrain/models.py`, already built)

All cross-module shapes live here. Fields in use:

- `ErrorInfo(code, message, retryable=False, context={})`
- `Result[T](ok, value=None, error=None, warnings=[])`; helpers `ok(value, warnings=None)`, `fail(code, message, *, retryable=False, **context)`
- `SourceType`: `GDOC="gdoc"`, `GSHEET="gsheet"`, `GPDF="gpdf"` (`NOTION` dormant)
- `SourceFileRef(source, source_id, title, url, modified_at, mime_type=None, folder_path=[])`
- `Listing(files, complete, excluded_count=0, warnings=[])`
- `ParsedSection(heading_path, text, prefix="", anchor_url=None, locator=None)`
- `ParsedDocument(ref, sections, content_hash, warnings=[])`
- `ChunkDraft(ordinal, text, section_header, heading_path, deep_url, locator, token_count)`
- `DocumentIndexEntry(document_id, source_id, source_modified_at, content_hash, status: "ok"|"parse_failed")`
- `UpsertOutcome(document_id, action: "inserted"|"updated"|"unchanged", chunk_count)`
- `RetrievedChunk(chunk_id, document_id, text, doc_title, section_header, deep_url, source_modified_at, vector_similarity=None, keyword_rank=None, fused_score)`
- `Citation(doc_title, url, section, last_modified)`
- `GroundedAnswer(status: "answered"|"unanswerable"|"error", answer_text=None, citations=[], retrieved_chunk_ids=[], top_vector_similarity=None, reason=None, model=None, latency_ms=0)`
- `SourceSyncStats(listed, inserted, updated, unchanged, purged, failed, excluded, listing_complete)` (all default 0/False)
- `SyncReport(run_id, trigger: "scheduled"|"manual", status: "success"|"partial"|"failed"|"skipped_locked", started_at, finished_at, per_source: dict[str, SourceSyncStats], errors=[])`. Always `trigger="manual"`, key `"drive"`.
- `ForceSyncResult(started, reason: "started"|"already_running")`

## 6. Database (already migrated, revision 0001)

- `documents`: id, source, source_id, title, url, folder_path, mime_type, source_modified_at, content_hash, status (`ok`/`parse_failed`), parse_warnings, last_synced_at, chunk_count. UNIQUE(source, source_id).
- `chunks`: id, document_id (FK, cascade), ordinal, text, section_header, heading_path, deep_url, locator, token_count, embedding vector(384), tsv (generated). HNSW + GIN indexes. UNIQUE(document_id, ordinal).
- `sync_runs`: id, trigger, status, started_at, finished_at (nullable), stats, errors.
- Dormant: interactions, feedback, triage_tickets, admin_users, digest_runs.
- Sync lock: Postgres advisory lock key `7424001`.

## 7. Module signatures and failure behavior

Outside-world functions (Google, Groq, Slack, OCR) NEVER raise; they log and return `Result` or a status model. Repo functions raise `StorageError`. Pure functions never raise on bad input.

### Built (import, do not reopen)
```python
get_settings() -> Settings
configure_logging(level="INFO") -> None
get_engine() -> Engine;  session_scope() -> ContextManager[Session];  class StorageError(Exception)
count_tokens(text) -> int;  sha256_text(text) -> str
is_excluded_folder_name(name, prefixes) -> bool;  is_excluded_title(title, markers) -> bool
chunk_sections(doc: ParsedDocument, *, max_tokens=500, overlap_tokens=50) -> list[ChunkDraft]
```

### Storage and retrieval
```python
# ingest/embeddings.py  (lazy model; all-or-nothing; code "embedding_failed")
def embed_texts(texts: list[str], *, embedder: Any|None=None, model: str|None=None, batch_size: int=64) -> Result[list[list[float]]]
def embed_query(text: str, *, embedder: Any|None=None) -> Result[list[float]]

# repo/documents.py
def get_document_index(session, source: SourceType) -> dict[str, DocumentIndexEntry]     # keyed by source_id
def upsert_document(session, parsed: ParsedDocument, chunks: list[ChunkDraft], embeddings: list[list[float]]) -> UpsertOutcome
#  atomic chunk replace; "unchanged" only if hash equal AND stored status is ok (still refreshes title/url/modified_at)
def mark_parse_failed(session, ref: SourceFileRef, warnings: list[str]) -> UUID          # removes chunks
def delete_documents(session, source: SourceType, source_ids: list[str]) -> int
def get_document_counts(session) -> tuple[int, int]                                       # (documents, chunks)

# repo/retrieval.py
def rrf_fuse(vector_hits: list[RetrievedChunk], keyword_hits: list[RetrievedChunk], *, k: int=60, limit: int=6) -> list[RetrievedChunk]   # pure
def vector_search(session, query_embedding: list[float], k: int=20) -> list[RetrievedChunk]   # similarity = 1 - cosine distance, clamped 0..1
def keyword_search(session, query_text: str, k: int=20) -> list[RetrievedChunk]
#  OR the query lexemes (natural questions rarely match with AND); empty query -> []
def hybrid_search(session, query_text, query_embedding, *, k_each=20, k_final=6, rrf_k=60) -> list[RetrievedChunk]
```

### Ingestion
```python
# ingest/clients.py  (lazy; missing creds -> None, logged; build fresh per sync run, Google clients are not thread-safe)
@dataclass
class SourceClients: drive: Any; docs: Any; sheets: Any; ocr: Callable|None; embedder: Any
def build_clients(settings: Settings) -> SourceClients

# ingest/sources/gdrive.py
def list_drive_files(drive, root_folder_id: str, *, excluded_prefixes: Sequence[str], excluded_markers: Sequence[str]) -> Listing
#  first fetch the root folder itself (inaccessible -> complete=False); recursive; paginate; skip trashed, excluded
#  folders+subtrees, excluded titles; keep Docs, Sheets, PDFs. ANY API error -> complete=False
def download_file_bytes(drive, file_id: str) -> Result[bytes]                     # "drive_download_failed"
def get_file_ref(drive, file_id: str) -> Result[SourceFileRef]                    # "drive_metadata_failed"

# Google API errors: retryable=False only for HTTP 400 (bad content); auth/403/404/429/5xx/network are
# retryable so they never wipe indexed data (R-9). Unreadable response content: retryable=False
def parse_google_doc(docs, ref) -> Result[ParsedDocument]                         # "gdoc_parse_failed"
#  split on HEADING_1..3; anchor = url + "#heading=<headingId>" (verify O-4); tables -> "a | b | c"
def parse_google_sheet(sheets, ref, *, rows_per_chunk: int=15) -> Result[ParsedDocument]   # "gsheet_parse_failed"
#  one section per row group per tab; prefix = "Sheet: T | Tab: X | Columns: ..."; row = "c1: v1; c2: v2"
#  locator "Tab: X"; anchor = url + "#gid=<sheetId>"; blank tabs skipped with warning
def parse_pdf(pdf_bytes: bytes, ref, *, min_chars_per_page: int=40, ocr: Callable[[bytes], Result[OcrPage]]|None=None) -> Result[ParsedDocument]
#  sparse page -> render (pypdfium2) -> ocr; one section per page, locator "Page N", anchor "#page=N" (verify O-5)
#  zero text overall -> "pdf_no_text"; low OCR confidence -> warning
def ocr_page_tesseract(png_bytes: bytes) -> Result[OcrPage]                       # "tesseract_failed"
#  OcrPage(text: str, avg_confidence: float) is defined in pdf.py (module-local)
# content_hash = sha256_text of all sections' heading_path+prefix+text with whitespace collapsed
#   (gdrive.compute_content_hash; heading included so renames refresh citations)

# ingest/locks.py
def sync_lock(engine) -> ContextManager[bool]                    # advisory lock on a dedicated connection

# ingest/sync.py
def plan_purge(indexed_ids: set[str], listed_ids: set[str], *, listing_complete: bool,
               max_fraction: float, allow_large: bool=False) -> tuple[set[str], str|None]     # pure; (ids, blocked_reason)
def run_sync(trigger="manual", *, settings=None, clients=None, allow_large_purge: bool=False) -> SyncReport   # NEVER raises
def request_sync(on_done: Callable[[SyncReport], None], *, allow_large_purge: bool=False, settings=None) -> ForceSyncResult
#  non-blocking: daemon thread; "already_running" if lock held. The thread itself holds the lock; no check-then-start race
#  (handshake with threading.Event); exceptions in on_done are logged
```

**`run_sync` algorithm:** lock (else `skipped_locked`) → list → per file skip if `modified_at` unchanged and status ok → parse → chunk → embed → upsert. Then purge via `plan_purge` → write `sync_runs`.

**Failure rules (protect existing data):**
1. Listing incomplete: purge nothing (`listing_incomplete`). Not overridable.
2. Listing has zero files while the index is not empty: purge nothing (`empty_listing`). Not overridable (usually lost folder access).
3. Purge set above `SYNC_MAX_PURGE_FRACTION`: purge nothing (`purge_aborted_safety_valve`) unless `allow_large_purge`.
4. Retryable fetch error, or embedding failure: keep the old version, count as failed.
5. Non-retryable parse error, or zero chunks: `mark_parse_failed`.
6. Any blocked purge or failed file: status `partial`.

### QA
```python
# qa/answer.py
def answer_question(question: str, *, session_factory=None, settings=None, llm_client=None, embedder=None) -> GroundedAnswer   # NEVER raises
# qa/prompts.py
def build_messages(question: str, chunks: list[RetrievedChunk]) -> list[dict]     # pure; chunks labelled C1..Cn
```
Flow: strip mention; empty → unanswerable → embed → hybrid search → gate: unanswerable without an LLM call if there are no chunks, or top similarity < `MIN_VECTOR_SIMILARITY` and no code-like token (containing a digit) from the question appears in a chunk → LLM JSON `{answerable: bool, answer: str, used_chunk_ids: list[str]}` (labels C1..Cn), context marked as untrusted data → not answerable or no valid label → unanswerable → citations from chunk metadata, deduped by document + section. LLM, DB, embedding or JSON failure → `status="error"`.

### Slack
```python
# slack/blocks.py (pure)
def answer_blocks(answer: GroundedAnswer) -> list[dict]       # text + "<url|title> › section · Last modified YYYY-MM-DD" (America/New_York)
def fallback_blocks() -> list[dict]                            # R-7 text
def error_blocks() -> list[dict]                               # "Something went wrong, please try again."
def sync_summary_text(report: SyncReport) -> str               # counts, warnings, what to do if a purge was blocked
#  escape &, <, > in all document/LLM text (blocks <!channel> injection); respect Slack length limits
# slack/handlers.py
@dataclass
class BotDeps: settings: Settings; answer_fn: Callable; sync_fn: Callable
def register_handlers(app, deps: BotDeps) -> None
#  app_mention + message.im -> reply with thread_ts = event.thread_ts or event.ts; ignore bot/edited messages;
#  in-memory dedupe of recent (channel, ts); any exception -> log + error_blocks
# slack/commands.py
def is_ops_lead(user_id: str, settings: Settings) -> bool      # empty list -> nobody
def register_sync_command(app, deps: BotDeps) -> None
#  ack() immediately; non-lead -> ephemeral refusal; "/sync" or "/sync confirm" (confirm = allow_large_purge);
#  reply "started"/"already running", then post the summary via respond() (ephemeral)
# slack/app.py
def build_slack_app(settings, deps: BotDeps|None=None) -> Any;  def start_socket_mode(app, settings) -> None   # blocking
#  (S8a: optional `deps` added for tests; default wires answer_question + request_sync)
#  S8a helpers in blocks.py: escape_slack, blocks_to_text (notification text), blocks_for_answer (status -> blocks)
```

### Entry points
`main.py: main() -> None` (logging, config check, Slack app, Socket Mode).
`cli.py`: `migrate` (built), `embed-smoke`, `search-demo`, `drive-list`, `parse-doc`, `parse-sheet`, `parse-pdf`, `sync-once [--allow-large-purge]`, `ask`, `eval`, `slack-run`.

## 8. Data flow

```
/sync (Ops Lead) -> ack -> request_sync -> lock -> list Drive -> diff -> parse/OCR -> chunk -> embed
                 -> upsert -> guarded purge -> sync_runs -> summary to the lead

mention / DM -> answer_question -> embed -> hybrid search -> gate -> Groq -> DB citations
             -> threaded reply (answer | fallback | error)
```

## 9. Cross-cutting rules

Inject external clients; tests use fakes and no network. Never log secrets or document text. Store UTC. No new dependencies without a Decision entry. Document content is untrusted LLM input.

## 10. Open items (verify, do not assume)

- O-4 Docs heading link format. O-5 Drive PDF `#page=N` (fall back to the file URL).
- O-11 Slack scopes; expected `app_mentions:read`, `chat:write`, `im:history`, `commands`, plus events `app_mention`, `message.im` and the Messages tab for DMs.
- O-13 Channel follow-ups need a new mention (planned).
- O-15/17 Groq key, model id, JSON-schema support, rate limits. Fallback: JSON-object mode + validation + one retry.
- O-19 Tesseract binary install.
- O-29 `/sync` command name availability, `response_url` time and use limits for long syncs.
- O-30 Exact fallback wording.
- O-31 bge-small has a 512-token input limit and its tokenizer differs from cl100k: check truncation in Sprint 2; lower `CHUNK_MAX_TOKENS` if needed.
- O-32 Whether `Ops_SOPs` is in a Shared Drive (needs all-drives flags) or contains shortcuts.
- O-33 Anyone in the Slack workspace can ask the bot and so see SOP content. Client to confirm.
