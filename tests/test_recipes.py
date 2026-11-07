"""Tests for the declarative recipe engine (smartrim/recipes.py)."""

import os

import pytest

from smartrim import config, recipes
from smartrim.registry import CapabilityRegistry


class FakeClient:
    """In-memory stand-in for McpClient.call_tool."""

    def __init__(self, handler=None):
        self.handler = handler or (lambda name, args: {"ok": True})
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return self.handler(name, arguments or {})


def _catalog_registry():
    """Minimal catalog covering the tools the shipped recipes use."""
    def schema(*names):
        return {"type": "object", "properties": {name: {} for name in names}}

    thing_categories = sorted(recipes.THING_CATEGORIES)
    tools = [
        {"name": "list_things", "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": thing_categories},
                "defName": {"type": "string"},
                "limit": {"type": "integer"},
                "summary": {"type": "boolean"},
            },
        }},
        {"name": "list_colonists", "inputSchema": schema()},
        {"name": "list_zones", "inputSchema": schema()},
        {"name": "list_bills", "inputSchema": schema("id")},
        {"name": "build", "inputSchema": schema(
            "def", "x", "z", "minX", "minZ", "maxX", "maxZ", "fill", "stuff", "rot")},
        {"name": "designate", "inputSchema": schema(
            "designator", "minX", "minZ", "maxX", "maxZ")},
        {"name": "add_bill", "inputSchema": {
            "type": "object",
            "properties": {
                "id": {}, "recipe": {},
                "repeatMode": {"type": "string", "enum": ["forever", "repeatCount", "targetCount"]},
                "count": {},
            },
            "required": ["id", "recipe"],
        }},
        {"name": "order_pawn", "inputSchema": schema("id", "x", "z")},
        {"name": "inspect_thing", "inputSchema": schema("x", "z", "id")},
        {"name": "do_thing_action", "inputSchema": schema("id", "label")},
        # The survey capability's read tools.
        {"name": "get_area", "inputSchema": schema(
            "minX", "minZ", "maxX", "maxZ", "render", "layer", "scale")},
        {"name": "get_map", "inputSchema": schema()},
        {"name": "room_graph", "inputSchema": schema("stats")},
        {"name": "list_power_grids", "inputSchema": schema()},
        {"name": "get_resource_readout", "inputSchema": schema()},
    ]
    return CapabilityRegistry(tools=tools, policy={"allow": ["build", "designate", "add_bill"]})


def _recipe(tmp_path, body):
    path = tmp_path / "r.yaml"
    path.write_text("version: 1\n" + body, encoding="utf-8")
    return recipes.load_recipe_file(str(path))


def _expr(text, scope=None, client=None):
    ctx = recipes._Context(client or FakeClient(), "test", None, False)
    return recipes._eval(recipes._parse(text), scope or {}, ctx)


class TestExpressions:
    def test_arithmetic_and_precedence(self):
        assert _expr("1 + 2 * 3") == 7
        assert _expr("(1 + 2) * 3") == 9
        assert _expr("10 / 4") == 2.5

    def test_comparisons_and_boolean_logic(self):
        assert _expr("3 > 2 and not 1 == 2") is True
        assert _expr("1 > 2 or 3 >= 3") is True
        assert _expr("null == null") is True

    def test_string_regex_operator(self):
        assert _expr('"Stove_Fueled" ~ "(?i)stove|campfire"') is True
        assert _expr('"Table" ~ "(?i)stove|campfire"') is False

    def test_attr_and_index(self):
        scope = {"cell": {"x": 4, "z": 9}}
        assert _expr("cell.x + cell.z", scope) == 13

    def test_builtins(self):
        assert _expr("count([1, 2, 3])") == 3
        assert _expr("first([7, 8])") == 7
        assert _expr("none([]) and any([1])") is True

    def test_unknown_name_is_an_error(self):
        with pytest.raises(recipes.RecipeError):
            _expr("does_not_exist")

    def test_unknown_function_is_an_error(self):
        with pytest.raises(recipes.RecipeError):
            _expr("frobnicate(1)")

    def test_call_reads_only(self):
        client = FakeClient(lambda name, args: {"things": []})
        assert _expr("call(list_things, category='bed')", client=client) == {"things": []}
        with pytest.raises(recipes.RecipeError):
            _expr("call(build, def='Bed')", client=client)

    def test_source_filters(self):
        client = FakeClient(lambda name, args: {"things": [
            {"def": "Bed", "id": 1}, {"def": "Wall", "id": 2}, {"def": "Stove", "id": 3},
        ]})
        assert _expr('count(things(category="building", def~"(?i)bed"))', client=client) == 1
        assert _expr('count(things(category="building", def~"(?i)stove"))', client=client) == 1

    def test_string_literals_keep_their_backslashes(self):
        """Regex escapes must survive: \\b is a word boundary, not a backspace."""
        assert _expr(r"'(?i)\bbed'") == r"(?i)\bbed"
        assert _expr(r"'bed' ~ '(?i)\bbed'") is True
        assert _expr(r"'bedroll' ~ '(?i)\bbed'") is True
        assert _expr(r"'table' ~ '(?i)\bbed'") is False

    def test_things_summary_groups_and_sum(self):
        client = FakeClient(lambda name, args: {"groups": [
            {"def": "Bed", "label": "bed", "count": 7},
            {"def": "Wall", "label": "wall", "count": 480},
        ]})
        assert _expr('sum(things_summary(category="building", label~"(?i)bed"), key="count")',
                     client=client) == 7
        assert _expr('count(things_summary(category="building"))', client=client) == 2
        assert client.calls[0][1] == {"summary": True, "category": "building"}

    def test_center_falls_back_to_zones_when_colonists_have_no_cell(self):
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"name": "Ana"}]}   # no x/z, as RimMolt does
            if name == "list_zones":
                return {"zones": [{"kind": "stockpile", "x": 100, "z": 140},
                                  {"kind": "growing", "x": 120, "z": 160}]}
            raise AssertionError(name)

        ctx = recipes._Context(FakeClient(handler), "test", None, True)
        assert recipes._source_center(ctx) == {"x": 110, "z": 150}

    def test_center_falls_back_to_beds_then_none(self):
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"name": "Ana"}]}
            if name == "list_zones":
                return {"zones": []}
            if name == "list_things":
                return {"things": [{"def": "Bed", "x": 10, "z": 20}]}
            raise AssertionError(name)

        ctx = recipes._Context(FakeClient(handler), "test", None, True)
        assert recipes._source_center(ctx) == {"x": 10, "z": 20}

        empty = FakeClient(lambda name, args: {"colonists": [], "zones": [], "things": []})
        assert recipes._source_center(recipes._Context(empty, "test", None, True)) is None


class TestInterpolation:
    def test_whole_value_keeps_type(self):
        ctx = recipes._Context(FakeClient(), "test", None, False)
        assert recipes._interpolate("${c.x}", {"c": {"x": 4}}, ctx) == 4

    def test_embedded_value_stringifies(self):
        ctx = recipes._Context(FakeClient(), "test", None, False)
        assert recipes._interpolate("at ${c.x},${c.x + 1}", {"c": {"x": 4}}, ctx) == "at 4,5"


class TestStepExecution:
    def test_set_if_and_fail(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: demo-fail
policy: allow
steps:
  - set: n = 2 + 2
  - if: n == 4
    then:
      - fail: "n was ${n}"
""")
        run = recipes.run_recipe(recipe, client=FakeClient(), dry_run=False)
        assert run["ok"] is False
        assert run["detail"] == "n was 4"

    def test_for_each_limit(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: demo-loop
policy: allow
steps:
  - for_each: "cells"
    as: cell
    limit: 2
    do:
      - call: designate
        args: {designator: X, minX: "${cell.x}", minZ: "${cell.z}"}
""")
        # 'cells' is a variable, not a source: supply it through a guard-free
        # run by naming it with a source instead.
        recipe.steps[0]["for_each"] = "free_cells(radius=1)"

        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}]}
            if name == "list_things":
                return {"things": []}
            return {"ok": True}

        run = recipes.run_recipe(recipe, client=FakeClient(handler), dry_run=False)
        assert run["executed"] is True
        writes = [c for c in run["calls"] if c["tool"] == "designate"]
        assert len(writes) == 2

    def test_for_each_continue_on_error(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: demo-retry
policy: allow
steps:
  - for_each: free_cells(radius=1)
    as: cell
    limit: 3
    on_error: continue
    do:
      - call: build
        args: {def: Bed, x: "${cell.x}", z: "${cell.z}", verify: false}
        on_error: continue
""")

        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 5, "z": 5}]}
            if name == "list_things":
                return {"things": []}
            if name == "build":
                return {"error": "blocked"}
            return {"ok": True}

        run = recipes.run_recipe(recipe, client=FakeClient(handler), dry_run=False)
        assert run["executed"] is False
        assert "build failed" in run["detail"]
        assert len([c for c in run["calls"] if c["tool"] == "build"]) == 3


class TestPolicy:
    def test_new_recipe_defaults_to_dry_run(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: demo-new
steps:
  - call: designate
    args: {designator: X}
""")
        assert recipe.policy == recipes.RECIPE_POLICY_DRY

    def test_dry_run_records_intent_without_calling(self, tmp_path):
        client = FakeClient()
        recipe = _recipe(tmp_path, """
id: demo-dry
policy: dry-run
steps:
  - call: designate
    args: {designator: Designator_Mine}
""")
        run = recipes.run_recipe(recipe, client=client, dry_run=False)
        assert run["dry_run"] is True
        assert run["executed"] is False
        assert run["intents"][0]["tool"] == "designate"
        assert client.calls == []

    def test_allow_policy_executes(self, tmp_path):
        client = FakeClient(lambda name, args: {"ok": True})
        recipe = _recipe(tmp_path, """
id: demo-allow
policy: allow
steps:
  - call: designate
    args: {designator: Designator_Mine}
""")
        run = recipes.run_recipe(recipe, client=client, dry_run=False)
        assert run["ok"] is True
        assert run["executed"] is True
        assert client.calls == [("designate", {"designator": "Designator_Mine"})]

    def test_guard_failure_reports_message(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: demo-guard
policy: allow
guard_failure: no walls here
guards:
  - count(things(category="wall")) > 0
steps:
  - call: build
    args: {def: Wall, x: 1, z: 1}
""")
        client = FakeClient(lambda name, args: {"things": []})
        run = recipes.run_recipe(recipe, client=client, dry_run=False)
        assert run["ok"] is False
        assert run["detail"] == "no walls here"
        assert client.calls == [("list_things", {"category": "wall", "limit": 200})]


class TestLoadingAndValidation:
    def test_missing_id_rejected(self, tmp_path):
        path = tmp_path / "bad.yaml"
        path.write_text("steps: []\n", encoding="utf-8")
        with pytest.raises(recipes.RecipeError):
            recipes.load_recipe_file(str(path))

    def test_empty_steps_rejected(self, tmp_path):
        path = tmp_path / "bad.yaml"
        path.write_text("id: x\nsteps: []\n", encoding="utf-8")
        with pytest.raises(recipes.RecipeError):
            recipes.load_recipe_file(str(path))

    def test_bad_policy_rejected(self, tmp_path):
        path = tmp_path / "bad.yaml"
        path.write_text("id: x\npolicy: live\nsteps:\n  - fail: no\n", encoding="utf-8")
        with pytest.raises(recipes.RecipeError):
            recipes.load_recipe_file(str(path))

    def test_load_directory(self):
        loaded = recipes.load_recipes()
        assert set(loaded) == {"ensure-beds", "ensure-walls", "ensure-stockpile",
                               "ensure-cooking-bill", "survey-map"}

    def test_shipped_recipes_validate_against_catalog(self):
        registry = _catalog_registry()
        assert config.RECIPES_DIR.endswith(os.path.join("capabilities", "recipes"))
        for recipe in recipes.load_recipes().values():
            assert recipes.validate_recipe(recipe, registry) == [], recipe.id

    def test_validation_catches_unknown_tool(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: bad-tool
policy: dry-run
steps:
  - call: not_a_tool
    args: {}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert any("unknown tool" in e for e in errors)

    def test_validation_catches_unknown_argument(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: bad-arg
policy: dry-run
steps:
  - call: add_bill
    args: {id: s1, recipe: CookMealSimple, nonsense: 1}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert any("no argument 'nonsense'" in e for e in errors)

    def test_validation_catches_missing_required_argument(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: missing-arg
policy: dry-run
steps:
  - call: add_bill
    args: {id: s1}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert any("requires argument 'recipe'" in e for e in errors)

    def test_validation_catches_bad_expression(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: bad-expr
policy: dry-run
guards:
  - count(things( > 0
steps:
  - call: designate
    args: {designator: X}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert errors

    def test_validation_catches_out_of_enum_source_argument(self, tmp_path):
        """``category="bed"`` is not a list_things category; the server ignores it."""
        recipe = _recipe(tmp_path, """
id: bad-category
policy: dry-run
guards:
  - count(things(category="bed")) == 0
steps:
  - call: designate
    args: {designator: X}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert any("category='bed'" in e and "not one of" in e for e in errors)

    def test_validation_catches_out_of_enum_tool_argument(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: bad-enum
policy: dry-run
steps:
  - call: add_bill
    args: {id: s1, recipe: CookMealSimple, repeatMode: sometimes}
""")
        errors = recipes.validate_recipe(recipe, _catalog_registry())
        assert any("repeatMode must be one of" in e for e in errors)

    def test_validation_accepts_interpolated_enum_values(self, tmp_path):
        recipe = _recipe(tmp_path, """
id: enum-var
policy: dry-run
steps:
  - call: add_bill
    args: {id: s1, recipe: CookMealSimple, repeatMode: "${mode}"}
""")
        assert not any("repeatMode" in e for e in
                       recipes.validate_recipe(recipe, _catalog_registry()))


class TestShippedRecipes:
    def test_ensure_stockpile_dry_run_makes_no_writes(self):
        client = FakeClient(lambda name, args: {
            "zones": [], "colonists": [{"x": 10, "z": 10}],
        })
        run = recipes.run_recipe_id("ensure-stockpile", client=client, dry_run=True)
        assert run["ok"] is True
        assert run["executed"] is False
        assert [i["tool"] for i in run["intents"]] == ["designate"]
        assert run["intents"][0]["arguments"] == {
            "designator": "Designator_ZoneAddStockpile_Resources",
            "minX": 2, "minZ": 2, "maxX": 18, "maxZ": 18,
        }

    def test_ensure_stockpile_skips_when_zone_exists(self):
        client = FakeClient(lambda name, args: {
            "zones": [{"id": 1, "kind": "stockpile"}], "colonists": [{"x": 10, "z": 10}],
        })
        run = recipes.run_recipe_id("ensure-stockpile", client=client, dry_run=False)
        assert run["ok"] is False
        assert run["detail"] == "stockpile zone already present"
        assert run["calls"] == []

    def test_ensure_beds_dry_run_plans_a_build_per_deficit(self):
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}, {"x": 12, "z": 10}]}
            if name == "list_things" and args.get("summary"):
                return {"groups": [{"def": "Bed", "label": "bed", "count": 1}]}
            if name == "list_things":
                return {"things": [{"def": "Bed", "x": 10, "z": 10},
                                   {"def": "Wall", "x": 11, "z": 10}]}
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is True
        # Two unassigned colonists, one bed: exactly one bed is planned, and it
        # is not placed on the occupied cell.
        assert [i["tool"] for i in run["intents"]] == ["build"]
        assert run["intents"][0]["arguments"]["def"] == "Bed"
        placed = run["intents"][0]["arguments"]
        assert (placed["x"], placed["z"]) not in {(10, 10), (11, 10)}

    def test_ensure_beds_counts_existing_beds_from_the_summary(self):
        """A live colony has thousands of buildings; beds must be counted, not listed."""
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}]}
            if name == "list_things" and args.get("summary"):
                return {"groups": [{"def": "Bed", "label": "bed", "count": 3}]}
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is False
        assert run["intents"] == []
        assert run["detail"] == "3 beds for 1 unassigned colonists (assign manually)"

    def test_unknown_recipe_is_a_clean_failure(self):
        run = recipes.run_recipe_id("no-such-recipe", client=FakeClient())
        assert run["ok"] is False
        assert "unknown recipe" in run["detail"]
