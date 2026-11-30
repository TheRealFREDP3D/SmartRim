"""Central dispatch validation, normalization, routing, and audit tests."""

import json
import os

import pytest

from smartrim import config, recipes, registry
from smartrim.game_client import SmartRimClient


class FakeClient:
    def __init__(self, answer=None, error=None):
        self.answer = {"ok": True} if answer is None else answer
        self.error = error
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        if self.error:
            raise self.error
        return dict(self.answer)


def _registry(*, allow=("build",), forbid=(), schema=None):
    return registry.CapabilityRegistry(
        tools=[{
            "name": "build",
            "description": "build",
            "inputSchema": schema or {
                "type": "object",
                "properties": {
                    "def": {"type": "string", "minLength": 1},
                    "x": {"type": "integer", "minimum": 0, "maximum": 250},
                    "z": {"type": "integer", "minimum": 0, "maximum": 250},
                },
                "required": ["def", "x"],
                "additionalProperties": False,
            },
        }],
        policy={"allow": list(allow), "forbid": list(forbid)},
    )


def _audit_rows():
    path = config.actions_file() or os.path.join(config.CONTROL_DIR, "actions.jsonl")
    if not os.path.exists(path):
        return []
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


def test_missing_required_argument_is_rejected_before_transport():
    client = FakeClient()
    result = _registry().dispatch("build", {"x": 1}, client=client)
    assert client.calls == []
    assert result["executed"] is False
    assert "missing required argument: def" in result["error"]


def test_range_type_and_unknown_arguments_are_validated():
    client = FakeClient()
    reg = _registry()
    assert reg.dispatch("build", {"def": "Bed", "x": -1}, client=client)["executed"] is False
    assert reg.dispatch("build", {"def": "Bed", "x": True}, client=client)["executed"] is False
    assert reg.dispatch("build", {"def": "Bed", "x": 1, "extra": 2}, client=client)["executed"] is False
    assert client.calls == []


def test_non_object_arguments_fail_closed():
    client = FakeClient()
    result = _registry().dispatch("build", [], client=client)
    assert client.calls == []
    assert result["executed"] is False
    assert "arguments must be an object" in result["error"]


@pytest.mark.parametrize("answer", [
    {"ok": False, "message": "refused"},
    {"success": False, "message": "refused"},
    {"error": "refused"},
    {"dry_run": True},
])
def test_failure_shapes_are_normalized(answer):
    client = FakeClient(answer=answer)
    result = _registry().dispatch("build", {"def": "Bed", "x": 1}, client=client)
    assert result["ok"] is False
    assert result["executed"] is False
    assert result["correlation_id"]


def test_transport_exception_is_normalized_and_audited():
    client = FakeClient(error=RuntimeError("connection lost"))
    result = _registry().dispatch(
        "build", {"def": "Bed", "x": 1}, client=client, correlation_id="corr-1"
    )
    assert result["executed"] is False
    assert "connection lost" in result["error"]
    row = _audit_rows()[-1]
    assert row["correlation_id"] == "corr-1"
    assert row["executed"] is False


def test_successful_dispatch_is_audited_with_tool_args_and_result():
    client = FakeClient(answer={"ok": True, "id": "bed-1"})
    result = _registry().dispatch(
        "build", {"def": "Bed", "x": 1}, client=client, correlation_id="corr-2"
    )
    assert result["executed"] is True
    assert result["id"] == "bed-1"
    row = _audit_rows()[-1]
    assert row["tool"] == "build"
    assert row["arguments"] == {"def": "Bed", "x": 1}
    assert row["correlation_id"] == "corr-2"
    assert row["result"]["id"] == "bed-1"


def test_human_override_is_explicit_and_audited():
    client = FakeClient()
    reg = _registry(allow=[], forbid=["build"])
    result = reg.dispatch(
        "build", {"def": "Bed", "x": 1}, client=client, actor="human", human=True
    )
    assert result["executed"] is True
    assert _audit_rows()[-1]["human_override"] is True


def test_real_client_write_routes_through_registry_without_recursion(monkeypatch):
    reg = _registry(allow=("say",))
    # The registry needs the tool in its catalog to check policy against it
    reg._add({
        "name": "say",
        "description": "say",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    })
    monkeypatch.setattr(registry, "_DEFAULT", reg)
    client = SmartRimClient("http://localhost:8788/", delay=0, token="test-token")
    raw_calls = []

    def raw(name, arguments=None):
        raw_calls.append((name, arguments))
        return {"ok": True, "result": {"queued": True}}

    monkeypatch.setattr(client, "_call_tool_raw", raw)
    with registry.action_context("reflex", correlation_id="corr-reflex"):
        result = client.call_tool("say", {"text": "test"})
    assert result["executed"] is True
    assert raw_calls == [("say", {"text": "test"})]
    assert _audit_rows()[-1]["actor"] == "reflex"
    assert _audit_rows()[-1]["correlation_id"] == "corr-reflex"


def test_real_client_read_stays_direct(monkeypatch):
    monkeypatch.setattr(registry, "_DEFAULT", None)
    client = SmartRimClient("http://localhost:8788/", delay=0, token="test-token")
    raw_calls = []

    def raw(name, arguments=None):
        raw_calls.append((name, arguments))
        return {"status": "ok"}

    monkeypatch.setattr(client, "_call_tool_raw", raw)
    assert client.call_tool("get_status") == {"status": "ok"}
    assert raw_calls == [("get_status", None)]
    assert _audit_rows() == []


def test_direct_control_refusal_is_audited(monkeypatch):
    from smartrim import counselor_llm

    monkeypatch.setenv("REFLEX_KILL", "1")
    client = FakeClient()
    result = counselor_llm.execute_direct_actions(
        [{"tool": "build", "arguments": {"def": "Bed", "x": 1, "z": 2}}],
        client=client,
        registry=_registry(allow=["build"]),
    )[0]
    assert client.calls == []
    assert result["skipped_reason"] == "kill_switch"
    row = _audit_rows()[-1]
    assert row["actor"] == "counselor-direct-control"
    assert row["tool"] == "build"
    assert row["executed"] is False


def test_human_action_is_rechecked_at_each_low_level_write(monkeypatch):
    from datetime import datetime

    client = FakeClient()

    def record_human(name, arguments):
        with open(config.HUMAN_ACTION_FILE, "w", encoding="utf-8") as f:
            json.dump({"timestamp": datetime.now().isoformat()}, f)

    original_call = client.call_tool

    def call_and_record(name, arguments=None):
        result = original_call(name, arguments)
        record_human(name, arguments)
        return result

    client.call_tool = call_and_record
    reg = _registry()
    first = reg.dispatch("build", {"def": "Bed", "x": 1}, client=client)
    second = reg.dispatch("build", {"def": "Bed", "x": 2}, client=client)
    assert first["executed"] is True
    assert second["executed"] is False
    assert second["error"] == "human_action"
    assert len(client.calls) == 1


def test_recipe_partial_success_records_each_call_and_correlation():
    class PartialClient(FakeClient):
        def call_tool(self, name, arguments=None):
            self.calls.append((name, arguments or {}))
            if name == "build":
                return {"ok": True, "id": "bed-1"}
            if name == "list_colonists":
                return {"colonists": []}
            return {"ok": False, "message": "say refused"}

    reg = registry.CapabilityRegistry(
        tools=[{"name": "build"}, {"name": "list_colonists"}, {"name": "say"}],
        policy={"allow": ["build", "say"], "forbid": []},
    )
    recipe = recipes.Recipe(
        "partial",
        [
            {"call": "build", "args": {"def": "Bed", "x": 1, "z": 2}},
            {"call": "say", "args": {"text": "done"}},
        ],
        policy="allow",
    )
    run = recipes.run_recipe(
        recipe, client=PartialClient(), registry=reg, correlation_id="recipe-corr"
    )
    assert run["executed"] is True
    assert run["partial_success"] is True
    assert run["correlation_id"] == "recipe-corr"
    assert [call["tool"] for call in run["calls"]] == ["build", "list_colonists", "say"]
    assert {call["correlation_id"] for call in run["calls"]} == {"recipe-corr"}
    rows = _audit_rows()
    assert [row["executed"] for row in rows[-2:]] == [True, False]


def test_adapter_verification_failure_still_records_partial_success():
    class VerificationClient(FakeClient):
        def call_tool(self, name, arguments=None):
            self.calls.append((name, arguments or {}))
            if name == "build":
                return {"ok": True, "id": "bed-1"}
            return {"ok": False, "message": "colonist read failed"}

    reg = registry.CapabilityRegistry(
        tools=[{"name": "build"}, {"name": "list_colonists"}],
        policy={"allow": ["build"], "forbid": []},
    )
    recipe = recipes.Recipe(
        "verify-fails",
        [{"call": "build", "args": {"def": "Bed", "x": 1, "z": 2}}],
        policy="allow",
    )
    run = recipes.run_recipe(recipe, client=VerificationClient(), registry=reg)
    assert run["executed"] is True
    assert run["partial_success"] is True
    assert [call["tool"] for call in run["calls"]] == ["build", "list_colonists"]
