"""Pure exclusion rules (R-3, R-4). Matching is case-insensitive (O-12 plan)."""

from __future__ import annotations

from collections.abc import Sequence


def is_excluded_folder_name(name: str, prefixes: Sequence[str]) -> bool:
    """True if the folder name starts with any non-empty prefix (case-insensitive)."""
    folded = name.casefold()
    return any(p and folded.startswith(p.casefold()) for p in prefixes)


def is_excluded_title(title: str, markers: Sequence[str]) -> bool:
    """True if the title contains any non-empty marker (case-insensitive substring)."""
    folded = title.casefold()
    return any(m and m.casefold() in folded for m in markers)
