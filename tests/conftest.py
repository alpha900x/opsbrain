"""Shared fixtures. DB tests run against a throwaway database created on the server that
DATABASE_URL points at (needs a role allowed to CREATE DATABASE and CREATE EXTENSION vector).
They are skipped, not failed, if that server is unreachable."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from opsbrain.config import Settings, get_settings
from opsbrain.db import session as db_session


def _clear_caches() -> None:
    get_settings.cache_clear()
    db_session.get_engine.cache_clear()
    db_session._session_factory.cache_clear()


@pytest.fixture(scope="session")
def migrated_db_url() -> Iterator[str]:
    """Create a temp database, run `alembic upgrade head` on it, point the app at it."""
    base_url = make_url(Settings().database_url)  # honours .env / DATABASE_URL
    admin_engine = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    name = f"opsbrain_test_{uuid.uuid4().hex[:8]}"
    try:
        with admin_engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except OperationalError as exc:
        admin_engine.dispose()
        pytest.skip(f"Postgres not reachable for DB tests: {exc.orig}")

    test_url = base_url.set(database=name).render_as_string(hide_password=False)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_url
    _clear_caches()
    try:
        command.upgrade(Config("alembic.ini"), "head")
        yield test_url
    finally:
        _clear_caches()
        db_session.get_engine.cache_clear()
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        _clear_caches()
        with admin_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :n AND pid <> pg_backend_pid()"
                ),
                {"n": name},
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin_engine.dispose()


@pytest.fixture()
def engine(migrated_db_url: str):
    eng = db_session.get_engine()
    yield eng


@pytest.fixture(autouse=True)
def _clean_tables(request):
    """Tests that commit (session_scope) must not leak rows into later tests."""
    yield
    if "migrated_db_url" in request.fixturenames:
        with db_session.get_engine().begin() as conn:
            conn.execute(text("TRUNCATE documents, chunks, sync_runs CASCADE"))
