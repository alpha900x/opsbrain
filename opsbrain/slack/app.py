"""Slack app construction and Socket Mode start."""

from __future__ import annotations

from typing import Any

from opsbrain.config import Settings
from opsbrain.slack.commands import register_sync_command
from opsbrain.slack.handlers import BotDeps, register_handlers


def default_deps(settings: Settings) -> BotDeps:
    from opsbrain.ingest.sync import request_sync
    from opsbrain.qa.answer import answer_question

    return BotDeps(
        settings=settings,
        answer_fn=lambda question: answer_question(question, settings=settings),
        sync_fn=lambda on_done, *, allow_large_purge=False: request_sync(
            on_done, allow_large_purge=allow_large_purge, settings=settings
        ),
    )


def build_slack_app(settings: Settings, deps: BotDeps | None = None) -> Any:
    """Create the Bolt app and register handlers. Raises on bad token (startup only)."""
    from slack_bolt import App

    app = App(token=settings.slack_bot_token)
    deps = deps or default_deps(settings)
    register_handlers(app, deps)
    register_sync_command(app, deps)
    return app


def start_socket_mode(app: Any, settings: Settings) -> None:
    """Blocking."""
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    SocketModeHandler(app, settings.slack_app_token).start()
