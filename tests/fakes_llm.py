"""FakeLLM: mimics the OpenAI SDK surface used by qa.answer (chat.completions.create)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any


def llm_json(answerable: bool = True, answer: str = "Do X.", used: list[str] | None = None) -> str:
    return json.dumps(
        {
            "answerable": answerable,
            "answer": answer,
            "used_chunk_ids": used if used is not None else ["C1"],
        }
    )


class FakeLLM:
    """responses: list of str (content) or Exception (raised); the last item repeats."""

    def __init__(self, responses: list[Any] | str | None = None) -> None:
        if responses is None:
            responses = [llm_json()]
        self.responses = [responses] if isinstance(responses, str | Exception) else list(responses)
        self.calls: list[dict] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        if isinstance(item, Exception):
            raise item
        msg = SimpleNamespace(content=item)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])
