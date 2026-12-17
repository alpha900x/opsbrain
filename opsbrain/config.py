"""Application settings. All configuration is read from the environment / a git-ignored .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_COMMA_LIST_FIELDS = (
    "admin_slack_user_ids",
    "notion_exclude_page_ids",
    "excluded_folder_prefixes",
    "excluded_title_markers",
)


class Settings(BaseSettings):
    """Field names are the lower-cased env var names from ARCHITECTURE s2.

    Secrets default to empty strings: the code carries no secret values. Later sprints validate
    that the secrets they need are present when they first use them.
    """

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    # --- app ---
    app_env: str = "local"
    log_level: str = "INFO"
    web_base_url: str = "http://localhost:8000"
    session_secret: str = ""

    # --- database ---
    database_url: str = "postgresql+psycopg://opsbrain:opsbrain@localhost:5432/opsbrain"

    # --- llm (Groq, OpenAI-compatible) ---
    groq_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"

    # --- embeddings (local fastembed) ---
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384

    # --- slack bot ---
    slack_bot_token: str = ""
    slack_app_token: str = ""
    slack_triage_channel_id: str = ""
    slack_digest_channel_id: str = ""

    # --- dashboard auth ---
    slack_client_id: str = ""
    slack_client_secret: str = ""
    slack_allowed_team_id: str = ""
    admin_slack_user_ids: Annotated[list[str], NoDecode] = []

    # --- google ---
    google_service_account_json: str = ""
    gdrive_root_folder_id: str = ""

    # --- notion ---
    notion_token: str = ""
    notion_root_page_id: str = ""
    notion_exclude_page_ids: Annotated[list[str], NoDecode] = []

    # --- ocr ---
    ocr_enabled: bool = True

    # --- ingestion rules ---
    excluded_folder_prefixes: Annotated[list[str], NoDecode] = ["_Archive", "Manager_"]
    excluded_title_markers: Annotated[list[str], NoDecode] = ["[OLD]", "DEPRECATED"]
    sync_interval_minutes: int = 15
    sync_max_purge_fraction: float = 0.30
    stale_days: int = 180
    chunk_max_tokens: int = 500
    chunk_overlap_tokens: int = 50
    sheet_rows_per_chunk: int = 15
    pdf_min_chars_per_page: int = 40
    ocr_min_confidence: int = 80

    # --- retrieval / answering ---
    retrieval_k_each: int = 20
    retrieval_k_final: int = 6
    rrf_k: int = 60
    min_vector_similarity: float = 0.35
    require_llm_answerable: bool = True

    # --- triage / digest ---
    cluster_similarity: float = 0.80
    digest_day_of_week: str = "mon"
    digest_hour: int = 9
    digest_timezone: str = "America/New_York"

    @field_validator(*_COMMA_LIST_FIELDS, mode="before")
    @classmethod
    def _split_comma_list(cls, value: object) -> object:
        """Parse 'a, b,,c' into ['a', 'b', 'c']; empty string -> []. Lists pass through."""
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    """Cached settings. Raises (pydantic ValidationError) only at startup if config is invalid."""
    return Settings()
