"""Eval harness: runs labelled questions through answer_question and reports metrics.

questions.jsonl, one JSON object per line:
  {"question": "...", "answerable": true, "expected_doc": "Freight Claims"}   # expected_doc optional
  {"question": "...", "answerable": false}
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

DEFAULT_QUESTIONS = Path(__file__).with_name("questions.jsonl")


def load_questions(path: str | Path) -> list[dict]:
    """Read JSONL; skip blank lines; raise ValueError on a malformed line."""
    rows: list[dict] = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"{path}:{n}: invalid JSON") from exc
        if (
            not isinstance(item, dict)
            or not item.get("question")
            or not isinstance(item.get("answerable"), bool)
        ):
            raise ValueError(f"{path}:{n}: need 'question' and boolean 'answerable'")
        rows.append(item)
    return rows


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def compute_metrics(rows: list[dict]) -> dict:
    """rows: {"answerable": bool, "expected_doc": str|None, "status": str, "titles": list[str], "latency_ms": int}.

    - correct_answer_rate: answerable questions answered (and, if expected_doc given, cited it).
    - false_answers: unanswerable questions that got status 'answered' (must be 0).
    - missed_answerable: answerable questions refused. errors counted separately.
    """
    ans = [r for r in rows if r["answerable"]]
    unans = [r for r in rows if not r["answerable"]]

    def correct(r: dict) -> bool:
        if r["status"] != "answered":
            return False
        exp = (r.get("expected_doc") or "").casefold()
        return not exp or any(exp in t.casefold() for t in r.get("titles", []))

    n_correct = sum(1 for r in ans if correct(r))
    latencies = [r["latency_ms"] for r in rows]
    return {
        "total": len(rows),
        "answerable": len(ans),
        "unanswerable": len(unans),
        "correct_answers": n_correct,
        "correct_answer_rate": _rate(n_correct, len(ans)),
        "missed_answerable": sum(1 for r in ans if r["status"] == "unanswerable"),
        "false_answers": sum(1 for r in unans if r["status"] == "answered"),
        "correct_refusal_rate": _rate(
            sum(1 for r in unans if r["status"] == "unanswerable"), len(unans)
        ),
        "errors": sum(1 for r in rows if r["status"] == "error"),
        "avg_latency_ms": int(sum(latencies) / len(latencies)) if latencies else 0,
    }


def run_eval(path: str | Path = DEFAULT_QUESTIONS, *, answer_fn: Callable | None = None) -> dict:
    """Run every question; returns {"metrics": {...}, "rows": [...]}. Never raises on a bad answer."""
    if answer_fn is None:
        from opsbrain.qa.answer import answer_question

        answer_fn = answer_question
    out_rows: list[dict] = []
    for q in load_questions(path):
        a = answer_fn(q["question"])
        out_rows.append(
            {
                "question": q["question"],
                "answerable": q["answerable"],
                "expected_doc": q.get("expected_doc"),
                "status": a.status,
                "reason": a.reason,
                "titles": [c.doc_title for c in a.citations],
                "top_similarity": a.top_vector_similarity,
                "latency_ms": a.latency_ms,
            }
        )
    return {"metrics": compute_metrics(out_rows), "rows": out_rows}


def format_report(result: dict) -> str:
    lines = []
    for r in result["rows"]:
        sim = "-" if r["top_similarity"] is None else f"{r['top_similarity']:.2f}"
        ok_flag = "ok " if (r["status"] == "answered") == r["answerable"] else "BAD"
        lines.append(f"{ok_flag} {r['status']:<12} sim={sim:<5} {r['question'][:70]}")
    lines.append("")
    lines += [f"{k}: {v}" for k, v in result["metrics"].items()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    path = args[0] if args else DEFAULT_QUESTIONS
    result = run_eval(path)
    print(format_report(result))
    return 1 if result["metrics"]["false_answers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
