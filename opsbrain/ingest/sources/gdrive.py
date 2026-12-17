"""Google Drive listing and download. Nothing here raises; failures are returned."""

import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from opsbrain.ingest.filters import is_excluded_folder_name, is_excluded_title
from opsbrain.models import (
    Listing,
    ParsedSection,
    Result,
    SourceFileRef,
    SourceType,
    fail,
    ok,
)
from opsbrain.util.hashing import sha256_text

log = logging.getLogger(__name__)

FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
SOURCE_BY_MIME = {
    "application/vnd.google-apps.document": SourceType.GDOC,
    "application/vnd.google-apps.spreadsheet": SourceType.GSHEET,
    "application/pdf": SourceType.GPDF,
}
FILE_FIELDS = "id,name,mimeType,modifiedTime,webViewLink,trashed"
API_RETRIES = 3


def error_status(exc: Exception) -> int | None:
    """HTTP status of a Google API error, or None for network and other errors."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def is_retryable_error(exc: Exception) -> bool:
    """Only HTTP 400 means bad content. Everything else (auth, permission, API disabled,
    404, 429, 5xx, network) keeps the previously indexed version (R-9)."""
    return error_status(exc) != 400


def api_failure(code: str, exc: Exception, file_id: str) -> Result:
    status = error_status(exc)
    log.warning("%s file_id=%s status=%s type=%s", code, file_id, status, type(exc).__name__)
    return fail(
        code,
        f"Google API request failed (status={status}, {type(exc).__name__})",
        retryable=is_retryable_error(exc),
        file_id=file_id,
    )


def compute_content_hash(sections: list[ParsedSection]) -> str:
    """Whitespace-insensitive hash of headings, prefix and text of every section."""
    parts = [" ".join([*s.heading_path, s.prefix, s.text]) for s in sections]
    return sha256_text(" ".join(" ".join(parts).split()))


def _to_ref(item: dict, source: SourceType, folder_path: list[str]) -> SourceFileRef:
    return SourceFileRef(
        source=source,
        source_id=item["id"],
        title=item["name"],
        url=item.get("webViewLink") or f"https://drive.google.com/file/d/{item['id']}/view",
        modified_at=datetime.fromisoformat(item["modifiedTime"].replace("Z", "+00:00")),
        mime_type=item["mimeType"],
        folder_path=folder_path,
    )


def _list_children(drive: Any, folder_id: str) -> tuple[list[dict], bool]:
    """All non-trashed children. The bool is False if Drive reports a partial search."""
    items: list[dict] = []
    complete = True
    token = None
    while True:
        page = (
            drive.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields=f"nextPageToken,incompleteSearch,files({FILE_FIELDS})",
                pageSize=1000,
                pageToken=token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute(num_retries=API_RETRIES)
        )
        items.extend(page.get("files", []))
        complete = complete and not page.get("incompleteSearch", False)
        token = page.get("nextPageToken")
        if not token:
            return items, complete


def list_drive_files(
    drive: Any,
    root_folder_id: str,
    *,
    excluded_prefixes: Sequence[str],
    excluded_markers: Sequence[str],
) -> Listing:
    """In-scope Docs, Sheets and PDFs below the root. Any error gives complete=False.

    excluded_count counts each excluded folder once (its contents are never listed)
    plus each excluded file.
    """
    files: list[SourceFileRef] = []
    warnings: list[str] = []
    excluded = 0
    complete = True

    def problem(message: str) -> None:
        nonlocal complete
        complete = False
        warnings.append(message)
        log.warning(message)

    if drive is None or not root_folder_id:
        problem("Drive client or root folder id is not configured")
        return Listing(files=[], complete=False, warnings=warnings)
    try:
        root = (
            drive.files()
            .get(fileId=root_folder_id, fields="id,mimeType,trashed", supportsAllDrives=True)
            .execute(num_retries=API_RETRIES)
        )
        if root.get("mimeType") != FOLDER_MIME or root.get("trashed"):
            problem("Root id is not an accessible folder")
            return Listing(files=[], complete=False, warnings=warnings)
    except Exception as exc:
        problem(f"Root folder is inaccessible (status={error_status(exc)})")
        return Listing(files=[], complete=False, warnings=warnings)

    pending: list[tuple[str, list[str]]] = [(root_folder_id, [])]
    seen: set[str] = {root_folder_id}
    while pending:
        folder_id, path = pending.pop()
        try:
            children, page_complete = _list_children(drive, folder_id)
        except Exception as exc:
            problem(f"Could not list folder {folder_id} (status={error_status(exc)})")
            continue
        if not page_complete:
            problem(f"Drive returned an incomplete search for folder {folder_id}")
        for item in children:
            try:
                item_id, name, mime = item["id"], item["name"], item["mimeType"]
                if item.get("trashed") or item_id in seen:
                    continue
                seen.add(item_id)
                if mime == FOLDER_MIME:
                    if is_excluded_folder_name(name, excluded_prefixes):
                        excluded += 1
                    else:
                        pending.append((item_id, [*path, name]))
                elif is_excluded_title(name, excluded_markers):
                    excluded += 1
                elif mime == SHORTCUT_MIME:
                    warnings.append(f"Shortcut not followed: {name}")
                elif mime in SOURCE_BY_MIME:
                    files.append(_to_ref(item, SOURCE_BY_MIME[mime], path))
                else:
                    warnings.append(f"Unsupported file type skipped: {name}")
            except Exception as exc:
                problem(f"Bad entry in folder {folder_id} ({type(exc).__name__})")

    return Listing(files=files, complete=complete, excluded_count=excluded, warnings=warnings)


def get_file_ref(drive: Any, file_id: str) -> Result[SourceFileRef]:
    """Metadata for one Doc, Sheet or PDF (used by the parse-* commands)."""
    if drive is None:
        return fail("drive_metadata_failed", "Drive client is not configured", retryable=True)
    try:
        item = (
            drive.files()
            .get(fileId=file_id, fields=FILE_FIELDS, supportsAllDrives=True)
            .execute(num_retries=API_RETRIES)
        )
    except Exception as exc:
        return api_failure("drive_metadata_failed", exc, file_id)
    try:
        return ok(_to_ref(item, SOURCE_BY_MIME[item["mimeType"]], []))
    except (KeyError, ValueError, TypeError):
        return fail("drive_metadata_failed", "Not a Google Doc, Sheet or PDF", file_id=file_id)


def download_file_bytes(drive: Any, file_id: str) -> Result[bytes]:
    if drive is None:
        return fail("drive_download_failed", "Drive client is not configured", retryable=True)
    try:
        data = (
            drive.files()
            .get_media(fileId=file_id, supportsAllDrives=True)
            .execute(num_retries=API_RETRIES)
        )
    except Exception as exc:
        return api_failure("drive_download_failed", exc, file_id)
    return ok(data)
