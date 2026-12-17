from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from opsbrain.models import (
    Citation,
    DigestPayload,
    ErrorInfo,
    GroundedAnswer,
    ParsedDocument,
    ParsedSection,
    Result,
    SourceFileRef,
    SourceType,
    SyncReport,
    TriageTicketView,
    fail,
    ok,
)


def test_ok_shape():
    r = ok([1, 2], warnings=["w"])
    assert r.ok is True
    assert r.value == [1, 2]
    assert r.error is None
    assert r.warnings == ["w"]
    assert ok("x").warnings == []


def test_fail_shape_and_context():
    r = fail("drive_list_failed", "boom", retryable=True, folder="abc", status=503)
    assert r.ok is False
    assert r.value is None
    assert r.error == ErrorInfo(
        code="drive_list_failed",
        message="boom",
        retryable=True,
        context={"folder": "abc", "status": 503},
    )
    assert fail("x", "y").error.retryable is False


def test_result_round_trips_json():
    r = Result[int](ok=True, value=3)
    assert Result[int].model_validate_json(r.model_dump_json()) == r


def test_ok_does_not_share_warning_list():
    shared: list[str] = ["a"]
    r = ok(1, shared)
    shared.append("b")
    assert r.warnings == ["a"]


def test_source_type_values():
    assert {s.value for s in SourceType} == {"gdoc", "gsheet", "gpdf", "notion"}


def test_parsed_document_defaults():
    ref = SourceFileRef(
        source=SourceType.GDOC,
        source_id="f1",
        title="T",
        url="https://x",
        modified_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    doc = ParsedDocument(
        ref=ref, sections=[ParsedSection(heading_path=[], text="hi")], content_hash="h"
    )
    assert doc.warnings == []
    assert doc.sections[0].prefix == "" and doc.sections[0].anchor_url is None
    assert ref.folder_path == []


def test_literals_are_enforced():
    with pytest.raises(ValidationError):
        GroundedAnswer(status="maybe")
    with pytest.raises(ValidationError):
        SyncReport(
            run_id=None,
            trigger="cron",
            status="success",
            started_at=datetime.now(UTC),
            finished_at=datetime.now(UTC),
            per_source={},
        )


def test_grounded_answer_defaults():
    a = GroundedAnswer(status="unanswerable", reason="low_retrieval_confidence")
    assert a.citations == [] and a.retrieved_chunk_ids == [] and a.latency_ms == 0
    c = Citation(doc_title="d", url="u", section="s", last_modified=datetime.now(UTC))
    assert GroundedAnswer(status="answered", citations=[c]).citations[0].section == "s"


def test_ticket_and_digest_construct():
    t = TriageTicketView(
        id=uuid4(),
        kind="unanswered",
        status="open",
        cluster_id=uuid4(),
        topic_label="PTO",
        question_text="q",
        slack_user_id="U1",
        slack_channel_id="C1",
        thread_permalink=None,
        created_at=datetime.now(UTC),
    )
    assert t.notes == [] and t.drafted_snippet is None
    d = DigestPayload(
        week_start=datetime.now(UTC),
        week_end=datetime.now(UTC),
        total_questions=0,
        answered=0,
        deflection_rate=0.0,
        downvotes=0,
        top_gaps=[],
        stale_docs=[],
    )
    assert d.deflection_rate == 0.0
