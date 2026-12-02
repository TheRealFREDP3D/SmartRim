"""Task push contract: planner pushes are planner-scoped snapshots.

Phase 1 splits planner/player storage in the mod. Planner push must not erase
player/counselor tasks on the mod side; Python still sends the full planner snapshot.

These tests exercise the Python client/UI wrappers with a fake mod client; they do not
run the C# mod handler.
"""

from smartrim.in_game_ui import InGameUI


class FakeMod:
    def __init__(self):
        self.calls = []
        self.player_tasks: dict[str, dict] = {}

    def push_tasks(self, tasks, plan=""):
        self.calls.append({"method": "tasks.push", "tasks": list(tasks), "plan": plan})
        return True

    def add_player_task(self, task):
        self.calls.append({"method": "tasks.player.add", "task": dict(task)})
        task_id = task.get("id")
        if not task_id:
            return {"added": False, "error": "missing id"}
        if task_id in self.player_tasks:
            return {"added": False, "error": "exists"}
        self.player_tasks[task_id] = dict(task)
        return {"added": True, "task": dict(self.player_tasks[task_id])}

    def update_player_task(self, task_id, patch):
        self.calls.append({"method": "tasks.player.update", "id": task_id, "patch": dict(patch)})
        if task_id not in self.player_tasks:
            return {"updated": False, "error": "not found"}
        self.player_tasks[task_id].update(patch)
        self.player_tasks[task_id]["id"] = task_id
        return {"updated": True, "task": dict(self.player_tasks[task_id])}

    def list_player_tasks(self, state=None):
        self.calls.append({"method": "tasks.player.list", "state": state})
        items = [dict(t) for t in self.player_tasks.values() if state is None or t.get("state") == state]
        return {"tasks": items, "count": len(items)}

    def accept_player_task(self, task_id):
        self.calls.append({"method": "tasks.player.accept", "id": task_id})
        if task_id in self.player_tasks:
            self.player_tasks[task_id]["state"] = "active"
            self.player_tasks[task_id]["reportedToTasklist"] = True
            return {"updated": True, "task": dict(self.player_tasks[task_id])}
        return {"updated": False, "error": "not found"}

    def reject_player_task(self, task_id):
        self.calls.append({"method": "tasks.player.reject", "id": task_id})
        if task_id in self.player_tasks:
            self.player_tasks[task_id]["state"] = "dismissed"
            return {"updated": True, "task": dict(self.player_tasks[task_id])}
        return {"updated": False, "error": "not found"}

    def dismiss_player_task(self, task_id):
        self.calls.append({"method": "tasks.player.dismiss", "id": task_id})
        if task_id in self.player_tasks:
            self.player_tasks[task_id]["state"] = "dismissed"
            return {"updated": True, "task": dict(self.player_tasks[task_id])}
        return {"updated": False, "error": "not found"}

    def drain_task_events(self, max_events=100):
        self.calls.append({"method": "tasks.events.drain", "max": max_events})
        return {"events": [], "count": 0, "remaining": 0}

    def show_message(self, message, msg_type="info"):
        self.calls.append({"method": "show_message", "message": message, "type": msg_type})
        return True


def test_push_task_list_sends_full_planner_snapshot():
    mod = FakeMod()
    ui = InGameUI(mod)
    tasks = [
        {"id": "a", "title": "A", "status": "open"},
        {"id": "b", "title": "B", "status": "open"},
    ]
    ok = ui.push_task_list(tasks, plan="Plan: 1. A; 2. B")
    assert ok is True
    assert len(mod.calls) == 1
    # Contract: caller sends the complete planner snapshot; mod side replaces planner board only.
    assert mod.calls[0]["method"] == "tasks.push"
    assert mod.calls[0]["plan"] == "Plan: 1. A; 2. B"
    assert [t["id"] for t in mod.calls[0]["tasks"]] == ["a", "b"]


def test_push_task_list_sends_empty_planner_snapshot():
    """Client contract only: empty push asks mod to clear/replace planner snapshot."""
    mod = FakeMod()
    ui = InGameUI(mod)
    ok = ui.push_task_list([], plan="")
    assert ok is True
    assert mod.calls == [{"method": "tasks.push", "tasks": [], "plan": ""}]


def test_in_game_ui_player_task_wrappers_forward_args():
    mod = FakeMod()
    ui = InGameUI(mod)
    task = {"id": "p1", "title": "Build wall", "state": "candidate", "adviceId": "adv-1"}

    added = ui.add_player_task(task)
    assert added == {"added": True, "task": task}

    updated = ui.update_player_task("p1", {"state": "active"})
    assert updated["updated"] is True
    assert updated["task"]["id"] == "p1"
    assert updated["task"]["state"] == "active"

    listed = ui.list_player_tasks(state="candidate")
    assert listed == {"tasks": [], "count": 0}
    listed_active = ui.list_player_tasks(state="active")
    assert listed_active["count"] == 1
    assert listed_active["tasks"][0]["id"] == "p1"

    assert mod.calls == [
        {"method": "tasks.player.add", "task": task},
        {"method": "tasks.player.update", "id": "p1", "patch": {"state": "active"}},
        {"method": "tasks.player.list", "state": "candidate"},
        {"method": "tasks.player.list", "state": "active"},
    ]

def test_in_game_ui_player_task_transition_and_drain_wrappers():
    mod = FakeMod()
    ui = InGameUI(mod)
    mod.player_tasks["p1"] = {"id": "p1", "title": "Build wall", "state": "candidate", "adviceId": "adv-1"}

    accepted = ui.accept_player_task("p1")
    assert accepted["updated"] is True
    assert accepted["task"]["state"] == "active"
    assert accepted["task"]["reportedToTasklist"] is True

    rejected = ui.reject_player_task("p1")
    assert rejected["updated"] is True
    assert rejected["task"]["state"] == "dismissed"

    drained = ui.drain_task_events(50)
    assert drained == {"events": [], "count": 0, "remaining": 0}

    assert mod.calls == [
        {"method": "tasks.player.accept", "id": "p1"},
        {"method": "tasks.player.reject", "id": "p1"},
        {"method": "tasks.events.drain", "max": 50},
    ]
