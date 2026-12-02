"""Phase 1 task lifecycle contract tests (Python-side).

These tests validate the Python client/UI/monitor behavior against the Phase 1
task-stream contract using fake mod clients. They do not execute the C# mod.

Covers:
- planner push remains planner-scoped snapshot (does not erase player tasks in mod model)
- player task accept/reject/dismiss wrappers forward correctly
- lifecycle drain projects task events to lifecycle_log and advice_log
- candidate creation is dedupe-safe
"""

from smartrim import advice_log, config, lifecycle_log, monitor
from smartrim.in_game_ui import InGameUI


class FakePhase1Mod:
    """Minimal fake mod implementing the Phase 1 task contract."""

    ALLOWED_STATES = frozenset({"candidate", "active", "verify_pending", "resolved", "unrelated", "dismissed", "expired"})

    def __init__(self):
        self.calls = []
        self.planner_tasks = []
        self.player_tasks: dict[str, dict] = {}
        self.events = []
        self.plan = ""

    def push_tasks(self, tasks, plan=""):
        self.calls.append({"method": "tasks.push", "tasks": list(tasks), "plan": plan})
        self.planner_tasks = list(tasks)
        self.plan = plan
        return True

    def get_tasks(self):
        merged = list(self.player_tasks.values()) + list(self.planner_tasks)
        return {
            "tasks": merged,
            "count": len(merged),
            "plannerCount": len(self.planner_tasks),
            "playerCount": len(self.player_tasks),
            "plan": self.plan,
        }

    def add_player_task(self, task):
        self.calls.append({"method": "tasks.player.add", "task": dict(task)})
        tid = task.get("id")
        if not tid:
            return {"added": False, "error": "Missing task id"}
        if tid in self.player_tasks:
            return {"added": False, "error": f"Task already exists: {tid}"}
        t = dict(task)
        st = str(t.get("state") or "candidate")
        if st not in self.ALLOWED_STATES:
            return {"added": False, "error": f"Invalid task state: {st}"}
        t["state"] = st
        self.player_tasks[tid] = t
        self.events.append({
            "eventType": "advice.candidate",
            "adviceId": t.get("adviceId", ""),
            "taskId": tid,
            "state": "candidate",
            "previousState": "",
            "actor": "counselor",
            "reportedToTasklist": bool(t.get("reportedToTasklist", False)),
        })
        return {"added": True, "task": dict(t)}

    def update_player_task(self, task_id, patch):
        self.calls.append({"method": "tasks.player.update", "id": task_id, "patch": dict(patch)})
        if task_id not in self.player_tasks:
            return {"updated": False, "error": f"Player task not found: {task_id}"}
        if "state" in patch:
            st = str(patch.get("state") or "")
            if st not in self.ALLOWED_STATES:
                return {"updated": False, "error": f"Invalid task state: {st}"}
        self.player_tasks[task_id].update(patch)
        return {"updated": True, "task": dict(self.player_tasks[task_id])}

    def list_player_tasks(self, state=None):
        items = [dict(t) for t in self.player_tasks.values() if state is None or t.get("state") == state]
        return {"tasks": items, "count": len(items)}

    def clear_tasks(self, scope="all"):
        self.calls.append({"method": "tasks.clear", "scope": scope})
        if scope not in {"all", "planner", "player"}:
            return {"cleared": False, "error": "Invalid scope. Must be all, planner, or player"}
        if scope in {"all", "planner"}:
            self.planner_tasks = []
            self.plan = ""
        if scope in {"all", "player"}:
            self.player_tasks = {}
        return {"cleared": True, "scope": scope}

    def accept_player_task(self, task_id):
        self.calls.append({"method": "tasks.player.accept", "id": task_id})
        if task_id not in self.player_tasks:
            return {"updated": False, "error": "not found"}
        prev = self.player_tasks[task_id].get("state", "")
        self.player_tasks[task_id]["state"] = "active"
        self.player_tasks[task_id]["status"] = "active"
        self.player_tasks[task_id]["reportedToTasklist"] = True
        self.events.append({
            "eventType": "advice.activated",
            "adviceId": self.player_tasks[task_id].get("adviceId", ""),
            "taskId": task_id,
            "state": "active",
            "previousState": prev,
            "actor": "player",
            "reportedToTasklist": True,
        })
        return {"updated": True, "task": dict(self.player_tasks[task_id])}

    def reject_player_task(self, task_id):
        self.calls.append({"method": "tasks.player.reject", "id": task_id})
        if task_id not in self.player_tasks:
            return {"updated": False, "error": "not found"}
        prev = self.player_tasks[task_id].get("state", "")
        self.player_tasks[task_id]["state"] = "dismissed"
        self.player_tasks[task_id]["status"] = "dismissed"
        self.events.append({
            "eventType": "advice.dismissed",
            "adviceId": self.player_tasks[task_id].get("adviceId", ""),
            "taskId": task_id,
            "state": "dismissed",
            "previousState": prev,
            "actor": "player",
            "reportedToTasklist": False,
        })
        return {"updated": True, "task": dict(self.player_tasks[task_id])}

    def dismiss_player_task(self, task_id):
        return self.reject_player_task(task_id)

    def drain_task_events(self, max_events=100):
        self.calls.append({"method": "tasks.events.drain", "max": max_events})
        batch = self.events[:max_events]
        self.events = self.events[max_events:]
        return {"events": batch, "count": len(batch), "remaining": len(self.events)}


def test_planner_push_preserves_player_tasks_contract():
    mod = FakePhase1Mod()
    ui = InGameUI(mod)
    mod.player_tasks["p1"] = {"id": "p1", "title": "Player task", "state": "active", "source": "player"}

    ui.push_task_list([{"id": "plan-1", "title": "Planner task", "status": "open"}], plan="p")

    tasks = mod.get_tasks()
    ids = {t["id"] for t in tasks["tasks"]}
    assert "p1" in ids
    assert "plan-1" in ids
    assert tasks["plannerCount"] == 1
    assert tasks["playerCount"] == 1


def test_accept_reject_drain_lifecycle_projection(tmp_path, monkeypatch):
    run_id = "run-071-adv"
    (tmp_path / "runtime" / run_id).mkdir(parents=True)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "RUN_ID", run_id)
    monkeypatch.setattr(monitor, "RUN_ID", run_id)
    monkeypatch.setattr(advice_log, "ADVICE_DIR", None)
    monkeypatch.setattr(advice_log, "ADVICE_FILE", None)

    advice_log.log_advice(
        run_id=run_id,
        snapshot_day="1st of Aprimay",
        trigger="counselor",
        severity="warning",
        situation="Need beds",
        actions=[{"action": "Build beds"}],
        advice_id="adv-10",
    )

    mod = FakePhase1Mod()
    mod.player_tasks["task-adv-10"] = {
        "id": "task-adv-10", "adviceId": "adv-10", "title": "Build beds", "state": "candidate"
    }

    accepted = mod.accept_player_task("task-adv-10")
    assert accepted["task"]["state"] == "active"
    assert accepted["task"]["reportedToTasklist"] is True

    monitor._drain_task_lifecycle_events(mod)
    events = lifecycle_log.read_events(run_id=run_id)
    assert any(e["event_type"] == "advice.activated" and e["advice_id"] == "adv-10" for e in events)

    rec = advice_log.find_advice_by_id("adv-10")
    assert rec is not None
    assert rec["status"] == "active"

    mod.reject_player_task("task-adv-10")
    monitor._drain_task_lifecycle_events(mod)
    rec2 = advice_log.find_advice_by_id("adv-10")
    assert rec2 is not None
    assert rec2["status"] == "dismissed"


def test_candidate_creation_is_deduped(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    mod = FakePhase1Mod()

    first = monitor._create_advice_candidate(mod, advice_id="adv-d1", title="Build farm", source="counselor")
    second = monitor._create_advice_candidate(mod, advice_id="adv-d1", title="Build farm", source="counselor")

    assert first.get("added") is True
    assert second.get("added") is False
    assert len(mod.player_tasks) == 1

class FakeTask:
    def __init__(self, id, title, status="open", executed=False, category="food", tier="normal", evidence="", action="", rationale=""):
        self.id = id
        self.title = title
        self.status = status
        self.executed = executed
        self.category = category
        self.tier = tier
        self.evidence = evidence
        self.action = action
        self.rationale = rationale


def test_create_planner_candidates_dedupes_and_skips_executed(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    monkeypatch.setattr(monitor, "_tasks", type("T", (), {"rank": staticmethod(lambda board, limit=5: board[:limit])})())
    mod = FakePhase1Mod()
    board = [
        FakeTask("t1", "Build farm", status="open", executed=False, category="food"),
        FakeTask("t2", "Build beds", status="open", executed=True, category="rest"),
        FakeTask("t3", "Fix power", status="resolved", executed=False, category="power"),
    ]

    created = monitor._create_planner_candidates(mod, board, day_label="1st of Aprimay", limit=2)
    assert created == 1
    assert "task-plan-t1" in mod.player_tasks
    assert "task-plan-t2" not in mod.player_tasks
    assert "task-plan-t3" not in mod.player_tasks

    created2 = monitor._create_planner_candidates(mod, board, day_label="1st of Aprimay", limit=2)
    assert created2 == 0

def test_snapshot_diff_candidates_create_and_cooldown(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    mod = FakePhase1Mod()
    state = monitor.PollResult()

    prev = {"food_days": 5.0, "colonist_count": 3, "min_mood": 60}
    curr = {"food_days": 3.5, "colonist_count": 2, "min_mood": 20}
    created = monitor._create_snapshot_diff_candidates(mod, prev, curr, day_label="2nd of Aprimay", state=state)
    assert created >= 1
    ids = set(mod.player_tasks.keys())
    assert any("diff-food_drop-" in i for i in ids)
    assert any("diff-colonist_loss-" in i for i in ids)
    assert any("diff-mood_crash-" in i for i in ids)

    # Cooldown prevents immediate duplicates
    created2 = monitor._create_snapshot_diff_candidates(mod, prev, curr, day_label="3rd of Aprimay", state=state)
    assert created2 == 0

def test_invalid_scope_and_state_contract():
    mod = FakePhase1Mod()
    mod.player_tasks["p1"] = {"id": "p1", "state": "candidate", "title": "t"}
    mod.planner_tasks = [{"id": "pl1", "title": "plan"}]

    bad_scope = mod.clear_tasks("bogus")
    assert bad_scope["cleared"] is False
    assert "invalid scope" in bad_scope["error"].lower()

    planner_only = mod.clear_tasks("planner")
    assert planner_only == {"cleared": True, "scope": "planner"}
    assert mod.player_tasks["p1"]["id"] == "p1"
    assert mod.planner_tasks == []

    bad_add = mod.add_player_task({"id": "p2", "title": "x", "state": "bogus"})
    assert bad_add["added"] is False
    assert "invalid task state" in bad_add["error"].lower()

    bad_update = mod.update_player_task("p1", {"state": "bogus"})
    assert bad_update["updated"] is False
    assert "invalid task state" in bad_update["error"].lower()


def test_tasks_get_merged_shape_contract():
    mod = FakePhase1Mod()
    mod.player_tasks["p1"] = {"id": "p1", "title": "Player", "state": "active"}
    mod.planner_tasks = [{"id": "pl1", "title": "Planner", "status": "open"}]
    mod.plan = "Plan text"

    got = mod.get_tasks()
    assert got["count"] == 2
    assert got["plannerCount"] == 1
    assert got["playerCount"] == 1
    assert got["plan"] == "Plan text"
    ids = {t["id"] for t in got["tasks"]}
    assert ids == {"p1", "pl1"}
