"""External clients used by one sync run. Google clients are not thread-safe."""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build

from opsbrain.config import Settings
from opsbrain.ingest.sources.pdf import build_ocr

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]


@dataclass
class SourceClients:
    drive: Any = None
    docs: Any = None
    sheets: Any = None
    ocr: Callable | None = None  # set in Sprint 5
    embedder: Any = None  # None = embed_texts uses the configured default model


def build_clients(settings: Settings) -> SourceClients:
    """Never raises. Missing or invalid credentials leave the Google clients as None."""
    clients = SourceClients(ocr=build_ocr(settings))
    raw = settings.google_service_account_json
    if not raw:
        log.warning("GOOGLE_SERVICE_ACCOUNT_JSON is empty")
        return clients
    try:
        credentials = service_account.Credentials.from_service_account_info(
            json.loads(raw), scopes=SCOPES
        )
        clients.drive = build("drive", "v3", credentials=credentials, cache_discovery=False)
        clients.docs = build("docs", "v1", credentials=credentials, cache_discovery=False)
        clients.sheets = build("sheets", "v4", credentials=credentials, cache_discovery=False)
    except Exception as exc:
        # Type only: the message could echo key material.
        log.warning("Google client setup failed: %s", type(exc).__name__)
        return SourceClients(ocr=build_ocr(settings))
    return clients
