"""Mod RPC retries must never repeat non-idempotent operations."""

import pytest
import requests

from smartrim import mod_client


class _Response:
    def __init__(self, json_data=None, status=200):
        self._json_data = json_data or {"ok": True, "result": {"mode": "counselor"}, "id": 1}
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error")

    def json(self):
        return self._json_data


def _mock_session_post(monkeypatch, factory):
    """Mock ModClient's session.post with a callable factory."""
    def post(self, url, json=None, timeout=None, headers=None):
        return factory(url, json, timeout, headers)
    monkeypatch.setattr(mod_client.requests.Session, "post", post)


def test_read_rpc_retries_after_timeout(monkeypatch):
    calls = []

    def factory(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        if len(calls) == 1:
            raise requests.Timeout("ambiguous read")
        return _Response({"ok": True, "result": {"mode": "counselor"}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    monkeypatch.setattr(mod_client.time, "sleep", lambda _: None)
    client = mod_client.ModClient(delay=0, max_retries=2, token="test-token")
    assert client.get_mode() == "counselor"
    assert len(calls) == 2


def test_write_rpc_is_not_retried_after_timeout(monkeypatch):
    calls = []

    def factory(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        raise requests.Timeout("ambiguous write")

    _mock_session_post(monkeypatch, factory)
    client = mod_client.ModClient(delay=0, max_retries=3, token="test-token")
    with pytest.raises(mod_client.ModError):
        client.set_mode("direct_control")
    assert len(calls) == 1


def test_execute_plan_sends_correlation_id_once(monkeypatch):
    calls = []

    def factory(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        return _Response({"ok": True, "result": {"executed": []}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    client = mod_client.ModClient(delay=0, token="test-token")
    client.execute_plan([{"tool": "build", "arguments": {"def": "Bed"}}],
                        correlation_id="plan-1")
    assert len(calls) == 1
    assert calls[0]["params"]["correlationId"] == "plan-1"
    assert calls[0]["params"]["actions"] == [{"tool": "build", "arguments": {"def": "Bed"}}]


def test_missing_token_fails_before_network(monkeypatch):
    def factory(*args, **kwargs):
        raise AssertionError("network must not be called without a token")

    _mock_session_post(monkeypatch, factory)
    monkeypatch.setattr(mod_client.config, "load_mod_token", lambda: "")
    client = mod_client.ModClient(token="")
    ok, error = client.ping()
    assert ok is False
    assert "token unavailable" in error
    with pytest.raises(mod_client.ModError):
        client.get_mode()


def test_token_created_after_client_construction_is_discovered(monkeypatch):
    tokens = iter(["", "late-token"])

    def load_token():
        return next(tokens, "late-token")

    def factory(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer late-token"}
        return _Response({"ok": True, "result": {"mode": "counselor"}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    monkeypatch.setattr(mod_client.config, "load_mod_token", load_token)
    client = mod_client.ModClient()
    assert client.ping() == (True, None)


def test_ping_sends_bearer_token(monkeypatch):
    def factory(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer ping-token"}
        # ping() now calls mod.health
        return _Response({"ok": True, "result": {"version": "0.1.0"}, "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    client = mod_client.ModClient(token="ping-token")
    assert client.ping() == (True, None)


def test_disabled_plan_error_is_returned_to_caller(monkeypatch):
    def factory(url, json, timeout, headers=None):
        # Mod returns 200 with ok:false for JSON-RPC level errors
        return _Response({"ok": False, "error": "Full-auto plan execution is disabled", "id": json["id"]})

    _mock_session_post(monkeypatch, factory)
    client = mod_client.ModClient(delay=0, token="test-token")
    result = client.execute_plan([])
    assert "disabled" in result["error"]
