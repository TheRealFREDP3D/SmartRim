"""Atomic publication and OS-lock recovery when a writer dies abruptly."""

import json
import multiprocessing
import os
import time

import pytest

from smartrim import action_controls, advice_log, config
from smartrim.file_lock import FileLock, exclusive_lock


def _die_before_replace(path, ready):
    def paused_replace(source, destination):
        ready.set()
        time.sleep(60)

    action_controls.os.replace = paused_replace
    action_controls.atomic_write_text(path, "new\n")


def _hold_lock_until_killed(path, ready):
    lock = FileLock(path)
    assert lock.acquire()
    ready.set()
    time.sleep(60)


def test_active_run_failed_replace_preserves_previous_safety_record(tmp_path, monkeypatch):
    path = tmp_path / "active.json"
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(path))
    config.write_active_run(
        "run-old", pid=1, arm="off", observe_only=True,
        reflex_kill="1", reflex_dry_run="1",
    )
    original = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(action_controls.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        config.write_active_run(
            "run-new", pid=2, arm="reflex", observe_only=False,
            reflex_kill="0", reflex_dry_run="0",
        )

    assert path.read_bytes() == original
    assert config.read_active_run()["run_id"] == "run-old"
    assert not list(tmp_path.glob("*.tmp"))


def test_advice_failed_replace_preserves_previous_complete_ledger(tmp_path, monkeypatch):
    path = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(path))
    monkeypatch.setattr(advice_log, "ADVICE_DIR", None)
    advice_id = advice_log.log_advice(
        "run-1", "day-1", "event", "info", "Original", [], advice_id="advice-1"
    )
    original = path.read_bytes()

    def fail_replace(source, destination):
        raise OSError("replace failed")

    monkeypatch.setattr(advice_log.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        advice_log.update_outcome(advice_id, "helped", "recovered")

    assert path.read_bytes() == original
    assert advice_log.find_advice_by_id(advice_id)["status"] == "open"
    assert not list(tmp_path.glob("*.tmp"))


def test_writer_killed_before_replace_leaves_old_target_intact(tmp_path):
    path = tmp_path / "atomic.txt"
    path.write_text("old\n", encoding="utf-8")
    ready = multiprocessing.Event()
    process = multiprocessing.Process(target=_die_before_replace, args=(str(path), ready))
    process.start()
    try:
        assert ready.wait(timeout=10)
        process.terminate()
        process.join(timeout=10)
        assert process.exitcode is not None
        assert path.read_text(encoding="utf-8") == "old\n"
        assert list(tmp_path.glob("*.tmp")), "the crash should leave only temp debris"
    finally:
        if process.is_alive():
            process.kill()
            process.join(timeout=5)
        for temp in tmp_path.glob("*.tmp"):
            temp.unlink(missing_ok=True)


def test_killed_lock_owner_does_not_leave_lock_held(tmp_path):
    path = str(tmp_path / "crash.lock")
    ready = multiprocessing.Event()
    process = multiprocessing.Process(target=_hold_lock_until_killed, args=(path, ready))
    process.start()
    try:
        assert ready.wait(timeout=10)
        assert FileLock.is_held(path) is True
        process.terminate()
        process.join(timeout=10)
        assert FileLock.is_held(path) is False
    finally:
        if process.is_alive():
            process.kill()
            process.join(timeout=5)


def test_exclusive_lock_releases_when_protected_body_raises(tmp_path):
    path = str(tmp_path / "body.lock")
    with pytest.raises(RuntimeError, match="body failed"), exclusive_lock(path):
        raise RuntimeError("body failed")
    assert FileLock.is_held(path) is False


def test_active_run_record_is_valid_json_after_publish(tmp_path, monkeypatch):
    path = tmp_path / "active.json"
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(path))
    config.write_active_run("run-1", pid=os.getpid(), arm="on")
    assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == "run-1"
