import threading

import pytest

from opsbrain.config import Settings
from opsbrain.db.session import get_engine
from opsbrain.ingest import sync as sync_mod
from opsbrain.ingest.locks import sync_lock
from opsbrain.ingest.sync import request_sync
from opsbrain.models import Listing


@pytest.fixture(autouse=True)
def _empty_drive(monkeypatch, engine):
    monkeypatch.setattr(
        sync_mod, "list_drive_files", lambda *a, **k: Listing(files=[], complete=True)
    )


def test_request_sync_runs_and_calls_back():
    settings = Settings(gdrive_root_folder_id="root-id")
    done = threading.Event()
    reports = []

    def on_done(report):
        reports.append(report)
        done.set()

    result = request_sync(on_done, settings=settings)
    assert result.started is True
    assert result.reason == "started"
    assert done.wait(timeout=10)
    assert reports[0].status in ("success", "partial")


def test_request_sync_already_running():
    engine = get_engine()
    with sync_lock(engine) as acquired:
        assert acquired is True
        settings = Settings(gdrive_root_folder_id="root-id")
        result = request_sync(lambda report: None, settings=settings)
        assert result.started is False
        assert result.reason == "already_running"
