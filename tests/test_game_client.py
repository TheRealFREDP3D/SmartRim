"""SmartRim mod RPC adapter and fail-closed tool surface."""

import pytest

from smartrim import game_client, registry


def _client(monkeypatch, responses):
    """Create a SmartRimClient with a mocked ModClient that returns responses.

    The mock returns proper JSON-RPC responses with matching IDs.
    """
    client = game_client.SmartRimClient(token="test-token")
    calls = []

    def call(method, params=None, timeout=None, correlation_id=None):
        calls.append((method, params or {}))
        result = responses.get(method)
        if result is None:
            return {"ok": False, "error": f"no mock for {method}"}
        return {"ok": True, "result": result, "id": 1}

    monkeypatch.setattr(client.mod, "call", call)
    return client, calls


def test_status_combines_summary_and_time(monkeypatch):
    client, calls = _client(monkeypatch, {
        "state.summary": {
            "colonists": {"total": 3}, "difficulty": "Adventure story",
            "storyteller": "Cassandra Classic", "biome": "TemperateForest",
            "wealthTotal": 1234.5,
        },
        "time.now": {"tick": 120001, "date": "2nd of Aprimay, 5500",
                      "paused": False, "timeSpeed": "Normal"},
        "state.pawns": {"pawns": []},
        "state.alerts": {"activeAlerts": [], "activeLetters": [],
                         "recentLetters": [], "recentMessages": []},
    })
    status = client.call_tool("get_status")
    assert status["colonistCount"] == 0  # no pawns in mock
    assert status["daysPassed"] == 2
    assert status["biome"] == "TemperateForest"
    assert status["wealthTotal"] == 1234.5
    assert status["bundled"]["list_colonists"]["colonists"] == []
    assert calls[0] == ("state.summary", {})
    assert calls[1] == ("time.now", {})


def test_colonist_fractions_are_converted_to_percentages(monkeypatch):
    client, _calls = _client(monkeypatch, {
        "state.pawns": {"pawns": [{
            "id": "Human1", "name": "Ana", "health": 0.75, "mood": 0.42,
            "job": "Doctor", "skills": {"Medicine": {"level": 8}},
        }]},
    })
    colonists = client.call_tool("list_colonists")["colonists"]
    assert colonists[0]["health"] == 75
    assert colonists[0]["mood"] == 42
    assert colonists[0]["id"] == "Human1"


def test_say_routes_through_registry_to_mod_ui(monkeypatch):
    client, calls = _client(monkeypatch, {
        "ui.show_message": {"queued": True},
    })
    reg = registry.CapabilityRegistry(
        tools=client.list_tools(), policy={"allow": ["say"], "forbid": []}
    )
    monkeypatch.setattr(registry, "_DEFAULT", reg)
    result = client.call_tool("say", {"text": "Food is low"})
    assert result["executed"] is True
    assert calls == [("ui.show_message", {"message": "Food is low", "type": "info"})]


def test_set_speed_rejects_unknown_actions_before_rpc(monkeypatch):
    client, calls = _client(monkeypatch, {})
    result = client.call_tool("set_speed", {"action": "fast"})
    assert result["error"]
    assert calls == []


def test_unsupported_write_fails_closed_without_rpc(monkeypatch):
    client, calls = _client(monkeypatch, {})
    monkeypatch.setattr(registry, "_DEFAULT", None)
    # Not in the supported catalog: it must be refused before any transport.
    result = client.call_tool("teleport_pawn", {"id": "Human1"})
    assert result["executed"] is False
    assert result["error"] == "unknown tool"
    assert calls == []


def test_mod_error_is_normalized():
    client = game_client.SmartRimClient(token="test-token")

    def fail(method, params=None, timeout=None, correlation_id=None):
        return {"ok": False, "error": {"message": "No map loaded"}}

    client.mod.call = fail
    with pytest.raises(game_client.SmartRimError, match="No map loaded"):
        client.call_tool("get_status")


def test_read_tools_map_to_native_rpcs(monkeypatch):
    client, calls = _client(monkeypatch, {
        "time.now": {"season": "Summer"},
        "state.resources": {"resources": [{"defName": "Steel", "count": 20}]},
        "state.research": {"current": None},
        "state.alerts": {"activeAlerts": []},
        "state.map": {"biome": "TemperateForest"},
        "state.zones": {"zones": [{"id": 1}]},
        "state.things": {"things": [{"id": "Steel1"}]},
        "state.architect": {"designators": []},
        "state.power": {"grids": [], "current": 0},
    })
    cases = [
        ("get_conditions", {}, "time.now", {}),
        ("get_resources", {}, "state.resources", {}),
        ("get_research", {}, "state.research", {}),
        ("get_alerts", {}, "state.alerts", {}),
        ("get_map", {}, "state.map", {}),
        ("list_zones", {}, "state.zones", {}),
        ("list_things", {"category": "item"}, "state.things", {"category": "item"}),
        ("list_architect", {"category": "Structure"}, "state.architect", {"category": "Structure"}),
        ("list_power_grids", {}, "state.power", {}),
        ("list_wildlife", {}, "state.things", {"category": "pawn", "limit": 200}),
    ]
    for tool, arguments, method, params in cases:
        client.call_tool(tool, arguments)
        assert calls[-1] == (method, params)


def test_world_combines_map_and_factions(monkeypatch):
    client, calls = _client(monkeypatch, {
        "state.map": {"name": "Test Colony"},
        "state.factions": {"factions": [{"defName": "Tribal"}]},
    })
    world = client.call_tool("get_world")
    assert world["name"] == "Test Colony"
    assert world["factions"] == [{"defName": "Tribal"}]
    assert calls == [("state.map", {}), ("state.factions", {})]


def test_get_pawn_accepts_stable_id_and_reports_missing(monkeypatch):
    client, _calls = _client(monkeypatch, {
        "state.pawns": {"pawns": [{"id": "Human1", "name": "Ana", "health": 0.5}]},
    })
    assert client.call_tool("get_pawn", {"id": "Human1"})["health"] == 50
    assert "not found" in client.call_tool("get_pawn", {"name": "Missing"})["error"]


def test_get_quest_matches_id_and_reports_missing(monkeypatch):
    client, _calls = _client(monkeypatch, {
        "state.quests": {"quests": [{"id": 7, "name": "Supply"}]},
    })
    assert client.call_tool("get_quest", {"id": 7})["name"] == "Supply"
    assert "not found" in client.call_tool("get_quest", {"id": 8})["error"]


def test_set_speed_success_routes_through_registry(monkeypatch):
    client, calls = _client(monkeypatch, {
        "time.set_speed": {"paused": True, "timeSpeed": "Paused", "requestedAction": "pause"},
    })
    reg = registry.CapabilityRegistry(
        tools=client.list_tools(), policy={"allow": ["set_speed"], "forbid": []}
    )
    monkeypatch.setattr(registry, "_DEFAULT", reg)
    result = client.call_tool("set_speed", {"action": "pause"})
    assert result["executed"] is True
    assert result["paused"] is True
    assert result["timeSpeed"] == "Paused"
    assert calls == [("time.set_speed", {"action": "pause"})]


def test_percent_conversion_leaves_non_numeric_values_unchanged():
    assert game_client.SmartRimClient._percent("unknown") == "unknown"


def test_unknown_read_tool_fails_closed(monkeypatch):
    client, calls = _client(monkeypatch, {})
    monkeypatch.setattr(registry, "_DEFAULT", None)
    result = client.call_tool("get_unsupported")
    assert result["error"] == "unsupported SmartRim tool: get_unsupported"
    assert calls == []
