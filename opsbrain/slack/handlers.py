"""Slack event handlers: @mentions and DMs -> threaded grounded answers."""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from opsbrain.config import Settings
from opsbrain.slack.blocks import blocks_for_answer, blocks_to_text, error_blocks

log = logging.getLogger(__name__)

DEDUPE_MAX = 1000
DEDUPE_TTL_SECONDS = 600


@dataclass
class BotDeps:
    settings: Settings
    answer_fn: Callable[..., Any]  # answer_question(question) -> GroundedAnswer
    sync_fn: Callable[
        ..., Any
    ]  # request_sync(on_done, *, allow_large_purge=False) -> ForceSyncResult


class EventDedupe:
    """Thread-safe in-memory set of recent (channel, ts) keys."""

    def __init__(self, max_size: int = DEDUPE_MAX, ttl: float = DEDUPE_TTL_SECONDS) -> None:
        self._seen: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_size
        self._ttl = ttl

    def seen_before(self, key: tuple[str, str]) -> bool:
        """Return True if key was already recorded; otherwise record it and return False."""
        now = time.monotonic()
        with self._lock:
            while self._seen and (
                len(self._seen) > self._max or next(iter(self._seen.values())) < now - self._ttl
            ):
                self._seen.popitem(last=False)
            if key in self._seen:
                return True
            self._seen[key] = now
            return False


def should_ignore(event: dict) -> bool:
    """Bot messages, edits/deletes/other subtypes and events without user/text/ts are ignored."""
    if event.get("bot_id") or event.get("subtype"):
        return True
    return not (
        event.get("user") and event.get("text") and event.get("ts") and event.get("channel")
    )


def thread_ts_for(event: dict) -> str:
    return event.get("thread_ts") or event["ts"]


def handle_event(event: dict, client: Any, deps: BotDeps, dedupe: EventDedupe) -> None:
    """Answer one mention/DM event in-thread. Never raises."""
    try:
        if should_ignore(event):
            return
        if dedupe.seen_before((event["channel"], event["ts"])):
            return
        thread_ts = thread_ts_for(event)
        try:
            answer = deps.answer_fn(event["text"])
            blocks = blocks_for_answer(answer)
            log.info("slack_answer status=%s reason=%s", answer.status, answer.reason)
        except Exception:
            log.exception("slack_answer_failed")
            blocks = error_blocks()
        client.chat_postMessage(
            channel=event["channel"],
            thread_ts=thread_ts,
            text=blocks_to_text(blocks),
            blocks=blocks,
        )
    except Exception:
        log.exception("slack_reply_failed")


def register_handlers(app: Any, deps: BotDeps) -> None:
    dedupe = EventDedupe()

    @app.event("app_mention")
    def on_mention(event, client):
        handle_event(event, client, deps, dedupe)

    @app.event("message")
    def on_message(event, client):
        if event.get("channel_type") != "im":
            return  # channel chatter is ignored; only DMs answer without a mention
        handle_event(event, client, deps, dedupe)
