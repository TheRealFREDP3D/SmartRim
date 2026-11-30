"""Tests for the declarative recipe engine (smartrim/recipes.py)."""

import os

import pytest

from smartrim import capability_store, config, recipes
from smartrim.registry import CapabilityRegistry


class FakeClient:
    """In-memory stand-in for SmartRimClient.call_tool."""

    def __init__(self, handler=None):
        self.handler = handler or (lambda name, args: {"ok": True})
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return self.handler(name, arguments or {})


class TestRegistryGateOnTheRecipePath:
    """A recipe's own ``policy: allow`` must not override the tool policy.

    Writes used to go straight to client.call_tool, so a recipe calling a
    forbid-listed tool executed it, and validate_recipe only ever checked the
    optional ``tools:`` declaration — not the tool a step actually calls.
    """

    def _live_recipe(self, tmp_path, tool):
        return _recipe(tmp_path, f"""
id: demo-escape
description: call {tool}
policy: allow
tools: [list_colonists]
steps:
  - call: {tool}
""")

    def test_forbidden_tool_is_never_called(self, tmp_path):
        client = FakeClient()
        registry = CapabilityRegistry(
            tools=[{"name": "save_game", "inputSchema": {}},
                   {"name": "list_colonists", "inputSchema": {}}],
            policy={"forbid": ["save_game"]})
        recipe = self._live_recipe(tmp_path, "save_game")
        run = recipes.run_recipe(recipe, client=client, dry_run=False,
                                 registry=registry)
        assert run["executed"] is False
        assert client.calls == []           # nothing reached the game
        assert "forbidden" in run["detail"]

    def test_validation_rejects_the_called_tool_not_just_the_declaration(
            self, tmp_path):
        registry = CapabilityRegistry(
            tools=[{"name": "save_game", "inputSchema": {}},
                   {"name": "list_colonists", "inputSchema": {}}],
            policy={"forbid": ["save_game"]})
        # Declares a harmless tool, calls a forbidden one.
        recipe = self._live_recipe(tmp_path, "save_game")
        assert recipes.validate_recipe(recipe, registry) == [
            "demo-escape:steps[0]: tool 'save_game' is forbidden by policy"]

    def test_a_dry_run_policy_tool_held_by_a_live_recipe(self, tmp_path):
        client = FakeClient()
        registry = CapabilityRegistry(
            tools=[{"name": "designate", "inputSchema": {
                "type": "object", "properties": {"designator": {}}}}],
            policy={})
        recipe = _recipe(tmp_path, """
id: demo-held
policy: allow
tools: [designate]
steps:
  - call: designate
    args: {designator: Designator_Mine}
""")
        run = recipes.run_recipe(recipe, client=client, dry_run=False,
                                 registry=registry)
        assert client.calls == []            # the gate held it
        assert run["executed"] is False      # an intent is not an execution
        assert run["intents"][0]["tool"] == "designate"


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
        {"name": "get_research", "inputSchema": schema("list", "project", "tab")},
        {"name": "get_resource_readout", "inputSchema": schema()},
        # The freezer capability needs the Architect list (is the cooler
        # researched yet?) and the three zone-setting writes.
        {"name": "list_architect", "inputSchema": schema("category", "mapIndex")},
        {"name": "rename_zone", "inputSchema": {
            "type": "object",
            "properties": {"id": {}, "name": {}},
            "required": ["id"],
        }},
        {"name": "assign_building", "inputSchema": {
            "type": "object",
            "properties": {"id": {}, "action": {}, "pawn": {}},
            "required": ["id"],
        }},
        {"name": "set_stockpile_filter", "inputSchema": {
            "type": "object",
            "properties": {"id": {}, "disallowAll": {}, "allow": {}, "disallow": {}},
            "required": ["id"],
        }},
        {"name": "set_stockpile_priority", "inputSchema": {
            "type": "object",
            "properties": {"id": {}, "priority": {}},
            "required": ["id"],
        }},
    ]
    return CapabilityRegistry(tools=tools, policy={"allow": ["build", "designate", "add_bill"]})


def _recipe(tmp_path, body):
    path = tmp_path / "r.yaml"
    path.write_text("version: 1\n" + body, encoding="utf-8")
    return recipes.load_recipe_file(str(path))


def _expr(text, scope=None, client=None):
    ctx = recipes._Context(client or FakeClient(), "test", None, False)
    return recipes._eval(recipes._parse(text), scope or {}, ctx)


def _fog_payload(cx, cz, seen_radius, span=10):
    """A ``get_area(render="ascii", layer="terrain")`` payload with fog.

    Inside ``seen_radius`` of ``(cx, cz)`` the ground is open ('.'); beyond it
    the game reports fog ('?'). Rows run north-first from ``cz + span``.
    """
    rows = []
    for r in range(2 * span + 1):
        z = cz + span - r
        rows.append("".join(
            "." if abs(x - cx) <= seen_radius and abs(z - cz) <= seen_radius else "?"
            for x in range(cx - span, cx + span + 1)))
    return {"bounds": {"minX": cx - span, "minZ": cz - span,
                       "maxX": cx + span, "maxZ": cz + span},
            "grid": rows, "scale": 1,
            "legend": {".": "open ground", "?": "fogged / unknown"}}


class TestExpressions:
    def test_free_rect_skips_a_cell_that_holds_a_blueprint(self):
        """The bedroom was placed over the stockpile room's wall blueprints:
        a planned cell is not empty ground, and the game answers "Space already
        occupied" for anything built on it."""
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 11, "z": 10}]}
            if name == "list_zones":
                return {"zones": []}
            if name == "list_things" and args.get("category") == "construction":
                # A whole room already planned there: its wall ring.
                cells = []
                for ix in range(7):
                    cells.append({"def": "Wall", "x": 14 + ix, "z": 12})
                    cells.append({"def": "Wall", "x": 14 + ix, "z": 18})
                for iz in range(1, 7):
                    cells.append({"def": "Wall", "x": 14, "z": 12 + iz})
                    cells.append({"def": "Wall", "x": 20, "z": 12 + iz})
                return {"things": cells}
            if name == "list_things":
                return {"things": []}
            if name == "get_area":
                return _fog_payload(11, 10, 10, span=12)
            raise AssertionError(name)

        ctx = recipes._Context(FakeClient(handler), "test", None, False)
        spot = recipes._eval(
            recipes._parse("free_rect(width=7, height=7, radius=6, min_distance=1)"),
            {}, ctx)
        assert spot is not None
        blocked = {(14 + ix, 12 + iz) for ix in range(7) for iz in range(7)}
        assert not any((spot["x"] + ix, spot["z"] + iz) in blocked
                       for ix in range(7) for iz in range(7))

    def test_free_cells_never_offers_fog(self):
        """A blueprint in fog is rejected by the game ("Cannot place in
        undiscovered areas"), which read as a silent no-op in the ledger."""
        client = FakeClient(lambda name, args: {
            "colonists": [{"x": 11, "z": 10}],
            "things": [],
            **_fog_payload(11, 10, 2, span=6),
        } if name in ("list_colonists", "list_things", "get_area")
            else AssertionError(name))
        ctx = recipes._Context(client, "test", None, False)
        cells = recipes._eval(recipes._parse("free_cells(radius=6)"), {}, ctx)
        assert cells
        for cell in cells:
            assert abs(cell["x"] - 11) <= 2
            assert abs(cell["z"] - 10) <= 2

    def test_free_rect_never_lands_in_fog(self):
        client = FakeClient(lambda name, args: {
            "colonists": [{"x": 11, "z": 10}],
            "things": [{"def": "Wall", "x": 20, "z": 20}],
            "zones": [],
            **_fog_payload(11, 10, 6, span=8),
        } if name in ("list_colonists", "list_things", "list_zones", "get_area")
            else AssertionError(name))
        ctx = recipes._Context(client, "test", None, False)
        spot = recipes._eval(
            recipes._parse("free_rect(width=9, height=7, radius=10, min_distance=1)"),
            {}, ctx)
        assert spot is not None
        assert abs(spot["x"] + 4 - 11) <= 6
        assert abs(spot["z"] + 3 - 10) <= 6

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
                return {"colonists": [{"name": "Ana"}]}   # no x/z, as SmartRim does
            if name == "list_things":
                return {"things": []}        # no pawn cells either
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


_DAY_ZERO = {
    "list_colonists": {"colonists": [{"id": "AnaCT", "name": "Ana"},
                                     {"id": "BoCT", "name": "Bo"}]},
    "list_zones": {"zones": []},
    "list_things": {"things": []},
    "get_pawn": {"x": 214, "z": 198},
    "get_map": {"size": [350, 300]},
}

class TestCenterOnAnEmptyMap:
    """The day-0 case that broke the 2026-11-08 autonomy run.

    A fresh colony has no zones and no beds, and ``list_colonists`` carries no
    coordinates, so the old chain returned None and every placement recipe
    (ensure-beds, ensure-walls, ensure-stockpile) failed with "cannot locate the
    colony centre" and expired on the retry cap.
    """

    def _client(self, overrides=None):
        data = dict(_DAY_ZERO)
        if overrides:
            data.update(overrides)
        return FakeClient(lambda name, args: data.get(name, {}))

    def _center(self, overrides=None):
        return recipes._source_center(
            recipes._Context(self._client(overrides), "test", None, True))

    def test_get_pawn_supplies_the_position_when_colonists_have_none(self):
        """list_colonists has no x/z; get_pawn does, so the pawns anchor it."""
        assert self._center() == {"x": 214, "z": 198}

    def test_the_map_centre_is_the_last_resort(self):
        """No positioned pawn at all: the map size still gives an anchor."""
        assert self._center({"get_pawn": {"hint": "cannot inspect right now"}}) \
            == {"x": 175, "z": 150}

    def test_sizex_sizez_shape_also_works(self):
        assert self._center({"get_pawn": {}, "get_map": {"sizeX": 200, "sizeZ": 120}}) \
            == {"x": 100, "z": 60}

    def test_pawn_cells_are_preferred_over_the_map_centre(self):
        assert self._center({"list_things": {"things": [
            {"id": "p1", "x": 40, "z": 60}, {"id": "p2", "x": 60, "z": 80}]}}) \
            == {"x": 50, "z": 70}

    def test_only_player_pawns_are_asked_for(self):
        """A raider's position is not the colony centre."""
        seen = []

        def handler(name, args):
            seen.append((name, dict(args)))
            return _DAY_ZERO.get(name, {})

        recipes._source_center(recipes._Context(FakeClient(handler), "test", None, True))
        pawn_calls = [a for n, a in seen
                      if n == "list_things" and a.get("category") == "pawn"]
        assert pawn_calls and all(a.get("faction") == "player" for a in pawn_calls)

    def test_nothing_anywhere_still_returns_none(self):
        """No pawn position, no zones, no beds, no readable map: no anchor."""
        assert self._center({"get_pawn": {"hint": "no"},
                             "get_map": {"size": None}}) is None


class TestDayZeroRecipesGetPastTheCentreGuard:
    """The recipes that failed on 2026-11-08, run against a day-0 colony.

    ensure-walls and ensure-stockpile both died at the same line then:
    "cannot locate the colony centre (no colonists, zones or beds)". They must
    now get past that guard and reach their real step, whatever it then decides.
    """

    def _handler(self, name, args):
        if name == "list_colonists":
            return {"colonists": [{"id": "a", "name": "Ana"}]}
        if name == "list_zones":
            return {"zones": []}
        if name == "list_things":
            if args.get("summary"):
                return {"groups": []}
            return {"things": []}
        if name == "get_map":
            return {"size": [350, 300]}
        if name in ("designate", "build"):
            return {"ok": True}
        return {}

    def _run(self, recipe_id):
        return recipes.run_recipe_id(recipe_id,
                                     client=FakeClient(self._handler),
                                     dry_run=False)

    def test_ensure_stockpile_reaches_the_designation(self):
        run = self._run("ensure-stockpile")
        assert "cannot locate the colony centre" not in str(run.get("detail")), \
            run
        # It either designated, or explained why it could not; either is past
        # the guard that stopped it before.
        assert run["detail"]

    def test_ensure_walls_reaches_its_guard(self):
        """ensure-walls' first guard is "there are already walls"; on a
        wall-free map it must proceed to the centre step and fail there only."""
        run = self._run("ensure-walls")
        assert "cannot locate the colony centre" not in str(run.get("detail")), \
            run

    def test_ensure_beds_reports_its_own_reason_not_the_centre(self):
        run = self._run("ensure-beds")
        assert "cannot locate the colony centre" not in str(run.get("detail")), \
            run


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
  - count(things(category="building", label~"(?i)^(wall|sandbag|barrier)")) > 0
steps:
  - call: build
    args: {def: Wall, x: 1, z: 1}
""")
        client = FakeClient(lambda name, args: {"things": []})
        run = recipes.run_recipe(recipe, client=client, dry_run=False)
        assert run["ok"] is False
        assert run["detail"] == "no walls here"
        assert client.calls == [
            ("list_things", {"category": "building", "limit": 200})]

    def test_out_of_enum_category_fails_loudly(self, tmp_path):
        """An illegal category is dropped by the server, not by us:
        "count the walls" would silently become "count the whole map"."""
        recipe = _recipe(tmp_path, """
id: demo-bad-category
policy: allow
guards:
  - count(things(category="wall")) > 0
steps:
  - call: build
    args: {def: Wall, x: 1, z: 1}
""")
        client = FakeClient(lambda name, args: {"things": []})
        run = recipes.run_recipe(recipe, client=client, dry_run=False)
        assert run["ok"] is False
        assert "no category 'wall'" in run["detail"]
        assert client.calls == []  # never sent a query with a bogus filter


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

    def test_list_shaped_needs_is_a_recipe_error(self, tmp_path):
        """capability_store only catches RecipeError; a ValueError escaped
        both list_proposals and propose and crashed `cli capability list`."""
        path = tmp_path / "bad.yaml"
        path.write_text("id: x\nneeds: [a, b]\nsteps:\n  - fail: no\n",
                        encoding="utf-8")
        with pytest.raises(recipes.RecipeError):
            recipes.load_recipe_file(str(path))

    def test_one_bad_file_does_not_take_down_the_others(self, tmp_path):
        (tmp_path / "a-good.yaml").write_text(
            "id: good\nsteps:\n  - fail: no\n", encoding="utf-8")
        (tmp_path / "b-bad.yaml").write_text("steps: []\n", encoding="utf-8")
        loaded = recipes.load_recipes(str(tmp_path))
        assert set(loaded) == {"good"}

    def test_needs_round_trips_through_promotion(self, tmp_path):
        """Promotion used to drop the needs gate, silently ungating the
        recipe the engine would otherwise have deferred."""
        path = tmp_path / "needs.yaml"
        path.write_text(
            "id: needs-fresh\npolicy: dry-run\nneeds:\n  survey: fresh\n"
            "steps:\n  - fail: no\n", encoding="utf-8")
        recipe = recipes.load_recipe_file(str(path))
        assert recipe.needs == {"survey": "fresh"}
        payload = capability_store._recipe_payload(recipe, "dry-run")
        promoted = recipes.parse_recipe(payload)
        assert promoted.needs == {"survey": "fresh"}

    def test_load_directory(self):
        loaded = recipes.load_recipes()
        assert set(loaded) == {"ensure-beds", "ensure-walls", "ensure-stockpile",
                               "ensure-cooking-bill", "ensure-freezer",
                               "ensure-power", "survey-map"}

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
        tools = [i["tool"] for i in run["intents"]]
        assert tools == ["build"] * 6 + ["designate"]
        zone = run["intents"][-1]["arguments"]
        assert zone == {
            "designator": "Designator_ZoneAddStockpile_Resources",
            "minX": 4, "minZ": 4, "maxX": 10, "maxZ": 8,
        }
        # Storage is a ROOM: walls and a door go up before the zone, and the
        # zone is strictly inside the wall ring.
        assert {i["arguments"]["def"] for i in run["intents"][:-1]} == {"Wall", "Door"}

    def test_ensure_stockpile_skips_when_zone_exists(self):
        client = FakeClient(lambda name, args: {
            "zones": [{"id": 1, "kind": "stockpile"}], "colonists": [{"x": 10, "z": 10}],
        })
        run = recipes.run_recipe_id("ensure-stockpile", client=client, dry_run=False)
        assert run["ok"] is False
        assert run["detail"] == "stockpile zone already present"
        assert run["executed"] is False
        assert run["calls"]
        assert all(call["kind"] == "read" for call in run["calls"])

    def test_ensure_beds_dry_run_builds_a_room_per_missing_bed(self):
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}, {"x": 12, "z": 10}]}
            if name == "list_things" and args.get("defName") == "Bed":
                # One bed, unowned: the deficit is unassigned colonists (2) minus
                # free beds (1).
                return {"things": [{"def": "Bed", "id": "Bed1", "x": 10, "z": 10}]}
            if name == "list_things" and args.get("summary"):
                return {"groups": [{"def": "Bed", "label": "bed", "count": 1}]}
            if name == "list_things":
                return {"things": [{"def": "Bed", "x": 10, "z": 10},
                                   {"def": "Wall", "x": 11, "z": 10}]}
            if name == "assign_building":
                return {"id": "Bed1", "assigned": [], "candidates": [
                    {"id": "C1", "name": "One"}, {"id": "C2", "name": "Two"}]}
            if name == "list_unmanaged_items":
                # The drop-pod cargo: forbidden food the colony must be allowed.
                return {"items": [{"id": "MealSurvivalPack1", "forbidden": True,
                                   "def": "MealSurvivalPack"}]}
            if name == "get_area":
                # Fog is '?': only a 15x15 patch around the colony centre is
                # explored, so a planned room may never land outside it.
                return _fog_payload(11, 10, 9, span=12)
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is True
        # Two unassigned colonists, one free bed: one ROOM is planned, and the
        # existing bed is handed out rather than duplicated.
        tools = [i["tool"] for i in run["intents"]]
        # Five wall builds (a split south wall, the north wall, both flanks),
        # a door, and one bed inside.
        assert tools.count("build") == 7
        assert {a["arguments"]["def"] for a in run["intents"]
                if a["tool"] == "build"} == {"Wall", "Door", "Bed"}
        assert run["intents"][0]["arguments"] == {
            "id": "MealSurvivalPack1", "label": "Allow"}
        assign = [a["arguments"] for a in run["intents"]
                  if a["tool"] == "assign_building"]
        assert assign == [{"id": "Bed1", "action": "assign", "pawn": "C1"}]

    def test_a_bed_with_no_owner_is_a_free_bed(self):
        """Ownership, not existence, is what a colonist can claim."""
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}]}
            if name == "list_things" and args.get("defName") == "Bed":
                return {"things": [{"def": "Bed", "id": "Bed1", "x": 10, "z": 10}]}
            if name == "assign_building":
                return {"id": "Bed1", "assigned": [], "candidates": [
                    {"id": "C1", "name": "One"}]}
            if name == "list_unmanaged_items":
                return {"items": []}
            if name == "list_things":
                return {"things": [{"def": "Wall", "x": 11, "z": 10}]}
            if name == "get_area":
                return _fog_payload(10, 10, 8, span=10)
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is True
        # No build: the bed exists, it only ever needed an owner.
        assert [i["tool"] for i in run["intents"]] == ["assign_building"]
        assert run["intents"][0]["arguments"]["pawn"] == "C1"

    def test_a_free_bed_is_handed_out_not_rebuilt(self):
        """A live colony has thousands of buildings; the free beds are what matter."""
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}]}
            if name == "list_things" and args.get("defName") == "Bed":
                return {"things": [{"def": "Bed", "id": "Bed1", "x": 10, "z": 10},
                                   {"def": "Bed", "id": "Bed2", "x": 12, "z": 10},
                                   {"def": "Bed", "id": "Bed3", "x": 14, "z": 10}]}
            if name == "assign_building":
                # Bed1 is free, and only for the first caller.
                return {"id": "Bed1",
                        "assigned": [] if args.get("action", "list") == "list" else [{"id": "C1"}],
                        "candidates": [{"id": "C1", "name": "One"}]}
            if name == "list_unmanaged_items":
                return {"items": []}
            if name == "list_things":
                return {"things": [{"def": "Wall", "x": 11, "z": 10}]}
            if name == "get_area":
                return _fog_payload(10, 10, 8, span=10)
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is True
        # One free bed, one unassigned colonist: an assignment, not a build site.
        assert [i["tool"] for i in run["intents"]] == ["assign_building"]
        assert run["intents"][0]["arguments"] == {
            "id": "Bed1", "action": "assign", "pawn": "C1"}

    def test_every_bed_owned_builds_the_missing_one(self):
        """Three beds for three colonists is a shortage once they are all owned."""
        def handler(name, args):
            if name == "list_colonists":
                return {"colonists": [{"x": 10, "z": 10}]}
            if name == "list_things" and args.get("defName") == "Bed":
                return {"things": [{"def": "Bed", "id": "Bed1", "x": 10, "z": 10},
                                   {"def": "Bed", "id": "Bed2", "x": 12, "z": 10},
                                   {"def": "Bed", "id": "Bed3", "x": 14, "z": 10}]}
            if name == "assign_building":
                return {"id": args["id"], "assigned": [{"id": "C1"}], "candidates": []}
            if name == "list_unmanaged_items":
                return {"items": []}
            if name == "get_area":
                return _fog_payload(10, 10, 8, span=10)
            if name == "list_things":
                return {"things": [{"def": "Wall", "x": 11, "z": 10}]}
            raise AssertionError(name)

        run = recipes.run_recipe_id("ensure-beds", client=FakeClient(handler), dry_run=True)
        assert run["ok"] is True
        # Every bed is owned, so the one unassigned colonist gets a whole ROOM:
        # walls, door and bed, not a bare bed in the open.
        builds = [i["arguments"] for i in run["intents"] if i["tool"] == "build"]
        assert {a["def"] for a in builds} == {"Wall", "Door", "Bed"}

    def test_unknown_recipe_is_a_clean_failure(self):
        run = recipes.run_recipe_id("no-such-recipe", client=FakeClient())
        assert run["ok"] is False
        assert "unknown recipe" in run["detail"]
