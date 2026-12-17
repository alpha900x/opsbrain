"""Local text embeddings. Fails soft: every public function returns a Result."""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from opsbrain.config import get_settings
from opsbrain.models import Result, fail, ok

logger = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _load_model(name: str) -> Any:
    from fastembed import TextEmbedding  # heavy import and model download: first use only

    return TextEmbedding(model_name=name)


def embed_texts(
    texts: list[str],
    *,
    embedder: Any | None = None,
    model: str | None = None,
    batch_size: int = 64,
) -> Result[list[list[float]]]:
    """Embed all texts, or none. Vectors are returned in input order."""
    if not texts:
        return ok([])
    try:
        settings = get_settings()
        client = embedder or _load_model(model or settings.embedding_model)
        size = max(1, batch_size)
        vectors: list[list[float]] = []
        for start in range(0, len(texts), size):
            batch = texts[start : start + size]
            out = [[float(x) for x in vec] for vec in client.embed(batch)]
            if len(out) != len(batch) or any(len(v) != settings.embedding_dim for v in out):
                raise ValueError("unexpected embedding count or dimension")
            vectors.extend(out)
    except Exception as exc:  # external boundary: never raise
        # Log the type only: the message could contain document text.
        logger.error("embedding_failed: %s", type(exc).__name__)
        return fail(
            "embedding_failed",
            f"Could not embed text ({type(exc).__name__})",
            retryable=isinstance(exc, OSError),
        )
    return ok(vectors)


def embed_query(text: str, *, embedder: Any | None = None) -> Result[list[float]]:
    result = embed_texts([text], embedder=embedder)
    if not result.ok:
        return fail(result.error.code, result.error.message, retryable=result.error.retryable)
    return ok(result.value[0])
