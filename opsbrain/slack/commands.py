"""/sync slash command (Ops Leads only)."""

from __future__ import annotations

import logging
import threading
from typing import Any

from opsbrain.config import Settings
from opsbrain.slack.blocks import sync_summary_text
from opsbrain.slack.handlers import BotDeps

log = logging.getLogger(__name__)

NOT_ALLOWED_TEXT = "Only Ops Leads can run /sync."
USAGE_TEXT = "Usage: `/sync` or `/sync confirm` (confirm allows a large purge)."
STARTED_TEXT = "Sync started. I'll post a summary here when it finishes."
STARTED_CONFIRM_TEXT = (
    "Sync started with large purge allowed. I'll post a summary here when it finishes."
)
RUNNING_TEXT = "A sync is already running. Try again in a few minutes."
ERROR_TEXT = "Could not start the sync. Please check the logs."


def is_ops_lead(user_id: str, settings: Settings) -> bool:
    """Empty allow-list means nobody."""
    return bool(user_id) and user_id in (settings.admin_slack_user_ids or [])


def register_sync_command(app: Any, deps: BotDeps) -> None:
    @app.command("/sync")
    def on_sync(ack, command, respond):
        ack()  # within 3s, before anything slow
        try:
            if not is_ops_lead(command.get("user_id", ""), deps.settings):
                log.info("sync_refused_non_lead")
                respond(text=NOT_ALLOWED_TEXT, response_type="ephemeral")
                return
            arg = (command.get("text") or "").strip().lower()
            if arg not in ("", "confirm"):
                respond(text=USAGE_TEXT, response_type="ephemeral")
                return
            confirm = arg == "confirm"

            # Keep "started" ahead of the summary even if the sync finishes instantly.
            lock = threading.Lock()
            state: dict[str, Any] = {"started_posted": False, "report": None}

            def _post_summary(report: Any) -> None:
                respond(text=sync_summary_text(report), response_type="ephemeral")

            def on_done(report: Any) -> None:
                with lock:
                    if not state["started_posted"]:
                        state["report"] = report
                        return
                _post_summary(report)

            result = deps.sync_fn(on_done, allow_large_purge=confirm)
            if not result.started:
                respond(text=RUNNING_TEXT, response_type="ephemeral")
                return
            respond(
                text=STARTED_CONFIRM_TEXT if confirm else STARTED_TEXT, response_type="ephemeral"
            )
            with lock:
                state["started_posted"] = True
                pending = state["report"]
            if pending is not None:
                _post_summary(pending)
        except Exception:
            log.exception("sync_command_failed")
            try:
                respond(text=ERROR_TEXT, response_type="ephemeral")
            except Exception:
                log.exception("sync_respond_failed")
