from opsbrain.db.session import get_engine
from opsbrain.ingest.locks import sync_lock


def test_lock_blocks_concurrent_acquire(engine):
    eng = get_engine()
    with sync_lock(eng) as first:
        assert first is True
        with sync_lock(eng) as second:
            assert second is False
    with sync_lock(eng) as third:
        assert third is True  # released after the outer `with` exited
