from opsbrain.ingest.filters import is_excluded_folder_name, is_excluded_title

P = ["_Archive", "Manager_"]
M = ["[OLD]", "DEPRECATED"]


def test_excluded_folders():
    for n in [
        "_Archive_Old_Policies",
        "Manager_Calibration_Notes",
        "_archive_x",
        "manager_x",
    ]:
        assert is_excluded_folder_name(n, P), n


def test_not_excluded_folders():
    for n in ["Managers", "Manager", "Ops_SOPs", "My_Archive", "Archive"]:
        assert not is_excluded_folder_name(n, P), n


def test_empty_prefixes_and_markers_ignored():
    assert not is_excluded_folder_name("Anything", [""])
    assert not is_excluded_folder_name("Anything", [])
    assert not is_excluded_title("Anything", ["", ""])


def test_title_markers():
    assert is_excluded_title("Claims SOP [OLD]", M)
    assert is_excluded_title("[old] Claims", M)
    assert is_excluded_title("Policy deprecated v2", M)
    assert is_excluded_title("DEPRECATED", M)
    assert not is_excluded_title("Claims SOP", M)
    assert not is_excluded_title("Old policies", M)
