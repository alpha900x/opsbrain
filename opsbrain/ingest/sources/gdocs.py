"""Google Docs parser: sections split on Heading 1 to 3."""

import logging
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from opsbrain.ingest.sources.gdrive import API_RETRIES, api_failure, compute_content_hash
from opsbrain.models import ParsedDocument, ParsedSection, Result, SourceFileRef, fail, ok

log = logging.getLogger(__name__)

_LEVELS = {"HEADING_1": 1, "HEADING_2": 2, "HEADING_3": 3}


def _element_text(element: dict) -> str:
    if "textRun" in element:
        return element["textRun"].get("content", "")
    if "person" in element:
        props = element["person"].get("personProperties", {})
        return props.get("name") or props.get("email", "")
    if "richLink" in element:
        return element["richLink"].get("richLinkProperties", {}).get("title", "")
    return ""


def _paragraph_text(paragraph: dict) -> str:
    text = "".join(_element_text(e) for e in paragraph.get("elements", []))
    return text.replace("\u000b", "\n").strip()


def _cell_text(cell: dict) -> str:
    parts: list[str] = []
    for block in cell.get("content", []):
        if "paragraph" in block:
            parts.append(_paragraph_text(block["paragraph"]))
        elif "table" in block:
            parts.extend(_table_lines(block["table"]))
    return " ".join(" ".join(parts).split())


def _table_lines(table: dict) -> list[str]:
    lines = []
    for row in table.get("tableRows", []):
        cells = [_cell_text(c) for c in row.get("tableCells", [])]
        if any(cells):
            lines.append(" | ".join(cells))
    return lines


def _walk_tabs(tabs: list[dict]) -> Iterator[dict]:
    for tab in tabs:
        yield tab
        yield from _walk_tabs(tab.get("childTabs", []))


def _with_tab(url: str, tab_id: str) -> str:
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "tab"] + [("tab", tab_id)]
    return urlunsplit(parts._replace(query=urlencode(query), fragment=""))


def _body_sections(content: list[dict], base_url: str, root: list[str]) -> list[ParsedSection]:
    sections: list[ParsedSection] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []
    anchor = base_url
    level = 0

    def flush(next_level: int) -> None:
        path = [*root, *(name for _, name in stack)]
        text = "\n".join(lines).strip()
        # A heading with no body and no sub-heading is itself content; keep it.
        if not text and stack and next_level <= level:
            text = stack[-1][1]
        if text:
            sections.append(ParsedSection(heading_path=path, text=text, anchor_url=anchor))

    for block in content:
        if "table" in block:
            lines.extend(_table_lines(block["table"]))
            continue
        if "paragraph" not in block:
            continue
        paragraph = block["paragraph"]
        text = _paragraph_text(paragraph)
        if not text:
            continue
        style = paragraph.get("paragraphStyle", {})
        new_level = _LEVELS.get(style.get("namedStyleType", ""))
        if new_level is None:
            lines.append(f"- {text}" if "bullet" in paragraph else text)
            continue
        flush(new_level)
        while stack and stack[-1][0] >= new_level:
            stack.pop()
        stack.append((new_level, " ".join(text.split())))
        level = new_level
        heading_id = style.get("headingId")
        anchor = f"{base_url}#heading={heading_id}" if heading_id else base_url
        lines = []
    flush(0)
    return sections


def parse_google_doc(docs: Any, ref: SourceFileRef) -> Result[ParsedDocument]:
    if docs is None:
        return fail("gdoc_parse_failed", "Docs client is not configured", retryable=True)
    try:
        doc = (
            docs.documents()
            .get(
                documentId=ref.source_id,
                includeTabsContent=True,
                suggestionsViewMode="PREVIEW_WITHOUT_SUGGESTIONS",
            )
            .execute(num_retries=API_RETRIES)
        )
    except Exception as exc:
        return api_failure("gdoc_parse_failed", exc, ref.source_id)
    try:
        sections: list[ParsedSection] = []
        tabs = list(_walk_tabs(doc.get("tabs", [])))
        if not tabs:
            content = doc.get("body", {}).get("content", [])
            sections = _body_sections(content, ref.url, [])
        for tab in tabs:
            props = tab.get("tabProperties", {})
            content = tab.get("documentTab", {}).get("body", {}).get("content", [])
            url, root = ref.url, []
            if len(tabs) > 1:
                url = _with_tab(ref.url, props.get("tabId", ""))
                root = [props.get("title", "Untitled tab")]
            sections.extend(_body_sections(content, url, root))
        warnings = [] if sections else [f"{ref.title}: document has no text"]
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
        log.warning("gdoc_parse_failed file_id=%s type=%s", ref.source_id, type(exc).__name__)
        return fail("gdoc_parse_failed", f"Unreadable document ({type(exc).__name__})")
