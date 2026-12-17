"""Token counting (tiktoken cl100k_base)."""

from __future__ import annotations

from functools import lru_cache

import tiktoken


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    # First use may download the BPE file; set TIKTOKEN_CACHE_DIR to run offline.
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """Number of cl100k_base tokens in ``text``; ``""`` -> 0."""
    if not text:
        return 0
    return len(_encoding().encode(text, disallowed_special=()))
