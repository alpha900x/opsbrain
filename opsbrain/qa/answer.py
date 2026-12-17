"""Grounded question answering. answer_question NEVER raises."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from opsbrain.config import Settings, get_settings
from opsbrain.db.session import StorageError, session_scope
from opsbrain.ingest.embeddings import embed_query
from opsbrain.models import Citation, GroundedAnswer, Result, RetrievedChunk, fail, ok
from opsbrain.qa.prompts import build_messages
from opsbrain.repo.retrieval import hybrid_search, vector_search

log = logging.getLogger(__name__)

_MENTION_RE = re.compile(r"<@[UW][A-Z0-9]+(?:\|[^>]*)?>")
_LABEL_RE = re.compile(r"^C(\d+)$")
_LABEL_IN_TEXT_RE = re.compile(r"\s*\[C\d+(?:\s*,\s*C\d+)*\]")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
LLM_ATTEMPTS = 2  # one retry, only for unparseable output


def strip_mention(text: str) -> str:
    """Remove Slack user mentions and collapse whitespace."""
    return " ".join(_MENTION_RE.sub(" ", text or "").split())


def code_tokens(question: str) -> list[str]:
    """Code-like tokens: contain a digit (e.g. 'FC-104'). Casefolded, edge punctuation stripped."""
    out = []
    for raw in question.split():
        tok = raw.strip(".,;:!?()[]{}\"'").casefold()
        if tok and any(ch.isdigit() for ch in tok):
            out.append(tok)
    return out


def gate_reason(
    question: str,
    chunks: list[RetrievedChunk],
    top_similarity: float | None,
    min_similarity: float,
) -> str | None:
    """Return an unanswerable reason if the LLM must not be called, else None. Pure."""
    if not chunks:
        return "no_chunks"
    if top_similarity is not None and top_similarity >= min_similarity:
        return None
    haystack = "\n".join(c.text for c in chunks).casefold()
    if any(tok in haystack for tok in code_tokens(question)):
        return None
    return "below_similarity_threshold"


def parse_llm_json(raw: str | None) -> dict | None:
    """Validate the LLM JSON contract. Returns None if malformed."""
    if not raw or not raw.strip():
        return None
    try:
        data = json.loads(_FENCE_RE.sub("", raw.strip()))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("answerable"), bool) or not isinstance(data.get("answer"), str):
        return None
    ids = data.get("used_chunk_ids")
    if not isinstance(ids, list):
        return None
    return {"answerable": data["answerable"], "answer": data["answer"], "used_chunk_ids": ids}


def valid_label_indexes(used: list[Any], n_chunks: int) -> list[int]:
    """Map labels like 'C2' to 0-based indexes; drop invalid/out-of-range/duplicates, keep order."""
    seen: list[int] = []
    for item in used:
        m = _LABEL_RE.match(str(item).strip().upper())
        if not m:
            continue
        idx = int(m.group(1)) - 1
        if 0 <= idx < n_chunks and idx not in seen:
            seen.append(idx)
    return seen


def build_citations(chunks: list[RetrievedChunk], indexes: list[int]) -> list[Citation]:
    """Citations from DB metadata only, deduped by (document, section)."""
    out: list[Citation] = []
    seen: set[tuple] = set()
    for i in indexes:
        c = chunks[i]
        key = (c.document_id, c.section_header)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            Citation(
                doc_title=c.doc_title,
                url=c.deep_url,
                section=c.section_header,
                last_modified=c.source_modified_at,
            )
        )
    return out


def default_llm_client(settings: Settings) -> Any | None:
    """OpenAI SDK pointed at Groq. None if no key or SDK missing. Never raises."""
    if not settings.groq_api_key:
        return None
    try:
        from openai import OpenAI

        return OpenAI(
            api_key=settings.groq_api_key,
            base_url=settings.llm_base_url,
            timeout=30.0,
            max_retries=2,
        )
    except Exception:
        log.exception("llm_client_build_failed")
        return None


def _call_llm(client: Any, settings: Settings, messages: list[dict]) -> Result[str]:
    """One chat completion in JSON-object mode. Never raises."""
    try:
        resp = client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            temperature=0,
            response_format={"type": "json_object"},
        )
        return ok(resp.choices[0].message.content or "")
    except Exception as exc:  # noqa: BLE001 - boundary
        log.warning("llm_call_failed", extra={"error_type": type(exc).__name__})
        return fail("llm_failed", f"LLM call failed: {type(exc).__name__}", retryable=True)


def _elapsed_ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def answer_question(
    question: str,
    *,
    session_factory=None,
    settings: Settings | None = None,
    llm_client=None,
    embedder=None,
) -> GroundedAnswer:
    """Answer from indexed documents or refuse. NEVER raises."""
    t0 = time.perf_counter()
    top_sim: float | None = None
    chunk_ids: list = []

    def done(status: str, **kw: Any) -> GroundedAnswer:
        kw.setdefault("retrieved_chunk_ids", chunk_ids)
        kw.setdefault("top_vector_similarity", top_sim)
        ans = GroundedAnswer(status=status, latency_ms=_elapsed_ms(t0), **kw)
        log.info(
            "answer_done",
            extra={"status": status, "reason": ans.reason, "chunks": len(ans.retrieved_chunk_ids)},
        )
        return ans

    try:
        settings = settings or get_settings()
        text = strip_mention(question)
        if not text:
            return done("unanswerable", reason="empty_question")

        emb = embed_query(text, embedder=embedder)
        if not emb.ok:
            return done("error", reason="embedding_failed")

        factory = session_factory or session_scope
        try:
            with factory() as session:
                chunks = hybrid_search(
                    session,
                    text,
                    emb.value,
                    k_each=settings.retrieval_k_each,
                    k_final=settings.retrieval_k_final,
                    rrf_k=settings.rrf_k,
                )
                top = vector_search(session, emb.value, k=1)  # O-35: gate on true top similarity
        except StorageError:
            log.exception("answer_storage_error")
            return done("error", reason="storage_error")
        top_sim = top[0].vector_similarity if top else None
        chunk_ids = [c.chunk_id for c in chunks]

        reason = gate_reason(text, chunks, top_sim, settings.min_vector_similarity)
        if reason:
            return done("unanswerable", reason=reason)

        client = llm_client or default_llm_client(settings)
        if client is None:
            return done("error", reason="llm_not_configured")

        messages = build_messages(text, chunks)
        parsed = None
        for _ in range(LLM_ATTEMPTS):
            res = _call_llm(client, settings, messages)
            if not res.ok:
                return done("error", reason="llm_failed", model=settings.llm_model)
            parsed = parse_llm_json(res.value)
            if parsed is not None:
                break
        if parsed is None:
            return done("error", reason="llm_bad_json", model=settings.llm_model)

        if settings.require_llm_answerable and not parsed["answerable"]:
            return done("unanswerable", reason="llm_not_answerable", model=settings.llm_model)
        answer_text = _LABEL_IN_TEXT_RE.sub("", parsed["answer"]).strip()
        if not answer_text:
            return done("unanswerable", reason="empty_answer", model=settings.llm_model)
        indexes = valid_label_indexes(parsed["used_chunk_ids"], len(chunks))
        if not indexes:
            return done("unanswerable", reason="no_valid_citation", model=settings.llm_model)

        return done(
            "answered",
            answer_text=answer_text,
            citations=build_citations(chunks, indexes),
            model=settings.llm_model,
        )
    except Exception:
        log.exception("answer_unexpected_error")
        return done("error", reason="unexpected")
