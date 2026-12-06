"""The SmartRim mod client is shared by poll-loop and background workers."""

import threading
import time

import requests

from smartrim.mod_client import ModClient


class _RecordingServer:
    def __init__(self):
        self.stamps = []
        self.ids = []
        self.lock = threading.Lock()


class _Response:
    def __init__(self, json_data=None, status=200):
        self._json_data = json_data or {"ok": True, "result": {}, "id": 1}
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error")

    def json(self):
        return self._json_data


def _mock_session_post(monkeypatch, post_fn):
    def post(self, url, json=None, timeout=None, headers=None):
        return post_fn(url, json, timeout, headers)
    monkeypatch.setattr("smartrim.mod_client.requests.Session.post", post)


def test_a_second_caller_waits_for_the_throttle_window(monkeypatch):
    server = _RecordingServer()
    next_id = {"value": 0}

    def factory(url, json, timeout, headers=None):
        next_id["value"] += 1
        server.ids.append(json["id"])
        server.stamps.append(time.monotonic())
        return _Response({"ok": True, "result": {}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    client = ModClient("http://localhost:8788/", delay=0.3, token="test-token")
    client.call("state.summary")

    errors = []

    def call():
        try:
            client.call("state.summary")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    first = threading.Thread(target=call)
    second = threading.Thread(target=call)
    first.start()
    second.start()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not first.is_alive() and not second.is_alive()
    assert not errors, errors
    # All three calls (initial + two threads) must complete with distinct IDs.
    # The exact order depends on thread scheduling; we only require the set.
    assert set(server.ids) == {1, 2, 3}
    # The throttle window (delay=0.3) means the second and third calls must be
    # spaced by at least ~0.25s. Check the time between the last two stamps.
    assert server.stamps[2] - server.stamps[1] >= 0.25


def test_concurrent_calls_get_distinct_ids(monkeypatch):
    server = _RecordingServer()

    def factory(url, json, timeout, headers=None):
        server.ids.append(json["id"])
        server.stamps.append(time.monotonic())
        return _Response({"ok": True, "result": {}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    client = ModClient("http://localhost:8788/", delay=0, token="test-token")
    errors = []

    def hammer():
        try:
            for _ in range(20):
                client.call("state.summary")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=hammer) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert all(not thread.is_alive() for thread in threads)
    assert not errors, errors
    assert len(server.ids) == 120
    assert len(set(server.ids)) == 120
    assert client.id_counter == 120
