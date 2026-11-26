"""Blueprints: remembered layouts, their outcomes, and who retrieves them.

The store is committed memory, like lessons and recipes — so these tests point
``blueprints.BLUEPRINT_DIR`` at a private directory and never touch the real one.
"""

import json

import pytest

from smartrim import blueprints, config, outcomes, tasks
from smartrim.blueprints import Blueprint

SURVEY = {
    "available": True,
    "run_id": "run-016-adv",
    "day": 6,
    "timestamp": "2026-11-07T12:00:00",
    "map": {"center": {"x": 125, "z": 118}},
    "ascii_layers": {
        "overview": {"scale": 8, "ascii": "....\n....", "legend": ". ground"},
        "terrain": {"scale": 1,
                    "ascii": "#####\n#...#\n#####",
                    "legend": "# wall / . ground",
                    "bounds": {"minX": 100, "minZ": 100, "maxX": 130, "maxZ": 130}},
    },
    "sections": {"defense": {"walls": 300, "available": True}},
    "gaps": [],
}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    root = tmp_path / "blueprints"
    root.mkdir()
    monkeypatch.setattr(blueprints, "BLUEPRINT_DIR", str(root))
    monkeypatch.setattr(tasks, "board_file", lambda *a, **kw: None)
    # close_board_outcomes writes an advice record, which needs a run.
    config.write_active_run("run-016-adv")
    monkeypatch.setattr(config, "RUN_ID", "run-016-adv")
    return root


def _promote(**overrides):
    kwargs = {"section": "defense", "title": "Wood choke at the north gap",
              "tags": ["defense", "choke", "wood"],
              "description": "Two-tile-wide gap, walled both sides."}
    kwargs.update(overrides)
    ok, detail, blueprint = blueprints.promote(SURVEY, **kwargs)
    assert ok, detail
    return blueprint


class TestPromotion:
    def test_stores_the_surveys_own_grid_verbatim(self, store):
        blueprint = _promote()
        assert blueprint.ascii == "#####\n#...#\n#####"
        assert blueprint.legend == "# wall / . ground"
        assert blueprint.bounds == {"minX": 100, "minZ": 100,
                                    "maxX": 130, "maxZ": 130}
        assert blueprint.center == {"x": 125, "z": 118}
        assert blueprint.source_run == "run-016-adv"
        assert blueprint.source_day == 6

    def test_prefers_the_fine_layer_over_the_overview(self, store):
        assert _promote().ascii == "#####\n#...#\n#####"

    def test_promotes_as_pending(self, store):
        blueprint = _promote()
        assert blueprint.outcome == blueprints.OUTCOME_PENDING
        assert blueprint.times_helped == 0

    def test_a_duplicate_id_is_refused(self, store):
        _promote()
        ok, detail, _ = blueprints.promote(SURVEY, section="defense",
                                          title="Wood choke at the north gap")
        assert not ok and "already exists" in detail

    def test_refuses_a_bad_section_or_kind(self, store):
        ok, detail, _ = blueprints.promote(SURVEY, section="spaceships",
                                          title="x")
        assert not ok and "section must be one of" in detail
        ok, detail, _ = blueprints.promote(SURVEY, section="defense", title="x",
                                          kind="guess")
        assert not ok and "kind must be one of" in detail

    def test_refuses_an_unavailable_survey(self, store):
        ok, detail, _ = blueprints.promote({"available": False}, section="defense",
                                          title="x")
        assert not ok and "survey unavailable" in detail


class TestPersistence:
    def test_roundtrip_keys_and_all(self, store):
        _promote()
        loaded = blueprints.load_blueprints()
        assert len(loaded) == 1
        assert loaded[0].id == "wood-choke-at-the-north-gap"
        assert loaded[0].ascii == "#####\n#...#\n#####"
        assert blueprints.get_blueprint("wood-choke-at-the-north-gap") is not None

    def test_the_section_decides_the_folder(self, store):
        _promote()
        path = blueprints.get_blueprint("wood-choke-at-the-north-gap").path
        assert path.replace("\\", "/").endswith("blueprints/defense/"
                                               "wood-choke-at-the-north-gap.yaml")

    def test_filters(self, store):
        _promote()
        _promote(section="freezer", title="Compact 3x4 freezer",
                 tags=["freezer", "compact"])
        assert len(blueprints.load_blueprints()) == 2
        assert len(blueprints.load_blueprints(section="defense")) == 1
        assert len(blueprints.load_blueprints(section="power")) == 0

    def test_a_bad_file_is_skipped_not_fatal(self, store):
        (store / "defense").mkdir(parents=True, exist_ok=True)
        (store / "defense" / "broken.yaml").write_text("nope: [", encoding="utf-8")
        assert blueprints.load_blueprints() == []

    def test_delete(self, store):
        _promote()
        assert blueprints.delete_blueprint("wood-choke-at-the-north-gap")
        assert blueprints.load_blueprints() == []
        assert not blueprints.delete_blueprint("nope")

    def test_an_empty_store(self, store):
        assert blueprints.load_blueprints() == []
        assert blueprints.summary()["total"] == 0


class TestJudging:
    def test_helped_moves_the_counters_like_a_lesson(self, store):
        _promote()
        ok, detail = blueprints.judge("wood-choke-at-the-north-gap", "helped",
                                     run_id="run-016-adv")
        assert ok, detail
        blueprint = blueprints.get_blueprint("wood-choke-at-the-north-gap")
        assert blueprint.outcome == "helped"
        assert blueprint.times_helped == 1
        assert blueprint.confidence == 0.4          # 0.3 + 0.1
        assert "run-016-adv" in blueprint.source_runs if hasattr(
            blueprint, "source_runs") else True
        assert blueprint.times_used == 1

    def test_failed_docks_confidence(self, store):
        _promote()
        blueprints.judge("wood-choke-at-the-north-gap", "failed")
        blueprint = blueprints.get_blueprint("wood-choke-at-the-north-gap")
        assert blueprint.times_failed == 1
        assert blueprint.confidence == 0.15        # 0.3 - 0.15

    def test_three_failures_flag_it_for_review(self, store):
        _promote()
        for _ in range(3):
            blueprints.judge("wood-choke-at-the-north-gap", "failed")
        blueprint = blueprints.get_blueprint("wood-choke-at-the-north-gap")
        assert blueprint.times_failed == 3
        assert blueprint.outcome == "failed"

    def test_a_note_appends_rather_than_replaces(self, store):
        _promote(notes="held on day 7")
        blueprints.judge("wood-choke-at-the-north-gap", "helped",
                         note="raid on day 8 repelled")
        notes = blueprints.get_blueprint("wood-choke-at-the-north-gap").notes
        assert "held on day 7" in notes and "raid on day 8 repelled" in notes

    def test_refuses_a_nonsense_verdict(self, store):
        _promote()
        ok, detail = blueprints.judge("wood-choke-at-the-north-gap", "meh")
        assert not ok and "must be helped or failed" in detail

    def test_unknown_id(self, store):
        assert not blueprints.judge("nope", "helped")[0]


class TestRetirement:
    def test_retired_blueprints_are_not_buildable(self, store):
        _promote()
        ok, detail = blueprints.retire("wood-choke-at-the-north-gap", "superseded")
        assert ok, detail
        blueprint = blueprints.get_blueprint("wood-choke-at-the-north-gap")
        assert blueprint.outcome == "retired"
        assert blueprint.usable is False

    def test_a_cautionary_blueprint_is_not_buildable_either(self, store):
        blueprint = _promote(kind="cautionary")
        assert blueprint.usable is False
        assert blueprint.kind == "cautionary"

    def test_unknown_id(self, store):
        assert not blueprints.retire("nope")[0]


class TestRetrieval:
    def test_proven_first(self, store):
        proven = _promote(title="Choke that worked")
        blueprints.judge(proven.id, "helped")
        _promote(title="Unproven alternative")
        ranked = blueprints.retrieve(section="defense")
        assert ranked[0].id == proven.id

    def test_tag_hits_rank_ahead(self, store):
        _promote(title="Tagged", tags=["defense", "choke", "wood"])
        _promote(title="Untagged", tags=["mood"])
        ranked = blueprints.retrieve(section="defense", tags=["defense", "choke"])
        assert ranked[0].title == "Tagged"

    def test_least_failed_first(self, store):
        failed = _promote(title="Failed once")
        blueprints.judge(failed.id, "failed")
        _promote(title="Never tried")
        ranked = blueprints.retrieve(section="defense")
        assert ranked[0].title == "Never tried"

    def test_include_cautionary_false_builds_only_on_layouts(self, store):
        warning = _promote(kind="cautionary")
        layout = _promote(title="Good choke")
        buildable = blueprints.retrieve(section="defense",
                                        include_cautionary=False)
        assert [b.id for b in buildable] == [layout.id]
        both = blueprints.retrieve(section="defense")
        assert len(both) == 2 and warning.id in {b.id for b in both}

    def test_limit(self, store):
        for i in range(5):
            _promote(title=f"variant {i}")
        assert len(blueprints.retrieve(section="defense", limit=2)) == 2

    def test_prompt_lines_carry_the_outcome(self, store):
        _promote()
        blueprints.judge("wood-choke-at-the-north-gap", "helped")
        text = blueprints.prompt_lines(blueprints.retrieve(section="defense"))
        assert "wood-choke-at-the-north-gap" in text
        assert "layout" in text and "helped" in text and "1h/0f" in text

    def test_prompt_lines_of_an_empty_store(self, store):
        assert blueprints.prompt_lines([]) == "(no blueprints yet)"


class TestToolMakerIntegration:
    def test_the_proposal_prompt_lists_proven_layouts(self, store):
        from smartrim import capability_store

        _promote()
        blueprints.judge("wood-choke-at-the-north-gap", "helped")
        prompt = capability_store.build_proposal_prompt(
            {"title": "No defense", "evidence": "survey:no_defense",
             "category": "defense"},
            [{"name": "build", "policy": "allow", "summary": "build a thing"}],
            {"ensure-beds"},
            blueprints=blueprints.retrieve(tags=["defense"], limit=3),
        )
        assert "PROVEN LAYOUTS" in prompt
        assert "wood-choke-at-the-north-gap" in prompt

    def test_no_blueprints_means_no_block(self, store):
        from smartrim import capability_store

        prompt = capability_store.build_proposal_prompt(
            {"title": "x"}, [], set())
        assert "PROVEN LAYOUTS" not in prompt


class TestBoardIntegration:
    def test_a_task_that_followed_a_blueprint_teaches_it(self, store, tmp_path,
                                                         monkeypatch):
        """The closed loop: task verdict -> blueprint counters."""
        lessons = tmp_path / "lessons.jsonl"
        lessons.write_text(json.dumps({
            "id": "L-0099", "title": "Wall early", "confidence": 0.3,
            "trigger": {"phases": [], "threats": [], "resources": []},
            "recommendation": "Build walls", "rationale": "Slow raids",
            "source": ["day-1"], "times_applied": 0, "times_helped": 0,
            "times_failed": 0, "status": "active"}) + "\n", encoding="utf-8")
        monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))
        _promote()

        board = [tasks.make_task(
            "Reinforce the choke", category="defense",
            evidence="survey:no_defense", action="ensure-walls",
            lesson_ids=["L-0099"])]
        board[0].blueprint_ref = "wood-choke-at-the-north-gap"
        board[0].status = tasks.STATUS_RESOLVED
        board[0].executed = True

        tasks.close_board_outcomes(board, run_id="run-016-adv", day="day 7")

        blueprint = blueprints.get_blueprint("wood-choke-at-the-north-gap")
        assert blueprint.times_helped == 1
        assert blueprint.outcome == "helped"
        assert blueprint.times_used == 1
        lesson = json.loads(lessons.read_text(encoding="utf-8").strip())
        assert lesson["times_helped"] == 1

    def test_a_missing_blueprint_never_blocks_the_lesson_verdict(self, store,
                                                                 tmp_path,
                                                                 monkeypatch):
        lessons = tmp_path / "lessons.jsonl"
        lessons.write_text(json.dumps({
            "id": "L-0099", "title": "Wall early", "confidence": 0.3,
            "trigger": {"phases": [], "threats": [], "resources": []},
            "recommendation": "Build walls", "rationale": "Slow raids",
            "source": ["day-1"], "times_applied": 0, "times_helped": 0,
            "times_failed": 0, "status": "active"}) + "\n", encoding="utf-8")
        monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))

        board = [tasks.make_task("Reinforce", category="defense",
                                 evidence="survey:no_defense",
                                 action="ensure-walls",
                                 lesson_ids=["L-0099"])]
        board[0].blueprint_ref = "does-not-exist"
        board[0].status = tasks.STATUS_RESOLVED
        board[0].executed = True

        logged = tasks.close_board_outcomes(board, run_id="run-016-adv")
        assert logged and logged[0]["verdict"] == "helped"
        assert json.loads(lessons.read_text(encoding="utf-8").strip()
                          )["times_helped"] == 1


class TestIndex:
    def test_rebuild_writes_a_derived_cache(self, store, monkeypatch, tmp_path):
        monkeypatch.setattr(blueprints.config, "CONTROL_DIR", str(tmp_path / "control"))
        _promote()
        path = blueprints.rebuild_index()
        assert path and path.endswith("blueprints.json")
        rows = [json.loads(line) for line in open(path, encoding="utf-8")]
        assert len(rows) == 1 and rows[0]["id"] == "wood-choke-at-the-north-gap"


class TestSummaryLine:
    def test_summarises_the_library(self, store):
        _promote()
        _promote(section="freezer", title="Compact 3x4", tags=["freezer"])
        counts = blueprints.summary()
        assert counts["total"] == 2
        assert counts["by_section"] == {"defense": 1, "freezer": 1}
        assert counts["pending"] == 2


class TestBlueprintDataclass:
    def test_from_dict_repairs_bad_values(self):
        blueprint = Blueprint.from_dict({
            "id": "x", "section": "spaceships", "kind": "guess",
            "outcome": "someday", "tags": "not-a-list", "title": "T",
        })
        assert blueprint.section == "production"
        assert blueprint.kind == "layout"
        assert blueprint.outcome == "pending"
        assert blueprint.tags == []

    def test_from_dict_rejects_a_record_without_an_id(self):
        assert Blueprint.from_dict({"title": "no id"}) is None
        assert Blueprint.from_dict("nonsense") is None

    def test_usable(self):
        assert Blueprint("a", "defense", "t").usable is True
        assert Blueprint("a", "defense", "t", outcome="retired").usable is False
