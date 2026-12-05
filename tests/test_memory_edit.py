"""Editing committed memory from a UI: lessons and blueprints.

Both stores are the *owners* of their files, so both edits are validated before
anything is written, restricted to operator-owned fields, and leave a row in the
memory edit trail. The evidence fields on a blueprint — the map, the legend, the
bounds and the provenance — are deliberately not editable: a UI must not rewrite
what the agent actually saw.
"""

import json
import os

import pytest

from smartrim import blueprints, config, data, lesson_store
from smartrim import tasks as _tasks


def _lesson(**overrides):
    record = {
        "id": "L-0099",
        "title": "Build beds early",
        "trigger": {"phases": ["early_survival"], "threats": [],
                    "resources": [], "difficulty": [], "storyteller": [],
                    "biome": []},
        "recommendation": "One bed per colonist before day 5.",
        "rationale": "Session 4 Day 6: no beds at all.",
        "source": ["session-4.md"],
        "confidence": 0.3,
        "status": "active",
        "tags": ["housing", "early_game"],
        "times_applied": 6, "times_helped": 1, "times_failed": 0,
        "source_runs": ["run-015-adv"],
        "last_updated": "2026-10-31",
    }
    record.update(overrides)
    return record


@pytest.fixture()
def lessons_file(tmp_path, monkeypatch):
    path = tmp_path / "lessons.jsonl"
    path.write_text(json.dumps(_lesson()) + "\n", encoding="utf-8")
    monkeypatch.setattr(config, "LESSONS_FILE", str(path))
    monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))
    return path


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


SURVEY = {
    "available": True, "run_id": "run-016-adv", "day": 6,
    "map": {"center": {"x": 125, "z": 118}},
    "ascii_layers": {"terrain": {"scale": 1, "ascii": "#####\n#...#",
                                 "legend": "# wall",
                                 "bounds": {"minX": 100, "minZ": 100}}},
    "sections": {}, "gaps": [],
}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    root = tmp_path / "blueprints"
    root.mkdir()
    monkeypatch.setattr(blueprints, "BLUEPRINT_DIR", str(root))
    monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))
    monkeypatch.setattr(_tasks, "board_file", lambda *a, **kw: None)
    config.write_active_run("run-016-adv")
    monkeypatch.setattr(config, "RUN_ID", "run-016-adv")
    ok, _detail, blueprint = blueprints.promote(SURVEY, section="defense",
                                                title="Wood choke",
                                                tags=["defense", "wood"],
                                                notes="held a raid")
    assert ok
    return blueprint


class TestLessonEdits:
    def test_a_field_edit_lands_in_the_file(self, lessons_file):
        ok, detail = lesson_store.update_lesson(
            "L-0099", {"recommendation": "Two beds per colonist by day 4."},
            path=str(lessons_file))
        assert ok, detail
        saved = _read(lessons_file)[0]
        assert saved["recommendation"] == "Two beds per colonist by day 4."
        assert saved["id"] == "L-0099"
        assert saved["times_applied"] == 6, "counters must survive an edit"
        assert saved["source_runs"] == ["run-015-adv"]

    def test_a_trigger_slice_merges_without_dropping_the_others(self, lessons_file):
        ok, _ = lesson_store.update_lesson(
            "L-0099", {"threats": "raid_incoming, danger_high"},
            path=str(lessons_file))
        assert ok
        trigger = _read(lessons_file)[0]["trigger"]
        assert trigger["threats"] == ["raid_incoming", "danger_high"]
        assert trigger["phases"] == ["early_survival"]
        assert "resources" in trigger, "the schema requires all three slices"

    def test_tags_and_confidence_are_coerced(self, lessons_file):
        ok, _ = lesson_store.update_lesson(
            "L-0099", {"tags": "housing, early", "confidence": "0.55"},
            path=str(lessons_file))
        assert ok
        saved = _read(lessons_file)[0]
        assert saved["tags"] == ["housing", "early"]
        assert saved["confidence"] == 0.55

    def test_clearing_a_slice_is_allowed(self, lessons_file):
        ok, _ = lesson_store.update_lesson("L-0099", {"tags": ""},
                                          path=str(lessons_file))
        assert ok
        assert _read(lessons_file)[0]["tags"] == []

    def test_the_last_updated_date_moves(self, lessons_file):
        ok, _ = lesson_store.update_lesson("L-0099", {"title": "Beds before day 4"},
                                          path=str(lessons_file))
        assert ok
        saved = _read(lessons_file)[0]
        assert saved["last_updated"] and saved["last_updated"] != "2026-10-31"

    def test_a_schema_violation_is_refused_and_nothing_is_written(self, lessons_file):
        ok, detail = lesson_store.update_lesson(
            "L-0099", {"title": "", "recommendation": "x"}, path=str(lessons_file))
        assert not ok
        assert "missing title" in detail or "title" in detail
        assert _read(lessons_file)[0]["title"] == "Build beds early"

    def test_a_non_numeric_confidence_is_refused(self, lessons_file):
        ok, detail = lesson_store.update_lesson("L-0099", {"confidence": "high"},
                                               path=str(lessons_file))
        assert not ok and "confidence must be a number" in detail
        assert _read(lessons_file)[0]["confidence"] == 0.3

    def test_an_unknown_field_is_refused(self, lessons_file):
        ok, detail = lesson_store.update_lesson(
            "L-0099", {"times_helped": 99}, path=str(lessons_file))
        assert not ok and "not editable" in detail
        assert _read(lessons_file)[0]["times_helped"] == 1

    def test_an_unknown_lesson_is_refused(self, lessons_file):
        ok, detail = lesson_store.update_lesson("L-0000", {"title": "x"},
                                                path=str(lessons_file))
        assert not ok and "no lesson" in detail

    def test_nothing_to_change(self, lessons_file):
        ok, detail = lesson_store.update_lesson("L-0099", {}, path=str(lessons_file))
        assert not ok and "nothing to change" in detail

    def test_every_edit_is_recorded_in_the_trail(self, lessons_file):
        lesson_store.update_lesson("L-0099", {"title": "Beds early", "status": "active"},
                                   path=str(lessons_file), actor="dashboard",
                                   note="operator fix")
        rows = data.load_edits()
        assert len(rows) == 1
        assert rows[0]["kind"] == "lesson"
        assert rows[0]["id"] == "L-0099"
        assert set(rows[0]["fields"]) == {"title", "status"}
        assert rows[0]["actor"] == "dashboard"
        assert rows[0]["note"] == "operator fix"

    def test_an_edit_survives_a_reload_through_the_store(self, lessons_file):
        lesson_store.update_lesson("L-0099", {"title": "Beds early"},
                                   path=str(lessons_file))
        reloaded = lesson_store.JsonlLessonStore(str(lessons_file)).load_all()
        assert reloaded[0].title == "Beds early"

    def test_two_edits_do_not_duplicate_the_lesson(self, lessons_file):
        lesson_store.update_lesson("L-0099", {"title": "one"},
                                   path=str(lessons_file))
        lesson_store.update_lesson("L-0099", {"title": "two"},
                                   path=str(lessons_file))
        rows = _read(lessons_file)
        assert len(rows) == 1 and rows[0]["title"] == "two"


class TestBlueprintEdits:
    def test_operator_fields_are_editable(self, store):
        ok, detail = blueprints.edit(store.id, {
            "title": "Reinforced choke", "description": "walls both sides",
            "tags": "defense, choke, wood", "notes": "cost 40 wood",
            "kind": "layout", "outcome": "pending",
        })
        assert ok, detail
        saved = blueprints.get_blueprint(store.id)
        assert saved.title == "Reinforced choke"
        assert saved.tags == ["defense", "choke", "wood"]
        assert saved.notes == "cost 40 wood"

    def test_the_evidence_is_not_editable(self, store):
        ok, detail = blueprints.edit(store.id, {"ascii": "######"})
        assert not ok and "not editable" in detail
        assert blueprints.get_blueprint(store.id).ascii == "#####\n#...#"

    def test_provenance_is_not_editable(self, store):
        for field in ("source_run", "source_survey", "source_day", "bounds",
                      "center", "legend"):
            ok, detail = blueprints.edit(store.id, {field: "x"})
            assert not ok, f"{field} must stay read-only"
            assert "not editable" in detail

    def test_a_bad_enum_is_refused_before_writing(self, store):
        ok, detail = blueprints.edit(store.id, {"outcome": "someday"})
        assert not ok and "outcome must be one of" in detail
        assert blueprints.get_blueprint(store.id).outcome == "pending"

    def test_an_empty_title_is_refused(self, store):
        ok, detail = blueprints.edit(store.id, {"title": "   "})
        assert not ok and "title must not be empty" in detail

    def test_changing_the_section_moves_the_file(self, store):
        ok, detail = blueprints.edit(store.id, {"section": "freezer"})
        assert ok, detail
        saved = blueprints.get_blueprint(store.id)
        assert saved.section == "freezer"
        assert saved.path.replace("\\", "/").endswith("blueprints/freezer/"
                                                     f"{saved.id}.yaml")

    def test_counters_survive_an_edit(self, store):
        blueprints.judge(store.id, "helped")
        blueprints.edit(store.id, {"title": "Renamed"})
        saved = blueprints.get_blueprint(store.id)
        assert saved.times_helped == 1
        assert saved.confidence == 0.4

    def test_every_edit_is_recorded_in_the_trail(self, store):
        blueprints.edit(store.id, {"title": "Renamed", "notes": "why"})
        rows = data.load_edits()
        assert rows and rows[-1]["kind"] == "blueprint"
        assert rows[-1]["id"] == store.id
        assert set(rows[-1]["fields"]) == {"title", "notes"}

    def test_an_unknown_blueprint_is_refused(self, store):
        ok, detail = blueprints.edit("nope", {"title": "x"})
        assert not ok and "no blueprint" in detail

    def test_nothing_to_change(self, store):
        ok, detail = blueprints.edit(store.id, {})
        assert not ok and "nothing to change" in detail


class TestEditTrail:
    def test_the_trail_is_ordered_and_bounded(self, tmp_path, monkeypatch):
        monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))
        for i in range(4):
            data.record_edit("lesson", f"L-000{i}", {"title": "x"}, note=str(i))
        rows = data.load_edits()
        assert [r["note"] for r in rows] == ["0", "1", "2", "3"]
        assert len(data.load_edits(limit=2)) == 2

    def test_an_unwritable_trail_is_not_fatal(self, monkeypatch, tmp_path):
        monkeypatch.setattr(data.config, "CONTROL_DIR",
                            str(tmp_path / "no" / "such" / "dir"))
        # CONTROL_DIR's parent does not exist and makedirs will create it, so
        # force the failure instead: a read-only path.
        blocker = tmp_path / "control"
        blocker.write_text("not a directory", encoding="utf-8")
        monkeypatch.setattr(data.config, "CONTROL_DIR", str(blocker))
        assert data.record_edit("lesson", "L-0000", {"title": "x"}) is None
        assert data.load_edits() == []

    def test_an_empty_trail(self, monkeypatch, tmp_path):
        monkeypatch.setattr(data.config, "CONTROL_DIR", str(tmp_path / "control"))
        assert data.load_edits() == []


class TestSharedVerdictHelper:
    def test_the_arithmetic_is_shared(self):
        """A blueprint verdict and a lesson verdict move identically."""
        from smartrim import outcomes

        lesson = {"confidence": 0.3, "times_helped": 0, "times_failed": 0,
                  "times_applied": 0, "source_runs": []}
        blueprint = dict(lesson)
        outcomes._apply_verdict_counters(lesson, "helped", run_id="run-x")
        outcomes._apply_verdict_counters(blueprint, "helped", run_id="run-x")
        for key in ("confidence", "times_applied", "times_helped",
                    "times_failed", "source_runs", "last_updated"):
            assert lesson[key] == blueprint[key], key

    def test_a_failure_moves_both_the_same_way(self):
        from smartrim import outcomes

        lesson = {"confidence": 0.3, "times_helped": 0, "times_failed": 0}
        blueprint = dict(lesson)
        outcomes._apply_verdict_counters(lesson, "failed")
        outcomes._apply_verdict_counters(blueprint, "failed")
        assert lesson["confidence"] == blueprint["confidence"] == 0.15
        assert lesson["times_failed"] == blueprint["times_failed"] == 1


def test_display_path_survives_a_different_windows_drive(monkeypatch):
    """A CI checkout on D: and a tmp_path on C: must not raise from a message."""
    def _different_drive(*_args, **_kwargs):
        raise ValueError("path is on mount 'C:', start on mount 'D:'")

    monkeypatch.setattr(config.os.path, "relpath", _different_drive)
    assert config.display_path(r"C:\temp\thing") == os.path.abspath(r"C:\temp\thing")


class TestEditableFieldSets:
    def test_lesson_fields_exclude_the_loop_owned_ones(self):
        for locked in ("id", "times_applied", "times_helped", "times_failed",
                       "source_runs", "last_updated"):
            assert locked not in lesson_store.EDITABLE_LESSON_FIELDS

    def test_blueprint_fields_exclude_the_evidence(self):
        for locked in ("ascii", "legend", "bounds", "center", "source_run",
                       "source_survey", "source_day", "confidence",
                       "times_helped", "times_failed"):
            assert locked not in blueprints.EDITABLE_BLUEPRINT_FIELDS
