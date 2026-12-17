"""Google Sheets parser: every grid tab, split into row groups that repeat the columns."""

import logging
import math
from typing import Any

from opsbrain.ingest.sources.gdrive import API_RETRIES, api_failure, compute_content_hash
from opsbrain.models import ParsedDocument, ParsedSection, Result, SourceFileRef, fail, ok

log = logging.getLogger(__name__)

HEADER_SCAN_ROWS = 10
HEADER_MIN_FILL = 0.6


def _clean(value: Any) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _column_letter(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _header_index(rows: list[list[str]]) -> int:
    """First of the leading rows filled to at least 60% of the widest one (min 2 cells).

    Skips title and note rows above the real header. `rows` holds non-blank rows only.
    """
    counts = [sum(1 for c in row if c) for row in rows[:HEADER_SCAN_ROWS]]
    needed = max(2, math.ceil(HEADER_MIN_FILL * max(counts)))
    return next((i for i, n in enumerate(counts) if n >= needed), 0)


def _tab_sections(
    title: str, tab: str, values: list[list[Any]], url: str, rows_per_chunk: int
) -> list[ParsedSection]:
    rows = [[_clean(c) for c in row] for row in values]
    rows = [row for row in rows if any(row)]
    if not rows:
        return []
    base = f"Sheet: {title} | Tab: {tab}"

    def section(text: str, prefix: str) -> ParsedSection:
        return ParsedSection(
            heading_path=[], text=text, prefix=prefix, anchor_url=url, locator=f"Tab: {tab}"
        )

    def plain(row: list[str]) -> str:
        return " | ".join(c for c in row if c)

    head = _header_index(rows)
    preamble, header, data = rows[:head], rows[head], rows[head + 1 :]
    sections = []
    if preamble:
        sections.append(section("\n".join(plain(r) for r in preamble), base))
    if not data:
        return [*sections, section(plain(header), base)]

    width = max(len(r) for r in [header, *data])
    header = header + [""] * (width - len(header))
    used = [i for i in range(width) if header[i] or any(i < len(r) and r[i] for r in data)]
    names = {i: header[i] or f"Column {_column_letter(i)}" for i in used}
    prefix = f"{base} | Columns: {', '.join(names[i] for i in used)}"
    lines = ["; ".join(f"{names[i]}: {r[i]}" for i in used if i < len(r) and r[i]) for r in data]
    for start in range(0, len(lines), rows_per_chunk):
        sections.append(section("\n".join(lines[start : start + rows_per_chunk]), prefix))
    return sections


def parse_google_sheet(
    sheets: Any, ref: SourceFileRef, *, rows_per_chunk: int = 15
) -> Result[ParsedDocument]:
    if sheets is None:
        return fail("gsheet_parse_failed", "Sheets client is not configured", retryable=True)
    try:
        meta = (
            sheets.spreadsheets()
            .get(
                spreadsheetId=ref.source_id,
                fields="sheets(properties(sheetId,title,sheetType,hidden))",
            )
            .execute(num_retries=API_RETRIES)
        )
        tabs = [
            s["properties"]
            for s in meta.get("sheets", [])
            if s["properties"].get("sheetType", "GRID") == "GRID"
        ]
        value_ranges = []
        if tabs:
            ranges = ["'" + t["title"].replace("'", "''") + "'" for t in tabs]
            response = (
                sheets.spreadsheets()
                .values()
                .batchGet(
                    spreadsheetId=ref.source_id,
                    ranges=ranges,
                    valueRenderOption="FORMATTED_VALUE",
                )
                .execute(num_retries=API_RETRIES)
            )
            value_ranges = response.get("valueRanges", [])
    except Exception as exc:
        return api_failure("gsheet_parse_failed", exc, ref.source_id)
    if len(value_ranges) != len(tabs):
        return fail("gsheet_parse_failed", "Some tabs were not returned", retryable=True)
    try:
        sections: list[ParsedSection] = []
        warnings: list[str] = []
        for props, value_range in zip(tabs, value_ranges, strict=True):
            tab = props["title"]
            found = _tab_sections(
                ref.title,
                tab,
                value_range.get("values", []),
                f"{ref.url}#gid={props['sheetId']}",
                max(1, rows_per_chunk),
            )
            if not found:
                warnings.append(f"{ref.title}: blank tab skipped: {tab}")
            elif props.get("hidden"):
                warnings.append(f"{ref.title}: hidden tab was indexed: {tab}")
            sections.extend(found)
        return ok(
            ParsedDocument(
                ref=ref,
                sections=sections,
                content_hash=compute_content_hash(sections),
                warnings=warnings,
            ),
            warnings,
        )
    except Exception as exc:
        log.warning("gsheet_parse_failed file_id=%s type=%s", ref.source_id, type(exc).__name__)
        return fail("gsheet_parse_failed", f"Unreadable spreadsheet ({type(exc).__name__})")
