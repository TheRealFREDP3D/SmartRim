"""Direct-control actions must use the registry and every autonomous safety gate."""

import json
from datetime import datetime, timedelta

import pytest

from smartrim import config, counselor_llm, registry


class FakeClient:
    def __init__(self, result=None, on_call=None):
        self.calls = []
        self.result = result if result is not None else {"ok": True}
        self.on_call = on_call

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        if self.on_call:
            self.on_call(name, arguments or {})
        return dict(self.result)


def _registry(*, allow=(), forbid=(), tools=("say", "save_game", "build", "list_colonists")):
    return registry.CapabilityRegistry(
        tools=[{"name": name, "inputSchema": {"type": "object"}} for name in tools],
        policy={"allow": list(allow), "forbid": list(forbid)},
    )


def _say(text="hello"):
    return {"tool": "say", "arguments": {"text": text}, "rationale": "test"}


@pytest.fixture()
def live_gates(monkeypatch):
    monkeypatch.setenv("REFLEX_KILL", "0")
    monkeypatch.setenv("REFLEX_DRY_RUN", "0")
    monkeypatch.setenv("REFLEX_PAUSE", "0")
    monkeypatch.delenv("OBSERVE_ONLY", raising=False)


def test_observe_only_blocks_direct_control(live_gates):
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"]), observe_only=True
    )[0]
    assert client.calls == []
    assert result["success"] is False
    assert result["skipped_reason"] == "observe_only"


def test_kill_switch_blocks_direct_control(live_gates, monkeypatch):
    monkeypatch.setenv("REFLEX_KILL", "1")
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "kill_switch"


def test_global_dry_run_blocks_direct_control(live_gates, monkeypatch):
    monkeypatch.setenv("REFLEX_DRY_RUN", "1")
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert client.calls == []
    assert result["result"]["dry_run"] is True
    assert result["skipped_reason"] == "dry_run"


def test_policy_dry_run_blocks_direct_control(live_gates):
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=[])
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "dry_run"


def test_forbidden_save_game_never_reaches_transport(live_gates):
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [{"tool": "save_game", "arguments": {"name": "llm-save"}}],
        client=client,
        registry=_registry(allow=["save_game"], forbid=["save_game"]),
    )[0]
    assert client.calls == []
    assert result["success"] is False
    assert result["result"]["policy"] == "forbid"


def test_pause_blocks_direct_control(live_gates, monkeypatch):
    monkeypatch.setenv("REFLEX_PAUSE", "1")
    with open(config.REFLEX_PAUSE_FILE, "w", encoding="utf-8") as f:
        json.dump({"day": "day-1"}, f)
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"]), current_day="day-1"
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "paused"


def test_malformed_pause_fails_closed(live_gates, monkeypatch):
    monkeypatch.setenv("REFLEX_PAUSE", "1")
    with open(config.REFLEX_PAUSE_FILE, "w", encoding="utf-8") as f:
        f.write("not json")
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"]), current_day="day-2"
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "paused"


def test_recent_human_action_blocks_direct_control(live_gates):
    with open(config.HUMAN_ACTION_FILE, "w", encoding="utf-8") as f:
        json.dump({"timestamp": datetime.now().isoformat()}, f)
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "human_action"


def test_human_action_is_rechecked_between_actions(live_gates):
    client = FakeClient()

    def record_human(name, arguments):
        if name == "say":
            with open(config.HUMAN_ACTION_FILE, "w", encoding="utf-8") as f:
                json.dump({"timestamp": datetime.now().isoformat()}, f)

    client.on_call = record_human
    results = counselor_llm.execute_direct_actions(
        [_say("first"), _say("second")],
        client=client,
        registry=_registry(allow=["say"]),
    )
    assert len(client.calls) == 1
    assert results[0]["success"] is True
    assert results[1]["skipped_reason"] == "human_action"


def test_all_gates_clear_uses_injected_client(live_gates):
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert client.calls == [("say", {"text": "hello"})]
    assert result["success"] is True


def test_ok_false_is_not_success(live_gates):
    client = FakeClient(result={"ok": False, "message": "refused"})
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert result["success"] is False


def test_missing_registry_fails_closed(live_gates, monkeypatch):
    monkeypatch.setattr(registry, "_DEFAULT", None)
    client = FakeClient()
    result = counselor_llm.execute_direct_actions([_say()], client=client)[0]
    assert client.calls == []
    assert result["skipped_reason"] == "registry_unavailable"


def test_boolean_like_kill_value_fails_closed(live_gates, monkeypatch):
    monkeypatch.setenv("REFLEX_KILL", "true")
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "kill_switch"


def test_build_verification_uses_the_same_gated_client(live_gates, monkeypatch):
    def build_result(name, arguments):
        if name == "build":
            return {"ok": True, "footprint": {"minX": 1, "maxX": 1, "minZ": 2, "maxZ": 2}}
        if name == "list_colonists":
            return {"colonists": []}
        return {"ok": True}

    client = FakeClient(on_call=build_result)
    # Any fallback to counselor's hidden singleton is a test failure.
    monkeypatch.setattr(
        counselor_llm.c._client,
        "call_tool",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("hidden client used")),
    )
    result = counselor_llm.execute_direct_actions(
        [{"tool": "build", "arguments": {"def": "Bed", "x": 1, "z": 2}}],
        client=client,
        registry=_registry(allow=["build"]),
    )[0]
    assert result["success"] is True
    assert [name for name, _ in client.calls] == ["build", "list_colonists"]


def test_expired_human_action_allows_direct_control(live_gates):
    with open(config.HUMAN_ACTION_FILE, "w", encoding="utf-8") as f:
        json.dump({"timestamp": (datetime.now() - timedelta(seconds=120)).isoformat()}, f)
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [_say()], client=client, registry=_registry(allow=["say"])
    )[0]
    assert result["success"] is True


def test_prepare_direct_control_honors_active_observe_only(monkeypatch):
    config.write_active_run("run-obs", arm="off", observe_only=True)
    client = FakeClient()
    reg = _registry(allow=["say"])
    monkeypatch.setattr(counselor_llm.c, "conditions", lambda: {"date": "day-1"})
    runtime = counselor_llm.prepare_direct_control(client=client, registry=reg)
    assert runtime["client"] is client
    assert runtime["registry"] is reg
    assert runtime["observe_only"] is True
    assert runtime["current_day"] == "day-1"
