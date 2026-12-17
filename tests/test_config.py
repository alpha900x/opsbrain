from __future__ import annotations

import pytest

from opsbrain.config import Settings


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch, tmp_path):
    """Run Settings with no .env and no inherited OpsBrain env vars."""
    monkeypatch.chdir(tmp_path)
    for name in list(__import__("os").environ):
        if name.upper() in {f.upper() for f in Settings.model_fields}:
            monkeypatch.delenv(name, raising=False)


def test_defaults_match_architecture():
    s = Settings()
    assert s.app_env == "local"
    assert s.embedding_dim == 384
    assert s.excluded_folder_prefixes == ["_Archive", "Manager_"]
    assert s.excluded_title_markers == ["[OLD]", "DEPRECATED"]
    assert s.sync_interval_minutes == 15
    assert s.sync_max_purge_fraction == pytest.approx(0.30)
    assert s.stale_days == 180
    assert (s.chunk_max_tokens, s.chunk_overlap_tokens, s.sheet_rows_per_chunk) == (500, 50, 15)
    assert (s.retrieval_k_each, s.retrieval_k_final, s.rrf_k) == (20, 6, 60)
    assert s.min_vector_similarity == pytest.approx(0.35)
    assert s.cluster_similarity == pytest.approx(0.80)
    assert s.digest_timezone == "America/New_York"
    assert s.llm_model == "openai/gpt-oss-120b"
    assert s.admin_slack_user_ids == []
    assert s.notion_exclude_page_ids == []
    assert s.ocr_enabled is True and s.require_llm_answerable is True


def test_comma_lists_are_parsed(monkeypatch):
    monkeypatch.setenv("ADMIN_SLACK_USER_IDS", "U1, U2 ,,U3")
    monkeypatch.setenv("EXCLUDED_FOLDER_PREFIXES", "_Archive,Manager_,Draft_")
    monkeypatch.setenv("EXCLUDED_TITLE_MARKERS", "[OLD],DEPRECATED")
    monkeypatch.setenv("NOTION_EXCLUDE_PAGE_IDS", "")
    s = Settings()
    assert s.admin_slack_user_ids == ["U1", "U2", "U3"]
    assert s.excluded_folder_prefixes == ["_Archive", "Manager_", "Draft_"]
    assert s.excluded_title_markers == ["[OLD]", "DEPRECATED"]
    assert s.notion_exclude_page_ids == []


def test_env_overrides_scalars(monkeypatch):
    monkeypatch.setenv("SYNC_INTERVAL_MINUTES", "5")
    monkeypatch.setenv("MIN_VECTOR_SIMILARITY", "0.5")
    monkeypatch.setenv("OCR_ENABLED", "false")
    s = Settings()
    assert s.sync_interval_minutes == 5
    assert s.min_vector_similarity == pytest.approx(0.5)
    assert s.ocr_enabled is False


def test_dotenv_file_is_read(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ADMIN_SLACK_USER_IDS=UA,UB\nLOG_LEVEL=DEBUG\n")
    s = Settings()
    assert s.admin_slack_user_ids == ["UA", "UB"]
    assert s.log_level == "DEBUG"


def test_invalid_value_raises_at_startup(monkeypatch):
    monkeypatch.setenv("SYNC_INTERVAL_MINUTES", "often")
    with pytest.raises(ValueError):
        Settings()


def test_no_secret_defaults():
    s = Settings()
    for field in (
        "groq_api_key",
        "slack_bot_token",
        "slack_app_token",
        "slack_client_secret",
        "session_secret",
        "notion_token",
        "google_service_account_json",
    ):
        assert getattr(s, field) == ""
