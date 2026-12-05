"""`smartrim monitor stop` must return through the poll loop, not kill it.

On Windows ``os.kill(pid, SIGTERM)`` is ``TerminateProcess``: the monitor's
``finally`` never runs, so ``active.json``, the monitor lock and the background
pool are stranded and the next startup has to guess the run was abandoned. These
tests pin the cooperative path (control file), its fallback, and the stale-state
cleanup on start.
"""

from __future__ import annotations

import argparse
import json

from smartrim import app, config


def _ns(**kwargs):
    return argparse.Namespace(**kwargs)


def _paths(tmp_path, monkeypatch):
    control = tmp_path / "control"
    control.mkdir(exist_ok=True)
    runtime = tmp_path / "runtime"
    runtime.mkdir(exist_ok=True)
    monkeypatch.setattr(config, "CONTROL_DIR", str(control))
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "MONITOR_PID_FILE", str(control / "monitor.pid"))
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(control / "active.json"))
    monkeypatch.setattr(config, "MONITOR_STOP_FILE", str(control / "monitor.stop"))
    monkeypatch.setattr(config, "MONITOR_STARTUP_LOCK", str(control / "monitor.startup.lock"))
    monkeypatch.setattr(config, "MONITOR_LOG_FILE", str(control / "monitor.log"))
    monkeypatch.setattr(config, "MONITOR_ERR_LOG_FILE", str(control / "monitor.err.log"))
    return control


# ---------------------------------------------------------------------------
# stop: cooperative request + fallback
# ---------------------------------------------------------------------------


def test_stop_writes_request_and_returns_when_the_process_exits(tmp_path, monkeypatch, capsys):
    control = _paths(tmp_path, monkeypatch)
    pid_file = control / "monitor.pid"
    pid_file.write_text("4242\n", encoding="utf-8")
    seen_request = {}

    monkeypatch.setattr(app, "_read_pid_file", lambda _path: 4242)
    monkeypatch.setattr(app, "_verified_monitor_process", lambda _pid: True)

    def alive(_pid):
        # First call happens after the request is written; report the process
        # gone so the command takes the cooperative path and never signals.
        seen_request["file"] = (control / "monitor.stop").exists()
        return False

    monkeypatch.setattr(app, "_pid_alive", alive)
    killed = []
    monkeypatch.setattr(app.os, "kill", lambda *a: killed.append(a))

    rc = app.cmd_monitor_stop(_ns())

    assert rc == 0
    assert seen_request["file"] is True, "stop file must exist before waiting"
    assert killed == [], "a cooperative exit must not be signalled"
    assert not (control / "monitor.stop").exists(), "request must not be stranded"
    assert not pid_file.exists()


def test_stop_falls_back_to_sigterm_when_the_loop_ignores_the_request(tmp_path, monkeypatch):
    control = _paths(tmp_path, monkeypatch)
    (control / "monitor.pid").write_text("4243\n", encoding="utf-8")

    monkeypatch.setattr(app, "_read_pid_file", lambda _path: 4243)
    monkeypatch.setattr(app, "_verified_monitor_process", lambda _pid: True)
    monkeypatch.setattr(app, "_monitor_stop_timeout", lambda: 0.0)

    state = {"alive": True}

    def alive(_pid):
        return state["alive"]

    signals = []

    def kill(pid, sig):
        signals.append(sig)
        state["alive"] = False  # SIGTERM is enough for this fake

    monkeypatch.setattr(app, "_pid_alive", alive)
    monkeypatch.setattr(app.os, "kill", kill)

    rc = app.cmd_monitor_stop(_ns())

    assert rc == 0
    assert signals and signals[0] == app.signal.SIGTERM


def test_stop_does_nothing_when_no_monitor_is_running(tmp_path, monkeypatch, capsys):
    control = _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(app, "_read_pid_file", lambda _path: None)

    rc = app.cmd_monitor_stop(_ns())

    assert rc == 0
    assert "not running" in capsys.readouterr().out
    assert not (control / "monitor.stop").exists()


# ---------------------------------------------------------------------------
# start: clear state a killed monitor left behind
# ---------------------------------------------------------------------------


def test_start_clears_active_run_and_stop_file_left_by_a_dead_monitor(tmp_path, monkeypatch, capsys):
    control = _paths(tmp_path, monkeypatch)
    (control / "active.json").write_text(
        json.dumps({"run_id": "run-009-adv", "pid": 999999}), encoding="utf-8"
    )
    (control / "monitor.stop").write_text("1\n", encoding="utf-8")

    monkeypatch.setattr(app, "_read_pid_file", lambda _path: None)
    monkeypatch.setattr(app, "_pid_alive", lambda pid: False)
    monkeypatch.setattr(app, "_acquire_startup_lock", lambda _path: True)
    monkeypatch.setattr(app, "_release_startup_lock", lambda _path: None)
    monkeypatch.setattr(app, "_check_import", lambda *a, **k: (True, ""))
    monkeypatch.setattr(app, "_monitor_preflight", lambda _url: (True, ""))
    monkeypatch.setattr(app, "_python_exe", lambda: "python")

    class _Proc:
        pid = 4321
        returncode = 0

        def poll(self):
            return None

    monkeypatch.setattr(app.subprocess, "Popen", lambda *a, **k: _Proc())

    rc = app.cmd_monitor_start(_ns(mod_url=None, observe_only=False, force=True, forwarded=[]))

    assert rc == 0
    assert not (control / "active.json").exists(), "dead run must not stay active"
    assert not (control / "monitor.stop").exists(), "stale stop must not stop the new run"
    assert "Cleared stale active run" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# monitor loop helpers
# ---------------------------------------------------------------------------


def test_consume_stop_request_removes_the_file(tmp_path, monkeypatch):
    from smartrim import monitor

    stop = tmp_path / "monitor.stop"
    monkeypatch.setattr(config, "MONITOR_STOP_FILE", str(stop))
    stop.write_text("x\n", encoding="utf-8")

    assert monitor._stop_requested() is True
    assert monitor._consume_stop_request() is True
    assert not stop.exists()
    assert monitor._consume_stop_request() is False


def test_sleep_returns_immediately_when_a_stop_is_waiting(tmp_path, monkeypatch):
    from smartrim import monitor

    stop = tmp_path / "monitor.stop"
    monkeypatch.setattr(config, "MONITOR_STOP_FILE", str(stop))
    stop.write_text("x\n", encoding="utf-8")

    # 30s would make this test hang if the slice check were missing.
    assert monitor._sleep_until_next_poll(30.0) is True


def test_sleep_returns_false_when_no_stop_arrives(tmp_path, monkeypatch):
    from smartrim import monitor

    monkeypatch.setattr(config, "MONITOR_STOP_FILE", str(tmp_path / "absent.stop"))
    assert monitor._sleep_until_next_poll(0.05) is False
