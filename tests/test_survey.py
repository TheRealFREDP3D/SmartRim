"""Colony surveys: the artifact, the spatial findings, and the ``needs:`` gate.

The live payload shapes were confirmed against a running colony on 2026-11-07:
``get_area(render="ascii")`` returns ``{grid: [rows], legend: {char: meaning},
orientation, scale, bounds}``, ``get_resource_readout`` returns
``{categories: [{items: [{label, count}]}]}``, and ``list_power_grids`` returns
``{nets: [], problems: [], unconnected: []}``. The fixtures below use those real
shapes, so the tolerant extractors stay honest.
"""

import os

import pytest

from smartrim import config, recipes, survey

ASCIi_AREA = {
    "loaded": True,
    "layer": "terrain",
    "scale": 1,
    "bounds": {"minX": 100, "minZ": 100, "maxX": 130, "maxZ": 130},
    "legend": {"#": "constructed wall", "%": "natural rock", ".": "open ground"},
    "orientation": "Rows top→bottom are z=130→100.",
    "grid": [
        "...............................",
        "...............*...............",
        "......~~~..~~~~................",
        "..*..~~~~~~~~~~~~.........*....",
    ],
}

ROOM_GRAPH = {
    "loaded": True,
    "nodeCount": 3,
    "nodes": [
        {"id": "outdoors", "role": "outdoors", "outdoors": True,
         "doorCount": 0, "cellCount": 5000, "reachableFromOutside": True},
        {"id": "bedroom", "role": "bedroom", "doorCount": 1, "cellCount": 22,
         "reachableFromOutside": True},
        {"id": "storage", "role": "storage", "doorCount": 0, "cellCount": 30,
         "reachableFromOutside": False},
    ],
    "problems": ["Storage has no door at all."],
}

READOUT = {
    "loaded": True,
    "categories": [{"category": "Raw resources", "items": [
        {"defName": "Steel", "label": "steel", "count": 71},
        {"defName": "WoodLog", "label": "wood", "count": 3},
    ]}],
}

GRIDS = {
    "loaded": True,
    "netCount": 1,
    "nets": [{"gainWatts": -120, "storedEnergy": 50}],
    "problems": [],
    "unconnected": [],
}

THINGS = [
    {"def": "Wall", "label": "wall", "count": 350},
    {"def": "Door", "label": "door", "count": 14},
    {"def": "Bed", "label": "bed", "count": 2},
]


class FakeClient:
    """Replays canned answers, with the calls recorded for assertions."""

    def __init__(self, handlers):
        self.handlers = handlers
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        handler = self.handlers.get(name)
        if callable(handler):
            return handler(arguments or {})
        return handler if handler is not None else {}


def _client(**overrides):
    handlers = {
        "get_status": {"loaded": True, "daysPassed": 6, "colonistCount": 3},
        "get_conditions": {"date": "7th of Jugust, 5500"},
        "get_area": ASCIi_AREA,
        "get_map": {"loaded": True, "sizeX": 250, "sizeZ": 250,
                    "biome": "temperate forest", "wealthTotal": 16660},
        "room_graph": ROOM_GRAPH,
        "get_resource_readout": READOUT,
        "list_power_grids": GRIDS,
        "list_zones": {"zones": [{"kind": "stockpile", "fullPercent": 12.5},
                                 {"kind": "growing", "plant": "Plant_Rice"}]},
        "list_things": {"groups": THINGS},
        "list_colonists": {"colonists": [{"name": "Ana", "x": 120, "z": 130}]},
    }
    handlers.update(overrides)
    return FakeClient(handlers)


@pytest.fixture()
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUN_ID", "run-survey-test")
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    config.write_active_run("run-survey-test")
    return "run-survey-test"


class TestAsciiExtraction:
    def test_reads_the_real_grid_and_legend(self):
        assert survey._extract_ascii(ASCIi_AREA) == (
            "...............................\n"
            "...............*...............\n"
            "......~~~..~~~~................\n"
            "..*..~~~~~~~~~~~~.........*...."
        )
        assert "constructed wall" in survey._extract_legend(ASCIi_AREA)

    def test_tolerates_a_joined_string_and_list_legend(self):
        joined = {"ascii": "ab\ncd", "legend": ["# wall", ". ground"]}
        assert survey._extract_ascii(joined) == "ab\ncd"
        assert "wall" in survey._extract_legend(joined)

    def test_garbage_returns_none(self):
        assert survey._extract_ascii("nonsense") is None
        assert survey._extract_ascii({"grid": []}) is None
        assert survey._extract_legend({}) is None


class TestSectionExtractors:
    def test_rooms(self):
        rooms = survey._rooms(_client())
        assert rooms["count"] == 3
        assert rooms["roles"] == {"outdoors": 1, "bedroom": 1, "storage": 1}
        assert rooms["sealed"] == 2          # outdoors + a doorless storage room
        assert rooms["unreachable"] == 1
        assert rooms["problems"] == ["Storage has no door at all."]

    def test_defense_counts_are_sums_not_lengths(self):
        defense = survey._defense(survey._defense_counts(_client()))
        assert defense["walls"] == 350
        assert defense["doors"] == 14
        assert defense["turrets"] == 0

    def test_defense_reports_unreadable_as_unavailable(self):
        defense = survey._defense(survey._defense_counts(
            _client(list_things={"error": "boom"})))
        assert defense["available"] is False
        assert defense["walls"] == 0

    def test_a_zero_count_is_available(self):
        """0 walls is an answer, not a missing read."""
        defense = survey._defense(survey._defense_counts(
            _client(list_things={"groups": []})))
        assert defense["available"] is True
        assert defense["walls"] == 0

    def test_resources_flattens_the_real_readout(self):
        resources = survey._resources(_client())
        assert resources["resources"] == {"steel": 71, "wood": 3}
        assert resources["stockpile_zones"] == 1
        assert resources["mean_full_percent"] == 12.5

    def test_power_reads_the_real_nets(self):
        power = survey._power(_client())
        assert power["nets"] == 1
        assert power["gain_watts"] == -120
        assert power["deficit"] is True

    def test_zero_nets_is_available_not_missing(self):
        power = survey._power(_client(list_power_grids={"loaded": True, "nets": []}))
        assert power["available"] is True and power["nets"] == 0


class TestBuildSurvey:
    def test_collects_everything(self, run):
        payload = survey.build_survey(_client())
        assert payload["available"] is True
        assert payload["day"] == 6
        assert set(payload["ascii_layers"]) == {"overview", "terrain"}
        assert payload["sections"]["defense"]["walls"] == 350
        assert payload["map"]["center"] == {"x": 120, "z": 130}
        assert payload["gaps"]

    def test_survives_every_tool_failing(self, run):
        client = _client(get_area={"error": "boom"},
                        room_graph={"error": "boom"},
                        get_resource_readout={"error": "boom"},
                        list_power_grids={"error": "boom"},
                        list_things={"error": "boom"},
                        list_zones={"error": "boom"})
        payload = survey.build_survey(client)
        # A survey that learned nothing says so instead of raising.
        assert payload["available"] is False
        assert "no section" in payload["reason"]

    def test_one_working_tool_is_enough(self, run):
        """list_zones still answers, so the survey is usable, just thinner."""
        payload = survey.build_survey(_client(room_graph={"error": "boom"},
                                              list_things={"error": "boom"}))
        assert payload["available"] is True
        assert payload["sections"]["resources"]["available"] is True
        assert payload["sections"]["defense"]["available"] is False

    def test_a_failing_ascii_layer_loses_only_that_layer(self, run):
        payload = survey.build_survey(_client(get_area={}))
        assert payload["available"] is True      # sections still worked
        assert payload["ascii_layers"] == {}

    def test_without_tasks_skips_the_board(self, run):
        payload = survey.build_survey(_client(), with_tasks=False)
        assert "tasks" not in payload["sections"]


class TestPersistence:
    def test_roundtrip_keys_the_file_on_the_day(self, run):
        client = _client()
        payload = survey.build_survey(client)
        path = survey.save_survey(payload)
        assert path.endswith("day-6.json")
        assert os.path.exists(os.path.join(survey.survey_dir(), "day-6.txt"))
        loaded = survey.latest_survey()
        assert loaded["sections"]["defense"]["walls"] == 350

    def test_a_timestamp_stem_when_the_day_is_unknown(self, run):
        payload = survey.build_survey(_client(get_status={"loaded": True}))
        path = survey.save_survey(payload)
        assert "day-unknown" not in path
        assert len(survey.load_surveys()) == 1

    def test_no_run_means_no_artifact(self, monkeypatch):
        monkeypatch.setattr(config, "RUN_ID", config.UNSET_RUN_ID)
        assert survey.survey_paths() == (None, None)
        assert survey.save_survey({"available": True}) is None

    def test_a_corrupt_artifact_is_skipped(self, run):
        directory = survey.survey_dir(create=True)
        with open(f"{directory}/day-9.json", "w", encoding="utf-8") as f:
            f.write("{not json")
        assert survey.load_surveys() == []

    def test_ascii_text_carries_layers_and_findings(self, run):
        payload = survey.build_survey(_client())
        text = survey.ascii_text_from(payload)
        assert "## overview" in text and "## terrain" in text
        assert "legend:" in text
        assert "## sections" in text
        assert "## findings" in text


class TestFreshness:
    def _survey(self, **overrides):
        payload = {"available": True, "day": 6,
                   "timestamp": "2026-11-07T06:00:00"}
        payload.update(overrides)
        return payload

    def test_same_day_is_fresh_and_the_day_before_is_not(self):
        assert survey.survey_is_fresh(self._survey(day=8), day=8)
        assert survey.survey_is_fresh(self._survey(day=9), day=8)
        assert not survey.survey_is_fresh(self._survey(day=7), day=8)

    def test_an_older_day_is_stale(self):
        assert not survey.survey_is_fresh(self._survey(day=4), day=9)

    def test_wall_clock_fallback(self):
        fresh = self._survey(timestamp="2026-11-07T06:00:00")
        stale = self._survey(timestamp="2026-01-01T06:00:00")
        assert survey.survey_is_fresh(fresh, max_age_hours=6,
                                      now=__import__("datetime").datetime(
                                          2026, 11, 7, 8, 0, 0))
        assert not survey.survey_is_fresh(stale, max_age_hours=6,
                                          now=__import__("datetime").datetime(
                                              2026, 11, 7, 8, 0, 0))

    def test_an_unavailable_survey_is_never_fresh(self):
        assert not survey.survey_is_fresh({"available": False})

    def test_age_hours_of_garbage_is_none(self):
        assert survey.survey_age_hours({"timestamp": "nonsense"}) is None
        assert survey.survey_age_hours(None) is None


class TestSpatialGaps:
    def _payload(self, **sections):
        payload = {"available": True, "day": 6,
                   "sections": {name: dict(section, available=True)
                                for name, section in sections.items()}}
        return payload

    def test_each_finding_has_a_stable_evidence_key(self):
        payload = self._payload(
            freezer={"has_freezer": False},
            defense={"walls": 0},
            resources={"stockpile_zones": 0},
        )
        keys = {gap["evidence"] for gap in survey.spatial_gaps(payload)}
        assert keys == {"survey:no_freezer", "survey:no_defense",
                        "survey:no_stockpile"}

    def test_findings_merge_into_the_board_like_any_gap(self):
        from smartrim import tasks

        payload = self._payload(freezer={"has_freezer": False})
        candidates = tasks.collect_gaps({}, {}, survey=payload)
        findings = [c for c in candidates if c["evidence"] == "survey:no_freezer"]
        assert findings and findings[0]["category"] == "food"
        board, added, _ = tasks.merge_board([], candidates)
        assert added == len(candidates)
        freezer_id = tasks.evidence_key("food", findings[0]["evidence"])
        assert {t.id for t in board} >= {freezer_id}
        merged = next(t for t in board if t.id == freezer_id)
        assert merged.category == "food"
        assert merged.action == "survey-map"

    def test_room_findings_come_from_room_graph(self):
        payload = self._payload(rooms={"sealed": 2, "unreachable": 1})
        evidence = {g["evidence"] for g in survey.spatial_gaps(payload)}
        assert evidence == {"survey:sealed_rooms", "survey:unreachable_rooms"}

    def test_a_power_deficit_is_high_tier(self):
        payload = self._payload(power={"deficit": True, "nets": 2})
        gap = survey.spatial_gaps(payload)[0]
        assert gap["evidence"] == "survey:power_deficit"
        assert gap["tier"] == "high"

    def test_nothing_to_report(self):
        payload = self._payload(freezer={"has_freezer": True},
                                defense={"walls": 300},
                                resources={"stockpile_zones": 1})
        assert survey.spatial_gaps(payload) == []

    def test_an_unavailable_survey_reports_nothing(self):
        assert survey.spatial_gaps({"available": False}) == []


class TestSurveySource:
    def test_the_recipe_can_call_it_and_get_the_payload(self):
        ctx = recipes._Context(_client(), "test", None, False, run_id="run-x")
        result = recipes._eval(recipes._parse("survey()"), {}, ctx)
        assert result["available"] is True
        assert result["sections"]["defense"]["walls"] == 350

    def test_a_dry_run_collects_but_does_not_persist(self, run):
        client = _client()
        payload = recipes._eval(
            recipes._parse("survey()"),
            {}, recipes._Context(client, "test", None, True, run_id=run))
        assert payload["available"] is True
        assert payload["saved_to"] is None
        assert survey.load_surveys() == []

    def test_a_live_run_persists(self, run):
        recipes._eval(recipes._parse("survey()"), {},
                      recipes._Context(_client(), "test", None, False, run_id=run))
        assert survey.latest_survey()["day"] == 6


class TestNeedsGate:
    def _recipe(self, **kwargs):
        return recipes.Recipe("r", [{"set": "x = 1"}], needs=kwargs.pop("needs", None),
                              **kwargs)

    def test_no_needs_never_blocks(self):
        assert recipes._needs_blocking(self._recipe()) is None

    def test_a_missing_survey_blocks(self, run):
        blocked = recipes._needs_blocking(self._recipe(needs={"survey": "fresh"}))
        assert blocked == "survey='fresh'"

    def test_a_fresh_survey_satisfies(self, run):
        survey.save_survey(survey.build_survey(_client()))
        assert recipes._needs_blocking(
            self._recipe(needs={"survey": "fresh"})) is None

    def test_an_old_survey_does_not(self, run):
        payload = survey.build_survey(_client())
        payload["timestamp"] = "2026-01-01T06:00:00"
        survey.save_survey(payload)
        assert recipes._needs_blocking(
            self._recipe(needs={"survey": "fresh"})) == "survey='fresh'"
        assert recipes._needs_blocking(
            self._recipe(needs={"survey": 0.001})) == "survey=0.001"

    def test_any_survey_satisfies_any_mode(self, run):
        payload = survey.build_survey(_client())
        payload["timestamp"] = "2026-01-01T06:00:00"
        survey.save_survey(payload)
        assert recipes._needs_blocking(
            self._recipe(needs={"survey": "any"})) is None

    def test_an_unknown_need_blocks(self):
        assert recipes._needs_blocking(
            self._recipe(needs={"satellite": True})) == "unknown need 'satellite'"

    def test_validation_rejects_an_unknown_need(self):
        recipe = self._recipe(needs={"satellite": True})
        errors = recipes.validate_recipe(recipe)
        assert any("unknown need 'satellite'" in e for e in errors)

    def test_validation_rejects_a_nonsense_value(self):
        errors = recipes.validate_recipe(self._recipe(needs={"survey": "sometimes"}))
        assert any("needs.survey" in e for e in errors)


class TestNeedsAtRunTime:
    def test_a_blocked_recipe_defers_instead_of_failing(self, run):
        path = survey.survey_dir(create=True) + "/needs.yaml"
        with open(path, "w", encoding="utf-8") as f:
            f.write("version: 1\nid: needs\npolicy: allow\n"
                    "needs:\n  survey: fresh\nsteps:\n  - set: x = 1\n")
        recipe = recipes.load_recipe_file(path)
        run_result = recipes.run_recipe(recipe, client=_client())
        assert run_result["blocked"] == "survey='fresh'"
        assert run_result["executed"] is False
        assert "waiting on needs" in run_result["detail"]

    def test_an_unsatisfied_need_is_not_a_failure_of_the_recipe(self, run):
        path = survey.survey_dir(create=True) + "/needs.yaml"
        with open(path, "w", encoding="utf-8") as f:
            f.write("version: 1\nid: needs\npolicy: allow\n"
                    "needs:\n  survey: fresh\nsteps:\n  - set: x = 1\n")
        recipe = recipes.load_recipe_file(path)
        result = recipes.run_recipe(recipe, client=_client())
        assert result["ok"] is False
        # The detail reads as a deferral, not an error.
        assert "waiting" in result["detail"]


class TestShippedSurveyRecipe:
    def test_it_loads_and_validates(self):
        recipe = recipes.get_recipe("survey-map")
        assert recipe is not None
        assert recipe.policy == "allow"
        assert recipe.tools and "get_area" in recipe.tools

    def test_it_collects_and_persists(self, run):
        result = recipes.run_recipe_id("survey-map", client=_client(), dry_run=False)
        assert result["ok"] is True
        assert result["executed"] is False        # a survey writes no game state
        assert survey.latest_survey()["day"] == 6

    def test_dry_run_collects_but_writes_no_artifact(self, run):
        result = recipes.run_recipe_id("survey-map", client=_client(), dry_run=True)
        assert result["ok"] is True
        assert survey.load_surveys() == []

    def test_no_colony_is_a_failure_not_an_exception(self, run):
        result = recipes.run_recipe_id(
            "survey-map",
            client=_client(get_area={}, room_graph={"error": "x"},
                           get_resource_readout={"error": "x"},
                           list_power_grids={"error": "x"},
                           list_things={"error": "x"},
                           list_zones={"error": "x"}))
        assert result["ok"] is False
        assert "no colony" in result["detail"]


class TestSurveySummary:
    def test_one_line(self):
        payload = survey.build_survey(_client())
        text = survey.survey_summary(payload)
        assert text.startswith("Survey (day 6):")
        assert "350 walls" in text and "ascii layers" in text

    def test_unavailable(self):
        assert "unavailable" in survey.survey_summary({"available": False,
                                                      "reason": "no colony"})
