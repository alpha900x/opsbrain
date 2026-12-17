"""ingest/locks.py: cross-process sync lock.

`sync_lock(engine)` takes a dedicated connection from the engine and calls
`pg_try_advisory_lock(ADVISORY_LOCK_KEY)`. The lock is held server-side for the
lifetime of that connection, so it is visible to other processes and threads
(non-blocking: a second caller gets False immediately). If the process dies the
server drops the connection and the lock with it.
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import text

ADVISORY_LOCK_KEY = 7424001

logger = logging.getLogger(__name__)


@contextmanager
def sync_lock(engine) -> Iterator[bool]:
    """Context manager yielding True if the advisory lock was acquired, else False.

    Non-blocking: never waits for the lock to free up. The lock is released on exit.
    """
    conn = engine.connect()
    acquired = False
    try:
        acquired = bool(
            conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": ADVISORY_LOCK_KEY}).scalar()
        )
        conn.commit()  # end the implicit transaction; session-level lock persists
        yield acquired
    finally:
        try:
            if acquired:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": ADVISORY_LOCK_KEY})
                conn.commit()
        except Exception:  # pragma: no cover - connection already gone: server released it
            logger.warning("advisory unlock failed; connection close will release it")
        finally:
            conn.close()
