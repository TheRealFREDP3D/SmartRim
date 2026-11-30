"""Tests for the unified smartrim app entrypoint."""

from __future__ import annotations

import json
from pathlib import Path

from smartrim import app, config

ROOT = Path(__file__).resolve().parents[1]


def test_no_operational_root_scripts_remain():
    scripts = {p.name for p in ROOT.iterdir() if p.suffix in {".ps1", ".sh"}}
    # Bootstrap installers are allowed; operational launchers were consolidated into `smartrim`.
    assert scripts == {"install.ps1", "install.sh"}


def test_game_command_passthrough_detection():
    cmds = app._game_commands()
    assert "ping" in cmds
    assert "status" in cmds
    assert "reflex" in cmds


def test_session_state_no_run(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    st = app._session_state(None)
    assert st["state"] == "no-run"
    assert "monitor start" in st["next"]


def test_session_ready_when_clean(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "CONTROL_DIR", str(tmp_path / "runtime" / "control"))
    monkeypatch.setattr(config, "MONITOR_PID_FILE", str(tmp_path / "runtime" / "control" / "monitor.pid"))
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(tmp_path / "runtime" / "control" / "active.json"))
    rc = app.cmd_session_ready(argparse_ns())
    out = capsys.readouterr().out
    assert rc == 0
    assert "READY" in out


def test_session_status_and_archive(tmp_path, monkeypatch, capsys):
    runtime = tmp_path / "runtime"
    control = runtime / "control"
    control.mkdir(parents=True, exist_ok=True)
    run_dir = runtime / "run-001-adv"
    (run_dir / "snapshots").mkdir(parents=True)
    (run_dir / "snapshots" / "day-01.json").write_text("{}", encoding="utf-8")
    (run_dir / "end.json").write_text('{"run_id":"run-001-adv","stop_reason":"run_length"}', encoding="utf-8")

    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "CONTROL_DIR", str(control))
    monkeypatch.setattr(config, "MONITOR_PID_FILE", str(control / "monitor.pid"))
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(control / "active.json"))

    rc = app.cmd_session_status(argparse_ns(run_id="run-001-adv"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "run-001-adv" in out
    assert "ended" in out.lower() or "processed" in out.lower() or "candidates" in out.lower()

    rc = app.cmd_session_archive(argparse_ns(run_id="run-001-adv"))
    out = capsys.readouterr().out
    assert rc == 0
    assert "Archived run-001-adv" in out
    assert not run_dir.exists()
    archives = list((runtime / "archive").glob("run-001-adv-*"))
    assert len(archives) == 1
    assert (archives[0] / "archive-manifest.json").exists()


def test_session_archive_refuses_without_end(tmp_path, monkeypatch, capsys):
    runtime = tmp_path / "runtime"
    run_dir = runtime / "run-002-adv"
    (run_dir / "snapshots").mkdir(parents=True)
    (run_dir / "snapshots" / "day-01.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(config, "RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(runtime / "control" / "active.json"))
    rc = app.cmd_session_archive(argparse_ns(run_id="run-002-adv"))
    err = capsys.readouterr().err
    assert rc == 1
    assert "end.json missing" in err
    assert run_dir.exists()


def test_watchdog_restart_settings_fail_closed_on_malformed_active(tmp_path, monkeypatch):
    control = tmp_path / "control"
    control.mkdir()
    active = control / "active.json"
    active.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(active))
    settings = app._watchdog_restart_settings()
    assert settings["ObserveOnly"] is True
    assert settings["ReflexKill"] == "1"
    assert settings["ReflexDryRun"] == "1"
    assert "--observe-only" in settings["Arguments"]


def test_watchdog_restart_settings_preserves_recorded_arm(tmp_path, monkeypatch):
    control = tmp_path / "control"
    control.mkdir()
    active = control / "active.json"
    active.write_text(json.dumps({
        "run_id": "run-003-adv",
        "arm": "reflex",
        "observe_only": False,
        "reflex_kill": "0",
        "reflex_dry_run": "0",
    }), encoding="utf-8")
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(active))
    settings = app._watchdog_restart_settings()
    assert settings["RunId"] == "run-003-adv"
    assert settings["ObserveOnly"] is False
    assert settings["ReflexKill"] == "0"
    assert settings["ReflexDryRun"] == "0"
    assert "--advise" in settings["Arguments"]


def test_watchdog_print_restart_settings_cli(tmp_path, monkeypatch, capsys):
    control = tmp_path / "control"
    control.mkdir()
    active = control / "active.json"
    active.write_text(json.dumps({"run_id": "run-004-obs", "arm": "off", "observe_only": True}), encoding="utf-8")
    monkeypatch.setattr(config, "ACTIVE_RUN_FILE", str(active))
    rc = app.main(["watchdog", "--print-restart-settings"])
    out = capsys.readouterr().out
    assert rc == 0
    payload = json.loads(out)
    assert payload["RunId"] == "run-004-obs"
    assert payload["ObserveOnly"] is True


def test_main_defaults_to_tui(monkeypatch):
    called = {}
    def fake_tui(args):
        called["tui"] = True
        return 0
    monkeypatch.setattr(app, "cmd_tui", fake_tui)
    rc = app.main([])
    assert rc == 0
    assert called.get("tui") is True


def test_main_game_passthrough(monkeypatch):
    seen = {}
    def fake_cli_main(argv):
        seen["argv"] = argv
    import smartrim.cli as cli_mod
    monkeypatch.setattr(cli_mod, "main", fake_cli_main)
    rc = app.main(["ping"])
    assert rc == 0
    assert seen["argv"] == ["ping"]


def argparse_ns(**kwargs):
    import argparse
    return argparse.Namespace(**kwargs)
