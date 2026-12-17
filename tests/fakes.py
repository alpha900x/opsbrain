"""Test doubles for external clients. Empty stubs in Sprint 0; each sprint fills in its own.

Planned (ARCHITECTURE s3): FakeDrive (S4), FakeDocs (S4), FakeSheets (S5), FakeOcr (S6),
FakeNotion (S7), FakeEmbedder (S2), FakeLLM (S9), FakeSlack (S12).
"""

from __future__ import annotations

import hashlib  # Sprint 2: FakeEmbedder


class FakeDrive: ...


class FakeDocs: ...


class FakeSheets: ...


class FakeNotion: ...


class FakeOcr:
    """OCR callable double. `result` overrides; counts calls; keeps last PNG."""

    def __init__(self, text="scanned text", confidence=90.0, result=None):
        self.text, self.confidence, self.result = text, confidence, result
        self.calls = 0
        self.last_png = b""

    def __call__(self, png_bytes):
        from opsbrain.ingest.sources.pdf import OcrPage
        from opsbrain.models import ok

        self.calls += 1
        self.last_png = png_bytes
        return self.result or ok(OcrPage(text=self.text, avg_confidence=self.confidence))


try:
    from tests.fakes_llm import FakeLLM  # noqa: F401
except ImportError:
    from fakes_llm import FakeLLM  # noqa: F401


class FakeEmbedder:
    """Deterministic bag-of-words vectors: shared words give higher similarity."""

    def __init__(self, dim: int = 384, fail_on_call: int | None = None) -> None:
        self.dim = dim
        self.fail_on_call = fail_on_call
        self.calls: list[list[str]] = []

    def embed(self, texts):
        self.calls.append(list(texts))
        if len(self.calls) == self.fail_on_call:
            raise RuntimeError("fake embedder failure")
        for value in texts:
            vector = [0.0] * self.dim
            for word in value.lower().split() or [""]:
                digest = hashlib.sha256(word.encode()).digest()
                vector[int.from_bytes(digest[:4], "big") % self.dim] += 1.0
            norm = sum(x * x for x in vector) ** 0.5
            yield [x / norm for x in vector]


try:
    from tests.fakes_slack import FakeSlack  # noqa: F401
except ImportError:
    from fakes_slack import FakeSlack  # noqa: F401
