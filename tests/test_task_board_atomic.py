"""Task-board and planner-audit writes stay complete under concurrency."""

import json
import multiprocessing
import threading

from smartrim import action_controls, tasks


def _audit_in_process(path, index):
    action_controls.atomic_append_jsonl(
        path, {"actor": "planner", "task_id": f"task-{index}"}
    )


def test_concurrent_board_saves_always_leave_valid_json(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks.config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    errors = []

    def save(index):
        try:
            board = [tasks.make_task(f"Task {index}", evidence=f"gap:{index}")]
            tasks.save_board(board, run_id="run-atomic")
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    loaded = tasks.load_board(run_id="run-atomic")
    assert len(loaded) == 1
    assert loaded[0].title.startswith("Task ")


def test_planner_audit_appends_across_processes(tmp_path):
    path = str(tmp_path / "actions.jsonl")
    processes = [
        multiprocessing.Process(target=_audit_in_process, args=(path, index))
        for index in range(8)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=15)
    assert all(process.exitcode == 0 for process in processes)
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    assert len(rows) == 8
    assert {row["task_id"] for row in rows} == {f"task-{index}" for index in range(8)}
