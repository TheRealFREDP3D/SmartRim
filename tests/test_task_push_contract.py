"""Phase 0 contract: planner tasks.push is a replace-all snapshot.

Phase 1 must split planner/player storage before player-accepted tasks exist.
"""

from smartrim.in_game_ui import InGameUI


class FakeMod:
    def __init__(self):
        self.calls = []

    def push_tasks(self, tasks, plan=""):
        self.calls.append({"tasks": tasks, "plan": plan})
        return True

    def show_message(self, message, msg_type="info"):
        self.calls.append({"message": message, "type": msg_type})
        return True


def test_push_task_list_sends_full_snapshot_replace_contract():
    mod = FakeMod()
    ui = InGameUI(mod)
    tasks = [
        {"id": "a", "title": "A", "status": "open"},
        {"id": "b", "title": "B", "status": "open"},
    ]
    ok = ui.push_task_list(tasks, plan="Plan: 1. A; 2. B")
    assert ok is True
    assert len(mod.calls) == 1
    # Contract: caller sends the complete planner snapshot; mod side replaces board.
    assert mod.calls[0]["plan"] == "Plan: 1. A; 2. B"
    assert [t["id"] for t in mod.calls[0]["tasks"]] == ["a", "b"]


def test_push_task_list_empty_snapshot_clears_planner_view():
    mod = FakeMod()
    ui = InGameUI(mod)
    ok = ui.push_task_list([], plan="")
    assert ok is True
    assert mod.calls == [{"tasks": [], "plan": ""}]
