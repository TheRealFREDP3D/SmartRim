"""The tool catalog, the mod, and the shipped data must name the same tools.

Three separate surfaces used to drift: the Python adapter's ``TOOLS`` list, the
``_call("x")`` literals sprinkled through ``counselor``/``survey``/``timelapse``,
and the tool names inside ``memory/capabilities``. A name in the last two that is
not in the first fails closed with "unknown tool" in the middle of a reflex, and
a catalog entry with no transport branch silently returns "unsupported". These
tests make both mistakes fail here instead.
"""

import pathlib
import re

import pytest

from smartrim import game_client, recipes

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "smartrim"
CALL_SITE = re.compile(r'(?:_call|call_tool)\s*\(\s*"([a-z][a-z0-9_]*)"')
CATALOG = {tool["name"] for tool in game_client.TOOLS}


def _tool_names_used_in_source():
    used = {}
    for path in sorted(SRC.glob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in CALL_SITE.finditer(line):
                used.setdefault(match.group(1), f"{path.name}:{number}")
    return used


def test_every_tool_name_used_in_source_is_in_the_catalog():
    missing = {
        name: where
        for name, where in _tool_names_used_in_source().items()
        if name not in CATALOG
    }
    assert missing == {}, f"tools called in src/ but absent from TOOLS: {missing}"


def test_every_shipped_recipe_tool_is_in_the_catalog():
    missing = {}
    for recipe in recipes.load_recipes().values():
        wanted = set(recipe.tools)
        for step in recipes._iter_steps(recipe.steps):
            if step.get("call"):
                wanted.add(str(step["call"]))
        for name in sorted(wanted - CATALOG):
            missing.setdefault(name, []).append(recipe.id)
    assert missing == {}, f"recipe tools absent from TOOLS: {missing}"


@pytest.mark.parametrize("recipe", list(recipes.load_recipes().values()),
                         ids=lambda recipe: recipe.id)
def test_shipped_recipes_validate_against_the_real_catalog(recipe):
    reg = game_client.registry.CapabilityRegistry(
        tools=game_client.SmartRimClient().list_tools(),
        policy={"allow": [], "forbid": ["save_game"]},
    )
    # Validation must not depend on the operator's policy file: a dry-run tool
    # is valid here, a forbidden one is not.
    assert recipes.validate_recipe(recipe, reg) == []


def test_reflex_actions_only_name_catalog_tools():
    import yaml

    path = pathlib.Path(__file__).resolve().parents[1] / "memory" / "capabilities" / "reflex.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    missing = {}
    for action in data.get("reflex_actions") or []:
        for name in action.get("tools") or []:
            if name not in CATALOG:
                missing.setdefault(name, []).append(action.get("id"))
    assert missing == {}, f"reflex tools absent from TOOLS: {missing}"


def test_run_recipe_refuses_an_unknown_tool_before_any_call():
    """A recipe the catalog cannot run must not half-build a room first."""
    from smartrim import registry as capability_registry

    reg = capability_registry.CapabilityRegistry(
        tools=[{"name": "say", "inputSchema": {"type": "object", "properties": {}}}],
        policy={"allow": ["say"], "forbid": []},
    )
    recipe = recipes.parse_recipe(
        "id: needs-teleport\n"
        "policy: allow\n"
        "steps:\n"
        "  - call: say\n"
        "    args: {text: ok}\n"
        "  - call: teleport_pawn\n"
        "    args: {id: Human1}\n"
    )
    run = recipes.run_recipe(recipe, client=None, registry=reg, dry_run=False)
    assert run["ok"] is False
    assert run["executed"] is False
    assert run["calls"] == []
    assert "unknown tool 'teleport_pawn'" in run["detail"]


def test_validate_shipped_accepts_the_committed_recipes():
    client = game_client.SmartRimClient(token="test-token")
    reg = game_client.registry.CapabilityRegistry(
        tools=client.list_tools(), policy={"allow": [], "forbid": ["save_game"]},
    )
    assert recipes.validate_shipped(reg) == {}


class _RecordingMod:
    """Stand-in for ModClient that answers every method with a generic result."""

    def __init__(self):
        self.methods = []

    def call(self, method, params=None, timeout=None, correlation_id=None):
        self.methods.append((method, dict(params or {})))
        return {
            "ok": True,
            "result": {
                "queued": True, "paused": False, "timeSpeed": "Normal",
                "windows": [], "bills": [], "items": [], "nodes": [],
                "categories": [], "path": "C:/shots/x.png", "ok": True,
            },
            "id": 1,
        }


def test_every_catalog_tool_has_a_transport_branch():
    client = game_client.SmartRimClient(token="test-token")
    fake = _RecordingMod()
    client.mod = fake
    # The only tool that validates before it reaches the mod. Everything else
    # forwards `{}` and lets the game answer.
    minimal = {"set_speed": {"action": "unpause"}}
    unsupported = []
    for tool in game_client.TOOLS:
        fake.methods.clear()
        result = client._call_tool_raw(tool["name"], minimal.get(tool["name"], {}))
        if isinstance(result, dict) and str(result.get("error", "")).startswith(
            "unsupported SmartRim tool"
        ):
            unsupported.append(tool["name"])
        assert fake.methods, f"{tool['name']} reached no mod RPC"
    assert unsupported == [], f"catalog entries with no transport: {unsupported}"
