"""Fakes for the Google Drive, Docs and Sheets clients. No network."""

import re

import httplib2
from googleapiclient.errors import HttpError

FOLDER = "application/vnd.google-apps.folder"
DOC = "application/vnd.google-apps.document"
SHEET = "application/vnd.google-apps.spreadsheet"


def http_error(status: int) -> HttpError:
    return HttpError(httplib2.Response({"status": status}), b"error")


class _Request:
    def __init__(self, action):
        self._action = action

    def execute(self, num_retries=0):
        return self._action()


def node(file_id, name, mime=DOC, parent="root", **extra):
    return {
        "id": file_id,
        "name": name,
        "mimeType": mime,
        "parent": parent,
        "modifiedTime": "2026-12-01T10:00:00.000Z",
        "webViewLink": f"https://example.test/{file_id}/edit",
        **extra,
    }


class FakeDrive:
    """nodes: dicts from node(). errors: {folder_or_file_id: exception}."""

    def __init__(self, nodes=(), *, page_size=100, errors=None, content=None, incomplete=False):
        self.nodes = {n["id"]: n for n in nodes}
        self.nodes.setdefault("root", node("root", "Ops_SOPs", FOLDER, parent=None))
        self.page_size = page_size
        self.errors = errors or {}
        self.content = content or {}
        self.incomplete = incomplete
        self.listed: list[str] = []

    def files(self):
        return self

    def _check(self, key):
        if key in self.errors:
            raise self.errors[key]

    def get(self, fileId, **_):  # noqa: N803
        def run():
            self._check(fileId)
            if fileId not in self.nodes:
                raise http_error(404)
            return self.nodes[fileId]

        return _Request(run)

    def get_media(self, fileId, **_):  # noqa: N803
        def run():
            self._check(fileId)
            return self.content[fileId]

        return _Request(run)

    def list(self, q, pageToken=None, **_):  # noqa: N803
        def run():
            parent = re.match(r"'(.+?)' in parents", q).group(1)
            self._check(parent)
            self.listed.append(parent)
            children = [n for n in self.nodes.values() if n["parent"] == parent]
            start = int(pageToken or 0)
            end = start + self.page_size
            page = {"files": children[start:end], "incompleteSearch": self.incomplete}
            if end < len(children):
                page["nextPageToken"] = str(end)
            return page

        return _Request(run)


class FakeDocs:
    def __init__(self, docs=None, error=None):
        self.docs, self.error = docs or {}, error

    def documents(self):
        return self

    def get(self, documentId, **_):  # noqa: N803
        def run():
            if self.error:
                raise self.error
            return self.docs[documentId]

        return _Request(run)


class FakeSheets:
    """tabs: list of (title, sheet_id, rows) or (title, sheet_id, rows, properties)."""

    def __init__(self, tabs=(), error=None):
        self.tabs, self.error = list(tabs), error
        self.ranges: list[str] = []

    def spreadsheets(self):
        return self

    def values(self):
        return self

    def get(self, spreadsheetId, **_):  # noqa: N803
        def run():
            if self.error:
                raise self.error
            sheets = []
            for title, sheet_id, _rows, *extra in self.tabs:
                props = {"title": title, "sheetId": sheet_id, **(extra[0] if extra else {})}
                sheets.append({"properties": props})
            return {"sheets": sheets}

        return _Request(run)

    def batchGet(self, spreadsheetId, ranges, **_):  # noqa: N802, N803
        def run():
            self.ranges = ranges
            grids = [t for t in self.tabs if (t[3] if len(t) > 3 else {}).get("sheetType") is None]
            return {"valueRanges": [{"values": t[2]} for t in grids]}

        return _Request(run)
