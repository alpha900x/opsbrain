"""Pure Slack Block Kit builders. No I/O, never raise on bad input."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from opsbrain.models import Citation, GroundedAnswer, SyncReport

FALLBACK_TEXT = "I don't have a verified SOP on that yet. Please check with an Ops Lead."
ERROR_TEXT = "Something went wrong, please try again."
MAX_SECTION_CHARS = 2800  # Slack section text limit is 3000
MAX_CONTEXT_CHARS = 1900  # context element limit is 2000
MAX_CITATIONS = 10  # context block allows 10 elements
BLOCKED_PURGE_REASONS = ("listing_incomplete", "empty_listing", "purge_aborted_safety_valve")
_DISPLAY_TZ = "America/New_York"


def escape_slack(text: str) -> str:
    """Escape &, <, > so document/LLM text cannot trigger <!channel>, links or mentions."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _safe_url(url: str) -> str:
    # Inside <url|label>, '|' and '>' would break the link syntax.
    return (
        (url or "")
        .replace("&", "&amp;")
        .replace("<", "%3C")
        .replace(">", "%3E")
        .replace("|", "%7C")
        .replace(" ", "%20")
    )


def format_date(dt: datetime) -> str:
    """YYYY-MM-DD in America/New_York (UTC if tz data is missing). Naive datetimes are treated as UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    try:
        return dt.astimezone(ZoneInfo(_DISPLAY_TZ)).strftime("%Y-%m-%d")
    except (ZoneInfoNotFoundError, ValueError):
        return dt.astimezone(UTC).strftime("%Y-%m-%d")


def citation_line(c: Citation) -> str:
    title = escape_slack(c.doc_title).replace("|", "¦") or "Source"
    line = f"<{_safe_url(c.url)}|{title}>" if c.url else title
    if c.section and c.section != c.doc_title:
        line += f" › {escape_slack(c.section)}"
    line += f" · Last modified {format_date(c.last_modified)}"
    return _truncate(line, MAX_CONTEXT_CHARS)


def answer_blocks(answer: GroundedAnswer) -> list[dict]:
    text = _truncate(escape_slack(answer.answer_text or ""), MAX_SECTION_CHARS)
    blocks: list[dict] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": text or "(empty answer)"}}
    ]
    cites = answer.citations[:MAX_CITATIONS]
    if cites:
        blocks.append({"type": "divider"})
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": citation_line(c)} for c in cites],
            }
        )
    return blocks


def fallback_blocks() -> list[dict]:
    return [{"type": "section", "text": {"type": "mrkdwn", "text": FALLBACK_TEXT}}]


def error_blocks() -> list[dict]:
    return [{"type": "section", "text": {"type": "mrkdwn", "text": ERROR_TEXT}}]


def blocks_to_text(blocks: list[dict]) -> str:
    """Plain notification text for chat.postMessage `text` (Slack requires it beside blocks)."""
    parts: list[str] = []
    for b in blocks:
        if b.get("type") == "section":
            parts.append(b["text"]["text"])
        elif b.get("type") == "context":
            parts.extend(e["text"] for e in b["elements"])
    return _truncate("\n".join(parts), 3000) or ERROR_TEXT


def blocks_for_answer(answer: GroundedAnswer) -> list[dict]:
    """Map a GroundedAnswer status to the right block set."""
    if answer.status == "answered" and answer.answer_text:
        return answer_blocks(answer)
    if answer.status == "unanswerable":
        return fallback_blocks()
    return error_blocks()


def sync_summary_text(report: SyncReport) -> str:
    if report.status == "skipped_locked":
        return "A sync is already running. Try again in a few minutes."
    stats = report.per_source.get("drive")
    lines = [f"Sync finished: *{escape_slack(report.status)}*"]
    if stats is not None:
        lines.append(
            f"Listed {stats.listed} · inserted {stats.inserted} · updated {stats.updated} · "
            f"unchanged {stats.unchanged} · purged {stats.purged} · failed {stats.failed} · "
            f"excluded {stats.excluded}"
        )
    reasons = [e.code for e in report.errors if e.code in BLOCKED_PURGE_REASONS]
    if stats is not None and not stats.listing_complete and "listing_incomplete" not in reasons:
        reasons.append("listing_incomplete")
    for code in reasons:
        if code == "purge_aborted_safety_valve":
            lines.append(
                "Purge was blocked: too many documents would be removed. If this is expected, "
                "run `/sync confirm`; otherwise check the Drive folder."
            )
        elif code == "empty_listing":
            lines.append(
                "Purge was blocked: Drive returned no files. Check the bot's access to the folder, then run `/sync` again."
            )
        else:
            lines.append(
                "Purge was blocked: the Drive listing was incomplete. Nothing was deleted; run `/sync` again."
            )
    others = [e for e in report.errors if e.code not in BLOCKED_PURGE_REASONS]
    for e in others[:5]:
        lines.append(f"• {escape_slack(e.code)}: {escape_slack(e.message)[:200]}")
    if len(others) > 5:
        lines.append(f"…and {len(others) - 5} more (see logs).")
    return _truncate("\n".join(lines), 2900)
