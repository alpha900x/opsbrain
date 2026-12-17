from __future__ import annotations

import json
import logging

from opsbrain.cli import build_parser
from opsbrain.logging_setup import configure_logging


def test_logging_emits_one_json_line(capsys):
    configure_logging("INFO")
    configure_logging("INFO")  # idempotent: must not duplicate handlers
    logging.getLogger("opsbrain.test").info("hello", extra={"doc_id": "d1"})
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["msg"] == "hello" and payload["level"] == "INFO" and payload["doc_id"] == "d1"


def test_cli_parser_has_migrate():
    args = build_parser().parse_args(["migrate"])
    assert args.command == "migrate"
