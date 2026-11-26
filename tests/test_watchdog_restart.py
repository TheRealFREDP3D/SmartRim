"""The PowerShell watchdog must restore the recorded run safety mode."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

PWSH = shutil.which("pwsh") or shutil.which("powershell")


def _settings(tmp_path, active_payload, *, ambient=None):
    repo = tmp_path / "repo"
    control = repo / "runtime" / "control"
    control.mkdir(parents=True)
    script = repo / "watchdog-monitor.ps1"
    shutil.copyfile(Path(__file__).parents[1] / "watchdog-monitor.ps1", script)
    if active_payload is not None:
        if isinstance(active_payload, str):
            (control / "active.json").write_text(active_payload, encoding="utf-8")
        else:
            (control / "active.json").write_text(json.dumps(active_payload), encoding="utf-8")
    env = dict(os.environ)
    env.update({
        "OBSERVE_ONLY": "0",
        "REFLEX_KILL": "0",
        "REFLEX_DRY_RUN": "0",
        "RUN_ID": "",
    })
    env.update(ambient or {})
    proc = subprocess.run(
        [PWSH, "-NoProfile", "-File", str(script), "-PrintRestartSettings"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_watchdog_restores_observe_only(tmp_path):
    settings = _settings(tmp_path, {
        "run_id": "run-001-obs",
        "observe_only": True,
        "arm": "off",
        "reflex_kill": "1",
        "reflex_dry_run": "1",
    })
    assert settings["RunId"] == "run-001-obs"
    assert settings["ObserveOnly"] is True
    assert "--observe-only" in settings["Arguments"]
    assert settings["ReflexKill"] == "1"


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_watchdog_restores_adviser_on_arm(tmp_path):
    settings = _settings(tmp_path, {
        "run_id": "run-002-adv",
        "observe_only": False,
        "arm": "on",
        "reflex_kill": "1",
        "reflex_dry_run": "1",
    })
    assert settings["ObserveOnly"] is False
    assert "--advise" in settings["Arguments"]
    assert settings["ReflexKill"] == "1"


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_watchdog_restores_reflex_arm_and_dry_run(tmp_path):
    settings = _settings(tmp_path, {
        "run_id": "run-003-adv",
        "observe_only": False,
        "arm": "reflex",
        "reflex_kill": "0",
        "reflex_dry_run": "0",
    })
    assert settings["ObserveOnly"] is False
    assert settings["ReflexKill"] == "0"
    assert settings["ReflexDryRun"] == "0"


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_arm_off_fails_closed_without_observe_flag(tmp_path):
    settings = _settings(tmp_path, {"run_id": "run-004-obs", "arm": "off"})
    assert settings["ObserveOnly"] is True
    assert "--observe-only" in settings["Arguments"]


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_malformed_active_record_fails_closed(tmp_path):
    settings = _settings(tmp_path, "not json")
    assert settings["ObserveOnly"] is True
    assert settings["ReflexKill"] == "1"
    assert settings["ReflexDryRun"] == "1"


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_conflicting_arm_and_flags_fail_closed(tmp_path):
    settings = _settings(tmp_path, {
        "run_id": "run-005-adv",
        "observe_only": False,
        "arm": "on",
        "reflex_kill": "0",
        "reflex_dry_run": "true",
    })
    assert settings["ReflexKill"] == "1"
    assert settings["ReflexDryRun"] == "1"
