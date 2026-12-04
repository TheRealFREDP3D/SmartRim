"""Observe-only mode must not advise, unpause, or execute counselor actions."""

from types import SimpleNamespace

from smartrim import config, monitor


class FakeClient:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return {"ok": True}

    def push_advice(self, message, source="counselor", tick=None, advice_id=None):
        self.calls.append(
            ("push_advice", {"message": message, "source": source, "advice_id": advice_id})
        )
        if self.error:
            raise self.error
        return {"pushed": True}


def test_observe_only_say_has_zero_transport_calls(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    client = FakeClient()
    result = monitor._say_visible(client, "must not display")
    assert client.calls == []
    assert result["shown"] is False


def test_adviser_say_uses_advice_window_and_never_changes_speed(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    client = FakeClient()
    result = monitor._say_visible(client, "advice")
    # Advice goes to the Counselor window only - never the "say" channel and
    # never a speed/pause RPC that could override the player.
    assert [name for name, _ in client.calls] == ["push_advice"]
    assert client.calls[0][1]["message"] == "advice"
    assert client.calls[0][1]["source"] == "monitor"
    assert result["shown"] is True
    assert result["channel"] == "advice_window"


def test_failed_say_is_suppressed_and_never_restores_stale_pause(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    client = FakeClient(error=RuntimeError("say failed"))
    result = monitor._say_visible(client, "advice")
    # A failed push is best-effort: it must not raise, and it must not fall
    # back to any other transport (no set_speed / pause / say).
    assert [name for name, _ in client.calls] == ["push_advice"]
    assert result["shown"] is False


def test_counselor_turns_are_disabled_in_observe_only(monkeypatch):
    monkeypatch.setattr(monitor, "COUNSELOR_MODE", "direct_control")
    assert monitor._counselor_enabled(True) is False
    assert monitor._counselor_enabled(False) is True


def test_observe_only_counselor_result_is_suppressed(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    monkeypatch.setattr(monitor, "COUNSELOR_MODE", "direct_control")
    calls = []
    response = SimpleNamespace(
        reasoning="do something",
        warnings=[],
        recommendations=[{"tool": "say", "arguments": {"text": "x"}}],
    )
    future = SimpleNamespace(result=lambda: response)
    monkeypatch.setattr(
        monitor._counselor_llm,
        "execute_direct_actions",
        lambda *a, **k: calls.append("execute"),
    )
    monkeypatch.setattr(monitor, "_say_visible", lambda *a, **k: calls.append("say"))
    from smartrim import advice_log

    monkeypatch.setattr(advice_log, "log_advice", lambda *a, **k: calls.append("log"))
    monitor._apply_counselor_llm(FakeClient(), future, "day-1", {"daysPassed": 1})
    assert calls == []


def test_direct_control_receives_monitor_client_and_registry(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    monkeypatch.setattr(monitor, "COUNSELOR_MODE", "direct_control")
    client = FakeClient()
    reg = object()
    captured = {}

    def execute(actions, **kwargs):
        captured.update(kwargs)
        return []

    response = SimpleNamespace(
        reasoning="act",
        warnings=[],
        recommendations=[{"tool": "say", "arguments": {"text": "x"}}],
    )
    future = SimpleNamespace(result=lambda: response)
    monkeypatch.setattr(monitor.capability_registry, "get_default", lambda: reg)
    monkeypatch.setattr(monitor._counselor_llm, "execute_direct_actions", execute)
    monkeypatch.setattr(monitor, "_say_visible", lambda *a, **k: {"shown": True})
    from smartrim import advice_log

    monkeypatch.setattr(advice_log, "log_advice", lambda *a, **k: "advice-id")
    monitor._apply_counselor_llm(client, future, "day-1", {"daysPassed": 1})
    assert captured["client"] is client
    assert captured["registry"] is reg
    assert captured["observe_only"] is False
    assert captured["current_day"] == "day-1"


def test_active_record_round_trips_restart_safety_fields():
    config.write_active_run(
        "run-001-obs",
        arm="off",
        observe_only=True,
        reflex_kill="1",
        reflex_dry_run="1",
    )
    active = config.read_active_run()
    assert active["observe_only"] is True
    assert active["arm"] == "off"
    assert active["reflex_kill"] == "1"
    assert active["reflex_dry_run"] == "1"
