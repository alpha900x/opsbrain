"""Slack fakes: no network. Handlers are captured and invoked directly."""

from __future__ import annotations

from typing import Any


class FakeSlack:
    """Stands in for both the Bolt App (decorators) and the WebClient (chat_postMessage)."""

    def __init__(self) -> None:
        self.events: dict[str, Any] = {}
        self.commands: dict[str, Any] = {}
        self.posts: list[dict] = []
        self.fail_post = False

    # --- Bolt App surface ---
    def event(self, name: str):
        def deco(fn):
            self.events[name] = fn
            return fn

        return deco

    def command(self, name: str):
        def deco(fn):
            self.commands[name] = fn
            return fn

        return deco

    # --- WebClient surface (passed to handlers as `client`) ---
    def chat_postMessage(self, **kwargs: Any) -> dict:
        if self.fail_post:
            raise RuntimeError("slack down")
        self.posts.append(kwargs)
        return {"ok": True}

    # --- helpers ---
    def fire(self, name: str, event: dict) -> None:
        self.events[name](event=event, client=self)

    def run_command(
        self, name: str, *, user_id: str, text: str = ""
    ) -> tuple[list[str], list[dict]]:
        """Returns (call_order, respond_calls). call_order has 'ack' and 'respond' entries in order."""
        order: list[str] = []
        responses: list[dict] = []

        def ack(*a, **k):
            order.append("ack")

        def respond(**kw):
            order.append("respond")
            responses.append(kw)

        self.commands[name](ack=ack, command={"user_id": user_id, "text": text}, respond=respond)
        return order, responses
