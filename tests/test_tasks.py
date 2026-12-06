"""Tests for the task board + planner turn (smartrim/tasks.py)."""

import json
from datetime import datetime, timedelta

import pytest

from smartrim import config, tasks
from smartrim import recipes as recipes_module
from smartrim.registry import CapabilityRegistry

# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

@pytest.fixture()
def active_run():
    """Point run resolution at a concrete run id (never the sentinel)."""
    config.write_active_run("run-tasks-test")
    return "run-tasks-test"


def _gap(category, message=None, action=""):
    return {
        "title": message or f"gap {category}",
        "category": "infrastructure",
        "tier": "high",
        "evidence": f"gap:{category}",
        "action": action,
        "rationale": "Infrastructure gap detected from game state.",
        "kind": "gap",
    }


# A colony with no infrastructure gaps at all.
_complete = {
    "beds": [{"id": "b1"}],
    "walls": [{"id": "w1"}],
    "zones": [{"kind": "stockpile", "id": 1}],
    "power": {"grids": [{"id": 1}]},
    # Enough wood that the colony is not "no wood": this state means "nothing
    # missing", and the wood gap would otherwise fire on every healthy colony.
    "resources": {"WoodLog": 120},
}


def _registry():
    tools = [
        {"name": "get_status", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "list_things", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "build", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "add_bill", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "save_game", "inputSchema": {"type": "object", "properties": {}}},
    ]
    return CapabilityRegistry(
        tools=tools, policy={"allow": ["build", "add_bill"], "forbid": ["save_game"]})


def _recipe_dir(tmp_path):
    recipes = tmp_path / "recipes"
    recipes.mkdir()
    (recipes / "ensure-beds.yaml").write_text(
        "version: 1\nid: ensure-beds\npolicy: dry-run\nguards: []\nsteps:\n"
        "  - call: build\n    args: {def: Bed}\n", encoding="utf-8")
    return str(recipes)


def recipes_of_store():
    """The committed recipe store (memory/capabilities/recipes/)."""
    return recipes_module.load_recipes()


# --------------------------------------------------------------------------
# keys + persistence
# --------------------------------------------------------------------------

class TestEvidenceKey:
    def test_stable_across_case_and_whitespace(self):
        assert tasks.evidence_key("Infrastructure", "  no beds  ") == \
            tasks.evidence_key("infrastructure", "no beds")

    def test_different_categories_differ(self):
        assert tasks.evidence_key("food", "x") != tasks.evidence_key("health", "x")

    def test_is_short_and_filesystem_safe(self):
        key = tasks.evidence_key("other", "a b/c\\d")
        assert len(key) == 12
        assert key.isalnum()


class TestPersistence:
    def test_roundtrip(self, active_run):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        path = tasks.save_board(board)
        assert path and path.endswith(tasks.BOARD_FILE)
        loaded = tasks.load_board()
        assert [t.id for t in loaded] == [t.id for t in board]
        assert loaded[0].title == "Build beds"

    def test_missing_file_is_empty(self, active_run):
        assert tasks.load_board() == []

    def test_corrupt_file_is_empty(self, active_run):
        path = config.run_file(tasks.BOARD_FILE, create=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("{not json")
        assert tasks.load_board() == []

    def test_no_run_id_means_no_board_file(self, monkeypatch):
        # The sentinel must never name a directory: without a run there is no file.
        monkeypatch.setattr(config, "RUN_ID", config.UNSET_RUN_ID)
        assert config.run_file(tasks.BOARD_FILE) is None
        assert tasks.load_board() == []
        assert tasks.save_board([tasks.make_task("x")]) is None

    def test_unknown_fields_are_dropped_on_load(self, active_run):
        path = config.run_file(tasks.BOARD_FILE, create=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"tasks": [{"id": "a" * 12, "title": "t", "bogus": 1,
                                  "status": "open"}]}, f)
        loaded = tasks.load_board()
        assert loaded[0].title == "t"
        assert not hasattr(loaded[0], "bogus")

    def test_task_without_id_or_title_is_skipped(self, active_run):
        assert tasks.Task.from_dict({"title": ""}) is None
        assert tasks.Task.from_dict({"id": "x"}) is None
        assert tasks.Task.from_dict("nonsense") is None

    def test_invalid_lesson_lineage_is_cleared_on_load(self, active_run):
        path = config.run_file(tasks.BOARD_FILE, create=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"tasks": [{"id": "a" * 12, "title": "t",
                                  "lesson_ids": ["L-0001", "L-1", "bogus",
                                                 None, "L-0001"]}]}, f)
        assert tasks.load_board()[0].lesson_ids == ["L-0001"]


# --------------------------------------------------------------------------
# merge semantics
# --------------------------------------------------------------------------

class TestMergeBoard:
    def test_dedupe_updates_in_place(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds", tier="normal")]
        candidate = _gap("no_beds", "Build beds", action="ensure-beds")
        board, added, updated = tasks.merge_board(board, [candidate])
        assert (added, updated) == (0, 1)
        assert len(board) == 1
        assert board[0].tier == "high"          # the proposal's tier wins
        assert board[0].action == "ensure-beds"

    def test_retry_count_survives_an_update(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        tasks.mark_attempted(board, board[0].id)
        tasks.merge_board(board, [_gap("no_beds", "Build beds")])
        assert board[0].retry_count == 1

    def test_resolved_tasks_are_not_reopened(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        board[0].status = tasks.STATUS_RESOLVED
        board, added, updated = tasks.merge_board(board, [_gap("no_beds", "Build beds")])
        assert (added, updated) == (0, 0)
        assert board[0].status == tasks.STATUS_RESOLVED

    def test_unknown_action_is_dropped_not_the_task(self):
        board, added, _ = tasks.merge_board([], [{
            "title": "Invent a tool", "category": "other", "evidence": "e",
            "action": "make_nukes", "tier": "urgent",
        }], known_actions={"ensure-beds", "add_bill"})
        assert added == 1
        assert board[0].action == ""            # the task survives, the tool does not

    def test_open_cap_is_respected(self):
        candidates = [_gap(f"g{i}") for i in range(10)]
        board, added, _ = tasks.merge_board([], candidates, cap=3)
        assert added == 3
        assert len(tasks.open_tasks(board)) == 3
        # highest tier first
        assert all(t.tier == "high" for t in board)

    def test_candidates_without_title_are_ignored(self):
        board, added, _ = tasks.merge_board([], [{"category": "food"}, {}, None])
        assert (added, len(board)) == (0, 0)

    def test_unknown_category_and_tier_fall_back(self):
        board, _, _ = tasks.merge_board([], [{
            "title": "t", "category": "nonsense", "tier": "whenever"}])
        assert board[0].category == "other"
        assert board[0].tier == "normal"

    def test_build_dedupe_includes_coordinates(self):
        first = {"title": "Build a wall", "category": "infrastructure",
                 "evidence": "build:wall", "action": "build",
                 "arguments": {"def": "Wall", "x": 0, "z": 0}}
        second = {**first, "arguments": {"def": "Wall", "x": 1, "z": 0}}
        repeat = {**first, "title": "Place wall at the origin"}

        board, added, updated = tasks.merge_board([], [first, second, repeat])

        assert (added, updated) == (2, 1)
        assert len(board) == 2
        assert board[0].id != board[1].id
        assert board[0].arguments == {"def": "Wall", "x": 0, "z": 0}
        origin = tasks.action_key("build", first["arguments"])
        assert "x=0" in origin and "z=0" in origin
        assert origin != tasks.action_key(
            "build", {"def": "Wall", "x": 0, "z": 1})

    def test_invalid_lesson_ids_are_cleared_on_update(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds", lesson_ids=["L-0001"])]
        board, added, updated = tasks.merge_board(
            board, [{**_gap("no_beds"), "lesson_ids": ["not-a-lesson"]}])
        assert (added, updated) == (0, 1)
        assert board[0].lesson_ids == []


class TestAutoResolve:
    def test_closes_gap_when_evidence_clears(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        closed = tasks.close_cleared(board, tasks.gap_keys([_gap("no_bags")]))
        assert closed == 1
        assert board[0].status == tasks.STATUS_RESOLVED

    def test_keeps_gap_still_present(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        assert tasks.close_cleared(board, tasks.gap_keys([_gap("no_beds")])) == 0
        assert board[0].status == tasks.STATUS_OPEN

    def test_manual_tasks_are_not_auto_resolved(self):
        board = [tasks.make_task("Plan a statue", category="mood",
                                 evidence="mood:statue")]
        assert tasks.close_cleared(board, set()) == 0
        assert board[0].status == tasks.STATUS_OPEN

    def test_gap_keys_are_stable(self):
        assert tasks.gap_keys([_gap("no_beds")]) == {
            tasks.evidence_key("infrastructure", "gap:no_beds")}


class TestRetryCap:
    def test_expires_after_cap_attempts(self):
        board = [tasks.make_task("Build beds", evidence="gap:no_beds")]
        for _ in range(tasks.RETRY_CAP - 1):
            tasks.mark_attempted(board, board[0].id)
        assert board[0].status == tasks.STATUS_OPEN
        tasks.mark_attempted(board, board[0].id)
        assert board[0].status == tasks.STATUS_EXPIRED
        assert board[0].retry_count == tasks.RETRY_CAP

    def test_cap_is_overridable(self):
        board = [tasks.make_task("Build beds", evidence="gap:no_beds")]
        tasks.mark_attempted(board, board[0].id, cap=1)
        assert board[0].status == tasks.STATUS_EXPIRED

    def test_attempting_a_closed_task_is_a_noop(self):
        board = [tasks.make_task("Build beds", evidence="gap:no_beds")]
        board[0].status = tasks.STATUS_RESOLVED
        tasks.mark_attempted(board, board[0].id, cap=1)
        assert board[0].retry_count == 0


class TestExpiry:
    def test_expires_old_open_tasks(self):
        board = [tasks.make_task("Stale", evidence="e:stale")]
        board[0].created_at = (datetime.now() - timedelta(days=30)).isoformat()
        fresh = [tasks.make_task("Fresh", evidence="e:fresh")]
        assert tasks.expire_stale(board + fresh, max_age_days=7) == 1
        assert board[0].status == tasks.STATUS_EXPIRED
        assert fresh[0].status == tasks.STATUS_OPEN

    def test_game_days_beat_wall_clock(self):
        board = [tasks.make_task("Old in game", evidence="e:game",
                                 days_passed=1)]
        assert tasks.expire_stale(board, current_days_passed=9,
                                  max_age_days=365) == 1
        assert tasks.expire_stale(board, current_days_passed=3,
                                  max_age_days=365) == 0

    def test_closed_tasks_are_untouched(self):
        board = [tasks.make_task("Done", evidence="e:done")]
        board[0].status = tasks.STATUS_RESOLVED
        assert tasks.expire_stale(board, max_age_days=0) == 0
        assert board[0].status == tasks.STATUS_RESOLVED


class TestRanking:
    def _board(self):
        return [
            tasks.make_task("low", tier="low", evidence="a"),
            tasks.make_task("urgent", tier="urgent", evidence="b"),
            tasks.make_task("normal", tier="normal", evidence="c"),
        ]

    def test_tier_then_created_then_id(self):
        board = self._board()
        assert [t.title for t in tasks.rank(board)] == ["urgent", "normal", "low"]

    def test_top_task_and_limit(self):
        board = self._board()
        assert tasks.top_task(board).title == "urgent"
        assert len(tasks.rank(board, limit=2)) == 2

    def test_plan_text(self):
        board = self._board()
        # Nothing has an action, so the say names the operator, not a plan.
        assert tasks.plan_text(board, limit=2) == "Needs an operator: urgent; normal"
        assert tasks.plan_text([]) == "Plan: nothing open."

    def test_plan_text_prefers_a_dispatchable_task(self):
        board = self._board()
        board[2].action = "ensure-beds"
        # Only 'normal' has an action, so it is the one announced.
        assert tasks.plan_text(board, limit=2) == "Plan: 1. normal"
        assert tasks.plan_text(board) == "Plan: 1. normal"
        board[1].action = "ensure-walls"
        assert tasks.plan_text(board, limit=2) == "Plan: 1. urgent; 2. normal"
        assert tasks.plan_text(board, limit=1) == "Plan: 1. urgent"

    def test_board_summary_counts(self):
        board = self._board()
        board[0].status = tasks.STATUS_RESOLVED
        assert tasks.board_summary(board) == {"open": 2, "resolved": 1, "expired": 0}


# --------------------------------------------------------------------------
# proposals
# --------------------------------------------------------------------------

class TestCollectGaps:
    def test_shares_the_reflex_gap_detector(self):
        gaps = tasks.collect_gaps({}, {"beds": [], "walls": [], "zones": []})
        categories = {g["evidence"] for g in gaps}
        assert "gap:no_beds" in categories
        assert "gap:no_walls" in categories

    def test_advice_carries_the_capability_that_performs_it(self):
        # The displayed advice and the dispatched work used to be two lists:
        # "Arm unarmed combatant" had no action, so it was a plan nobody ran.
        ranked = [{"rank": 1, "action": "Build a cooler so food keeps",
                   "rationale": "food rots outdoors", "lesson_id": "L-0001"},
                  {"rank": 2, "action": "Put colonists in beds",
                   "rationale": "unassigned", "lesson_id": None},
                  {"rank": 3, "action": "wait_for_event can get stuck",
                   "rationale": "agent note", "lesson_id": None},
                  {"rank": 4, "action": "Research electricity",
                   "rationale": "unlock powered machines", "lesson_id": "L-0002"}]
        candidates = tasks.deterministic_candidates({}, [], ranked, gaps=[])
        by_title = {c["title"]: c for c in candidates}
        assert by_title["Build a cooler so food keeps"]["action"] == "ensure-freezer"
        assert by_title["Put colonists in beds"]["action"] == "ensure-beds"
        # An agent-facing note has no colony action, and is left empty (logged,
        # not shown as a task).
        assert by_title["wait_for_event can get stuck"]["action"] == ""
        assert by_title["Research electricity"]["action"] == "set_research"
        assert by_title["Research electricity"]["lesson_ids"] == ["L-0002"]

    def test_gap_actions_map_to_recipes(self):
        gaps = {g["evidence"]: g["action"] for g in
                tasks.collect_gaps({}, {"beds": [], "zones": []})}
        assert gaps["gap:no_beds"] == "ensure-beds"
        assert gaps["gap:no_walls"] == "ensure-walls"
        assert gaps["gap:no_stockpile"] == "ensure-stockpile"
        # The power gap maps to a survey, not to a build: nothing a recipe can
        # place fills it, and an action-less task used to become a speculative
        # LLM recipe proposal on every run.
        assert gaps["gap:no_power"] == "ensure-power"

    def test_summary_thresholds(self):
        gaps = tasks.collect_gaps({"food_days": 1.5, "min_health": 40}, _complete)
        titles = [g["title"] for g in gaps]
        assert "Food supply under 2 days" in titles
        assert "Colonist health below 60%" in titles
        assert tasks.collect_gaps({"food_days": 9, "min_health": 90},
                                  _complete) == []

    def test_threshold_evidence_is_stable_as_values_change(self):
        first = tasks.collect_gaps({"food_days": 1.9, "min_health": 59}, _complete)
        second = tasks.collect_gaps({"food_days": 1.1, "min_health": 41}, _complete)
        assert {g["evidence"] for g in first} == {g["evidence"] for g in second}
        assert {g["evidence"] for g in first} == {"food_days<2", "min_health<60"}

        board, added, updated = tasks.merge_board([], first)
        board, more, touched = tasks.merge_board(board, second)
        assert (added, updated, more, touched) == (2, 0, 0, 2)
        assert len(board) == 2

    def test_non_mapping_state_is_safe(self):
        assert tasks.collect_gaps(None, "nonsense") == []


class TestDeterministicCandidates:
    def test_gaps_come_first_then_advice_then_alerts(self):
        gaps = [_gap("no_beds")]
        candidates = tasks.deterministic_candidates(
            {"colonist_count": 3},
            [{"type": "urgent", "message": "Raid incoming"}],
            [{"action": "Draft colonists", "rationale": "raid", "lesson_id": "L-0001"}],
            gaps=gaps,
        )
        assert candidates[0]["evidence"] == "gap:no_beds"
        assert any(c["title"] == "Draft colonists" and c["lesson_ids"] == ["L-0001"]
                   for c in candidates)
        assert candidates[-1]["evidence"] == "alert:Raid incoming"

    def test_gaps_are_never_truncated_by_the_ceiling(self):
        """A gap is a fact, not a suggestion: the ceiling applies to advice.

        With MAX_PROPOSALS at 6 and a seventh gap, a survey finding used to be
        cut off the board and the freezer never got built.
        """
        gaps = [_gap("no_beds"), _gap("no_walls"), _gap("no_stockpile"),
                _gap("no_power"), _gap("no_wood")]
        gaps.append({"title": "No cooler on map", "category": "food",
                     "tier": "high", "evidence": "survey:no_freezer",
                     "action": "ensure-freezer", "rationale": "", "kind": "gap"})
        candidates = tasks.deterministic_candidates(
            {}, [{"type": "warning", "message": f"alert {i}"} for i in range(20)],
            [{"action": "Advice row", "rationale": ""}], gaps=gaps)
        assert len(candidates) == tasks.MAX_PROPOSALS
        assert "survey:no_freezer" in {c["evidence"] for c in candidates}

    def test_proposal_ceiling(self):
        alerts = [{"type": "warning", "message": f"alert {i}"} for i in range(20)]
        assert len(tasks.deterministic_candidates({}, alerts, [])) == \
            tasks.MAX_PROPOSALS


class TestValidatePlan:
    def test_accepts_a_good_payload(self):
        data = {"tasks": [{"title": "Build beds", "category": "infrastructure",
                           "tier": "high", "evidence": "gap:no_beds",
                           "action": "ensure-beds", "rationale": "no beds",
                           "lesson_ids": ["L-0001"]}]}
        out, errors = tasks.validate_plan(data, {"ensure-beds"})
        assert errors == []
        assert out[0]["action"] == "ensure-beds"
        assert out[0]["category"] == "infrastructure"

    def test_rejects_unknown_action_and_reports_it(self):
        out, errors = tasks.validate_plan(
            {"tasks": [{"title": "x", "action": "make_nukes"}]}, {"ensure-beds"})
        assert any("unknown action 'make_nukes'" in e for e in errors)
        assert out[0]["action"] == ""

    def test_rejects_garbage(self):
        assert tasks.validate_plan("nope", set())[1] == ["proposal is not an object"]
        assert tasks.validate_plan({}, set())[1] == ["proposal has no 'tasks' list"]

    def test_skips_tasks_without_a_title(self):
        out, errors = tasks.validate_plan(
            {"tasks": [{"title": ""}, {"title": "  "}, {"title": "ok"}]}, set())
        assert len(out) == 1
        assert len(errors) == 2

    def test_bad_category_and_tier_are_repaired(self):
        out, _ = tasks.validate_plan(
            {"tasks": [{"title": "t", "category": "spaceships", "tier": "whenever"}]},
            set())
        assert out[0]["category"] == "other"
        assert out[0]["tier"] == "normal"

    def test_non_list_lesson_ids_are_dropped(self):
        out, errors = tasks.validate_plan(
            {"tasks": [{"title": "t", "lesson_ids": "L-0001"}]}, set())
        assert out[0]["lesson_ids"] == []
        assert any("lesson_ids must be a list" in error for error in errors)

    def test_invalid_and_unknown_lesson_ids_are_rejected_and_cleared(self):
        out, errors = tasks.validate_plan(
            {"tasks": [{"title": "t", "lesson_ids": [
                "L-0001", "L-1", "L-9999", None, "L-0001"]}]},
            set(), lessons=[{"id": "L-0001", "title": "Real lesson"}])
        assert out[0]["lesson_ids"] == ["L-0001"]
        assert sum("invalid or unknown lesson id" in error for error in errors) == 3

    def test_limit_is_honoured(self):
        data = {"tasks": [{"title": f"t{i}"} for i in range(9)]}
        out, _ = tasks.validate_plan(data, set(), limit=3)
        assert len(out) == 3


# --------------------------------------------------------------------------
# the planner turn
# --------------------------------------------------------------------------

class TestReflect:
    def _inputs(self, gaps=None, board=None, generate=False):
        return {
            "summary": {"colonist_count": 2},
            "alerts": [{"message": "Raid incoming"}],
            "lessons": [{"id": "L-0001", "title": "Wall early"}],
            "board": board or [],
            "gaps": gaps or [_gap("no_beds")],
            "action_vocabulary": {"ensure-beds", "add_bill"},
            "generate": generate,
        }

    def test_no_llm_uses_the_ranker(self):
        result = tasks.reflect(**self._inputs(generate=False))
        assert result["source"] == "fallback"
        assert result["tasks"][0]["evidence"] == "gap:no_beds"
        assert result["plan"].startswith("Plan: 1.")

    def test_llm_payload_is_used_when_valid(self):
        args = self._inputs()
        args["generate"] = lambda prompt: json.dumps({"tasks": [
            {"title": "Expand the bedroom", "category": "housing", "tier": "normal",
             "evidence": "housing:bedroom", "action": "",
             "rationale": "mood", "lesson_ids": ["L-0001"]}]})

        result = tasks.reflect(**args)
        assert result["source"] == "llm"
        assert result["errors"] == []
        assert result["tasks"][0]["title"] == "Expand the bedroom"

    def test_prompt_carries_the_action_vocabulary(self):
        seen = {}

        def generate(prompt):
            seen["prompt"] = prompt
            return '{"tasks": []}'

        args = self._inputs()
        args["generate"] = generate
        tasks.reflect(**args)
        assert "ensure-beds" in seen["prompt"]
        assert "no_beds" in seen["prompt"]
        assert "L-0001" in seen["prompt"]
        assert "Wall early" in seen["prompt"]

    def test_fabricated_lesson_lineage_is_cleared(self):
        args = self._inputs()
        args["generate"] = lambda prompt: json.dumps({"tasks": [
            {"title": "Build beds", "action": "ensure-beds",
             "lesson_ids": ["L-9999"]}]})
        result = tasks.reflect(**args)
        assert result["source"] == "llm"
        assert result["tasks"][0]["lesson_ids"] == []
        assert any("unknown lesson id 'L-9999'" in error
                   for error in result["errors"])

    def test_fallback_advice_cannot_persist_fabricated_lineage(self):
        args = self._inputs(generate=False)
        args["advice"] = [{"action": "Research electricity",
                           "lesson_id": "L-9999"}]
        result = tasks.reflect(**args)
        research = next(task for task in result["tasks"]
                        if task["title"] == "Research electricity")
        assert research["action"] == "set_research"
        assert research["lesson_ids"] == []

    def test_bad_json_falls_back(self):
        args = self._inputs()
        args["generate"] = lambda prompt: "I would build many beds, m'lord."
        result = tasks.reflect(**args)
        assert result["source"] == "fallback"
        assert result["tasks"]

    def test_fenced_json_is_accepted(self):
        args = self._inputs()
        args["generate"] = lambda prompt: (
            "```json\n" + json.dumps({"tasks": [{"title": "Fenced"}]}) + "\n```")
        result = tasks.reflect(**args)
        assert result["source"] == "llm"
        assert result["tasks"][0]["title"] == "Fenced"

    def test_llm_outage_never_raises(self):
        args = self._inputs()

        def boom(prompt):
            raise RuntimeError("ollama is down")

        args["generate"] = boom
        result = tasks.reflect(**args)
        assert result["source"] == "fallback"
        assert "ollama is down" in result["errors"][0]

    def test_schema_violation_is_repaired_not_trusted(self):
        args = self._inputs()
        args["generate"] = lambda prompt: json.dumps({"tasks": [
            {"title": "Invent a tool", "action": "make_nukes"}]})
        result = tasks.reflect(**args)
        # The task survives (it is a real observation), the fabricated tool does not.
        assert any("unknown action 'make_nukes'" in e for e in result["errors"])
        assert result["tasks"][0]["action"] == ""

    def test_nothing_usable_falls_back(self):
        args = self._inputs()
        args["generate"] = lambda prompt: json.dumps({"tasks": [{"tier": "high"}]})
        result = tasks.reflect(**args)
        assert result["source"] == "fallback"
        assert any("missing title" in e for e in result["errors"])


class TestApplyPlan:
    def test_auto_resolves_before_merging(self):
        # The gap cleared, but the same turn re-proposed it: the closed task
        # must stay closed (auto-resolution runs first, merge never reopens).
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        board, stats = tasks.apply_plan(board, {"tasks": [_gap("no_beds")]},
                                        known_actions={"ensure-beds"}, gaps=[])
        assert stats["resolved"] == 1
        assert stats["updated"] == 0
        assert board[0].status == tasks.STATUS_RESOLVED

    def test_updates_in_place_when_the_gap_persists(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds", tier="normal")]
        board, stats = tasks.apply_plan(
            board, {"tasks": [_gap("no_beds", action="ensure-beds")]},
            known_actions={"ensure-beds"}, gaps=[_gap("no_beds")])
        assert stats == {"added": 0, "updated": 1, "resolved": 0,
                         "source": None, "errors": []}
        assert board[0].status == tasks.STATUS_OPEN
        assert board[0].action == "ensure-beds"
        assert board[0].tier == "high"

    def test_gap_task_closes_when_the_gap_clears(self):
        board = [tasks.make_task("Build beds", category="infrastructure",
                                 evidence="gap:no_beds")]
        board, stats = tasks.apply_plan(board, {"tasks": [_gap("no_stockpile")]},
                                       gaps=[])
        assert stats["resolved"] == 1
        assert board[0].status == tasks.STATUS_RESOLVED

    def test_stats_report_the_source(self):
        board, stats = tasks.apply_plan(
            [], {"tasks": [], "source": "llm"}, gaps=[])
        assert stats["source"] == "llm"
        assert stats["added"] == 0


class FakeClient:
    """Records every call the transport would have made."""

    def __init__(self, result=None):
        self.result = result if result is not None else {"ok": True}
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments or {}))
        return self.result


class TestDispatchPlan:
    def _board(self, action, arguments=None):
        return [tasks.make_task("do the thing", category="infrastructure",
                                evidence="gap:no_beds", action=action,
                                arguments=arguments)]

    def test_a_build_task_with_no_target_is_never_sent(self):
        # The shape an LLM emits for "build a cooler": a def and no cell. The
        # game rejects it, so the task read as dispatched and nothing was built.
        reg = CapabilityRegistry(
            tools=[{"name": "build", "inputSchema": {
                "type": "object",
                "properties": {"def": {}, "x": {}, "z": {},
                               "minX": {}, "minZ": {}},
            }}],
            policy={"allow": ["build"]})
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("build", {"def": "Cooler"}),
                                   registry=reg, client=client,
                                   dry_run=False, kill=False)
        # Only the vocabulary reads (which Architect defs exist) may have gone
        # out; the build itself never did.
        assert not any(name == "build" for name, _ in client.calls)
        assert rows[0]["executed"] is False
        assert "missing required arguments" in rows[0]["skipped_reason"]
        assert "x+z" in rows[0]["skipped_reason"]

    def test_build_at_the_origin_is_a_valid_target(self, monkeypatch):
        monkeypatch.setattr(tasks, "build_defs", lambda client: {"Cooler": "Cooler"})
        reg = CapabilityRegistry(
            tools=[{"name": "build", "inputSchema": {
                "type": "object",
                "properties": {"def": {}, "x": {}, "z": {}},
            }}],
            policy={"allow": ["build"]})
        client = FakeClient()
        arguments = {"def": "Cooler", "x": 0, "z": 0}
        rows = tasks.dispatch_plan(self._board("build", arguments),
                                   registry=reg, client=client,
                                   dry_run=False, kill=False)
        assert rows[0]["executed"] is True
        assert client.calls == [("build", arguments)]

    def test_forbidden_tool_is_skipped(self):
        reg = _registry()
        rows = tasks.dispatch_plan(self._board("save_game"), registry=reg, budget=4)
        assert rows[0]["skipped_reason"] == "policy_forbidden"
        assert rows[0]["executed"] is False

    def test_human_window_defers(self):
        reg = _registry()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   human_recent=True, dry_run=False, kill=False)
        assert rows[0]["skipped_reason"] == "human_window"

    def test_kill_switch_defers(self):
        reg = _registry()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   kill=True, dry_run=False)
        assert rows[0]["skipped_reason"] == "kill_switch"

    def test_dry_run_sends_nothing_to_the_game(self):
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=True, kill=False)
        assert client.calls == []
        assert rows[0]["skipped_reason"] == "dry_run"
        assert rows[0]["dry_run"] is True
        assert rows[0]["executed"] is False

    def test_live_write_calls_the_transport(self):
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False)
        assert [name for name, _ in client.calls] == ["add_bill"]
        assert rows[0]["executed"] is True
        assert rows[0]["dry_run"] is False

    def test_unknown_actions_are_never_dispatched(self):
        reg = _registry()
        client = FakeClient()
        assert tasks.dispatch_plan(self._board("make_nukes"), registry=reg,
                                   client=client) == []
        assert tasks.dispatch_plan(self._board(""), registry=reg, client=client) == []
        assert client.calls == []

    def test_tasks_without_an_action_are_skipped(self):
        board = [tasks.make_task("advice only", evidence="advice:1")]
        assert tasks.dispatch_plan(board, registry=_registry()) == []

    def test_recipe_action_runs_the_recipe(self, tmp_path):
        reg = _registry()
        client = FakeClient({"groups": [], "things": []})
        rows = tasks.dispatch_plan(self._board("ensure-beds"), registry=reg,
                                   client=client, recipes_dir=_recipe_dir(tmp_path),
                                   dry_run=True, kill=False)
        assert rows[0]["kind"] == "recipe"
        assert rows[0]["action"] == "ensure-beds"
        assert rows[0]["skipped_reason"] == "dry_run"
        assert rows[0]["intents"], "a dry-run recipe should report what it would do"

    def test_recipe_row_reports_the_recipes_own_policy(self, tmp_path):
        """Hardcoding "allow" made the policy_forbidden branch unreachable for
        recipes, so the ledger claimed a policy the run never had.

        All five shipped recipes declare ``policy: allow`` (see
        memory/capabilities/recipes/), so the defaulted row happened to be
        right for them and wrong for every dry-run proposal.
        """
        reg = _registry()
        # The fixture recipe is dry-run; the shipped ones are allow.
        rows = tasks.dispatch_plan(self._board("ensure-beds"), registry=reg,
                                   recipes_dir=_recipe_dir(tmp_path),
                                   dry_run=True, kill=False)
        assert rows[0]["kind"] == "recipe"
        assert rows[0]["policy"] == "dry-run"
        (tmp_path / "recipes" / "survey-map.yaml").write_text(
            "version: 1\nid: survey-map\npolicy: allow\nsteps:\n  - fail: no\n",
            encoding="utf-8")
        allowed = tasks.dispatch_plan(self._board("survey-map"), registry=reg,
                                      recipes_dir=str(tmp_path / "recipes"),
                                      dry_run=True, kill=False)
        assert allowed
        assert allowed[0]["policy"] == "allow"
        # The committed store really is all-allow, so the ledger can be checked
        # against it without a fixture.
        shipped = recipes_of_store()
        assert set(shipped) == {"ensure-beds", "ensure-cooking-bill",
                                "ensure-stockpile", "ensure-freezer",
                                "ensure-walls", "ensure-power",
                                "survey-map"}
        assert all(r.policy == "allow" for r in shipped.values())

    def test_a_failed_dispatch_says_so_instead_of_blaming_policy(self):
        reg = _registry()
        client = FakeClient({"error": "server said no"})
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False)
        assert rows[0]["executed"] is False
        assert rows[0]["skipped_reason"] == "server said no"
        assert rows[0]["skipped_reason"] != "policy_dry_run"

    def test_the_operators_pause_defers_the_planner(self, monkeypatch, tmp_path):
        """`reflex pause` suspends sidecar actions, and the planner writes to
        the game through the same machinery."""
        pause_file = tmp_path / "reflex_pause.json"
        pause_file.write_text('{"day": "3rd of Aprimay, 5500"}', encoding="utf-8")
        monkeypatch.setattr(config, "REFLEX_PAUSE_FILE", str(pause_file))
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False,
                                   current_day="3rd of Aprimay, 5500")
        assert client.calls == []
        assert rows[0]["skipped_reason"] == "paused"

    def test_a_pause_from_a_past_day_has_expired(self, monkeypatch, tmp_path):
        pause_file = tmp_path / "reflex_pause.json"
        pause_file.write_text('{"day": "2nd of Aprimay, 5500"}', encoding="utf-8")
        monkeypatch.setattr(config, "REFLEX_PAUSE_FILE", str(pause_file))
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False,
                                   current_day="3rd of Aprimay, 5500")
        assert rows[0]["executed"] is True
        assert client.calls == [("add_bill", {})]

    def test_an_indefinite_pause_holds_forever(self, monkeypatch, tmp_path):
        pause_file = tmp_path / "reflex_pause.json"
        pause_file.write_text('{"day": null}', encoding="utf-8")
        monkeypatch.setattr(config, "REFLEX_PAUSE_FILE", str(pause_file))
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False,
                                   current_day="9th of Aprimay, 5500")
        assert client.calls == []
        assert rows[0]["skipped_reason"] == "paused"

    def test_dispatch_budget_limits_a_turn(self):
        reg = _registry()
        board = [tasks.make_task(f"task {i}", evidence=f"e:{i}", action="add_bill")
                 for i in range(5)]
        rows = tasks.dispatch_plan(board, registry=reg, budget=2, dry_run=True,
                                   kill=False)
        assert len(rows) == 2

    def test_every_attempt_is_audited(self, active_run, tmp_path):
        reg = _registry()
        audit = tmp_path / "actions.jsonl"
        tasks.dispatch_plan(self._board("save_game"), registry=reg, budget=1,
                            audit_path=str(audit))
        rows = [json.loads(line) for line in
                audit.read_text(encoding="utf-8").splitlines()]
        assert rows[0]["actor"] == "planner"
        assert rows[0]["task_id"]

    def test_failed_write_counts_as_an_attempt(self):
        reg = _registry()
        board = self._board("add_bill")
        rows = tasks.dispatch_plan(board, registry=reg,
                                   client=FakeClient({"error": "nope"}),
                                   dry_run=False, kill=False)
        assert rows[0]["executed"] is False
        assert board[0].retry_count == 1

    def test_retry_cap_closes_a_task_the_sidecar_keeps_failing(self):
        reg = _registry()
        board = self._board("add_bill")
        for _ in range(tasks.RETRY_CAP):
            tasks.dispatch_plan(board, registry=reg,
                                client=FakeClient({"error": "nope"}),
                                dry_run=False, kill=False)
        assert board[0].status == tasks.STATUS_EXPIRED

    def test_human_recent_default_reads_the_gate(self, monkeypatch, tmp_path):
        human_file = tmp_path / "human.json"
        human_file.write_text(
            json.dumps({"timestamp": datetime.now().isoformat()}), encoding="utf-8"
        )
        monkeypatch.setattr(config, "HUMAN_ACTION_FILE", str(human_file))
        reg = _registry()
        client = FakeClient()
        rows = tasks.dispatch_plan(self._board("add_bill"), registry=reg,
                                   client=client, dry_run=False, kill=False)
        assert client.calls == []
        assert rows[0]["skipped_reason"] == "human_window"
        assert rows[0]["executed"] is False


class TestActionVocabulary:
    def test_action_vocabulary_excludes_reads_and_forbidden(self, tmp_path):
        vocabulary = tasks.action_vocabulary(_registry(), recipes_dir=_recipe_dir(tmp_path))
        assert "add_bill" in vocabulary       # an allowed write
        assert "ensure-beds" in vocabulary    # a recipe id
        assert "get_status" not in vocabulary  # reads are not work
        assert "save_game" not in vocabulary   # forbidden, never dispatchable

    def test_empty_registry_still_lists_recipes(self, tmp_path):
        assert "ensure-beds" in tasks.action_vocabulary(
            None, recipes_dir=_recipe_dir(tmp_path))

    def test_missing_recipes_dir_is_tolerated(self):
        vocabulary = tasks.action_vocabulary(_registry(), recipes_dir=str(
            "no" + "-such-dir"))
        assert "add_bill" in vocabulary


def test_module_exports_are_importable():
    """__all__ must stay in sync: every name a caller may import really exists."""
    for name in tasks.__all__:
        assert hasattr(tasks, name), name
