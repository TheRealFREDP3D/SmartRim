"""Planner wiring in the poll loop (Phase 4).

The planner is two halves with one rule: ``reflect`` runs off the loop and only
computes; the loop applies the result and stays the single writer to the board.
"""

import json
import os
import time

from smartrim import capability_store, config, monitor, survey, tasks
from smartrim import registry as capability_registry
from smartrim.registry import CapabilityRegistry
from tests.test_phase1 import FakeClient


def _snapshot(hour=6):
    return {
        "status": {"colonistCount": 2, "daysPassed": 2, "loaded": True,
                   "programState": "Playing"},
        "conditions": {"date": "3rd of Aprimay, 5500", "hour": hour},
        "colonists": {"colonists": [{"name": "A", "mood": 80, "health": 100}]},
        "resources": {"resources": [
            {"defName": "MealSimple", "count": 20},
            {"defName": "WoodLog", "count": 100}
        ]},
        "alerts": {"activeAlerts": []},
        "research": {},
    }


class _RecordingClient(FakeClient):
    """Real poll-loop client with detailed write-call recording."""

    def __init__(self, snapshot):
        super().__init__(snapshot)
        self.detailed_calls = []

    def call_tool(self, name, arguments=None):
        self.detailed_calls.append((name, arguments or {}))
        if name in {"add_bill", "build", "set_speed", "say"}:
            return {"ok": True}
        return super().call_tool(name, arguments)

    @property
    def write_calls(self):
        return [call for call in self.detailed_calls if call[0] in {
            "add_bill", "build", "set_speed", "say"
        }]


def _dispatch_registry():
    tools = [
        {"name": name, "inputSchema": {"type": "object", "properties": {}}}
        for name in ("list_things", "list_colonists", "list_zones",
                     "add_bill", "build", "save_game")
    ]
    return CapabilityRegistry(
        tools=tools,
        policy={"allow": ["add_bill", "build"], "forbid": ["save_game"]},
    )


def _proposal_registry():
    """A catalog that can actually validate a build-a-spot recipe."""
    tools = [
        {"name": "list_things", "inputSchema": {"type": "object", "properties": {
            "category": {"type": "string", "enum": ["all", "building"]}}}},
        {"name": "list_colonists", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "list_zones", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "add_bill", "inputSchema": {"type": "object", "properties": {}}},
        {"name": "build", "inputSchema": {"type": "object", "properties": {
            "def": {}, "x": {}, "z": {}, "stuff": {}}}},
        {"name": "save_game", "inputSchema": {"type": "object", "properties": {}}},
    ]
    return CapabilityRegistry(tools=tools, policy={"allow": ["build", "add_bill"],
                                                   "forbid": ["save_game"]})





def _planner_on(monkeypatch, **flags):
    monkeypatch.setattr(monitor, "TASK_BOARD", True)
    monkeypatch.setattr(monitor, "PLANNER_EVERY_POLLS", flags.get("every", 1))
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    monkeypatch.setattr(monitor, "_counselor", None)
    # The daily say shares the single background worker: take it out of the way
    # so these tests measure the planner, not the LLM-backed daily message.
    monkeypatch.setattr(monitor, "_say_daily_message", lambda *a, **kw: True)
    # No LLM in the test environment: reflect falls back to the deterministic
    # ranker (the same path a dead provider takes).
    monkeypatch.setattr(tasks, "_default_generate", lambda: None)


def test_board_off_means_no_planner_work(monkeypatch):
    monkeypatch.setattr(monitor, "TASK_BOARD", False)
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    config.write_active_run("run-planner-off")
    state = monitor.PollResult()

    for _ in range(3):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=5)

    assert state.planner_future is None
    assert state.planner_inputs is None
    assert tasks.load_board() == []


def test_reflect_runs_off_the_loop(monkeypatch):
    """The LLM turn is queued, not run inline: poll_once must not wait on it."""
    _planner_on(monkeypatch)
    monkeypatch.setattr(tasks, "reflect", _never_reflect)
    config.write_active_run("run-planner")
    state = monitor.PollResult()

    state = monitor.poll_once(FakeClient(_snapshot()), state)

    assert state.planner_future is not None          # queued
    monitor.drain_background(timeout=5)


def _never_reflect(*args, **kwargs):  # pragma: no cover - must not run inline
    raise AssertionError("reflect must run in the background pool")


def test_a_slow_reflect_turn_does_not_block_the_loop(monkeypatch):
    """The LLM call belongs off the poll loop: the reflex must not wait on it."""
    _planner_on(monkeypatch)

    def slow(prompt):
        time.sleep(0.6)
        return '{"tasks": []}'

    monkeypatch.setattr(tasks, "_default_generate", lambda: slow)
    config.write_active_run("run-planner-slow")
    state = monitor.PollResult()

    started = time.monotonic()
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    elapsed = time.monotonic() - started

    assert elapsed < 0.5, f"poll_once waited on the planner ({elapsed:.2f}s)"
    monitor.drain_background(timeout=5)
    assert state.planner_future is not None


def test_loop_applies_the_result_and_writes_the_board(monkeypatch):
    _planner_on(monkeypatch)
    said = []
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: said.append(t))
    config.write_active_run("run-planner")
    state = monitor.PollResult()

    for _ in range(2):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=5)

    board = tasks.load_board()
    # The board must contain infrastructure gaps (beds, walls, stockpile, power)
    # and may contain others depending on the snapshot. At minimum infrastructure.
    assert {t.category for t in board} >= {"infrastructure"}
    # Gap tasks must carry the recipe that fixes them.
    assert any(t.action for t in board), "gap tasks need their recipe action"
    assert state.last_plan_top is not None
    # The plan say is throttled to a change of top task: one say, not two.
    assert len(said) == 1
    assert said[0].startswith("Plan: 1.")


def test_top_task_change_but_not_every_poll_says(monkeypatch):
    _planner_on(monkeypatch)
    said = []
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: said.append(t))
    config.write_active_run("run-planner")
    state = monitor.PollResult()

    for _ in range(4):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=5)

    assert len(said) == 1, f"same top task must not re-say the plan: {said}"


def test_planner_apply_failure_never_kills_the_loop(monkeypatch):
    _planner_on(monkeypatch)
    config.write_active_run("run-planner")

    def boom(*args, **kwargs):
        raise RuntimeError("board is corrupt")

    monkeypatch.setattr(tasks, "apply_plan", boom)
    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=5)
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    assert state.poll_count >= 2
    assert state.planner_future is not None      # the loop keeps submitting


def test_observe_only_planner_never_dispatches_writes(monkeypatch):
    _planner_on(monkeypatch)  # deliberately leaves the production observe-only gate on
    monkeypatch.setattr(monitor, "_survey", None)
    monkeypatch.setattr(config, "RUN_ID", "run-planner-observe")
    config.write_active_run("run-planner-observe")
    monkeypatch.setattr(capability_registry, "get_default", _dispatch_registry)
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    client = _RecordingClient(_snapshot())

    state = monitor.PollResult()
    for _ in range(2):
        state = monitor.poll_once(client, state)
        monitor.drain_background(timeout=5)

    assert client.write_calls == []
    audit = config.run_file("actions.jsonl")
    rows = [json.loads(line) for line in open(audit, encoding="utf-8")] \
        if audit and os.path.exists(audit) else []
    assert not [row for row in rows if row.get("actor") == "planner"]
    assert tasks.load_board()


def test_a_dispatched_task_keeps_its_state_on_the_board(monkeypatch):
    """Dispatch bookkeeping must reach the file through the real registry gate."""
    _planner_on(monkeypatch)
    monkeypatch.setattr(monitor, "_survey", None)
    monkeypatch.setattr(config, "RUN_ID", "run-planner-persist")
    config.write_active_run("run-planner-persist")
    monkeypatch.setattr(capability_registry, "get_default", _dispatch_registry)
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    monkeypatch.setenv("REFLEX_KILL", "0")
    monkeypatch.setenv("REFLEX_DRY_RUN", "0")
    client = _RecordingClient(_snapshot())

    state = monitor.PollResult()
    for _ in range(2):  # observe-only while the deterministic ranker opens tasks
        state = monitor.poll_once(client, state)
        monitor.drain_background(timeout=5)
    board = tasks.load_board()
    open_tasks = [task for task in board if task.status == tasks.STATUS_OPEN]
    assert open_tasks, "the deterministic ranker must have opened some tasks"
    target = open_tasks[0]
    target.action = "add_bill"
    target.arguments = {}
    tasks.save_board([target])

    # Keep the finished reflection so _apply_planner reaches its dispatch half,
    # but replace only its merge result to isolate one real registry dispatch.
    monkeypatch.setattr(
        tasks, "apply_plan",
        lambda *args, **kwargs: ([target], {"source": "test", "errors": []}),
    )
    monkeypatch.setattr(monitor, "PLANNER_EVERY_POLLS", 999)
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    state = monitor.poll_once(client, state)
    monitor.drain_background(timeout=5)

    saved = tasks.load_board()
    dispatched = [task for task in saved if task.action == "add_bill" and task.executed]
    assert dispatched, (
        "a task the planner dispatched must persist executed=True, otherwise "
        f"task_verdict reports it as 'expired': {[(task.action, task.executed) for task in saved]}"
    )
    assert all(task.retry_count >= 1 for task in dispatched)
    assert client.write_calls == [("add_bill", {})]
    audit = config.run_file("actions.jsonl")
    rows = [json.loads(line) for line in open(audit, encoding="utf-8")]
    central_rows = [row for row in rows if row.get("actor") == "planner" and "tool" in row]
    task_rows = [row for row in rows if row.get("actor") == "planner" and "task_id" in row]
    assert len(central_rows) == 1
    assert central_rows[0]["tool"] == "add_bill"
    assert central_rows[0]["executed"] is True
    assert central_rows[0]["correlation_id"] == target.id
    assert len(task_rows) == 1
    assert task_rows[0]["action"] == "add_bill"


GOOD_RECIPE = """version: 1
id: ensure-meditation-spot
description: Build a meditation spot when a colonist has none.
policy: dry-run
tools: [list_things, list_colonists, list_zones, build]
guards:
  - count(colonists()) > 0
steps:
  - set: c = center()
  - if: c == null
    then:
      - fail: cannot locate the colony centre
  - call: build
    args:
      def: MeditationSpot
      x: "${c.x + 1}"
      z: "${c.z + 1}"
      stuff: WoodLog
"""


def test_a_gap_with_no_capability_becomes_a_proposal(monkeypatch, tmp_path):
    """Phase 5 tail: the loop asks for a capability instead of giving up."""
    _planner_on(monkeypatch)
    monkeypatch.setattr(monitor, "_survey", None)
    monkeypatch.setattr(config, "CAPABILITY_PENDING_DIR", str(tmp_path / "pending"))
    monkeypatch.setattr(config, "RECIPES_DIR", str(tmp_path / "recipes"))
    monkeypatch.setattr(capability_registry, "get_default", lambda: _proposal_registry())
    monkeypatch.setattr(tasks, "_default_generate",
                        lambda: (lambda prompt: GOOD_RECIPE))
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    config.write_active_run("run-planner-propose")
    state = monitor.PollResult()

    for _ in range(2):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=10)

    parked = capability_store.list_proposals()
    # no_power and food/health gaps have no recipe; the ones that do must not
    # produce a proposal.
    assert {p.id for p in parked} == {"ensure-meditation-spot"}
    assert all(p.ok for p in parked)
    assert parked[0].proposed_by == "planner"

    # A second turn must not re-ask for the same gap.
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)
    assert len(capability_store.list_proposals()) == 1


def test_a_gap_with_a_capability_is_not_proposed(monkeypatch, tmp_path):
    """no_beds already has a recipe: proposing another one would be noise."""
    _planner_on(monkeypatch)
    monkeypatch.setattr(monitor, "_survey", None)
    monkeypatch.setattr(config, "CAPABILITY_PENDING_DIR", str(tmp_path / "pending"))
    monkeypatch.setattr(config, "RECIPES_DIR", str(tmp_path / "recipes"))
    monkeypatch.setattr(capability_registry, "get_default", _dispatch_registry)
    monkeypatch.setattr(tasks, "_default_generate",
                        lambda: (lambda prompt: GOOD_RECIPE))
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    monkeypatch.setattr(monitor, "_counselor", _counselor_all_covered())
    config.write_active_run("run-planner-no-gaps")
    state = monitor.PollResult()

    for _ in range(2):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=10)

    assert capability_store.list_proposals() == []


def _counselor_all_covered():
    """A counselor whose game state has no infrastructure gaps at all."""
    return type("Counselor", (), {"game_state": staticmethod(
        lambda: {"beds": [{"id": 1}], "walls": [{"id": 1}],
                 "zones": [{"kind": "stockpile", "id": 1}],
                 "power": {"grids": [{"id": 1}]},
                 "resources": {"WoodLog": 100}})})()


def test_a_finished_task_teaches_a_lesson(monkeypatch):
    """The loop's back half: a resolved+executed task reaches the advice log."""
    _planner_on(monkeypatch)
    config.write_active_run("run-planner-outcomes")
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})

    import json

    from smartrim import outcomes

    # conftest already isolates outcomes.LESSONS_FILE into this test's runtime.
    lesson_file = outcomes.LESSONS_FILE
    with open(lesson_file, "w", encoding="utf-8") as f:
        f.write(json.dumps({
            "id": "L-0099", "title": "Build beds early", "confidence": 0.3,
            "trigger": {"phases": [], "threats": [], "resources": []},
            "recommendation": "Build beds", "rationale": "Rest sooner",
            "source": ["day-1"], "times_applied": 0, "times_helped": 0,
            "times_failed": 0, "status": "active",
        }) + "\n")

    # A board whose gap task already ran and whose evidence has now cleared.
    board = [tasks.make_task("Build beds", category="infrastructure",
                             evidence="gap:no_beds", action="ensure-beds",
                             lesson_ids=["L-0099"], days_passed=3)]
    board[0].status = tasks.STATUS_RESOLVED
    board[0].executed = True
    tasks.save_board(board)

    state = monitor.PollResult()
    for _ in range(2):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=10)

    from smartrim import advice_log

    records = advice_log.read_advice(run_id="run-planner-outcomes")
    planner_rows = [r for r in records if r["trigger"] == "planner"]
    assert [r["status"] for r in planner_rows] == ["helped"]
    assert planner_rows[0]["linked_lessons"] == ["L-0099"]
    lesson = json.loads(open(lesson_file, encoding="utf-8").read().strip())
    assert lesson["times_helped"] == 1

    # And the board remembers it was written, so the next roll does not repeat it.
    reloaded = {t.id: t for t in tasks.load_board()}
    assert reloaded[board[0].id].outcome_logged is True


def test_a_day_roll_writes_one_survey(monkeypatch):
    """Phase A: the loop surveys once per day, off the poll loop."""
    _planner_on(monkeypatch)
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    config.write_active_run("run-survey-monitor")
    monkeypatch.setattr(config, "RUN_ID", "run-survey-monitor")
    monkeypatch.setattr(tasks, "board_file", lambda *a, **kw: None)
    monkeypatch.setattr(survey, "build_survey",
                        lambda client=None, day=None: {
                            "available": True, "day": 3, "sections": {},
                            "gaps": [], "timestamp": "2026-11-07T00:00:00"})

    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)

    assert survey.latest_survey()["day"] == 3
    # A second poll on the same day must not survey again.
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)
    assert len(survey.load_surveys()) == 1


def test_a_day_roll_survey_failure_never_kills_the_loop(monkeypatch):
    _planner_on(monkeypatch)
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    config.write_active_run("run-survey-fail")
    monkeypatch.setattr(config, "RUN_ID", "run-survey-fail")
    monkeypatch.setattr(tasks, "board_file", lambda *a, **kw: None)

    def boom(client=None, day=None):
        raise OSError("game closed")

    monkeypatch.setattr(survey, "build_survey", boom)
    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)
    assert state.poll_count >= 1
    assert survey.load_surveys() == []


def test_survey_findings_reach_the_planner_gaps(monkeypatch):
    """Phase B: a spatial finding becomes task evidence on the next turn."""
    _planner_on(monkeypatch)
    config.write_active_run("run-survey-gaps")
    monkeypatch.setattr(config, "RUN_ID", "run-survey-gaps")
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: {})
    monkeypatch.setattr(capability_registry, "get_default", _dispatch_registry)
    monkeypatch.setattr(survey, "latest_survey", lambda run_id=None: {
        "available": True, "day": 2, "sections": {
            "freezer": {"has_freezer": False, "available": True},
        },
        "gaps": [{"title": "No cooler on map - no way to keep food from spoiling",
                  "category": "food", "tier": "high",
                  "evidence": "survey:no_freezer", "action": "survey-map",
                  "rationale": "From the 2 survey.", "kind": "gap"}],
    })

    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)

    evidence = {g["evidence"] for g in state.planner_inputs["gaps"]}
    assert "survey:no_freezer" in evidence
    state = monitor.poll_once(FakeClient(_snapshot()), state)
    monitor.drain_background(timeout=10)

    board = tasks.load_board()
    assert any(t.evidence == "survey:no_freezer" for t in board), \
        "a survey finding must land on the board"


def test_planner_inputs_carry_the_gap_evidence(monkeypatch):
    _planner_on(monkeypatch)
    config.write_active_run("run-planner-inputs")
    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)

    pending = state.planner_inputs
    assert pending and pending["gaps"]
    assert "gap:no_beds" in {g["evidence"] for g in pending["gaps"]}
    assert pending["vocabulary"] is not None
    assert pending["board"] == []
    monitor.drain_background(timeout=5)


def test_say_thoughts_is_subsumed_by_the_plan(monkeypatch):
    _planner_on(monkeypatch)
    # Poll 1 rolls the day and queues a survey; poll 2 would then read it back
    # and add survey:* gaps to the same plan (and their order is a race with the
    # background worker), so remove the survey from this test entirely. The
    # survey-to-planner path has its own tests below.
    monkeypatch.setattr(monitor, "_survey", None)
    monkeypatch.setattr(monitor, "SAY_THOUGHTS", True)
    seen = []
    monkeypatch.setattr(monitor, "_say_thoughts", lambda *a, **kw: seen.append("thoughts"))
    monkeypatch.setattr(monitor, "_say_visible", lambda c, t: seen.append(t))
    config.write_active_run("run-planner-say")
    state = monitor.PollResult()

    for _ in range(2):
        state = monitor.poll_once(FakeClient(_snapshot()), state)
        monitor.drain_background(timeout=5)

    # Only actionable tasks are announced: "Food supply under 2 days" has no
    # action (there is no food recipe to dispatch), and a plan line a colonist
    # cannot act on is exactly the "advice nobody reacts to" the operator
    # complained about. It stays on the board as advice.
    assert seen == [(
        "Plan: 1. No beds on map — build beds for colonists; "
        "2. No walls on map — build a choke line; "
        "3. No stockpile zone — designate one")]


def test_plan_loads_from_the_run_directory(monkeypatch):
    """A restart must see the board the previous process wrote."""
    _planner_on(monkeypatch)
    config.write_active_run("run-planner-restart")
    board = [tasks.make_task("Build beds", category="infrastructure",
                             evidence="gap:no_beds", action="ensure-beds")]
    tasks.save_board(board)

    state = monitor.PollResult()
    state = monitor.poll_once(FakeClient(_snapshot()), state)

    assert [t.id for t in state.planner_inputs["board"]] == [t.id for t in board]
    monitor.drain_background(timeout=5)
