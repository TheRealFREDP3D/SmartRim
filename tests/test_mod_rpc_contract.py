"""Static contract checks for the SmartRim-native RimWorld RPC surface.

The mod has no in-game test runner in CI, so these tests pin registration,
main-thread routing, response keys, validation, and the safe write surface.
"""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1] / "SmartRimMod"
SOURCE = ROOT / "Source"


def _source(name):
    return (SOURCE / name).read_text(encoding="utf-8")


def _method(text, signature):
    start = text.index(signature)
    next_method = re.search(r"\n        private static (?:JObject|void|JArray|bool|string|long) ", text[start + 1:])
    if next_method is None:
        return text[start:]
    return text[start:start + 1 + next_method.start()]


def test_native_state_methods_are_registered_and_main_threaded():
    native = _source("NativeStateMethods.cs")
    expected = {
        "state.alerts", "state.map", "state.resources", "state.zones",
        "state.things", "state.architect", "state.power",
    }
    for method in expected:
        assert f'RpcRegistry.Register("{method}"' in native
    assert "NativeStateMethods.Register();" in _source("StateMethods.cs")
    assert 'RpcRegistry.Register("time.set_speed", SetSpeed);' in _source("TimeMethods.cs")

    runner = _method(native, "private static JObject RunMapQuery")
    assert "MainThreadQueue.Run" in runner
    assert 'RpcRegistry.ErrorResponse("No map loaded")' in runner
    for method in expected - {"state.things", "state.architect"}:
        handler = _method(native, f"private static JObject Get{method.split('.')[1].capitalize()}")
        assert "RunMapQuery" in handler
    assert "RunMapQuery" in _method(native, "private static JObject GetThings")
    assert "RunMapQuery" in _method(native, "private static JObject GetArchitect")


def test_alerts_expose_active_and_archived_scalar_rows():
    native = _source("NativeStateMethods.cs")
    alerts = _method(native, "private static JObject GetAlerts")
    for key in ("activeAlerts", "activeLetters", "recentLetters", "recentMessages"):
        assert f'["{key}"]' in alerts
    assert "LettersListForReading" in alerts
    assert "ArchivablesListForReading" in alerts
    assert 'AccessTools.Field(typeof(AlertsReadout), "activeAlerts")' in native
    assert "letter.GetUniqueLoadID()" in native
    assert "message.GetUniqueLoadID()" in native
    assert "OpenLetter" not in native
    assert "RemoveLetter" not in native


def test_map_and_resource_shapes_use_rimworld_counters():
    native = _source("NativeStateMethods.cs")
    map_result = _method(native, "private static JObject GetMap")
    for key in ("name", "biome", "sizeX", "sizeZ", "size", "tile"):
        assert f'["{key}"]' in map_result
    resources = _method(native, "private static JObject GetResources")
    assert "AllCountedAmounts" in resources
    for key in ("defName", "label", "count", "wealthTotal"):
        assert f'["{key}"]' in resources


def test_zone_shape_covers_stockpiles_growing_and_other_zones():
    native = _source("NativeStateMethods.cs")
    zones = _method(native, "private static JObject GetZones")
    for key in ("id", "kind", "type", "label", "x", "z", "cells", "cellCount", "hidden"):
        assert f'["{key}"]' in zones
    assert 'zone is Zone_Stockpile ? "stockpile"' in zones
    assert 'zone is Zone_Growing ? "growing" : "other"' in zones
    assert "PlantDefToGrow" in zones
    assert "fullPercent" in zones
    assert "zone.cells.OrderBy" in zones


def test_things_filters_have_stable_ids_positions_and_complete_summaries():
    native = _source("NativeStateMethods.cs")
    things = _method(native, "private static JObject GetThings")
    for parameter in ("category", "defName", "def_name", "def", "label", "limit", "nearX", "nearZ", "radius"):
        assert f'"{parameter}"' in things
    for key in ("id", "def", "defName", "thingDefName", "label", "category",
                "x", "z", "stackCount", "faction", "hostile"):
        assert f'["{key}"]' in things
    assert '["id"] = thing.ThingID' in things
    assert "DistanceSquared" in things
    assert "MaxThingLimit = 5000" in native
    assert "'nearX' and 'nearZ' must be supplied together" in things
    assert "Unknown thing category" in things

    # Summaries must aggregate the whole match before limiting def rows; a
    # per-thing limit would undercount walls/beds and hide gear vocabulary.
    assert "var grouped = matched" in things
    assert "foreach (var group in grouped.Take(limit))" in things
    assert '["groupCount"] = grouped.Count' in things
    assert '["truncated"] = grouped.Count > limit' in things


def test_optional_query_parameters_are_actually_optional():
    native = _source("NativeStateMethods.cs")
    limit = _method(native, "private static bool TryGetLimit")
    things = _method(native, "private static JObject GetThings")
    assert 'TryGetOptionalInt(parameters, "limit", out int? parsed, out error);' in limit
    assert "if (error != null) return false;" in limit
    assert "if (!TryGetOptionalInt" not in limit
    assert 'TryGetBool(@params, "summary", false, out bool summary, out error);' in things
    assert 'TryGetOptionalInt(@params, "radius", out int? radius, out error);' in things
    assert "if (!TryGetBool" not in things
    assert 'if (!TryGetOptionalInt(@params, "radius"' not in things


def test_architect_and_power_shapes_match_sidecar_consumers():
    native = _source("NativeStateMethods.cs")
    architect = _method(native, "private static JObject GetArchitect")
    for key in ("categories", "designators"):
        assert f'["{key}"]' in architect
    add_designator = _method(native, "private static void AddDesignator")
    for key in ("buildDef", "buildDefLabel", "type"):
        assert f'["{key}"]' in add_designator
    assert "ResolvedAllowedDesignators" in architect
    assert "Designator_Dropdown" in native
    assert "PlacingDef" in native

    power = _method(native, "private static JObject GetPower")
    for key in ("grids", "nets", "current", "requested", "consumed", "produced", "storedEnergy"):
        assert f'["{key}"]' in power
    assert "AllNetsListForReading" in power
    assert "CurrentEnergyGainRate" in power
    assert "CurrentStoredEnergy" in power
    assert "comp.PowerOutput" in power


def test_pawns_keep_existing_fields_and_add_stable_identity_and_position():
    pawns = _method(_source("StateMethods.cs"), "private static JObject GetPawns")
    for key in ("id", "ThingID", "name", "age", "health", "mood", "rest", "hunger",
                "drafted", "x", "z", "downed", "dead", "carrying", "job", "skills", "topSkills"):
        assert f'["{key}"]' in pawns
    assert '["id"] = pawn.ThingID' in pawns
    assert '["ThingID"] = pawn.ThingID' in pawns
    assert "OrderByDescending(skill => skill.Level)" in pawns
    assert ".Take(3)" in pawns


def test_research_exposes_current_object_progress_and_project_lists():
    research = _method(_source("StateMethods.cs"), "private static JObject GetResearch")
    for key in ("current", "currentDefName", "progressPercent", "available", "projects"):
        assert f'["{key}"]' in research
    assert "current == null ? null : BuildResearchProject(current)" in research
    assert "!project.IsFinished && !project.IsHidden" in research
    assert "project.CanStartNow" in research
    assert 'if (map == null) return RpcRegistry.ErrorResponse("No map loaded");' in research
    project = _method(_source("StateMethods.cs"), "private static JObject BuildResearchProject")
    for key in ("defName", "label", "cost", "progress", "progressPercent", "canStartNow"):
        assert f'["{key}"]' in project


def test_time_set_speed_is_main_threaded_and_only_toggles_pause():
    time = _source("TimeMethods.cs")
    speed = _method(time, "private static JObject SetSpeed")
    assert "MainThreadQueue.Run" in speed
    assert 'action != "pause" && action != "unpause"' in speed
    assert "ticks.Pause()" in speed
    assert "ticks.TogglePaused()" in speed
    assert re.search(r"ticks\.CurTimeSpeed\s*=(?!=)", speed) is None
    assert "DebugSetTicksGame" not in speed
    assert '["paused"] = paused' in speed


def test_native_read_surface_contains_no_destructive_game_operations():
    native = _source("NativeStateMethods.cs")
    for forbidden in (".Destroy(", ".Kill(", ".DeSpawn(", "SetCurrentProject(",
                      "DesignateSingleCell(", "FinishProject(", "SetPositionDirect("):
        assert forbidden not in native
