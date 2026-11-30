"""Planner turns must not dispatch against evidence that changed while queued."""

from concurrent.futures import Future

from smartrim import monitor


class FakeClient:
    pass


def test_changed_gaps_discard_finished_planner_turn(monkeypatch):
    future = Future()
    future.set_result({"tasks": [], "source": "llm"})
    state = monitor.PollResult()
    state.planner_future = future
    state.planner_inputs = {
        "vocabulary": set(),
        "gaps": [],
        "gap_keys": {"old-gap"},
        "alert_signature": (),
    }
    monkeypatch.setattr(monitor, "_advice_context", lambda *a, **k: ({}, {}, [], []))
    monkeypatch.setattr(monitor._counselor, "game_state", dict)
    monkeypatch.setattr(monitor._survey, "latest_survey", lambda: None)
    monkeypatch.setattr(
        monitor._tasks,
        "collect_gaps",
        lambda *a, **k: [{"category": "food", "evidence": "new-gap"}],
    )
    applied = []
    monkeypatch.setattr(monitor._tasks, "apply_plan", lambda *a, **k: applied.append(True))

    monitor._apply_planner(
        FakeClient(), state, "day-1", 1, status_now={}, conditions={}, alerts=[]
    )

    assert applied == []
    assert state.planner_future is None
    assert state.planner_inputs is None


def test_changed_alert_signature_discards_finished_planner_turn(monkeypatch):
    future = Future()
    future.set_result({"tasks": [], "source": "llm"})
    state = monitor.PollResult()
    state.planner_future = future
    state.planner_inputs = {
        "vocabulary": set(),
        "gaps": [],
        "gap_keys": set(),
        "alert_signature": (),
    }
    monkeypatch.setattr(monitor, "_advice_context", lambda *a, **k: ({}, {}, [], []))
    monkeypatch.setattr(monitor._counselor, "game_state", dict)
    monkeypatch.setattr(monitor._survey, "latest_survey", lambda: None)
    monkeypatch.setattr(monitor._tasks, "collect_gaps", lambda *a, **k: [])
    applied = []
    monkeypatch.setattr(monitor._tasks, "apply_plan", lambda *a, **k: applied.append(True))

    monitor._apply_planner(
        FakeClient(), state, "day-1", 1, status_now={}, conditions={},
        alerts=[{"type": "urgent", "category": "raid", "message": "Raid incoming"}],
    )

    assert applied == []
    assert state.planner_inputs is None
