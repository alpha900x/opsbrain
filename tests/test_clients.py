from types import SimpleNamespace

from opsbrain.ingest.clients import build_clients


def test_missing_or_bad_credentials_give_none():
    for raw in ["", "not json", '{"type":"service_account","private_key":"dummy"}']:
        clients = build_clients(SimpleNamespace(google_service_account_json=raw, ocr_enabled=False))
        assert clients.drive is None and clients.docs is None and clients.sheets is None
