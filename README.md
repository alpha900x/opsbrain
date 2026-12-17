# OpsBrain

A Slack bot that answers operations questions **only from your own documents**. It reads a shared Google Drive
folder of SOPs (Docs, Sheets and PDFs, including scanned ones), and every answer comes with a link to the source,
the section, and the last-modified date. If the documents don't contain the answer, the bot says so instead of guessing.

Built for a fictional company (Northstar Logistics) as a local portfolio project. The sample documents in
`demo_data/` are synthetic.

## What it does

- **Answers questions in Slack.** @mention the bot in a channel or DM it. It replies in a thread.
- **Cites its sources.** Each answer links to the exact file and section, with the last-modified date.
- **Refuses instead of guessing.** Two checks (a similarity threshold, then the LLM's own "can this be answered
  from the text?" check) stop it from making things up. On the included 22-question test set it gave **14/14
  correct answers, 8/8 correct refusals, and 0 false answers**.
- **Stays up to date on demand.** An Ops Lead runs `/sync` and the bot re-reads Drive. It only re-processes files that
  changed, removes files that were deleted, and has safety checks so a bad Drive listing can't wipe the index.
- **Skips what it shouldn't read.** Folders starting with `_Archive` or `Manager_`, and files with `[OLD]` or
  `DEPRECATED` in the title, are never indexed.
- **Reads scanned PDFs** using OCR (Tesseract) when a page has no real text.

## Demo

**A grounded answer, with a source link:**

![Bot answering a freight claim question with a cited source](docs/answer.png)

**A guardrail refusal when the documents don't contain the answer:**

![Bot refusing to answer a question outside the documents](docs/guardrail.png)

## How it works, in simple language

1. **Sync (learning your documents).** The bot lists the files in the Drive folder, reads each one, cuts the text into
   small pieces (chunks of about 500 tokens), and turns each chunk into a list of numbers (an "embedding") that
   captures its meaning. The chunks and numbers are stored in PostgreSQL.
2. **Ask (answering).** When someone asks a question, the bot turns it into numbers the same way and finds the most
   similar chunks. It searches two ways at once, by meaning (vector search) and by exact words (keyword search), and
   merges the two rankings.
3. **Check.** If the best match isn't similar enough, the bot refuses. Otherwise the top chunks go to the LLM with a
   strict instruction: use only this text, say "not answerable" if it isn't there.
4. **Reply.** The bot checks that the LLM's cited chunks are real, then posts the answer with source links.
   Citation details come from the database, not from the LLM, so links can't be invented.

### Architecture

```mermaid
flowchart LR
    U(["Slack user"]) -- "ask a question" --> BOT["OpsBrain bot<br/>(Python, Socket Mode)"]
    BOT -- "answer + sources" --> U
    LEAD(["Ops Lead"]) -- "/sync" --> BOT
    BOT <--> DB[("PostgreSQL + pgvector<br/>search index")]
    BOT <--> LLM["Groq LLM<br/>writes the answer"]
    DRIVE[("Google Drive<br/>Ops_SOPs folder")] -- "read-only" --> BOT
```

**Answering a question**

```mermaid
flowchart TB
    Q["1. Embed the question"] --> H["2. Hybrid search<br/>vector + keyword, merged (RRF)"]
    H --> G{"3. Similarity<br/>high enough?"}
    G -- "no" --> R["Refuse: no verified SOP"]
    G -- "yes" --> LLM["4. Groq LLM answers only<br/>from the retrieved chunks"]
    LLM --> V{"5. Answerable and<br/>citations valid?"}
    V -- "no" --> R
    V -- "yes" --> A["Answer with link, section<br/>and last-modified date"]
```

**Syncing the documents**

```mermaid
flowchart LR
    S1["1. List Drive files<br/>apply exclusion rules"] --> S2["2. Parse Docs, Sheets, PDFs<br/>(OCR for scans)"]
    S2 --> S3["3. Split into<br/>~500-token chunks"]
    S3 --> S4["4. Embed locally<br/>(fastembed)"]
    S4 --> S5[("5. Save to Postgres<br/>log in sync_runs")]
```

Image versions of these diagrams are in [`docs/`](docs/) (`overview.png`, `answer-flow.png`, `sync-flow.png`).

## Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| Chat interface | Slack, via Socket Mode (no public URL needed) |
| Database | PostgreSQL 16 with the pgvector extension |
| Embeddings | `BAAI/bge-small-en-v1.5` (384 dimensions), run locally |
| LLM | Groq, model `openai/gpt-oss-120b` (OpenAI-compatible API) |
| Document source | Google Drive, Docs and Sheets APIs (service account, read-only) |
| OCR | Tesseract (optional) |

## Python libraries

Pinned in `pyproject.toml`.

| Library | Used for |
|---|---|
| `slack_bolt` | Slack bot: mentions, DMs, the `/sync` command, Socket Mode |
| `SQLAlchemy` | Database access (ORM and queries) |
| `alembic` | Database migrations (creates the tables) |
| `psycopg[binary]` | PostgreSQL driver |
| `pgvector` | Vector column type and similarity search in Postgres |
| `pydantic`, `pydantic-settings` | Data models and `.env` configuration |
| `openai` | Client for the Groq API (OpenAI-compatible) |
| `fastembed` | Local embedding model (no API key needed) |
| `google-api-python-client`, `google-auth` | Reading Drive, Docs and Sheets |
| `pypdf` | Extracting text from PDFs |
| `pypdfium2` | Rendering PDF pages to images for OCR |
| `pytesseract` | Python wrapper for the Tesseract OCR program |
| `tiktoken` | Counting tokens so chunks stay the right size |
| `httpx` | HTTP client (used by dependencies) |

Dev tools: `pytest`, `pytest-mock`, `respx`, `ruff`.

## Setup

You need: Python 3.12, a PostgreSQL 16 database with the `vector` extension (local, or a hosted one such as Neon),
a Slack app, a Groq API key, and a Google service account.

### 1. Install

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # Windows: copy .env.example .env
```

### 2. Configure `.env`

| Variable | What to put |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://user:password@host:5432/dbname` (add `?sslmode=require` for hosted databases; use a direct, non-pooled connection) |
| `GROQ_API_KEY` | From console.groq.com |
| `SLACK_BOT_TOKEN` | `xoxb-...` from the Slack app's OAuth & Permissions page |
| `SLACK_APP_TOKEN` | `xapp-...` App-Level Token with the `connections:write` scope |
| `ADMIN_SLACK_USER_IDS` | Comma-separated Slack member IDs allowed to run `/sync` |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | The whole service-account key file, on one line |
| `GDRIVE_ROOT_FOLDER_ID` | The ID in the Drive folder's URL (`.../folders/<ID>`) |
| `OCR_ENABLED` | `true` if Tesseract is installed, otherwise `false` |

Everything else in `.env.example` has a sensible default. **Never commit `.env`**; it is already git-ignored.

### 3. Google Drive

1. In Google Cloud, enable the **Drive**, **Docs** and **Sheets** APIs.
2. Create a service account and download its JSON key.
3. Share your documents folder with the service account's `client_email` as **Viewer**.

### 4. Slack app

- Turn on **Socket Mode**.
- Bot token scopes: `app_mentions:read`, `chat:write`, `im:history`, `commands`.
- Event subscriptions: `app_mention`, `message.im`.
- App Home: enable the **Messages Tab**.
- Create the slash command `/sync`.
- Install (or reinstall) the app to your workspace.

### 5. Create tables, index documents, run

```bash
alembic upgrade head
python -m opsbrain.cli sync-once                              # index the Drive folder
python -m opsbrain.cli ask "How do I file a freight claim?"   # try it from the terminal
python -m opsbrain.cli slack-run                              # start the Slack bot
```

In Slack: invite the bot to a channel (`/invite @botname`) and @mention it, or DM it.

### Docker (optional)

```bash
docker compose up --build -d
docker compose logs -f app
```

The full runbook (tuning, troubleshooting) is in [`docs/SETUP_AND_RUNBOOK.md`](docs/SETUP_AND_RUNBOOK.md).

## Commands

Run as `python -m opsbrain.cli <command>`:

| Command | What it does |
|---|---|
| `migrate` | Create or update the database tables |
| `embed-smoke "text"` | Check the embedding model works (prints 384) |
| `drive-list` | List the Drive files that are in scope |
| `parse-doc` / `parse-sheet` / `parse-pdf` | Show how one file is parsed |
| `sync-once [--allow-large-purge]` | Run one sync |
| `search-demo "query"` | Show ranked search results |
| `ask "question"` | Ask a question from the terminal |
| `eval` | Run the labelled test questions and print metrics |
| `slack-run` | Start the Slack bot |

## Testing and evaluation

```bash
pytest -q       # unit and integration tests (database tests need Postgres with pgvector)
ruff check .    # lint
python -m opsbrain.cli eval
```

`eval/questions.jsonl` has 22 questions (14 answerable, 8 not) written against the sample documents in
`demo_data/`. Results on the demo set:

| Metric | Result |
|---|---|
| Correct answers | 14 / 14 |
| Correct refusals | 8 / 8 |
| False answers | 0 |

If a question that should be refused ever gets answered, raise `MIN_VECTOR_SIMILARITY` in `.env` in steps of 0.05.

## Project layout

```
opsbrain/
  slack/        bot, message formatting, /sync command
  qa/           prompt building and answer checking
  ingest/       Drive listing, parsers (Docs/Sheets/PDF), chunking, embeddings, sync, lock
  repo/         database reads and writes, hybrid search
  db/           tables and Alembic migrations
  util/         token counting, hashing
  cli.py        command-line entry point
  main.py       Slack bot entry point
tests/          test suite and fakes
eval/           labelled questions and runner
demo_data/      synthetic sample documents
docs/           runbook and diagrams
```

## Good to know

- The index changes **only** when an Ops Lead runs `/sync` (there is no automatic polling).
- Only one sync can run at a time, enforced across processes with a PostgreSQL advisory lock.
- Every sync is logged in the `sync_runs` table.
- Word and Excel files are not indexed (convert them to Google Docs or Sheets).
- The first question after starting is slower because the embedding model loads.
- OCR has no page limit or timeout, so a very large scanned PDF can make a sync slow.
- Use synthetic or approved documents only.
