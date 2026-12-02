import json

from smartrim import advice_log, config, lifecycle_log, monitor


class FakeDrainClient:
    def __init__(self, events):
        self._events = list(events)
        self.calls = []

    def drain_task_events(self, max_events=100):
        self.calls.append(max_events)
        batch = self._events[:max_events]
        self._events = self._events[max_events:]
        return {"events": batch, "count": len(batch), "remaining": len(self._events)}


class FakeAddTaskClient:
    def __init__(self):
        self.tasks = []

    def add_player_task(self, task):
        self.tasks.append(task)
        return {"added": True, "task": task}


def test_drain_task_lifecycle_events_logs_and_projects(tmp_path, monkeypatch):
    run_id = "run-999-adv"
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
        situation="Low food",
        actions=[{"action": "Build farm"}],
        advice_id="adv-1",
    )

    client = FakeDrainClient([
        {
            "eventType": "advice.activated",
            "adviceId": "adv-1",
            "taskId": "task-adv-1",
            "state": "active",
            "previousState": "candidate",
            "actor": "player",
            "source": "counselor",
            "category": "food",
            "title": "Build farm",
            "reportedToTasklist": True,
        }
    ])

    monitor._drain_task_lifecycle_events(client)

    events = lifecycle_log.read_events(run_id=run_id)
    assert len(events) == 1
    assert events[0]["event_type"] == "advice.activated"
    assert events[0]["state"] == "active"
    assert "game_ui.tasklist" in events[0]["reported_to"]
    assert "debrief_metadata" in events[0]["reported_to"]
    assert "advice_log" in events[0]["reported_to"]

    rec = advice_log.find_advice_by_id("adv-1")
    assert rec is not None
    assert rec["status"] == "active"


def test_create_advice_candidate_adds_player_task(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)
    client = FakeAddTaskClient()
    res = monitor._create_advice_candidate(
        client,
        advice_id="adv-2",
        title="Build beds",
        detail="Colonists need beds",
        category="housing",
        severity="warning",
        source="counselor",
        ttl_seconds=120,
        evidence={"day": "2nd of Aprimay"},
    )
    assert res["added"] is True
    assert len(client.tasks) == 1
    task = client.tasks[0]
    assert task["id"] == "task-adv-2"
    assert task["adviceId"] == "adv-2"
    assert task["state"] == "candidate"
    assert task["ttlSeconds"] == 120
    assert json.loads(task["evidence"])["day"] == "2nd of Aprimay"


def test_create_advice_candidate_skips_observe_only(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    client = FakeAddTaskClient()
    res = monitor._create_advice_candidate(client, advice_id="adv-3", title="x")
    assert res is None
    assert client.tasks == []


def test_create_advice_candidate_dedupes_existing(monkeypatch):
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", False)

    class FakeAddDupClient:
        def add_player_task(self, task):
            return {"added": False, "error": f"Task already exists: {task['id']}"}

    res = monitor._create_advice_candidate(FakeAddDupClient(), advice_id="adv-dup", title="x")
    assert isinstance(res, dict)
    assert res.get("added") is False
    assert "already exists" in str(res.get("error")).lower()