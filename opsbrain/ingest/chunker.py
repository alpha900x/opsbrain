"""Pure, deterministic chunker. Never raises; empty document -> []."""

from __future__ import annotations

import logging

from opsbrain.models import ChunkDraft, ParsedDocument, ParsedSection
from opsbrain.util.tokens import count_tokens

logger = logging.getLogger(__name__)


def _split_oversized(line: str, budget: int) -> list[str]:
    """Split one long prose line into word-packed pieces of at most ``budget`` tokens."""
    pieces: list[str] = []
    cur: list[str] = []
    for word in line.split():
        if cur and count_tokens(" ".join([*cur, word])) > budget:
            pieces.append(" ".join(cur))
            cur = []
        cur.append(word)
    if cur:
        pieces.append(" ".join(cur))
    return pieces


def _chunk_section(
    doc: ParsedDocument, sec: ParsedSection, max_tokens: int, overlap_tokens: int
) -> list[str]:
    """Full chunk texts for one section."""
    lines = [ln.strip() for ln in sec.text.splitlines() if ln.strip()]
    if not lines:
        return []
    context = " > ".join([doc.ref.title, *sec.heading_path])
    header = context + "\n" + (sec.prefix + "\n" if sec.prefix else "")
    budget = max(1, max_tokens - count_tokens(header))
    is_table = bool(sec.prefix)  # sheet rows are never split mid-row

    units: list[str] = []
    for ln in lines:
        if not is_table and count_tokens(ln) > budget:
            units.extend(_split_oversized(ln, budget))
        else:
            units.append(ln)

    def fits(parts: list[str]) -> bool:
        return count_tokens(header + "\n".join(parts)) <= max_tokens

    chunks: list[list[str]] = []
    cur: list[str] = []
    for unit in units:
        if cur and not fits([*cur, unit]):
            chunks.append(cur)
            tail: list[str] = []
            if not is_table and overlap_tokens > 0:
                for prev in reversed(cur):
                    if count_tokens("\n".join([prev, *tail])) > overlap_tokens:
                        break
                    tail.insert(0, prev)
            cur = tail if tail and fits([*tail, unit]) else []
        cur.append(unit)
    if cur:
        chunks.append(cur)
    return [header + "\n".join(c) for c in chunks]


def chunk_sections(
    doc: ParsedDocument, *, max_tokens: int = 500, overlap_tokens: int = 50
) -> list[ChunkDraft]:
    """Split a parsed document into embeddable chunks with sequential ordinals from 0.

    Chunk text = "{doc title} > {heading path}" line, then section.prefix (if any), then body.
    Splits at line boundaries; sheet sections (non-empty prefix) never split mid-row and
    get no overlap. A single oversized row is its own chunk.
    """
    drafts: list[ChunkDraft] = []
    try:
        for sec in doc.sections:
            try:
                texts = _chunk_section(doc, sec, max_tokens, overlap_tokens)
            except Exception:  # noqa: BLE001 - chunker must never raise
                logger.warning("chunk_section_failed", extra={"title": doc.ref.title})
                continue
            header = (sec.heading_path[-1] if sec.heading_path else None) or sec.locator
            for text in texts:
                drafts.append(
                    ChunkDraft(
                        ordinal=len(drafts),
                        text=text,
                        section_header=header or doc.ref.title,
                        heading_path=list(sec.heading_path),
                        deep_url=sec.anchor_url or doc.ref.url,
                        locator=sec.locator,
                        token_count=count_tokens(text),
                    )
                )
    except Exception:  # noqa: BLE001
        logger.warning("chunk_sections_failed", extra={"title": doc.ref.title})
        return []
    return drafts
