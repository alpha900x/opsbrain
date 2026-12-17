# OpsBrain v1 (reduced scope): ROADMAP

Sprints 0 and 1 are done. Seven remain (S2 to S8), about 18 to 20 build hours plus your account setup.

## Session protocol
1. Attach the three docs only. Build ONLY the active sprint, using the signatures in ARCHITECTURE s7.
2. Changes to already-built files (`cli.py`, `tests/fakes.py`, `tests/conftest.py`) come as marked additive snippets with exact insertion points.
3. Record any signature change under "Signature changes". Never diverge silently.
4. You run the "Done when" commands and paste the output. A sprint is DONE only with that output; otherwise mark it "built, not verified".
5. Rewrite `PROJECT_STATE.md` (under 150 lines), then stop.

**To fit a free session:** write code directly, no long explanations, don't reprint the docs. About 400 lines of source plus tests per sprint. If running short, finish a working subset, list the rest as "Carry-over", and update PROJECT_STATE.

**Global:** tests use fakes, no network. `pytest -q` and `ruff check .` green.

## Sprint 2: Embeddings + documents repository (2 to 3 h)
- **Goal:** store, replace and delete documents and chunks atomically.
- **Build:** `ingest/embeddings.py`, `repo/documents.py`, `FakeEmbedder`, `cli embed-smoke`.
- **Tests:** batching; all-or-nothing failure; insert/update/unchanged; failed replace keeps old chunks; delete cascades; parse_failed has no chunks.
- **Done when:** `pytest -q tests/test_embeddings.py tests/test_documents_repo.py` passes; `python -m opsbrain.cli embed-smoke "hello"` prints `384`.
- **State:** real signatures, O-31 result.
- **Client:** nothing.

## Sprint 3: Hybrid retrieval (2 h)
- **Goal:** `hybrid_search` with RRF.
- **Build:** `repo/retrieval.py`, `cli search-demo`.
- **Tests:** keyword-only hit ("FC-104"); semantic-only hit; natural-language question still gets keyword hits; RRF order; empty query; similarity 0..1.
- **Done when:** `pytest -q tests/test_retrieval.py` passes; `python -m opsbrain.cli search-demo` prints ranked rows with both scores.
- **State:** how the keyword query is built.
- **Client:** nothing.

## Sprint 4: Drive listing + Docs and Sheets parsers (3 to 4 h)
- **Goal:** in-scope files listed; Docs and Sheets parsed.
- **Build:** `gdrive.py`, `gdocs.py`, `gsheets.py`, Google part of `clients.py`, `FakeDrive/Docs/Sheets`, `cli drive-list | parse-doc | parse-sheet`.
- **Tests:** excluded subtrees and titles; pagination; inaccessible root and mid-walk error → `complete=False`; H1 to H3; tables; all tabs; header not in row 1; blank tab; prefix and `col: value` rows.
- **Done when:** `pytest -q tests/test_gdrive.py tests/test_gdocs.py tests/test_gsheets.py` passes; `drive-list` shows counts by type and excluded count; `parse-doc <id>` and `parse-sheet <id>` print sections and links that open in the right place.
- **State:** O-4, O-32, header heuristic.
- **Client:** service account JSON, shared `Ops_SOPs` folder ID, sample Docs, the 3 sheets (or synthetic copies).

## Sprint 5: PDF + OCR (2 to 3 h)
- **Goal:** text-first parsing with OCR fallback.
- **Build:** `pdf.py`, `FakeOcr`, OCR part of `clients.py`, `cli parse-pdf`.
- **Tests:** text PDF makes no OCR calls; sparse pages do; missing Tesseract warns; low confidence warns; no text → `pdf_no_text`; corrupt bytes fail soft.
- **Done when:** `pytest -q tests/test_pdf.py` passes; `parse-pdf <id>` on a scanned form prints per-page text/ocr, confidence, warnings.
- **State:** OCR quality, O-5.
- **Client:** 1 or 2 synthetic scanned safety forms; Tesseract installed.

## Sprint 6: Sync engine (3 to 4 h)
- **Goal:** safe full re-index.
- **Build:** `locks.py`, `sync.py`, `cli sync-once`.
- **Tests:** insert, then unchanged with no re-embed; edit; delete/move/rename → purge; incomplete listing, empty listing and >30% purge all delete nothing; `allow_large_purge` overrides only the last; download/embed failure keeps old version; one bad file doesn't stop others; second run while locked is rejected.
- **Done when:** `pytest -q tests/test_sync.py` passes; `python -m opsbrain.cli sync-once` twice: first inserts, second all `unchanged`.
- **State:** real counts, duration, parse warnings.
- **Client:** full folder shared.

## Sprint 7: Grounded QA + eval (3 h)
- **Goal:** `answer_question` with refusal and server-built citations, plus a measuring tool.
- **Build:** `qa/prompts.py`, `qa/answer.py`, `FakeLLM`, `eval/run_eval.py`, `cli ask | eval`.
- **Tests:** gate refuses without LLM call; LLM refuses; invalid labels refused; citations deduped with link, section, date; LLM/JSON/embedding errors → `error`; document text stays inside the untrusted block; eval metrics math.
- **Done when:** `pytest -q tests/test_answer.py tests/test_eval.py` passes; `python -m opsbrain.cli ask "How do I file a freight claim?"` prints answer and citations.
- **State:** confirmed model id and output mode (O-17).
- **Client:** Groq API key.

## Sprint 8: Slack bot, /sync, packaging, handoff (4 h; split into 8a and 8b if the session runs short)
- **8a Goal:** working bot. **Build:** `slack/blocks.py`, `handlers.py`, `commands.py`, `app.py`, `main.py`, `cli slack-run`, `FakeSlack`.
  - **Tests:** always in-thread; DM; bot messages ignored; duplicate event answers once; fallback text; escaping of `<!channel>`; non-lead `/sync` refused; `confirm` flag; summary text for blocked purge.
  - **Done when:** `pytest -q tests/test_slack.py` passes; in the sandbox: a known question gets a cited threaded reply, an unknown one gets the fallback, `/sync` works for a lead and is refused for a non-lead (screenshots).
- **8b Goal:** hand over. **Build:** `Dockerfile` (tesseract, non-root), compose `app` service, `eval/questions.jsonl`, `demo_data/` (small), `docs/SETUP_AND_RUNBOOK.md`, README.
  - **Done when:** `docker compose up --build -d` then `docker compose logs app` shows Slack connected; `eval` shows 0 false answers on unanswerable questions (tune `MIN_VECTOR_SIMILARITY`); `pytest -q && ruff check .` green; delete a doc, `/sync`, confirm it is no longer cited.
- **Client:** Slack workspace and app tokens, Ops Lead user IDs, 15 to 25 labelled test questions, sign-off on fallback wording.

## Buffer
Keep about 15% of the budget for defects found in client testing.

## What I need from the client

| Before | Item |
|---|---|
| Now | Written sign-off on the removed scope, and that the index is only as fresh as the last `/sync` |
| S4 | Google service account (read-only), `Ops_SOPs` folder ID (say if it is a Shared Drive), sample Docs and Sheets |
| S5 | Scanned safety form samples (synthetic) |
| S6 | Full corpus access |
| S7 | Groq API key; approval that document excerpts go to Groq |
| S8 | Slack workspace, app install approval, `xoxb`/`xapp`, Ops Lead IDs, test questions, fallback wording, who may use the bot (O-33) |

**Data:** this build assumes synthetic documents. Using real SOPs needs the client's explicit approval and a Groq data-terms review, and should be priced as a change.

## Out of scope
Notion and any other source; scheduled or automatic sync; webhooks; web dashboard, login and OAuth; triage queue, escalation channel, 👍/👎; snippet drafting; weekly digest; stale-doc reports; conversation memory; Slack file attachments; other slash commands; writing back to Drive; re-rankers, fine-tuning, agent frameworks; cloud hosting and CI/CD; per-user document permissions; document cleanup; ongoing support.
