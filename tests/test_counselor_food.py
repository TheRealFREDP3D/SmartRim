"""Food capability tests: the cooking-bill recipe plus the zone helpers."""

from smartrim import counselor, recipes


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


def _patch_call(monkeypatch, handler):
    monkeypatch.setattr(counselor, "_call", handler)


def _colonists(_name, _args=None):
    return {"colonists": [{"name": "Ana", "x": 10, "z": 10}]}


class _FakeClient:
    """Routes recipe tool calls to a handler instead of the SmartRim mod."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return self.handler(name, arguments or {})


class TestPlaceFreezerCooler:
    """The cooler is placed later, when the room's walls actually stand."""

    ROOM = ((5, 5), (6, 5), (7, 5), (5, 6), (6, 6), (7, 6))
    RING = (tuple((x, 4) for x in range(4, 9)) + tuple((x, 7) for x in range(4, 9))
            + tuple((4, z) for z in range(5, 7)) + tuple((8, z) for z in range(5, 7)))

    def _handler(self, walled=(), cooler_at=None):
        """A zones-layer payload for the freezer room plus its built walls."""
        grid = [["."] * 16 for _ in range(16)]

        def cell_char(cell):
            if cell in self.ROOM:
                return "A"
            if cell in walled:
                return "#"
            return "."

        for r in range(16):          # row 0 is z = maxZ - 0
            for c in range(16):
                grid[r][c] = cell_char((c, 15 - r))
        payload = {
            "layer": "zones", "scale": 1,
            "bounds": {"minX": 0, "minZ": 0, "maxX": 15, "maxZ": 15},
            "grid": ["".join(row) for row in grid],
            "legend": {"A": "Stockpile zone 'freezer' (priority: Preferred)",
                       "#": "wall / impassable building or rock"},
        }
        built = []

        def handler(name, args=None):
            if name == "list_zones":
                return {"zones": [{"id": 21, "label": "freezer", "kind": "stockpile",
                                   "x": 5, "z": 5}]}
            if name == "get_area":
                return payload
            if name == "list_things":
                if args.get("def") == "Cooler":
                    things = ([{"x": cooler_at[0], "z": cooler_at[1]}]
                              if cooler_at else [])
                    return {"things": things}
                if args.get("def") == "Wall":
                    return {"things": [{"x": x, "z": z} for x, z in walled]}
                return {"things": []}
            if name == "build":
                built.append(args)
                return {"built": 1}
            raise AssertionError(name)

        handler.built = built
        return handler

    def test_no_freezer_zone_is_a_no_op(self, monkeypatch):
        monkeypatch.setattr(counselor, "_call",
                            lambda name, args=None: {"grid": [], "legend": {}})
        ok, detail = counselor.place_freezer_cooler()
        assert ok is False
        assert "no freezer zone" in detail

    def test_waits_for_the_walls_before_the_cooler(self, monkeypatch):
        handler = self._handler(walled=self.RING[:4])
        monkeypatch.setattr(counselor, "_call", handler)
        ok, detail = counselor.place_freezer_cooler()
        assert ok is False
        assert "not walled yet" in detail
        assert handler.built == []          # the cooler is NOT placed too early

    def test_places_the_cooler_in_the_south_wall(self, monkeypatch):
        handler = self._handler(walled=self.RING)
        monkeypatch.setattr(counselor, "_call", handler)
        ok, detail = counselor.place_freezer_cooler()
        assert ok is True
        assert handler.built == [{"def": "Cooler", "x": 6, "z": 4, "rot": 0}]
        assert "cooler placed" in detail

    def test_an_existing_cooler_is_not_rebuilt(self, monkeypatch):
        handler = self._handler(walled=self.RING, cooler_at=(6, 4))
        monkeypatch.setattr(counselor, "_call", handler)
        ok, detail = counselor.place_freezer_cooler()
        assert ok is True
        assert handler.built == []
        assert "already" in detail


class TestZoneListShapes:
    def test_bare_list(self):
        assert counselor._zone_list([{"id": 1}]) == [{"id": 1}]
    def test_wrapped(self):
        assert counselor._zone_list({"zones": [{"id": 1}]}) == [{"id": 1}]

    def test_error_or_garbage(self):
        assert counselor._zone_list({"error": "boom"}) == []
        assert counselor._zone_list("nonsense") == []
        assert counselor._zone_list(None) == []


class TestEnsureCookingBill:
    """The ported ensure-cooking-bill recipe (was counselor.ensure_cooking_bill)."""

    def _handler(self, buildings, bills_by_id, add_result=None):
        def handler(name, args=None):
            if name == "list_things":
                if args.get("summary"):
                    counts = {}
                    labels = {}
                    for item in buildings:
                        counts[item["def"]] = counts.get(item["def"], 0) + 1
                        labels[item["def"]] = str(item.get("label") or item["def"]).lower()
                    return {"groups": [
                        {"def": def_name, "label": labels[def_name], "count": count}
                        for def_name, count in counts.items()
                    ]}
                wanted = args.get("defName")
                return {"things": [b for b in buildings
                                   if wanted is None or b.get("def") == wanted]}
            if name == "list_bills":
                return {"bills": bills_by_id.get(args["id"], [])}
            if name == "list_unmanaged_items":
                return {"items": []}
            if name == "list_colonists":
                return _colonists(name, args)
            if name == "list_zones":
                return {"zones": []}
            if name == "get_area":
                return _fog_payload(10, 10, 12, span=16)
            if name == "build":
                return {"built": 1}
            if name == "add_bill":
                return add_result or {"added": True}
            raise AssertionError(name)
        return handler

    def _run(self, handler, **kwargs):
        return recipes.run_recipe_id("ensure-cooking-bill",
                                     client=_FakeClient(handler), **kwargs)

    def test_no_stoves_or_campfires(self):
        # No cooking spot is no longer a dead end: a campfire is wood-cheap and
        # needs no research, so the recipe places one instead of reporting the
        # colony cannot cook at all.
        run = self._run(self._handler([{"def": "Table", "id": "t1"}], {}))
        assert run["ok"] is True
        built = [call for call in run["calls"] if call["tool"] == "build"]
        assert len(built) == 1
        assert built[0]["arguments"]["def"] == "Campfire"
        assert built[0]["arguments"]["stuff"] == "WoodLog"

    def test_lists_things_error(self):
        run = self._run(lambda name, args=None: {"error": "mod offline"})
        assert run["ok"] is False
        assert "failed" in run["detail"]

    def test_adds_bill_to_stove_missing_one(self):
        run = self._run(self._handler(
            [{"def": "Stove_Fueled", "id": "s1"}], {},
            add_result={"added": True, "message": "bill added to s1"}))
        assert run["ok"] is True
        assert run["executed"] is True
        assert "s1" in run["detail"]

    def test_campfire_counts_as_stove(self):
        run = self._run(self._handler(
            [{"def": "Campfire", "id": "c1"}], {}, add_result={"added": True}))
        assert run["ok"] is True

    def test_existing_meal_bill_not_duplicated(self):
        run = self._run(self._handler(
            [{"def": "Stove_Fueled", "id": "s1"}], {"s1": [{"label": "Cook simple meal"}]}))
        assert run["ok"] is False
        assert "already present" in run["detail"]

    def test_add_bill_error_is_reported(self):
        run = self._run(self._handler(
            [{"def": "Stove_Fueled", "id": "s1"}], {}, add_result={"error": "no recipe"}))
        assert run["ok"] is False
        assert "add_bill failed: no recipe" in run["detail"]

    def test_first_stove_with_a_bill_wins(self):
        run = self._run(self._handler(
            [{"def": "Stove_Fueled", "id": "s1"}, {"def": "Campfire", "id": "c1"}],
            {"s1": [{"label": "Cook simple meal"}]}, add_result={"added": True}))
        assert run["ok"] is True
        bills = [call for call in run["calls"] if call["tool"] == "add_bill"]
        assert len(bills) == 1
        assert bills[0]["arguments"] == {
            "id": "c1", "recipe": "CookMealSimple", "repeatMode": "forever",
        }
        assert bills[0]["result"] == {"added": True}

    def test_dry_run_records_intent_and_calls_no_write(self):
        run = self._run(self._handler(
            [{"def": "Stove_Fueled", "id": "s1"}], {}), dry_run=True)
        assert run["dry_run"] is True
        assert run["executed"] is False
        assert [intent["tool"] for intent in run["intents"]] == ["add_bill"]


FARM_MIN_X = FARM_MIN_Z = 74
FARM_SIZE = counselor.FARM_RADIUS * 2 + 1  # the ASCII window around the colony


def _ascii(rows, min_x, min_z):
    """A ``get_area(render="ascii")`` payload, north-first row strings."""
    return {
        "grid": rows,
        "scale": 1,
        "bounds": {
            "minX": min_x, "minZ": min_z,
            "maxX": min_x + max(len(r) for r in rows) - 1,
            "maxZ": min_z + len(rows) - 1,
        },
    }


def _fertility_grid(rich_from_x):
    """Plain soil everywhere west of ``rich_from_x``, rich soil east of it."""
    return _ascii(
        ["".join("+" if FARM_MIN_X + c >= rich_from_x else "="
                 for c in range(FARM_SIZE)) for _ in range(FARM_SIZE)],
        FARM_MIN_X, FARM_MIN_Z,
    )


def _zone_grid(blocked=()):
    """The ``zones`` layer: every cell free except the ones in ``blocked``."""
    used = set(blocked)

    def row(r):
        # Row r is drawn north-first: its z is the top of the window minus r.
        z = FARM_MIN_Z + FARM_SIZE - 1 - r
        return "".join("A" if (FARM_MIN_X + c, z) in used else "."
                       for c in range(FARM_SIZE))
    return _ascii([row(r) for r in range(FARM_SIZE)], FARM_MIN_X, FARM_MIN_Z)


def _zone_handler(fertility, zone_mask, designations=None, terrain=None):
    """Answers a ``start_food_zone`` run over the two ASCII layers."""
    designations = designations if designations is not None else []
    terrain = terrain if terrain is not None else {"Soil": 96, "Rock": 16}

    def handler(name, args=None):
        if name == "list_colonists":
            return {"colonists": [{"name": "Ana", "id": "A", "x": 100, "z": 100}]}
        if name == "get_area":
            if args.get("layer") == "fertility":
                return fertility
            if args.get("summary"):
                return {"summary": True, "terrainSummary": terrain}
            return zone_mask
        if name == "designate":
            designations.append(args)
            return {"designated": 1}
        if name == "list_zones":
            return {"zones": []}
        if name == "set_growing_zone":
            return {"id": 42}
        raise AssertionError(name)
    return handler


class TestStartFoodZone:
    def _patch_arable(self, monkeypatch, terrain=None):
        """All candidates return the given terrain (or a healthy soil default)."""
        terrain = terrain if terrain is not None else {"Soil": 96, "Rock": 16}

        def handler(name, args=None):
            if name == "list_colonists":
                return _colonists(name, args)
            if name == "get_area":
                return {"summary": True, "terrainSummary": terrain}
            if name == "designate":
                return {"designated": 48}
            if name == "list_zones":
                handler.zones_calls += 1
                if handler.zones_calls == 1:
                    return {"zones": []}                      # before
                return {"zones": [{"id": 42, "kind": "growing", "plant": "Plant_Rice"}]}  # after
            if name == "set_growing_zone":
                return {"id": 42}
            raise AssertionError(name)
        handler.zones_calls = 0
        return handler

    def test_creates_zone_and_sets_plant(self, monkeypatch):
        handler = self._patch_arable(monkeypatch)
        _patch_call(monkeypatch, handler)
        ok, detail = counselor.start_food_zone()
        assert ok is True
        assert "growing zone" in detail

    def test_terrain_key_variants_are_tolerated(self, monkeypatch):
        terrain = {"Soil": 96, "Rock": 16}
        for key in ("terrainSummary", "terrain", "terrainCounts"):
            terrain_key = key
            calls = []

            def handler(name, args=None, _key=terrain_key, _calls=calls):
                if name == "list_colonists":
                    return _colonists(name, args)
                if name == "get_area":
                    return {"summary": True, _key: terrain}
                if name == "designate":
                    return {"designated": 48}
                if name == "list_zones":
                    _calls.append(name)
                    if len(_calls) == 1:
                        return {"zones": []}
                    return {"zones": [{"id": 42, "kind": "growing", "plant": "Plant_Rice"}]}
                if name == "set_growing_zone":
                    return {"id": 42}
                raise AssertionError(name)

            _patch_call(monkeypatch, handler)
            ok, _ = counselor.start_food_zone()
            assert ok is True, key

    def test_missing_terrain_info_proceeds_optimistically(self, monkeypatch):
        calls = []

        def handler(name, args=None):
            if name == "list_colonists":
                return _colonists(name, args)
            if name == "get_area":
                return {"summary": True}          # no terrain keys at all
            if name == "designate":
                return {"designated": 48}
            if name == "list_zones":
                calls.append(name)
                if len(calls) == 1:
                    return {"zones": []}
                return {"zones": [{"id": 42, "kind": "growing", "plant": "Plant_Rice"}]}
            if name == "set_growing_zone":
                return {"id": 42}
            raise AssertionError(name)

        _patch_call(monkeypatch, handler)
        ok, _ = counselor.start_food_zone()
        assert ok is True

    def test_no_arable_ground(self, monkeypatch):
        _patch_call(monkeypatch, self._patch_arable(monkeypatch, terrain={"Rock": 112}))
        ok, detail = counselor.start_food_zone()
        assert ok is False
        assert "fertile ground" in detail

    def test_no_colonists_on_map(self, monkeypatch):
        _patch_call(monkeypatch, lambda name, args=None: {"colonists": []})
        ok, detail = counselor.start_food_zone()
        assert ok is False
        assert "no colonists" in detail

    def test_farm_is_full_sized_and_on_rich_soil(self, monkeypatch):
        # A 9x7 zone on plain soil was the day-1 failure: too small, and it
        # stood beside the rich patch a few tiles east of the beds.
        designations = []
        _patch_call(monkeypatch, _zone_handler(
            _fertility_grid(rich_from_x=100), _zone_grid(), designations))
        ok, detail = counselor.start_food_zone()
        assert ok is True
        assert "108 rich-soil cells" in detail
        assert designations == [{
            "designator": "Designator_ZoneAdd_Growing",
            "minX": 100, "minZ": 96, "maxX": 111, "maxZ": 104,
        }]

    def test_farm_does_not_overlap_an_existing_zone(self, monkeypatch):
        # The storage room ate the farm the run it was built in: occupied cells
        # are read off the zones layer, and the rectangle moves instead.
        blocked = {(FARM_MIN_X + c, z)
                   for c in range(FARM_SIZE) for z in range(96, 105)}
        designations = []
        _patch_call(monkeypatch, _zone_handler(
            _fertility_grid(rich_from_x=100), _zone_grid(blocked), designations))
        ok, detail = counselor.start_food_zone()
        assert ok is True
        assert "108 rich-soil cells" in detail
        assert designations[0]["minX"] == 100
        # The rectangle is still 12x9, on rich soil, and outside the blocked band.
        zone = designations[0]
        assert zone["maxX"] - zone["minX"] == 11
        assert zone["maxZ"] - zone["minZ"] == 8
        assert not any((x, z) in blocked
                       for x in range(zone["minX"], zone["maxX"] + 1)
                       for z in range(zone["minZ"], zone["maxZ"] + 1))

    def test_farm_falls_back_to_plain_soil_when_no_rich_ground_exists(self, monkeypatch):
        # Rice grows on normal soil too; the zone is still placed, and the
        # detail says what the colony actually got.
        designations = []
        _patch_call(monkeypatch, _zone_handler(
            _fertility_grid(rich_from_x=200), _zone_grid(), designations))
        ok, detail = counselor.start_food_zone()
        assert ok is True
        assert "plain-soil cells" in detail
        assert designations[0] == {
            "designator": "Designator_ZoneAdd_Growing",
            "minX": 94, "minZ": 96, "maxX": 105, "maxZ": 104,
        }

    def test_farm_refuses_a_rock_map(self, monkeypatch):
        # '0' cannot grow: nothing is arable, so the farm is refused.
        everywhere = {(FARM_MIN_X + c, FARM_MIN_Z + r)
                      for c in range(FARM_SIZE) for r in range(FARM_SIZE)}
        _patch_call(monkeypatch, _zone_handler(
            _ascii(["0" * FARM_SIZE] * FARM_SIZE, FARM_MIN_X, FARM_MIN_Z),
            _zone_grid(everywhere), terrain={"Rock": 112}))
        ok, detail = counselor.start_food_zone()
        assert ok is False
        assert "fertile ground" in detail

    def test_get_area_error_places_optimistically(self, monkeypatch):
        # A failed terrain read is not a reason to leave the colony without a
        # farm: no terrain data at all is the optimistic case.
        calls = []

        def handler(name, args=None):
            if name == "list_colonists":
                return _colonists(name, args)
            if name == "get_area":
                return {"error": "area too big"}
            if name == "list_zones":
                calls.append(name)
                if len(calls) == 1:
                    return {"zones": []}
                return {"zones": [{"id": 42, "kind": "growing", "plant": "Plant_Rice"}]}
            if name == "designate":
                return {"designated": 48}
            if name == "set_growing_zone":
                return {"id": 42}
            raise AssertionError(name)
        _patch_call(monkeypatch, handler)
        ok, _detail = counselor.start_food_zone()
        assert ok is True
        assert calls  # the growing-zone path ran, it did not abort
