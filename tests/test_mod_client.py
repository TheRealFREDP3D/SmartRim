"""Mod RPC retries must never repeat non-idempotent operations."""

import pytest
import requests

from smartrim import mod_client


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {"ok": True, "result": {"mode": "counselor"}}


def test_read_rpc_retries_after_timeout(monkeypatch):
    calls = []

    def post(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        if len(calls) == 1:
            raise requests.Timeout("ambiguous read")
        return _Response()

    monkeypatch.setattr(mod_client.requests, "post", post)
    monkeypatch.setattr(mod_client.time, "sleep", lambda _: None)
    client = mod_client.ModClient(delay=0, max_retries=2, token="test-token")
    assert client.get_mode() == "counselor"
    assert len(calls) == 2


def test_write_rpc_is_not_retried_after_timeout(monkeypatch):
    calls = []

    def post(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        raise requests.Timeout("ambiguous write")

    monkeypatch.setattr(mod_client.requests, "post", post)
    client = mod_client.ModClient(delay=0, max_retries=3, token="test-token")
    with pytest.raises(mod_client.ModError):
        client.set_mode("direct_control")
    assert len(calls) == 1


def test_execute_plan_sends_correlation_id_once(monkeypatch):
    calls = []

    def post(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer test-token"}
        calls.append(json)
        return _Response()

    monkeypatch.setattr(mod_client.requests, "post", post)
    client = mod_client.ModClient(delay=0, token="test-token")
    client.execute_plan([{"tool": "build", "arguments": {"def": "Bed"}}],
                        correlation_id="plan-1")
    assert len(calls) == 1
    assert calls[0]["params"]["correlationId"] == "plan-1"
    assert calls[0]["params"]["actions"] == [{"tool": "build", "arguments": {"def": "Bed"}}]


def test_missing_token_fails_before_network(monkeypatch):
    def post(*args, **kwargs):
        raise AssertionError("network must not be called without a token")

    monkeypatch.setattr(mod_client.requests, "post", post)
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

    def post(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer late-token"}
        return _Response()

    monkeypatch.setattr(mod_client.config, "load_mod_token", load_token)
    monkeypatch.setattr(mod_client.requests, "post", post)
    client = mod_client.ModClient()
    assert client.ping() == (True, None)


def test_ping_sends_bearer_token(monkeypatch):
    def post(url, json, timeout, headers=None):
        assert headers == {"Authorization": "Bearer ping-token"}
        return _Response()

    monkeypatch.setattr(mod_client.requests, "post", post)
    client = mod_client.ModClient(token="ping-token")
    assert client.ping() == (True, None)


def test_disabled_plan_error_is_returned_to_caller(monkeypatch):
    class DisabledResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": False, "error": "Full-auto plan execution is disabled"}

    monkeypatch.setattr(mod_client.requests, "post", lambda *a, **k: DisabledResponse())
    client = mod_client.ModClient(delay=0, token="test-token")
    result = client.execute_plan([])
    assert "disabled" in result["error"]
