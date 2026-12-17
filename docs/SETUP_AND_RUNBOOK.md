# OpsBrain: Setup and Runbook

OpsBrain answers Ops questions in Slack using only the documents in one Google Drive folder (`Ops_SOPs`).
It refuses when the documents do not cover the question. **The index is only as fresh as the last `/sync`.**
Until a lead runs `/sync`, an edited or deleted policy can still be cited.

## 1. What you need
| Item | Where it goes |
|---|---|
| Docker + Docker Compose v2 | the machine that runs the bot |
| Groq API key | `GROQ_API_KEY` |
| Slack bot token (`xoxb-`) and app token (`xapp-`) | `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN` |
| Ops Lead Slack user IDs | `ADMIN_SLACK_USER_IDS` (comma separated) |
| Google service account JSON (read-only) | `GOOGLE_SERVICE_ACCOUNT_JSON` (one line) |
| `Ops_SOPs` folder ID | `GDRIVE_ROOT_FOLDER_ID` |

Document excerpts are sent to Groq to write answers. Use synthetic documents unless the client has approved real SOPs and reviewed Groq's data terms.

## 2. Google setup
1. In Google Cloud, create a project and enable the **Drive**, **Docs** and **Sheets** APIs.
2. Create a service account, create a JSON key, and paste the JSON on ONE line into `.env` (no surrounding quotes).
3. Share the `Ops_SOPs` folder with the service account's `client_email` as **Viewer**.
4. The folder ID is the last part of the folder URL. If the folder is in a Shared Drive, tell the developer (open item O-32).

Folders starting with `_Archive` or `Manager_` (any depth) and files whose title contains `[OLD]` or `DEPRECATED` are never indexed.

## 3. Slack app
1. Create an app at api.slack.com/apps ("From scratch"), or use this manifest:
```yaml
display_information:
  name: OpsBrain
features:
  app_home:
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
  bot_user:
    display_name: OpsBrain
  slash_commands:
    - command: /sync
      description: Re-index the Ops SOP folder (Ops Leads only)
      usage_hint: "[confirm]"
oauth_config:
  scopes:
    bot: [app_mentions:read, chat:write, im:history, commands]
settings:
  event_subscriptions:
    bot_events: [app_mention, message.im]
  interactivity:
    is_enabled: false
  socket_mode_enabled: true
```
2. Install the app to the workspace and copy the **Bot User OAuth Token** (`xoxb-`).
3. Under Basic Information > App-Level Tokens, create a token with scope `connections:write` (`xapp-`).
4. Invite the bot to any channel where it should answer (`/invite @OpsBrain`).
Anyone who can message the bot can read SOP content through it (open item O-33).

## 4. Configure and start
```
cp .env.example .env        # fill in the values from section 1
docker compose up --build -d
docker compose logs -f app  # look for the Slack connection line; Ctrl+C to stop following
```
The app container runs database migrations, then starts the bot. The first build downloads the embedding model (a few hundred MB).

## 5. First index
Either DM the bot and have a lead run `/sync` in Slack, or run it from the terminal:
```
docker compose run --rm app python -m opsbrain.cli sync-once
```
Run it twice: the second run should report everything `unchanged`.

## 6. Daily use
- Ask: `@OpsBrain How do I file a freight claim?` in a channel, or DM the bot. Replies are always in the thread, with a source link, section and last-modified date.
- If the documents do not cover it, the bot says: "I don't have a verified SOP on that yet. Please check with an Ops Lead."
- `/sync` (Ops Leads only) re-indexes. A second `/sync` while one is running is told "already running".
- If a sync would remove more than 30% of indexed documents, nothing is removed and the summary says so. If that is intended, run `/sync confirm`.
- A sync that cannot list the whole folder (or sees it empty) never deletes anything. Check the folder is still shared with the service account.

## 7. Measure answer quality
```
docker compose run --rm app python -m opsbrain.cli eval
```
Reads `eval/questions.jsonl` (one JSON object per line: `question`, `answerable` true/false, optional `expected_doc` = text that must appear in the cited document title). The command exits 1 if any unanswerable question gets an answer.
The shipped file is a placeholder written for `demo_data/`. Replace it with 15 to 25 client-labelled questions.

**Tuning `MIN_VECTOR_SIMILARITY`** (in `.env`, default 0.35):
1. Run `eval`. Any "false answer" (an unanswerable question that got an answer): raise the value by 0.05, restart (`docker compose up -d app`), rerun.
2. If too many answerable questions are now refused ("missed answerable"), lower it slightly, or improve the document wording.
3. Stop when false answers = 0 with the fewest missed answers.

## 8. Test removal
Delete a Doc in Drive (or move it to `_Archive`), run `/sync`, then ask a question that doc used to answer. It must no longer be cited.

## 9. Operations
- Logs: `docker compose logs app` (JSON lines; never contain questions, documents or secrets).
- Restart: `docker compose restart app`. Stop: `docker compose down` (add `-v` ONLY to delete the database).
- Update: pull the new code, `docker compose up --build -d`.
- Secrets live only in `.env` (git-ignored). Never commit it.

## 10. Troubleshooting
| Symptom | Check |
|---|---|
| App exits at start | `docker compose logs app`: missing `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN` or `GROQ_API_KEY`; or bad Slack token |
| Bot silent in a channel | bot not invited; scopes/events missing (section 3); Socket Mode off |
| Bot silent in DMs | Messages tab off; `im:history` / `message.im` missing |
| "Something went wrong" | Groq key/limits, or the first question while the model loads; see logs for the reason code |
| `/sync` refused | your Slack user ID is not in `ADMIN_SLACK_USER_IDS` |
| Sync status `partial` | read the summary: incomplete listing, blocked purge, or failed files |
| Scanned PDFs have no text | `OCR_ENABLED=true`; Tesseract is installed in the image |
| Citation dates look like UTC | tzdata missing (it is installed in the shipped image) |
| Everything refused | index empty (run a sync) or `MIN_VECTOR_SIMILARITY` too high |

## 11. Known limits
Manual sync only; no per-user document permissions; no conversation memory (each mention stands alone; follow-ups need a new mention); Word/Excel uploads are not indexed; scanned-form OCR quality depends on the scan.
