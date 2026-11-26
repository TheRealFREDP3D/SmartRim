"""The one McpClient is shared across the poll loop and its background worker.

Id assignment and throttling were unsynchronized, so two concurrent in-flight
requests could carry the same JSON-RPC id, and the throttle read a stale
``_last_call`` and let both calls through at once. The CPython GIL hides the
interleaving, so the guarantee is asserted behaviourally instead: a caller that
arrives while another is inside the critical section waits for that caller's
throttle window rather than overlapping it, and ids stay unique under load.
"""

import threading
import time

from smartrim.mcp_client import McpClient


class _RecordingServer:
    """Stands in for requests.post: records when each call reached the wire."""

    def __init__(self):
        self.stamps = []
        self.ids = []
        self.lock = threading.Lock()

    def post(self, url, json=None, timeout=None):
        with self.lock:
            self.ids.append(json["id"])
            self.stamps.append(time.monotonic())
        return _Response(json)


class _Response:
    def __init__(self, payload=None):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return {"result": {"content": [{"text": "{}"}]}}


def test_a_second_caller_waits_for_the_throttle_window(monkeypatch):
    """Without the lock, the second caller reads a stale _last_call while the
    first is still sleeping inside throttle, so both fire at once."""
    server = _RecordingServer()
    monkeypatch.setattr("smartrim.mcp_client.requests.post", server.post)
    client = McpClient("http://localhost:8787/", delay=0.3)
    client.call_tool("get_status")     # warm: the next caller must throttle

    errors = []

    def call():
        try:
            client.call_tool("get_status")
        except Exception as e:  # pragma: no cover - surfaced by the test
            errors.append(e)

    first = threading.Thread(target=call)
    second = threading.Thread(target=call)
    first.start()
    second.start()                     # both arrive inside the open window
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive() and not second.is_alive()
    assert not errors, errors
    assert server.ids == [1, 2, 3]
    # The second request went out a full throttle window after the first: it
    # waited for the caller ahead of it instead of riding along with it.
    window = server.stamps[2] - server.stamps[1]
    assert window >= 0.25, (
        f"throttle window was shared, not respected: {window:.3f}s")


class _Response2:
    pass


def test_concurrent_calls_get_distinct_ids(monkeypatch):
    server = _RecordingServer()
    monkeypatch.setattr("smartrim.mcp_client.requests.post", server.post)
    client = McpClient("http://localhost:8787/", delay=0)

    errors = []

    def hammer(name):
        try:
            for _ in range(20):
                client.call_tool(name)
        except Exception as e:  # pragma: no cover - surfaced by the test
            errors.append(e)

    threads = [threading.Thread(target=hammer, args=(f"get_tool_{i}",))
               for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert all(not thread.is_alive() for thread in threads)
    assert not errors, errors
    assert len(server.ids) == 120
    assert len(set(server.ids)) == 120, (
        f"duplicate JSON-RPC ids across threads: {sorted(server.ids)}")
    assert client.id_counter == 120
