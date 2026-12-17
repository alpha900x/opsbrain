from datetime import UTC, datetime

from opsbrain.ingest.sources.gsheets import parse_google_sheet
from opsbrain.models import SourceFileRef, SourceType

try:
    from tests.fakes_google import FakeSheets, http_error
except ImportError:
    from fakes_google import FakeSheets, http_error

REF = SourceFileRef(
    source=SourceType.GSHEET,
    source_id="s",
    title="PTO Policy",
    url="https://docs.google.com/spreadsheets/d/s/edit",
    modified_at=datetime(2026, 12, 1, tzinfo=UTC),
)


def test_all_tabs_prefix_rows_and_groups():
    sheets = FakeSheets(
        [
            ("PTO US", 0, [["role", "days"]] + [[f"r{i}", i] for i in range(5)]),
            ("Bob's tab", 77, [["k", "v"], ["a", "line1\nline2"]]),
            ("Empty", 5, [[], ["", " "]]),
        ]
    )
    result = parse_google_sheet(sheets, REF, rows_per_chunk=2)
    assert result.ok
    sections = result.value.sections
    assert len(sections) == 4
    assert sections[0].prefix == "Sheet: PTO Policy | Tab: PTO US | Columns: role, days"
    assert sections[0].text == "role: r0; days: 0\nrole: r1; days: 1"
    assert sections[0].locator == "Tab: PTO US"
    assert sections[0].anchor_url == REF.url + "#gid=0"
    assert sections[3].text == "k: a; v: line1 line2"
    assert sections[3].anchor_url.endswith("#gid=77")
    assert sheets.ranges[1] == "'Bob''s tab'"
    assert result.value.warnings == ["PTO Policy: blank tab skipped: Empty"]


def test_header_not_in_row_one():
    rows = [
        ["Carrier rates 2026"],
        [],
        ["Updated by ops"],
        ["carrier", "zone", "rate"],
        ["Acme", "", "12", "extra"],
    ]
    sections = parse_google_sheet(FakeSheets([("R", 1, rows)]), REF).value.sections
    assert sections[0].text == "Carrier rates 2026\nUpdated by ops"
    assert sections[0].prefix == "Sheet: PTO Policy | Tab: R"
    assert sections[1].prefix.endswith("Columns: carrier, zone, rate, Column D")
    assert sections[1].text == "carrier: Acme; rate: 12; Column D: extra"


def test_header_only_hidden_and_chart_tabs():
    sheets = FakeSheets(
        [
            ("H", 1, [["a", "b"]], {"hidden": True}),
            ("Chart", 2, [], {"sheetType": "OBJECT"}),
        ]
    )
    result = parse_google_sheet(sheets, REF)
    assert [s.text for s in result.value.sections] == ["a | b"]
    assert "hidden tab" in result.warnings[0]


def test_failures():
    for exc, retryable in [(http_error(429), True), (http_error(400), False)]:
        result = parse_google_sheet(FakeSheets(error=exc), REF)
        assert result.error.code == "gsheet_parse_failed"
        assert result.error.retryable is retryable
    assert parse_google_sheet(None, REF).error.retryable
