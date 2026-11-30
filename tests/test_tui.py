"""Smoke + pilot tests for the Textual TUI.

Gated behind ``pytest.importorskip('textual')`` so the core suite stays green
when the optional ``tui`` extra is not installed.
"""

import ast
import asyncio
import inspect
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

textual = pytest.importorskip("textual")

import smartrim.config as C
import smartrim.tui.app as tui_app
from smartrim.tui.app import SmartRimApp
from smartrim.tui.screens import workflow as W


def test_app_instantiates():
    app = SmartRimApp()
    assert app is not None


def test_pilot_runs():
    async def run():
        app = SmartRimApp()
        async with app.run_test() as pilot:
            await pilot.pause(0.2)
            await pilot.press("r")
            await pilot.pause(0.2)

    asyncio.run(run())


def test_app_has_one_main_entry_point():
    tree = ast.parse(inspect.getsource(tui_app))
    mains = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main"]
    assert len(mains) == 1


def test_workflow_pid_file_uses_current_runtime_config():
    assert W.WorkflowScreen._pid_file() == Path(C.MONITOR_PID_FILE)


def test_workflow_starts_monitor_with_portable_python_command():
    screen = W.WorkflowScreen()
    screen.run_cmd = Mock()
    event = SimpleNamespace(button=SimpleNamespace(id="wf-start-mon"))
    screen.on_button_pressed(event)
    screen.run_cmd.assert_called_once_with(
        "Start Monitor",
        [sys.executable, "-u", "-m", "smartrim.monitor"],
        background=True,
    )


def test_windows_process_inspection_uses_cim_not_wmic(monkeypatch):
    screen = W.WorkflowScreen()
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout="python -m smartrim.monitor\n"))
    monkeypatch.setattr(W.sys, "platform", "win32")
    monkeypatch.setattr(W.subprocess, "run", run)
    assert screen._proc_cmdline(123) == "python -m smartrim.monitor"
    command = run.call_args.args[0]
    assert command[0] == "powershell.exe"
    assert "Get-CimInstance" in command[-1]
    assert "wmic" not in " ".join(command).lower()


def test_posix_process_inspection_reads_procfs_without_ps(monkeypatch):
    screen = W.WorkflowScreen()
    cmdline = Mock()
    cmdline.exists.return_value = True
    cmdline.read_bytes.return_value = b"python\0-u\0-m\0smartrim.monitor\0"
    path_factory = Mock(return_value=cmdline)
    run = Mock(side_effect=AssertionError("ps should not be needed when procfs is available"))
    monkeypatch.setattr(W.sys, "platform", "linux")
    monkeypatch.setattr(W, "Path", path_factory)
    monkeypatch.setattr(W.subprocess, "run", run)
    assert screen._proc_cmdline(123) == "python -u -m smartrim.monitor"
    path_factory.assert_called_once_with("/proc/123/cmdline")
    run.assert_not_called()


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        ("python -u -m smartrim.monitor", True),
        ('python.exe -m "smartrim.monitor" --observe-only', True),
        ("python -m 'smartrim.monitor'", True),
        ("python -m smartrim.monitor_extra", False),
        ("python -c print('smartrim.monitor')", False),
        ("notepad smartrim.monitor", False),
    ],
)
def test_monitor_pid_requires_exact_module_argument(monkeypatch, cmdline, expected):
    screen = W.WorkflowScreen()
    monkeypatch.setattr(screen, "_proc_alive", lambda pid: True)
    monkeypatch.setattr(screen, "_proc_cmdline", lambda pid: cmdline)
    assert screen._is_monitor_pid(123) is expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [(ProcessLookupError(), False), (PermissionError(), True)],
)
def test_posix_process_alive_distinguishes_missing_and_forbidden(monkeypatch, error, expected):
    screen = W.WorkflowScreen()
    kill = Mock(side_effect=error)
    monkeypatch.setattr(W.sys, "platform", "linux")
    monkeypatch.setattr(W.os, "kill", kill)
    assert screen._proc_alive(123) is expected
    kill.assert_called_once_with(123, 0)


def test_stop_monitor_refuses_unrelated_live_pid(monkeypatch):
    screen = W.WorkflowScreen()
    pid_file = screen._pid_file()
    pid_file.write_text("123\n", encoding="utf-8")
    kill = Mock()
    logs = []
    monkeypatch.setattr(screen, "_proc_alive", lambda pid: True)
    monkeypatch.setattr(screen, "_is_monitor_pid", lambda pid: False)
    monkeypatch.setattr(screen, "_log", logs.append)
    monkeypatch.setattr(W.os, "kill", kill)
    screen._stop_monitor("test")
    kill.assert_not_called()
    assert pid_file.exists()
    assert any("refusing to kill" in line for line in logs)