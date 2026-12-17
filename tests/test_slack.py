from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from opsbrain.models import (
    Citation,
    ErrorInfo,
    ForceSyncResult,
    GroundedAnswer,
    SourceSyncStats,
    SyncReport,
)
from opsbrain.slack import blocks as B
from opsbrain.slack.commands import is_ops_lead, register_sync_command
from opsbrain.slack.handlers import BotDeps, register_handlers

try:
    from tests.fakes import FakeSlack
except ImportError:
    from fakes import FakeSlack

LEAD, OTHER = "U0000000001", "U0000000099"
NOW = datetime(2026, 12, 1, 3, 30, tzinfo=UTC)  # 22:30 on Nov 30 in New York


def mk_settings(admins=(LEAD,)):
    return SimpleNamespace(
        admin_slack_user_ids=list(admins),
        slack_bot_token="x",
        slack_app_token="y",
        groq_api_key="z",
    )


def cite(title="Freight SOP", url="https://docs.google.com/d/1", section="Claims"):
    return Citation(doc_title=title, url=url, section=section, last_modified=NOW)


def answered(text="File within 9 months.", cites=None):
    return GroundedAnswer(
        status="answered", answer_text=text, citations=cites if cites is not None else [cite()]
    )


def report(status="success", errors=(), **stats):
    base = {
        "listed": 3,
        "inserted": 1,
        "updated": 0,
        "unchanged": 2,
        "purged": 0,
        "failed": 0,
        "excluded": 1,
        "listing_complete": True,
    }
    base.update(stats)
    return SyncReport(
        run_id=None,
        trigger="manual",
        status=status,
        started_at=NOW,
        finished_at=NOW,
        per_source={"drive": SourceSyncStats(**base)},
        errors=list(errors),
    )


class Bot:
    def __init__(self, answer=None, sync_result=None, sync_report=None, admins=(LEAD,)):
        self.slack = FakeSlack()
        self.answer_calls, self.sync_calls = [], []
        ans = answer or answered()

        def answer_fn(q):
            self.answer_calls.append(q)
            if isinstance(ans, Exception):
                raise ans
            return ans

        def sync_fn(on_done, *, allow_large_purge=False):
            self.sync_calls.append(allow_large_purge)
            res = sync_result or ForceSyncResult(started=True, reason="started")
            if res.started and sync_report is not None:
                on_done(sync_report)
            return res

        self.deps = BotDeps(settings=mk_settings(admins), answer_fn=answer_fn, sync_fn=sync_fn)
        register_handlers(self.slack, self.deps)
        register_sync_command(self.slack, self.deps)


def ev(**kw):
    base = {
        "user": "U1",
        "text": "<@UBOT> how do I file a claim?",
        "ts": "100.1",
        "channel": "C1",
        "channel_type": "channel",
    }
    base.update(kw)
    return base


# ---------- handlers ----------
def test_mention_replies_in_thread_with_fallback_text():
    b = Bot()
    b.slack.fire("app_mention", ev())
    (post,) = b.slack.posts
    assert post["thread_ts"] == "100.1" and post["channel"] == "C1"
    assert post["text"] and post["blocks"]
    assert b.answer_calls == ["<@UBOT> how do I file a claim?"]


def test_existing_thread_is_reused():
    b = Bot()
    b.slack.fire("app_mention", ev(thread_ts="50.0"))
    assert b.slack.posts[0]["thread_ts"] == "50.0"


def test_dm_answered_in_thread():
    b = Bot()
    b.slack.fire("message", ev(channel="D1", channel_type="im", text="claims?"))
    assert b.slack.posts[0]["thread_ts"] == "100.1" and b.slack.posts[0]["channel"] == "D1"


def test_channel_message_without_mention_ignored():
    b = Bot()
    b.slack.fire("message", ev())
    assert b.slack.posts == [] and b.answer_calls == []


@pytest.mark.parametrize(
    "extra",
    [
        {"bot_id": "B1"},
        {"subtype": "bot_message"},
        {"subtype": "message_changed"},
        {"subtype": "message_deleted"},
    ],
)
def test_bot_and_edited_messages_ignored(extra):
    b = Bot()
    b.slack.fire("message", ev(channel_type="im", **extra))
    b.slack.fire("app_mention", ev(ts="200.1", **extra))
    assert b.slack.posts == []


def test_duplicate_event_answers_once():
    b = Bot()
    e = ev(channel_type="im")
    b.slack.fire("message", e)
    b.slack.fire("app_mention", e)  # DM mention fires both event types
    b.slack.fire("message", e)  # Slack retry
    assert len(b.slack.posts) == 1


def test_status_mapping():
    for ans, expected in [
        (GroundedAnswer(status="unanswerable", reason="no_chunks"), B.FALLBACK_TEXT),
        (GroundedAnswer(status="error", reason="llm_failed"), B.ERROR_TEXT),
    ]:
        b = Bot(answer=ans)
        b.slack.fire("app_mention", ev())
        assert b.slack.posts[0]["text"] == expected


def test_answer_fn_exception_gives_error_reply():
    b = Bot(answer=RuntimeError("boom"))
    b.slack.fire("app_mention", ev())
    assert b.slack.posts[0]["text"] == B.ERROR_TEXT


def test_post_failure_does_not_raise():
    b = Bot()
    b.slack.fail_post = True
    b.slack.fire("app_mention", ev())  # must not raise


# ---------- blocks ----------
def test_escapes_channel_injection_in_answer_and_title():
    a = answered("Ping <!channel> & <@U1> now", [cite(title="<!here> SOP | x", section="<b>S</b>")])
    blocks = B.answer_blocks(a)
    text = blocks[0]["text"]["text"]
    assert "<!channel>" not in text and "&lt;!channel&gt; &amp; &lt;@U1&gt;" in text
    line = blocks[-1]["elements"][0]["text"]
    assert "<!here>" not in line and "&lt;!here&gt;" in line and "&lt;b&gt;" in line


def test_citation_line_has_link_section_and_ny_date():
    line = B.citation_line(cite())
    assert line == "<https://docs.google.com/d/1|Freight SOP> › Claims · Last modified 2026-11-30"


def test_url_with_pipe_cannot_break_link():
    assert "|" not in B.citation_line(cite(url="https://x.com/a|b>c")).split("|")[0][1:]


def test_long_answer_truncated_and_citations_capped():
    a = answered("x" * 5000, [cite(title=f"D{i}") for i in range(15)])
    blocks = B.answer_blocks(a)
    assert len(blocks[0]["text"]["text"]) <= 3000
    assert len(blocks[-1]["elements"]) == 10


def test_blocks_to_text_never_empty():
    assert B.blocks_to_text([]) == B.ERROR_TEXT
    assert "File within" in B.blocks_to_text(B.answer_blocks(answered()))


def test_fallback_wording_is_r7():
    assert (
        B.fallback_blocks()[0]["text"]["text"]
        == "I don't have a verified SOP on that yet. Please check with an Ops Lead."
    )


def test_summary_blocked_safety_valve():
    r = report("partial", [ErrorInfo(code="purge_aborted_safety_valve", message="x")])
    t = B.sync_summary_text(r)
    assert "/sync confirm" in t and "partial" in t and "purged 0" in t


def test_summary_incomplete_listing_and_empty_listing():
    t = B.sync_summary_text(report("partial", listing_complete=False))
    assert "incomplete" in t
    t2 = B.sync_summary_text(report("partial", [ErrorInfo(code="empty_listing", message="")]))
    assert "no files" in t2


def test_summary_escapes_error_text_and_locked():
    t = B.sync_summary_text(report("partial", [ErrorInfo(code="parse", message="<!channel> bad")]))
    assert "<!channel>" not in t
    locked = SyncReport(
        run_id=None,
        trigger="manual",
        status="skipped_locked",
        started_at=NOW,
        finished_at=NOW,
        per_source={},
    )
    assert "already running" in B.sync_summary_text(locked)


# ---------- /sync ----------
def test_non_lead_refused_and_sync_not_called():
    b = Bot()
    order, resp = b.slack.run_command("/sync", user_id=OTHER)
    assert order[0] == "ack" and b.sync_calls == []
    assert resp[0]["response_type"] == "ephemeral" and "Ops Lead" in resp[0]["text"]


def test_empty_allowlist_means_nobody():
    assert is_ops_lead(LEAD, mk_settings(admins=())) is False
    assert is_ops_lead("", mk_settings()) is False
    assert is_ops_lead(LEAD, mk_settings()) is True


def test_lead_sync_started_then_summary_in_order():
    b = Bot(sync_report=report())
    order, resp = b.slack.run_command("/sync", user_id=LEAD)
    assert order[0] == "ack" and b.sync_calls == [False]
    assert "started" in resp[0]["text"].lower() and "Sync finished" in resp[1]["text"]
    assert all(r["response_type"] == "ephemeral" for r in resp)


def test_confirm_flag_sets_allow_large_purge():
    b = Bot()
    b.slack.run_command("/sync", user_id=LEAD, text=" Confirm ")
    assert b.sync_calls == [True]


def test_bad_argument_shows_usage():
    b = Bot()
    _, resp = b.slack.run_command("/sync", user_id=LEAD, text="nuke")
    assert b.sync_calls == [] and "Usage" in resp[0]["text"]


def test_already_running_reply():
    b = Bot(sync_result=ForceSyncResult(started=False, reason="already_running"))
    _, resp = b.slack.run_command("/sync", user_id=LEAD)
    assert "already running" in resp[0]["text"]


def test_sync_fn_exception_is_reported():
    b = Bot()
    b.deps.sync_fn = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
    _, resp = b.slack.run_command("/sync", user_id=LEAD)
    assert "Could not start" in resp[0]["text"]


# ---------- main ----------
def test_main_exits_when_config_missing(monkeypatch):
    from opsbrain import main as m

    monkeypatch.setattr(
        m,
        "get_settings",
        lambda: SimpleNamespace(
            slack_bot_token="",
            slack_app_token="x",
            groq_api_key="",
            admin_slack_user_ids=[],
            log_level="INFO",
        ),
    )
    with pytest.raises(SystemExit) as ei:
        m.main()
    assert ei.value.code == 1
    assert m.missing_config(
        SimpleNamespace(slack_bot_token="", slack_app_token="x", groq_api_key="")
    ) == ["SLACK_BOT_TOKEN", "GROQ_API_KEY"]
