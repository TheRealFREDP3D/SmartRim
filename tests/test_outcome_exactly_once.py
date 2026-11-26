"""Crash/retry idempotency for advice, lesson, and blueprint outcomes."""

import json
import multiprocessing
import threading

from smartrim import advice_log, blueprints, outcomes, tasks
from tests.process_cleanup import join_processes


def _update_in_process(path, index):
    advice_log.ADVICE_FILE = path
    advice_log.update_outcome(f"advice-{index}", "dismissed", f"process {index}")


def _judge_blueprint_in_process(path):
    blueprints.BLUEPRINT_DIR = path
    blueprints.judge("b1", "helped", run_id="run-1", application_id="task:t1:helped")


def _apply_same_verdict_in_process(path):
    outcomes.LESSONS_FILE = path
    outcomes.apply_verdict(
        ["L-0001"], "helped", run_id="run-1", application_id="advice:same:helped"
    )


def _log_same_advice_in_process(path):
    advice_log.ADVICE_FILE = path
    advice_log.ADVICE_DIR = None
    advice_log.log_advice(
        "run-1", "day-1", "event", "info", "Same event", [], advice_id="advice-same"
    )


def _lesson(path):
    path.write_text(json.dumps({
        "id": "L-0001",
        "title": "Keep food stocked",
        "trigger": {"phases": ["early_survival"], "threats": [], "resources": []},
        "recommendation": "Cook meals",
        "rationale": "Avoid starvation",
        "source": ["day 1"],
        "confidence": 0.3,
        "status": "active",
        "tags": [],
        "times_applied": 0,
        "times_helped": 0,
        "times_failed": 0,
    }) + "\n", encoding="utf-8")


def test_lesson_verdict_application_is_idempotent(tmp_path, monkeypatch):
    lessons = tmp_path / "lessons.jsonl"
    _lesson(lessons)
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))
    assert outcomes.apply_verdict(
        ["L-0001"], "helped", run_id="run-1", application_id="advice:a1:helped"
    ) is True
    assert outcomes.apply_verdict(
        ["L-0001"], "helped", run_id="run-1", application_id="advice:a1:helped"
    ) is False
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert row["_verdict_ids"] == ["advice:a1:helped"]


def test_same_lesson_verdict_is_applied_once_across_processes(tmp_path):
    lessons = tmp_path / "lessons.jsonl"
    _lesson(lessons)
    processes = [
        multiprocessing.Process(target=_apply_same_verdict_in_process, args=(str(lessons),))
        for _ in range(4)
    ]
    for process in processes:
        process.start()
    assert all(code == 0 for code in join_processes(processes))
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert row["_verdict_ids"] == ["advice:same:helped"]


def test_same_deterministic_advice_id_is_appended_once_across_processes(tmp_path):
    ledger = tmp_path / "advice.jsonl"
    processes = [
        multiprocessing.Process(target=_log_same_advice_in_process, args=(str(ledger),))
        for _ in range(4)
    ]
    for process in processes:
        process.start()
    assert all(code == 0 for code in join_processes(processes))
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["advice_id"] == "advice-same"


def test_crash_between_lesson_and_advice_commit_is_safe(tmp_path, monkeypatch):
    lessons = tmp_path / "lessons.jsonl"
    ledger = tmp_path / "advice.jsonl"
    _lesson(lessons)
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    advice_log.log_advice(
        "run-1", "day-1", "scheduled", "warning", "Food stock low", [],
        linked_lessons=["L-0001"], advice_id="advice-1",
    )
    summary = {"food_days": 5, "alerts": []}
    assert outcomes.close_outcomes(summary, run_id="run-1") is True
    # Simulate a crash after the lesson commit but before the advice commit.
    advice_log.update_outcome("advice-1", "open")
    assert outcomes.close_outcomes(summary, run_id="run-1") is True
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert advice_log.find_advice_by_id("advice-1")["status"] == "helped"


def test_lesson_commit_survives_advice_commit_failure(tmp_path, monkeypatch):
    lessons = tmp_path / "lessons.jsonl"
    ledger = tmp_path / "advice.jsonl"
    _lesson(lessons)
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    advice_log.log_advice(
        "run-1", "day-1", "scheduled", "warning", "Food stock low", [],
        linked_lessons=["L-0001"], advice_id="advice-1",
    )
    with monkeypatch.context() as scoped:
        scoped.setattr(
            advice_log,
            "_atomic_write_jsonl",
            lambda *a, **k: (_ for _ in ()).throw(OSError("advice disk full")),
        )
        try:
            outcomes.close_outcomes({"food_days": 5, "alerts": []}, run_id="run-1")
        except OSError:
            pass
        else:
            raise AssertionError("advice commit failure should propagate")
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert advice_log.find_advice_by_id("advice-1")["status"] == "open"
    assert outcomes.close_outcomes({"food_days": 5, "alerts": []}, run_id="run-1") is True
    assert json.loads(lessons.read_text(encoding="utf-8"))["times_helped"] == 1
    assert advice_log.find_advice_by_id("advice-1")["status"] == "helped"


def test_blueprint_verdict_is_idempotent_and_keeps_lineage(tmp_path, monkeypatch):
    monkeypatch.setattr(blueprints, "BLUEPRINT_DIR", str(tmp_path / "blueprints"))
    blueprint = blueprints.Blueprint("b1", "defense", "Choke")
    blueprints.save_blueprint(blueprint)
    assert blueprints.judge(
        "b1", "helped", run_id="run-1", application_id="task:t1:helped"
    )[0] is True
    assert blueprints.judge(
        "b1", "helped", run_id="run-1", application_id="task:t1:helped"
    )[0] is True
    loaded = blueprints.get_blueprint("b1")
    assert loaded.times_helped == 1
    assert loaded.source_runs == ["run-1"]
    assert loaded.verdict_ids == ["task:t1:helped"]


def test_planner_outcome_survives_crash_before_board_save(tmp_path, monkeypatch):
    lessons = tmp_path / "lessons.jsonl"
    ledger = tmp_path / "advice.jsonl"
    _lesson(lessons)
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(lessons))
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))

    task = tasks.make_task(
        "Keep food stocked", category="food", evidence="gap:food",
        action="ensure-food-supply", lesson_ids=["L-0001"],
    )
    task.status = tasks.STATUS_RESOLVED
    task.executed = True
    first = tasks.close_board_outcomes([task], run_id="run-1", day="day-1")
    assert first[0]["verdict"] == "helped"

    # A new process reloads the pre-outcome board and repeats the close.
    replay = tasks.make_task(
        "Keep food stocked", category="food", evidence="gap:food",
        action="ensure-food-supply", lesson_ids=["L-0001"],
    )
    replay.status = tasks.STATUS_RESOLVED
    replay.executed = True
    second = tasks.close_board_outcomes([replay], run_id="run-1", day="day-1")
    assert second[0]["advice_id"] == first[0]["advice_id"]
    assert len(advice_log.read_advice(run_id="run-1")) == 1
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert row["_verdict_ids"] == ["task:run-1:" + task.id + ":helped"]

    # Simulate the advice commit surviving but the lesson commit failing.
    row["times_helped"] = 0
    row["_verdict_ids"] = []
    lessons.write_text(json.dumps(row) + "\n", encoding="utf-8")
    replay.outcome_logged = False
    tasks.close_board_outcomes([replay], run_id="run-1", day="day-1")
    row = json.loads(lessons.read_text(encoding="utf-8"))
    assert row["times_helped"] == 1
    assert len(advice_log.read_advice(run_id="run-1")) == 1


def test_concurrent_blueprint_judgments_apply_once(tmp_path, monkeypatch):
    root = str(tmp_path / "blueprints")
    monkeypatch.setattr(blueprints, "BLUEPRINT_DIR", root)
    blueprints.save_blueprint(blueprints.Blueprint("b1", "defense", "Choke"))
    processes = [
        multiprocessing.Process(target=_judge_blueprint_in_process, args=(root,))
        for _ in range(2)
    ]
    for process in processes:
        process.start()
    assert all(code == 0 for code in join_processes(processes))
    loaded = blueprints.get_blueprint("b1")
    assert loaded.times_helped == 1
    assert loaded.verdict_ids == ["task:t1:helped"]


def test_deterministic_advice_id_is_append_once(tmp_path, monkeypatch):
    ledger = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    first = advice_log.log_advice(
        "run-1", "day-1", "planner", "info", "Task", [], advice_id="planner-t1"
    )
    second = advice_log.log_advice(
        "run-1", "day-1", "planner", "info", "Task", [], advice_id="planner-t1"
    )
    assert first == second == "planner-t1"
    assert len(advice_log.read_advice(run_id="run-1")) == 1


def test_concurrent_advice_mutations_do_not_lose_updates(tmp_path, monkeypatch):
    ledger = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    for index in range(12):
        advice_log.log_advice(
            "run-1", "day-1", "event", "info", f"event {index}", [],
            advice_id=f"advice-{index}",
        )

    errors = []

    def update(index):
        try:
            advice_log.update_outcome(f"advice-{index}", "dismissed", f"note {index}")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=update, args=(index,)) for index in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    rows = advice_log.read_advice(run_id="run-1")
    assert len(rows) == 12
    assert all(row["status"] == "dismissed" for row in rows)
    assert {row["outcome_note"] for row in rows} == {f"note {index}" for index in range(12)}


def test_concurrent_advice_mutations_across_processes(tmp_path, monkeypatch):
    ledger = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    for index in range(8):
        advice_log.log_advice(
            "run-1", "day-1", "event", "info", f"event {index}", [],
            advice_id=f"advice-{index}",
        )
    processes = [
        multiprocessing.Process(target=_update_in_process, args=(str(ledger), index))
        for index in range(8)
    ]
    for process in processes:
        process.start()
    assert all(code == 0 for code in join_processes(processes))
    rows = advice_log.read_advice(run_id="run-1")
    assert len(rows) == 8
    assert all(row["status"] == "dismissed" for row in rows)
