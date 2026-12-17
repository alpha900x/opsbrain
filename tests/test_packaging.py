"""S8b: static checks of the packaging and handoff files (no Docker, no network)."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo_data" / "Ops_SOPs"


def _questions():
    lines = (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines if x.strip()]


def _excluded(path: Path) -> bool:
    rel = path.relative_to(DEMO)
    for part in rel.parts[:-1]:
        if part.casefold().startswith(("_archive", "manager_")):
            return True
    t = path.stem.casefold()
    return "[old]" in t or "deprecated" in t


def _indexed_titles():
    return [p.stem.casefold() for p in DEMO.rglob("*") if p.is_file() and not _excluded(p)]


def test_questions_shape_and_size():
    qs = _questions()
    assert 15 <= len(qs) <= 25
    for q in qs:
        assert isinstance(q["question"], str) and q["question"].strip()
        assert isinstance(q["answerable"], bool)
        assert set(q) <= {"question", "answerable", "expected_doc"}
    assert any(q["answerable"] for q in qs)
    assert sum(1 for q in qs if not q["answerable"]) >= 5


def test_expected_docs_are_indexed_demo_titles():
    titles = _indexed_titles()
    for q in _questions():
        if q["answerable"]:
            assert q.get("expected_doc"), q
            assert any(q["expected_doc"].casefold() in t for t in titles), q


def test_demo_data_contains_exclusion_cases():
    assert (DEMO / "_Archive").is_dir() and (DEMO / "Manager_Only").is_dir()
    excluded = [p for p in DEMO.rglob("*") if p.is_file() and _excluded(p)]
    assert len(excluded) >= 4
    assert len(_indexed_titles()) >= 5


def test_dockerfile_basics():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "tesseract-ocr" in text and "tzdata" in text
    users = re.findall(r"^USER\s+(\S+)", text, flags=re.MULTILINE)
    assert users and users[-1] not in {"root", "0"}
    assert ".env" not in re.sub(r"\.env\.example", "", " ".join(
        ln for ln in text.splitlines() if ln.startswith(("COPY", "ADD"))))
    assert "alembic upgrade head" in text and "slack-run" in text


def test_dockerignore_protects_secrets():
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in lines


def test_compose_has_app_service_without_secrets():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert re.search(r"^  app:", text, flags=re.MULTILINE)
    assert "build: ." in text and "env_file: .env" in text and "depends_on" in text
    assert "xoxb-" not in text and "gsk-" not in text and "xapp-" not in text


def test_runbook_mentions_key_steps():
    text = (ROOT / "docs" / "SETUP_AND_RUNBOOK.md").read_text(encoding="utf-8")
    for needle in ("/sync", "MIN_VECTOR_SIMILARITY", "connections:write", "socket_mode_enabled",
                   "ADMIN_SLACK_USER_IDS", "docker compose up --build -d"):
        assert needle in text, needle
