"""OS-backed lock and production import-order regressions."""

import multiprocessing
import subprocess
import sys
from pathlib import Path

from smartrim import monitor
from smartrim.file_lock import FileLock


def _hold_lock(path, ready, release):
    lock = FileLock(path)
    ready.put(lock.acquire())
    release.wait(timeout=10)
    lock.release()


def test_lock_excludes_another_process(tmp_path):
    path = str(tmp_path / "actions.lock")
    ready = multiprocessing.Queue()
    release = multiprocessing.Event()
    proc = multiprocessing.Process(target=_hold_lock, args=(path, ready, release))
    proc.start()
    try:
        assert ready.get(timeout=5) is True
        assert FileLock.is_held(path) is True
        contender = FileLock(path)
        assert contender.acquire() is False
    finally:
        release.set()
        proc.join(timeout=5)
    assert proc.exitcode == 0
    assert FileLock.is_held(path) is False


def test_stale_pid_file_does_not_own_lock(tmp_path):
    path = tmp_path / "actions.lock"
    path.write_text("99999", encoding="utf-8")
    lock = FileLock(str(path))
    assert lock.acquire() is True
    lock.release()


def test_monitor_lock_uses_os_lock(tmp_path):
    path = str(tmp_path / "monitor.pid")
    assert monitor._acquire_lock(path) is True
    try:
        assert FileLock.is_held(path) is True
        assert monitor._acquire_lock(path) is False
    finally:
        monitor._release_lock(path)
    assert FileLock.is_held(path) is False


def test_production_import_order_has_no_circular_fallback():
    root = Path(__file__).parents[1] / "src"
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(root)!r}); "
        "import smartrim.monitor as m; "
        "import smartrim.reflex_actor as r; "
        "assert r.ReflexActor is not None; "
        "assert not hasattr(r, '_pid_alive'); "
        "print('ok')"
    )
    candidates = [
        root.parent / ".venv" / "Scripts" / "python.exe",
        root.parent / ".venv" / "bin" / "python",
    ]
    python = next((path for path in candidates if path.exists()), sys.executable)
    proc = subprocess.run(
        [str(python), "-I", "-c", code],
        cwd=root.parent,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"
