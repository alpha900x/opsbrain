from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

_p = Path(__file__).resolve().parents[1] / "eval" / "run_eval.py"
_spec = importlib.util.spec_from_file_location("run_eval", _p)
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)


def row(answerable, status, exp=None, titles=(), ms=100):
    return {
        "answerable": answerable,
        "status": status,
        "expected_doc": exp,
        "titles": list(titles),
        "latency_ms": ms,
    }


def test_metrics_math():
    rows = [
        row(True, "answered", "claims", ["Freight Claims SOP"], 100),  # correct
        row(True, "answered", "claims", ["Safety Form"], 200),  # answered, wrong doc
        row(True, "unanswerable", None, [], 300),  # missed
        row(True, "answered", None, ["Anything"], 400),  # correct (no expected_doc)
        row(False, "answered", None, ["X"], 500),  # FALSE ANSWER
        row(False, "unanswerable", None, [], 600),
        row(False, "error", None, [], 700),
    ]
    m = ev.compute_metrics(rows)
    assert m["total"] == 7 and m["answerable"] == 4 and m["unanswerable"] == 3
    assert m["correct_answers"] == 2 and m["correct_answer_rate"] == 0.5
    assert m["missed_answerable"] == 1 and m["false_answers"] == 1
    assert m["correct_refusal_rate"] == round(1 / 3, 4) and m["errors"] == 1
    assert m["avg_latency_ms"] == 400


def test_metrics_empty_and_no_division_errors():
    m = ev.compute_metrics([])
    assert m["total"] == 0 and m["correct_answer_rate"] is None and m["avg_latency_ms"] == 0


def test_load_questions(tmp_path):
    f = tmp_path / "q.jsonl"
    f.write_text(
        json.dumps({"question": "a", "answerable": True})
        + "\n\n"
        + json.dumps({"question": "b", "answerable": False})
        + "\n"
    )
    assert [q["question"] for q in ev.load_questions(f)] == ["a", "b"]


@pytest.mark.parametrize(
    "bad", ["{nope", '{"question": "a"}', '{"question": "a", "answerable": "yes"}', "[1]"]
)
def test_load_questions_rejects_bad_lines(tmp_path, bad):
    f = tmp_path / "q.jsonl"
    f.write_text(bad + "\n")
    with pytest.raises(ValueError):
        ev.load_questions(f)


def test_run_eval_with_fake_answer_fn(tmp_path):
    f = tmp_path / "q.jsonl"
    f.write_text(
        json.dumps({"question": "known?", "answerable": True, "expected_doc": "claims"})
        + "\n"
        + json.dumps({"question": "unknown?", "answerable": False})
        + "\n"
    )

    def fake(q):
        if q == "known?":
            return SimpleNamespace(
                status="answered",
                reason=None,
                citations=[SimpleNamespace(doc_title="Freight Claims SOP")],
                top_vector_similarity=0.8,
                latency_ms=10,
            )
        return SimpleNamespace(
            status="unanswerable",
            reason="no_chunks",
            citations=[],
            top_vector_similarity=None,
            latency_ms=2,
        )

    out = ev.run_eval(f, answer_fn=fake)
    assert out["metrics"]["correct_answers"] == 1 and out["metrics"]["false_answers"] == 0
    assert "correct_answer_rate: 1.0" in ev.format_report(out)
