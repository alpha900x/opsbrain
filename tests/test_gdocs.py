from datetime import UTC, datetime

from opsbrain.ingest.sources.gdocs import parse_google_doc
from opsbrain.models import SourceFileRef, SourceType

try:
    from tests.fakes_google import FakeDocs, http_error
except ImportError:
    from fakes_google import FakeDocs, http_error

REF = SourceFileRef(
    source=SourceType.GDOC,
    source_id="d",
    title="Claims",
    url="https://docs.google.com/document/d/d/edit?usp=drivesdk",
    modified_at=datetime(2026, 12, 1, tzinfo=UTC),
)


def para(text, style="NORMAL_TEXT", heading_id=None, bullet=False):
    paragraph = {
        "elements": [{"textRun": {"content": text + "\n"}}],
        "paragraphStyle": {"namedStyleType": style},
    }
    if heading_id:
        paragraph["paragraphStyle"]["headingId"] = heading_id
    if bullet:
        paragraph["bullet"] = {}
    return {"paragraph": paragraph}


def table(*rows):
    return {
        "table": {
            "tableRows": [
                {"tableCells": [{"content": [para(c)]} for c in row]} for row in rows
            ]
        }
    }


def tab(tab_id, title, content, children=()):
    return {
        "tabProperties": {"tabId": tab_id, "title": title},
        "documentTab": {"body": {"content": content}},
        "childTabs": list(children),
    }


def parse(doc):
    result = parse_google_doc(FakeDocs({"d": doc}), REF)
    assert result.ok
    return result.value


def test_headings_tables_and_anchors():
    content = [
        para("Intro"),
        para("Claims", "HEADING_1", "h.1"),
        para("Filing", "HEADING_2", "h.2"),
        para("Use form FC-104", bullet=True),
        table(["a", "b", "c"], ["1", "2", "3"]),
        para("Detail", "HEADING_3", "h.3"),
        para("Minor", "HEADING_4"),
        para("Call within 24h"),
        para("Never skip inspection", "HEADING_2", "h.4"),
        para("Other", "HEADING_1", "h.5"),
        para("End"),
    ]
    sections = parse({"body": {"content": content}}).sections
    assert [s.heading_path for s in sections] == [
        [],
        ["Claims", "Filing"],
        ["Claims", "Filing", "Detail"],
        ["Claims", "Never skip inspection"],
        ["Other"],
    ]
    assert sections[0].anchor_url == REF.url
    assert sections[1].anchor_url == REF.url + "#heading=h.2"
    assert sections[1].text == "- Use form FC-104\na | b | c\n1 | 2 | 3"
    assert sections[2].text == "Minor\nCall within 24h"
    assert sections[3].text == "Never skip inspection"


def test_multiple_tabs_including_child_tabs():
    doc = {"tabs": [tab("t.0", "Main", [para("A")], [tab("t.1", "Sub", [para("B")])])]}
    sections = parse(doc).sections
    assert [s.heading_path for s in sections] == [["Main"], ["Sub"]]
    assert sections[1].anchor_url.endswith("/edit?usp=drivesdk&tab=t.1")


def test_single_tab_keeps_plain_url():
    sections = parse({"tabs": [tab("t.0", "Tab 1", [para("A")])]}).sections
    assert sections[0].heading_path == [] and sections[0].anchor_url == REF.url


def test_hash_ignores_whitespace_but_not_heading_renames():
    def doc(heading, body):
        return {"body": {"content": [para(heading, "HEADING_1"), para(body)]}}

    base = parse(doc("A", "x  y")).content_hash
    assert parse(doc("A", "x y")).content_hash == base
    assert parse(doc("B", "x y")).content_hash != base


def test_empty_and_failures():
    assert parse({"body": {"content": []}}).warnings
    for exc, retryable in [(http_error(403), True), (http_error(503), True),
                           (TimeoutError(), True), (http_error(400), False)]:
        result = parse_google_doc(FakeDocs(error=exc), REF)
        assert result.error.code == "gdoc_parse_failed"
        assert result.error.retryable is retryable
    bad = parse_google_doc(FakeDocs({"d": {"body": {"content": 5}}}), REF)
    assert not bad.ok and not bad.error.retryable
    assert parse_google_doc(None, REF).error.retryable
