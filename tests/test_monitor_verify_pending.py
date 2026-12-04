"""Phase 2 verify-pending detection: snapshot selection, safety, and auditing."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import pytest

from smartrim import monitor


class FakeClient:
    def __init__(self, tasks=None):
        self.tasks = tasks or []
        self.update_calls = []
        self.tool_calls = []

    def list_player_tasks(self, state=None):
        return {"tasks": self.tasks}

    def call_tool(self, name, arguments=None):
        self.tool_calls.append((name, arguments or {}))
        if name == "get_alerts":
            return {"activeAlerts": []}
        return {"ok": True}

    def update_player_task(self, task_id, patch):
        self.update_calls.append((task_id, patch))
        return {"ok": True}


def _write_snapshot(path, *, days=None, timestamp=None, food_days=None):
    summary = {}
    if days is not None:
        summary["days_passed"] = days
    if food_days is not None:
        summary["food_days"] = food_days
    payload = {"summary": summary}
    if timestamp is not None:
        payload["timestamp"] = timestamp
    path.write_text(json.dumps(payload), encoding="utf-8")


def _snapshot_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "RUN_ID", "run-test-adv")
    monkeypatch.setattr(monitor.config, "snapshots_dir", lambda *a, **k: str(tmp_path))
    return tmp_path


def test_latest_snapshot_summary_uses_progression_not_filename(tmp_path, monkeypatch):
    snap_dir = _snapshot_dir(tmp_path, monkeypatch)
    # Lexicographically "day-9th..." sorts after "day-10th...", which is exactly
    # the stale-data bug this selection logic must avoid.
    _write_snapshot(snap_dir / "day-9th of Jugust, 5500.json", days=9, food_days=1)
    _write_snapshot(snap_dir / "day-10th of Jugust, 5500.json", days=10, food_days=4)

    assert monitor._latest_snapshot_summary()["days_passed"] == 10
    assert monitor._latest_snapshot_summary()["food_days"] == 4


def test_latest_snapshot_summary_falls_back_to_mtime(tmp_path, monkeypatch):
    snap_dir = _snapshot_dir(tmp_path, monkeypatch)
    older = snap_dir / "day-a.json"
    newer = snap_dir / "day-b.json"
    _write_snapshot(older, food_days=1)
    _write_snapshot(newer, food_days=2)
    os.utime(older, (1_000, 1_000))
    os.utime(newer, (2_000, 2_000))

    assert monitor._latest_snapshot_summary()["food_days"] == 2


def test_latest_snapshot_summary_ignores_unparsable_files(tmp_path, monkeypatch):
    snap_dir = _snapshot_dir(tmp_path, monkeypatch)
    (snap_dir / "day-broken.json").write_text("{not json", encoding="utf-8")
    _write_snapshot(snap_dir / "day-good.json", days=3, food_days=5)

    assert monitor._latest_snapshot_summary()["days_passed"] == 3


def _active_food_task(minutes_old=60):
    return {
        "id": "task-1",
        "state": "active",
        "category": "food",
        "title": "Low food",
        "evidence": "Need food",
        "acceptedAt": (datetime.now() - timedelta(minutes=minutes_old)).isoformat(),
    }


def _enable_detector(monkeypatch, *, observe_only):
    monkeypatch.setenv("RESOLUTION_DETECTOR", "1")
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", observe_only)
    monkeypatch.setattr(monitor, "_latest_snapshot_summary", lambda: {"food_days": 5, "threats": 0})


def test_verify_pending_is_suppressed_in_observe_only(monkeypatch):
    _enable_detector(monkeypatch, observe_only=True)
    client = FakeClient(tasks=[_active_food_task()])

    monitor._maybe_mark_verify_pending(client, {})

    assert client.update_calls == []


def test_verify_pending_write_is_audited(monkeypatch):
    _enable_detector(monkeypatch, observe_only=False)
    client = FakeClient(tasks=[_active_food_task()])
    audits = []
    from smartrim import action_audit

    monkeypatch.setattr(action_audit, "record_action", lambda **kw: audits.append(kw))

    monitor._maybe_mark_verify_pending(client, {})

    assert client.update_calls == [
        ("task-1", {"state": "verify_pending", "evidence": "Food alerts cleared; food_days=5."})
    ]
    assert len(audits) == 1
    assert audits[0]["tool"] == "tasks.player.update"
    assert audits[0]["actor"] == "resolution_detector"
    assert audits[0]["executed"] is True


def test_verify_pending_respects_cooldown(monkeypatch):
    _enable_detector(monkeypatch, observe_only=False)
    client = FakeClient(tasks=[_active_food_task()])
    state = monitor.PollResult()

    monitor._maybe_mark_verify_pending(client, {}, state)
    assert len(client.update_calls) == 1

    # A second poll inside the cooldown window must not re-prompt.
    monitor._maybe_mark_verify_pending(client, {}, state)
    assert len(client.update_calls) == 1


def test_verify_pending_skips_snoozed_task(monkeypatch):
    _enable_detector(monkeypatch, observe_only=False)
    task = _active_food_task()
    task["expiresAt"] = (datetime.now() + timedelta(minutes=10)).isoformat()
    client = FakeClient(tasks=[task])

    monitor._maybe_mark_verify_pending(client, {}, monitor.PollResult())

    assert client.update_calls == []


def test_verify_pending_skips_young_tasks(monkeypatch):
    _enable_detector(monkeypatch, observe_only=False)
    client = FakeClient(tasks=[_active_food_task(minutes_old=1)])

    monitor._maybe_mark_verify_pending(client, {})

    assert client.update_calls == []


@pytest.mark.parametrize("value", ["0", "", "off", "no"])
def test_verify_pending_disabled_by_default(monkeypatch, value):
    monkeypatch.setenv("RESOLUTION_DETECTOR", value)
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    client = FakeClient(tasks=[_active_food_task()])

    monitor._maybe_mark_verify_pending(client, {})

    assert client.update_calls == []
