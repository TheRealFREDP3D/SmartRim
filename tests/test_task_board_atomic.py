"""Task-board and planner-audit writes stay complete under concurrency."""

import json
import multiprocessing
import threading
import time

from smartrim import action_controls, tasks
from tests.process_cleanup import join_processes


def _audit_in_process(path, index):
    action_controls.atomic_append_jsonl(
        path, {"actor": "planner", "task_id": f"task-{index}"}
    )


def _save_board_in_process(runtime, index):
    tasks.config.RUNTIME_DIR = runtime
    for sequence in range(20):
        board = [tasks.make_task(f"Task {index}-{sequence}", evidence=f"gap:{index}:{sequence}")]
        tasks.save_board(board, run_id="run-process-atomic")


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


def test_process_board_writers_never_expose_partial_json(tmp_path):
    runtime = str(tmp_path / "runtime")
    path = tmp_path / "runtime" / "run-process-atomic" / "tasks.json"
    processes = [
        multiprocessing.Process(target=_save_board_in_process, args=(runtime, index))
        for index in range(4)
    ]
    for process in processes:
        process.start()
    observations = []
    deadline = time.monotonic() + 30
    try:
        while any(process.is_alive() for process in processes):
            assert time.monotonic() < deadline, "board writers did not finish"
            if path.exists():
                try:
                    with open(path, encoding="utf-8") as handle:
                        payload = json.load(handle)
                except PermissionError:
                    continue
                assert len(payload["tasks"]) == 1
                observations.append(payload["tasks"][0]["title"])
    finally:
        exitcodes = join_processes(processes)
    assert all(code == 0 for code in exitcodes)
    assert observations
    assert len(tasks.load_board(run_id="run-process-atomic")) == 1


def test_planner_audit_appends_across_processes(tmp_path):
    path = str(tmp_path / "actions.jsonl")
    processes = [
        multiprocessing.Process(target=_audit_in_process, args=(path, index))
        for index in range(8)
    ]
    for process in processes:
        process.start()
    assert all(code == 0 for code in join_processes(processes))
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    assert len(rows) == 8
    assert {row["task_id"] for row in rows} == {f"task-{index}" for index in range(8)}
