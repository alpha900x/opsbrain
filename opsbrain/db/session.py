"""Engine + session helpers. DB failures surface as StorageError."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from opsbrain.config import get_settings


class StorageError(Exception):
    """Raised by repo/DB functions; the next layer that crosses a boundary catches it."""


@lru_cache
def get_engine() -> Engine:
    """Process-wide engine built from Settings.database_url."""
    return create_engine(get_settings().database_url, pool_pre_ping=True, future=True)


@lru_cache
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Commit on clean exit, roll back on error. SQLAlchemy errors are wrapped in StorageError.

    Non-database exceptions raised inside the block roll back and propagate unchanged.
    """
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise StorageError(str(exc)) from exc
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
