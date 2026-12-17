import pytest

from opsbrain.ingest.sources.gdrive import download_file_bytes, get_file_ref, list_drive_files
from opsbrain.models import SourceType

try:
    from tests.fakes_google import FOLDER, SHEET, FakeDrive, http_error, node
except ImportError:
    from fakes_google import FOLDER, SHEET, FakeDrive, http_error, node


def listing(drive, root="root"):
    return list_drive_files(
        drive,
        root,
        excluded_prefixes=["_Archive", "Manager_"],
        excluded_markers=["[OLD]", "DEPRECATED"],
    )


def test_excluded_subtrees_and_titles():
    drive = FakeDrive(
        [
            node("f1", "Safety", FOLDER),
            node("a", "_archive 2024", FOLDER, "f1"),
            node("a1", "Old stuff", parent="a"),
            node("m", "MANAGER_notes", FOLDER),
            node("m1", "Secret", parent="m"),
            node("d1", "Claims", parent="f1"),
            node("d2", "PTO [old]"),
            node("d3", "deprecated process"),
            node("s1", "Rates", SHEET),
            node("p1", "Form", "application/pdf"),
            node("x", "photo", "image/png"),
            node("sc", "link", "application/vnd.google-apps.shortcut"),
            node("t", "Trashed", trashed=True),
        ]
    )
    result = listing(drive)
    assert result.complete
    assert {f.source_id for f in result.files} == {"d1", "s1", "p1"}
    assert result.excluded_count == 4
    assert "a" not in drive.listed and "m" not in drive.listed
    ref = next(f for f in result.files if f.source_id == "d1")
    assert ref.folder_path == ["Safety"] and ref.source == SourceType.GDOC
    assert len(result.warnings) == 2


def test_pagination():
    result = listing(FakeDrive([node(f"d{i}", f"Doc {i}") for i in range(7)], page_size=3))
    assert result.complete and len(result.files) == 7


@pytest.mark.parametrize("status", [403, 404, 500])
def test_inaccessible_root(status):
    result = listing(FakeDrive([node("d", "D")], errors={"root": http_error(status)}))
    assert not result.complete and result.files == []


def test_mid_walk_error_marks_incomplete():
    drive = FakeDrive(
        [node("f", "Sub", FOLDER), node("d", "D")], errors={"f": http_error(500)}
    )
    result = listing(drive)
    assert not result.complete and [f.source_id for f in result.files] == ["d"]


def test_incomplete_search_bad_entry_and_unconfigured():
    assert not listing(FakeDrive([node("d", "D")], incomplete=True)).complete
    assert not listing(FakeDrive([node("d", "D", modifiedTime="nonsense")])).complete
    assert not listing(None).complete
    assert not listing(FakeDrive(), root="").complete


def test_file_ref_and_download():
    drive = FakeDrive([node("d", "D"), node("x", "X", "image/png")], content={"d": b"abc"})
    assert get_file_ref(drive, "d").value.title == "D"
    assert not get_file_ref(drive, "x").ok
    assert download_file_bytes(drive, "d").value == b"abc"
    for exc, retryable in [(http_error(429), True), (OSError(), True), (http_error(400), False)]:
        result = download_file_bytes(FakeDrive(errors={"d": exc}), "d")
        assert result.error.code == "drive_download_failed"
        assert result.error.retryable is retryable
