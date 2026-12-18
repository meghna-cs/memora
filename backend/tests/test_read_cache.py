from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from backend.app.read_cache import ReadCache


def test_coalesces_and_expires_reads(monkeypatch):
    now = 0
    cache = ReadCache(clock=lambda: now)
    started, joined, finish = Event(), Event(), Event()
    calls = []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout)

    monkeypatch.setattr("backend.app.read_cache.Future", ObservedFuture)

    def fetch():
        calls.append(1)
        started.set()
        assert finish.wait(5)
        return {"total": 1}

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(cache.get, "records", 15, fetch)
        assert started.wait(5)
        b = pool.submit(cache.get, "records", 15, fetch)
        assert joined.wait(5)
        finish.set()
        assert a.result() == b.result() == {"total": 1}
    assert len(calls) == 1
    now = 15
    assert cache.get("records", 15, fetch) == {"total": 1}
    assert len(calls) == 2


def test_invalidation_prevents_stale_read_from_repopulating():
    cache = ReadCache()
    started, finish = Event(), Event()

    def fetch():
        started.set()
        assert finish.wait(5)
        return "old"

    with ThreadPoolExecutor() as pool:
        old = pool.submit(cache.get, "source", 15, fetch)
        assert started.wait(5)
        cache.invalidate(lambda key: key == "source")
        assert cache.get("source", 15, lambda: "new") == "new"
        finish.set()
        assert old.result() == "old"
    assert cache.get("source", 15, lambda: "unexpected") == "new"
