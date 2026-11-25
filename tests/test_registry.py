"""Tests for the capability registry (smartrim/registry.py)."""

import os

from smartrim import registry
from smartrim.registry import (
    POLICY_ALLOW,
    POLICY_DRY,
    POLICY_FORBID,
    POLICY_READ,
    CapabilityRegistry,
    is_read_name,
    load_policy,
)

TOOLS = [
    {"name": "get_status", "description": "Overall game status. Every loaded map.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_colonists", "description": "List colonists."},
    {"name": "room_graph", "description": "Verify room connectivity."},
    {"name": "build", "description": "Place a building or floor.",
     "inputSchema": {"type": "object"}},
    {"name": "set_speed", "description": "Pause or unpause the game."},
    {"name": "add_surgery", "description": "Queue a surgery."},
    {"name": "save_game", "description": "Save the current game."},
]


class FakeClient:
    def __init__(self, tools=None, answer=None):
        self.tools = TOOLS if tools is None else tools
        self.answer = answer or {"ok": True}
        self.calls = []
        self.list_calls = 0

    def list_tools(self):
        self.list_calls += 1
        return list(self.tools)

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        return dict(self.answer)


def _registry(**policy):
    return CapabilityRegistry(tools=TOOLS, policy=policy)


class TestClassification:
    def test_read_naming_convention(self):
        for name in ("get_status", "list_colonists", "read_letter", "inspect_thing",
                     "search_x", "find_world_tiles", "help", "room_graph",
                     "learning_helper", "entity_codex", "screenshot"):
            assert is_read_name(name), name
        for name in ("build", "set_speed", "draft", "order_pawn", "wait_for_event"):
            assert not is_read_name(name), name

    def test_policy_resolution(self):
        reg = _registry(allow=["set_speed"], forbid=["save_game"])
        assert reg.policy_for("get_status") == POLICY_READ
        assert reg.policy_for("set_speed") == POLICY_ALLOW
        assert reg.policy_for("save_game") == POLICY_FORBID
        assert reg.policy_for("build") == POLICY_DRY
        assert reg.policy_for("add_surgery") == POLICY_DRY

    def test_forbid_wins_over_allow(self):
        reg = _registry(allow=["save_game"], forbid=["save_game"])
        assert reg.policy_for("save_game") == POLICY_FORBID

    def test_forbid_wins_over_the_read_convention(self):
        """capability_policy.yaml promises forbid wins "whatever else says
        otherwise" — a read-prefixed name used to be classified read."""
        reg = _registry(forbid=["get_status"])
        assert reg.policy_for("get_status") == POLICY_FORBID

    def test_cache_carries_no_policy_unless_asked(self):
        """A cache registry built without the overlay cannot see forbid/allow."""
        cache = str(_tmp_catalog())
        reg = CapabilityRegistry(tools=TOOLS,
                                 policy={"allow": ["set_speed"], "forbid": ["save_game"]},
                                 cache_path=cache)
        reg.save_cache()
        bare = CapabilityRegistry.load_cache(cache_path=cache)
        assert bare is not None
        assert bare.policy_for("set_speed") == POLICY_DRY
        assert bare.policy_for("save_game") == POLICY_DRY
        aware = CapabilityRegistry.load_cache(
            policy={"allow": ["set_speed"], "forbid": ["save_game"]}, cache_path=cache)
        assert aware.policy_for("set_speed") == POLICY_ALLOW
        assert aware.policy_for("save_game") == POLICY_FORBID


def _tmp_catalog():
    import tempfile

    path = tempfile.mkdtemp()
    return os.path.join(path, "catalog.json")


class TestDispatch:
    def _client(self):
        return FakeClient()

    def test_read_calls_through(self):
        client = self._client()
        reg = _registry(allow=["set_speed"])
        assert reg.dispatch("get_status", client=client) == {"ok": True}
        assert client.calls == [("get_status", {})]

    def test_allow_calls_through(self):
        client = self._client()
        reg = _registry(allow=["set_speed"])
        reg.dispatch("set_speed", {"action": "pause"}, client=client)
        assert client.calls == [("set_speed", {"action": "pause"})]

    def test_dry_run_makes_no_call(self):
        client = self._client()
        reg = _registry()
        result = reg.dispatch("build", {"defName": "Bed"}, actor="planner", client=client)
        assert result["dry_run"] is True
        assert result["actor"] == "planner"
        assert result["arguments"] == {"defName": "Bed"}
        assert client.calls == []

    def test_forbid_makes_no_call(self):
        client = self._client()
        reg = _registry(forbid=["save_game"])
        result = reg.dispatch("save_game", client=client)
        assert result["error"] == "forbidden"
        assert client.calls == []

    def test_unknown_tool_refused(self):
        reg = _registry()
        assert reg.dispatch("does_not_exist")["error"] == "unknown tool"


class TestCatalog:
    def test_load_from_client_and_cache_round_trip(self, tmp_path):
        cache = tmp_path / "catalog.json"
        client = FakeClient()
        reg = CapabilityRegistry(policy={"allow": ["set_speed"]}, cache_path=str(cache))
        assert reg.load(client) == len(TOOLS)
        assert cache.exists()
        assert client.list_calls == 1

        cached = CapabilityRegistry.load_cache(policy={"allow": ["set_speed"]},
                                               cache_path=str(cache))
        assert cached is not None
        assert cached.names() == sorted(t["name"] for t in TOOLS)
        assert cached.policy_for("set_speed") == POLICY_ALLOW

    def test_load_cache_missing_returns_none(self, tmp_path):
        assert CapabilityRegistry.load_cache(cache_path=str(tmp_path / "nope.json")) is None

    def test_cache_is_valid_json(self, tmp_path):
        cache = tmp_path / "catalog.json"
        CapabilityRegistry(cache_path=str(cache)).load(FakeClient())
        import json

        payload = json.loads(cache.read_text(encoding="utf-8"))
        assert payload["version"] == 1
        assert len(payload["tools"]) == len(TOOLS)

    def test_summaries_are_one_line(self):
        reg = _registry()
        spec = reg.get("get_status")
        assert spec.summary == "Overall game status"
        summary = reg.catalog_summary()
        assert summary[0]["name"] == "add_surgery"  # sorted by name
        assert all({"name", "summary", "policy"} <= set(row) for row in summary)


class TestPolicyFile:
    def test_load_policy_reads_yaml(self, tmp_path):
        path = tmp_path / "policy.yaml"
        path.write_text("allow:\n  - say\nforbid:\n  - save_game\n", encoding="utf-8")
        assert load_policy(str(path)) == {"allow": ["say"], "forbid": ["save_game"]}

    def test_scalar_allow_is_one_tool_not_three(self, tmp_path):
        """`allow: say` used to iterate into ["s", "a", "y"]."""
        path = tmp_path / "policy.yaml"
        path.write_text("allow: say\n", encoding="utf-8")
        assert load_policy(str(path)) == {"allow": ["say"], "forbid": []}

    def test_malformed_yaml_yields_safe_defaults(self, tmp_path):
        """YAMLError is not a ValueError; it used to escape every caller."""
        path = tmp_path / "policy.yaml"
        path.write_text("allow: [\n  - unclosed\n:::", encoding="utf-8")
        assert load_policy(str(path)) == {"allow": [], "forbid": []}

    def test_load_policy_missing_file_defaults(self, tmp_path):
        assert load_policy(str(tmp_path / "missing.yaml")) == {"allow": [], "forbid": []}

    def test_shipped_policy_parses(self):
        policy = load_policy()  # the committed memory/capability_policy.yaml
        assert "say" in policy["allow"]
        assert "save_game" in policy["forbid"]


class TestGlobalReadOnly:
    def test_heuristic_without_registry(self):
        registry._set_default(None)
        assert registry.is_read_only("list_things")
        assert not registry.is_read_only("build")

    def test_registry_knowledge_wins(self):
        reg = _registry()
        registry._set_default(reg)
        try:
            assert registry.is_read_only("get_status")
            assert not registry.is_read_only("build")
        finally:
            registry._set_default(None)
