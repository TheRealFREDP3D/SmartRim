"""Task push contract: planner pushes are planner-scoped snapshots.

Phase 1 splits planner/player storage in the mod. Planner push must not erase
player/counselor tasks on the mod side; Python still sends the full planner snapshot.
"""

from smartrim.in_game_ui import InGameUI


class FakeMod:
    def __init__(self):
        self.calls = []
        self.player_tasks = []

    def push_tasks(self, tasks, plan=""):
        self.calls.append({"method": "tasks.push", "tasks": tasks, "plan": plan})
        return True

    def add_player_task(self, task):
        self.calls.append({"method": "tasks.player.add", "task": task})
        self.player_tasks.append(task)
        return {"added": True, "task": task}

    def update_player_task(self, task_id, patch):
        self.calls.append({"method": "tasks.player.update", "id": task_id, "patch": patch})
        return {"updated": True, "task": {"id": task_id, **patch}}

    def list_player_tasks(self, state=None):
        self.calls.append({"method": "tasks.player.list", "state": state})
        items = [t for t in self.player_tasks if state is None or t.get("state") == state]
        return {"tasks": items, "count": len(items)}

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


def test_push_task_list_empty_snapshot_clears_planner_view():
    mod = FakeMod()
    ui = InGameUI(mod)
    ok = ui.push_task_list([], plan="")
    assert ok is True
    assert mod.calls == [{"method": "tasks.push", "tasks": [], "plan": ""}]


def test_in_game_ui_player_task_wrappers():
    mod = FakeMod()
    ui = InGameUI(mod)
    task = {"id": "p1", "title": "Build wall", "state": "candidate", "adviceId": "adv-1"}
    added = ui.add_player_task(task)
    assert added["added"] is True
    updated = ui.update_player_task("p1", {"state": "active"})
    assert updated["updated"] is True
    listed = ui.list_player_tasks(state="candidate")
    assert listed["count"] == 1
    assert mod.calls[0]["method"] == "tasks.player.add"
    assert mod.calls[1]["method"] == "tasks.player.update"
    assert mod.calls[2]["method"] == "tasks.player.list"
