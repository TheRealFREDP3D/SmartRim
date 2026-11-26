"""Regression coverage for the root PowerShell and POSIX launchers."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PWSH = shutil.which("pwsh") or shutil.which("powershell")
BASH = shutil.which("bash")
if BASH is None and os.name == "nt":
    git_bash = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
    if git_bash.is_file():
        BASH = str(git_bash)

MOD_TOKEN = "launcher-test-token"

ROOT_SCRIPTS = {
    "install.ps1",
    "install.sh",
    "start-dashboard.ps1",
    "start-dashboard.sh",
    "start-monitor.ps1",
    "start-monitor.sh",
    "start-notify.ps1",
    "start-notify.sh",
    "start-ollama.ps1",
    "start-tui.ps1",
    "start-tui.sh",
    "stop-monitor.ps1",
    "stop-monitor.sh",
    "stop-ollama.ps1",
    "stop-rimsage.ps1",
    "watchdog-monitor.ps1",
    "watchdog-monitor.sh",
}

CAPTURE_MODULE = '''\
import json
import os
import sys
import time

if __name__ == "__main__":
    with open(os.environ["LAUNCH_CAPTURE"], "w", encoding="utf-8") as handle:
        json.dump({
            "argv": sys.argv,
            "module": __spec__.name if __spec__ else None,
            "cwd": os.getcwd(),
            "observe_only": os.getenv("OBSERVE_ONLY"),
            "reflex_kill": os.getenv("REFLEX_KILL"),
            "reflex_dry_run": os.getenv("REFLEX_DRY_RUN"),
            "run_id": os.getenv("RUN_ID"),
            "mod_url": os.getenv("MOD_URL"),
        }, handle)
    delay = float(os.getenv("LAUNCH_SLEEP", "0"))
    if delay:
        time.sleep(delay)
'''


def _write(path: Path, content: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _stub_repo(tmp_path: Path, *scripts: str) -> Path:
    repo = tmp_path / "repo with spaces"
    repo.mkdir()
    for name in scripts:
        shutil.copyfile(ROOT / name, repo / name)
    _write(repo / "src" / "smartrim" / "__init__.py")
    _write(
        repo / "src" / "smartrim" / "config.py",
        """\
import os
from pathlib import Path

MOD_URL = os.getenv("MOD_URL", "http://localhost:8788/")
MOD_TOKEN_FILE = os.getenv(
    "SMARTRIM_MOD_TOKEN_FILE", str(Path.home() / ".smartrim" / "mod-token.txt")
)


def load_mod_token():
    configured = os.getenv("SMARTRIM_MOD_TOKEN", "").strip()
    if configured:
        return configured
    try:
        return Path(MOD_TOKEN_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""
""",
    )
    shutil.copyfile(ROOT / "src" / "smartrim" / "mod_client.py", repo / "src" / "smartrim" / "mod_client.py")
    _write(repo / "src" / "smartrim" / "monitor.py", CAPTURE_MODULE)
    _write(repo / "src" / "smartrim" / "notify.py", CAPTURE_MODULE)
    _write(repo / "src" / "smartrim" / "dashboard.py", "")
    _write(repo / "src" / "smartrim" / "tui" / "__init__.py")
    _write(repo / "src" / "smartrim" / "tui" / "app.py", CAPTURE_MODULE)
    _write(repo / "src" / "textual.py")
    _write(repo / "src" / "pandas.py")
    _write(repo / "src" / "plotly.py")
    _write(repo / "src" / "streamlit" / "__init__.py")
    _write(repo / "src" / "streamlit" / "__main__.py", CAPTURE_MODULE)
    return repo


def _environment(repo: Path, capture: Path) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        SMARTRIM_PYTHON=sys.executable,
        LAUNCH_CAPTURE=str(capture),
        LAUNCH_SLEEP="0",
        REFLEX_KILL="0",
        REFLEX_DRY_RUN="0",
        OBSERVE_ONLY="0",
        SMARTRIM_MOD_TOKEN=MOD_TOKEN,
    )
    env.pop("MOD_URL", None)
    env.pop("SMARTRIM_MOD_TOKEN_FILE", None)
    env.pop("RUN_ID", None)
    return env


def _command(shell: str, script: Path, arguments: list[str]) -> list[str]:
    if shell == "powershell":
        return [PWSH, "-NoProfile", "-File", str(script), *arguments]
    return [BASH, script.as_posix(), *arguments]


def _run(
    shell: str,
    script: Path,
    arguments: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    input_text: str | None = None,
    timeout: int = 30,
    capture_pipes: bool = True,
) -> subprocess.CompletedProcess[str]:
    command = _command(shell, script, arguments)
    if capture_pipes:
        return subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    # A background Windows process can inherit an extra handle even with
    # Start-Process redirection. Files avoid waiting for the child to close the
    # calling test's stdout pipe while still preserving launcher diagnostics.
    out_path = cwd / "launcher.stdout.log"
    err_path = cwd / "launcher.stderr.log"
    with out_path.open("w", encoding="utf-8") as out, err_path.open("w", encoding="utf-8") as err:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            input=input_text,
            stdout=out,
            stderr=err,
            text=True,
            timeout=timeout,
            check=False,
        )
    result.stdout = out_path.read_text(encoding="utf-8")
    result.stderr = err_path.read_text(encoding="utf-8")
    return result


def _wait_for_capture(path: Path) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        time.sleep(0.05)
    raise AssertionError(f"launcher did not write {path}")


@contextmanager
def _mod_server():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
            authorization = self.headers.get("Authorization")
            calls.append({"request": request, "authorization": authorization})
            if authorization != f"Bearer {MOD_TOKEN}":
                self.send_response(401)
                response = {"jsonrpc": "2.0", "id": request.get("id"), "ok": False, "error": "unauthorized"}
            else:
                results = {
                    "mod.health": {"status": "ok"},
                    "counselor.mode.get": {"mode": "off"},
                }
                self.send_response(200)
                response = {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "ok": request.get("method") in results,
                    "result": results.get(request.get("method")),
                }
            payload = json.dumps(response).encode("utf-8")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _unrelated_monitor_lookalike() -> subprocess.Popen:
    # The exact module words appear in argv, but after `python -c`; they are data,
    # not a module invocation and must never make this process a stop target.
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "-m", "smartrim.monitor"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_root_launcher_inventory_and_portable_paths():
    actual = {path.name for path in ROOT.iterdir() if path.suffix in {".ps1", ".sh"}}
    assert actual == ROOT_SCRIPTS
    for path in ROOT.iterdir():
        if path.suffix not in {".ps1", ".sh"}:
            continue
        text = path.read_text(encoding="utf-8")
        assert "C:\\Users\\" not in text
        assert "/Users/" not in text
        assert "/home/" not in text
        assert r"D:\BACKUP" not in text
        if path.suffix == ".ps1":
            assert "$PSScriptRoot" in text
            assert "Set-Location" in text
        else:
            assert "pwd -P" in text
            assert "cd --" in text


def test_posix_launchers_are_executable_in_git():
    result = subprocess.run(
        ["git", "ls-files", "-s", "*.sh"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    rows = [line for line in result.stdout.splitlines() if line.strip()]
    assert rows
    assert all(line.startswith("100755 ") for line in rows)


@pytest.mark.skipif(PWSH is None, reason="PowerShell is not installed")
def test_all_powershell_launchers_parse():
    command = """
$failed = $false
Get-ChildItem -LiteralPath $env:LAUNCHER_REPO -Filter *.ps1 | ForEach-Object {
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$tokens, [ref]$errors)
    if ($errors.Count) { $failed = $true; $errors | ForEach-Object { Write-Output $_.Message } }
}
if ($failed) { exit 1 }
"""
    env = dict(os.environ, LAUNCHER_REPO=str(ROOT))
    result = subprocess.run(
        [PWSH, "-NoProfile", "-Command", command],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(BASH is None, reason="Bash is not installed")
def test_all_posix_launchers_parse():
    for path in ROOT.glob("*.sh"):
        result = subprocess.run(
            [BASH, "-n", path.as_posix()],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, f"{path.name}: {result.stderr}"


@pytest.mark.parametrize("shell", ["powershell", "sh"])
@pytest.mark.parametrize(
    ("script_name", "expected_module", "expected_prefix"),
    [
        ("start-tui", "smartrim.tui.app", []),
        ("start-notify", "smartrim.notify", []),
        (
            "start-dashboard",
            "streamlit.__main__",
            ["run", "dashboard.py", "--server.address", "127.0.0.1", "--server.port", "8501"],
        ),
    ],
)
def test_ui_launchers_use_selected_python_and_forward_arguments(
    tmp_path, shell, script_name, expected_module, expected_prefix
):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"{script_name}{suffix}"
    repo = _stub_repo(tmp_path, script)
    capture = tmp_path / "capture.json"
    env = _environment(repo, capture)
    outside = tmp_path / "outside"
    outside.mkdir()
    forwarded = ["--label", "value with spaces"]
    if shell == "powershell" or os.name != "nt":
        forwarded += ['quote"and\\slash', ""]
    result = _run(shell, repo / script, forwarded, cwd=outside, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    payload = _wait_for_capture(capture)
    assert Path(payload["cwd"]).resolve() == repo.resolve()
    actual = payload["argv"][1:]
    if script_name == "start-dashboard":
        assert actual[0] == "run"
        assert Path(actual[1]).resolve() == (repo / "src" / "smartrim" / "dashboard.py").resolve()
        actual = [actual[0], "dashboard.py", *actual[2:]]
    assert actual == [*expected_prefix, *forwarded]
    assert payload["module"] == expected_module


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_ui_launcher_reports_missing_dependencies(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"start-tui{suffix}"
    repo = _stub_repo(tmp_path, script)
    (repo / "src" / "textual.py").unlink()
    venv = tmp_path / "empty-venv"
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(venv)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = _environment(repo, tmp_path / "unused.json")
    env["SMARTRIM_PYTHON"] = str(venv_python)
    result = _run(shell, repo / script, [], cwd=tmp_path, env=env)
    assert result.returncode != 0
    assert "TUI dependencies are missing" in result.stdout + result.stderr


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_monitor_launcher_recovers_stale_pid_and_forwards_arguments(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    if shell == "sh" and os.name == "nt":
        pytest.skip("Git Bash cannot inspect native Windows PIDs reliably")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    start_script = f"start-monitor{suffix}"
    stop_script = f"stop-monitor{suffix}"
    repo = _stub_repo(tmp_path, start_script, stop_script)
    control = repo / "runtime" / "control"
    control.mkdir(parents=True)
    startup_lock = control / "monitor.startup.lock"
    startup_lock.mkdir()
    (startup_lock / "owner.pid").write_text("99999999", encoding="utf-8")
    if shell == "powershell":
        lock_literal = str(startup_lock).replace("'", "''")
        subprocess.run(
            [
                PWSH,
                "-NoProfile",
                "-Command",
                f"(Get-Item -LiteralPath '{lock_literal}').CreationTimeUtc = (Get-Date).AddSeconds(-60)",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
    else:
        old_time = time.time() - 60
        os.utime(startup_lock, (old_time, old_time))
    unrelated = _unrelated_monitor_lookalike()
    (control / "monitor.pid").write_text(str(unrelated.pid), encoding="utf-8")
    capture = tmp_path / "capture.json"
    env = _environment(repo, capture)
    env["LAUNCH_SLEEP"] = "30"
    token_file = tmp_path / "mod-token.txt"
    token_file.write_text(f"{MOD_TOKEN}\n", encoding="utf-8")
    env.pop("SMARTRIM_MOD_TOKEN")
    env["SMARTRIM_MOD_TOKEN_FILE"] = str(token_file)
    forwarded = ["--label", "value with spaces", 'quote"and\\slash', ""]
    try:
        with _mod_server() as (mod_url, calls):
            if shell == "powershell":
                arguments = ["-ObserveOnly", "-Force", "-ModUrl", mod_url, *forwarded]
            else:
                arguments = ["--observe-only", "--force", "--mod-url", mod_url, "--", *forwarded]
            result = _run(
                shell, repo / start_script, arguments, cwd=tmp_path, env=env, capture_pipes=False
            )
            assert result.returncode == 0, result.stdout + result.stderr
            payload = _wait_for_capture(capture)
            assert unrelated.poll() is None
            assert Path(payload["cwd"]).resolve() == repo.resolve()
            assert payload["module"] == "smartrim.monitor"
            assert payload["argv"][1:] == ["--observe-only", *forwarded]
            assert payload["observe_only"] == "1"
            assert payload["reflex_kill"] == "0"
            assert payload["reflex_dry_run"] == "0"
            assert payload["mod_url"] == mod_url
            assert [call["request"]["method"] for call in calls] == [
                "mod.health",
                "counselor.mode.get",
            ]
            assert all(call["authorization"] == f"Bearer {MOD_TOKEN}" for call in calls)
            assert not (control / "monitor.startup.lock").exists()
            assert (control / "monitor.pid").read_text(encoding="utf-8").strip() != str(unrelated.pid)
            stopped = _run(shell, repo / stop_script, [], cwd=tmp_path, env=env)
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert not (control / "monitor.pid").exists()
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=10)
        pid_file = control / "monitor.pid"
        if pid_file.exists():
            candidate = int(pid_file.read_text(encoding="utf-8").strip())
            if candidate != unrelated.pid:
                with suppress(OSError):
                    os.kill(candidate, signal.SIGTERM)


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_monitor_startup_lock_is_cleaned_on_abort(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"start-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    env = _environment(repo, tmp_path / "unused.json")
    if shell == "powershell":
        arguments = ["-ModUrl", "http://127.0.0.1:1/"]
    else:
        arguments = ["--mod-url", "http://127.0.0.1:1/"]
    result = _run(shell, repo / script, arguments, cwd=tmp_path, env=env, input_text="n\n")
    assert result.returncode == 1, result.stdout + result.stderr
    assert not (repo / "runtime" / "control" / "monitor.startup.lock").exists()


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_monitor_preflight_rejects_invalid_bearer_token(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"start-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    capture = tmp_path / "capture.json"
    env = _environment(repo, capture)
    env["SMARTRIM_MOD_TOKEN"] = "wrong-token"
    with _mod_server() as (mod_url, calls):
        arguments = (
            ["-ModUrl", mod_url] if shell == "powershell" else ["--mod-url", mod_url]
        )
        result = _run(shell, repo / script, arguments, cwd=tmp_path, env=env, input_text="n\n")
    assert result.returncode == 1, result.stdout + result.stderr
    assert [call["request"]["method"] for call in calls] == ["mod.health"]
    assert calls[0]["authorization"] == "Bearer wrong-token"
    assert not capture.exists()
    assert not (repo / "runtime" / "control" / "monitor.startup.lock").exists()


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_monitor_child_immediate_exit_cleans_pid_and_startup_lock(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"start-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    _write(
        repo / "src" / "smartrim" / "monitor.py",
        'if __name__ == "__main__":\n    raise SystemExit(7)\n',
    )
    env = _environment(repo, tmp_path / "unused.json")
    with _mod_server() as (mod_url, calls):
        arguments = (
            ["-Force", "-ModUrl", mod_url]
            if shell == "powershell"
            else ["--force", "--mod-url", mod_url]
        )
        result = _run(shell, repo / script, arguments, cwd=tmp_path, env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert [call["request"]["method"] for call in calls] == [
        "mod.health",
        "counselor.mode.get",
    ]
    control = repo / "runtime" / "control"
    assert not (control / "monitor.pid").exists()
    assert not (control / "monitor.startup.lock").exists()


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_monitor_startup_refuses_a_live_lock_owner(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"start-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    startup_lock = repo / "runtime" / "control" / "monitor.startup.lock"
    startup_lock.mkdir(parents=True)
    (startup_lock / "owner.pid").write_text(str(os.getpid()), encoding="utf-8")
    env = _environment(repo, tmp_path / "unused.json")
    arguments = (
        ["-Force", "-ModUrl", "http://127.0.0.1:1/"]
        if shell == "powershell"
        else ["--force", "--mod-url", "http://127.0.0.1:1/"]
    )
    result = _run(shell, repo / script, arguments, cwd=tmp_path, env=env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert startup_lock.is_dir()


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_stop_monitor_refuses_unrelated_process_with_module_words_in_argv(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    if shell == "sh" and os.name == "nt":
        pytest.skip("Git Bash cannot inspect native Windows PIDs reliably")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"stop-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    control = repo / "runtime" / "control"
    control.mkdir(parents=True)
    unrelated = _unrelated_monitor_lookalike()
    (control / "monitor.pid").write_text(str(unrelated.pid), encoding="utf-8")
    try:
        result = _run(shell, repo / script, [], cwd=tmp_path, env=dict(os.environ))
        assert result.returncode == 1, result.stdout + result.stderr
        assert unrelated.poll() is None
        assert not (control / "monitor.pid").exists()
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=10)


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_watchdog_without_active_record_preserves_ambient_safety_flags(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    script = f"watchdog-monitor{suffix}"
    repo = _stub_repo(tmp_path, script)
    env = dict(os.environ)
    env.update(
        SMARTRIM_PYTHON=sys.executable,
        OBSERVE_ONLY="1",
        REFLEX_KILL="0",
        REFLEX_DRY_RUN="0",
        RUN_ID="run-123-obs",
    )
    arguments = ["-PrintRestartSettings"] if shell == "powershell" else ["--print-restart-settings"]
    result = _run(shell, repo / script, arguments, cwd=tmp_path, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    settings = json.loads(result.stdout)
    assert settings["RunId"] == "run-123-obs"
    assert settings["ObserveOnly"] is True
    assert settings["ReflexKill"] == "0"
    assert settings["ReflexDryRun"] == "0"
    assert "--observe-only" in settings["Arguments"]


@pytest.mark.parametrize("shell", ["powershell", "sh"])
def test_watchdog_restart_preserves_recorded_run_and_arm(tmp_path, shell):
    if shell == "powershell" and (PWSH is None or os.name != "nt"):
        pytest.skip("Windows PowerShell is not available")
    if shell == "sh" and BASH is None:
        pytest.skip("Bash is not installed")
    if shell == "sh" and os.name == "nt":
        pytest.skip("Git Bash cannot inspect native Windows PIDs reliably")
    suffix = ".ps1" if shell == "powershell" else ".sh"
    watchdog_script = f"watchdog-monitor{suffix}"
    stop_script = f"stop-monitor{suffix}"
    repo = _stub_repo(tmp_path, watchdog_script, stop_script)
    control = repo / "runtime" / "control"
    control.mkdir(parents=True)
    (control / "active.json").write_text(
        json.dumps(
            {
                "run_id": "run-456-adv",
                "arm": "reflex",
                "observe_only": False,
                "reflex_kill": "0",
                "reflex_dry_run": "0",
            }
        ),
        encoding="utf-8",
    )
    capture = tmp_path / "capture.json"
    env = _environment(repo, capture)
    env.update(LAUNCH_SLEEP="30", OBSERVE_ONLY="1", REFLEX_KILL="1", REFLEX_DRY_RUN="1")
    arguments = (
        ["-CheckIntervalSeconds", "1"]
        if shell == "powershell"
        else ["--check-interval", "1"]
    )
    out_path = tmp_path / "watchdog.stdout.log"
    err_path = tmp_path / "watchdog.stderr.log"
    stopped = None
    with out_path.open("w", encoding="utf-8") as out, err_path.open("w", encoding="utf-8") as err:
        process = subprocess.Popen(
            _command(shell, repo / watchdog_script, arguments),
            cwd=tmp_path,
            env=env,
            stdout=out,
            stderr=err,
            text=True,
        )
        try:
            payload = _wait_for_capture(capture)
            assert payload["module"] == "smartrim.monitor"
            assert payload["argv"][1:] == ["--advise"]
            assert payload["run_id"] == "run-456-adv"
            assert payload["observe_only"] == "0"
            assert payload["reflex_kill"] == "0"
            assert payload["reflex_dry_run"] == "0"
            assert payload["mod_url"] == "http://localhost:8788/"
            (control / "monitor.watchdog.stop").write_text("stop\n", encoding="utf-8")
            assert process.wait(timeout=20) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            stopped = _run(shell, repo / stop_script, [], cwd=tmp_path, env=env)
    assert stopped is not None
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert not (control / "monitor.pid").exists()


@pytest.mark.skipif(BASH is None, reason="Bash is not installed")
def test_posix_watchdog_restores_recorded_reflex_mode_and_fails_closed(tmp_path):
    repo = _stub_repo(tmp_path, "watchdog-monitor.sh")
    control = repo / "runtime" / "control"
    control.mkdir(parents=True)
    active = control / "active.json"
    active.write_text(
        json.dumps(
            {
                "run_id": "run-321-adv",
                "arm": "reflex",
                "observe_only": False,
                "reflex_kill": 0,
                "reflex_dry_run": 0,
            }
        ),
        encoding="utf-8",
    )
    env = dict(os.environ)
    env.update(SMARTRIM_PYTHON=sys.executable, OBSERVE_ONLY="1", REFLEX_KILL="1", REFLEX_DRY_RUN="1")
    result = _run(
        "sh", repo / "watchdog-monitor.sh", ["--print-restart-settings"], cwd=tmp_path, env=env
    )
    assert result.returncode == 0, result.stdout + result.stderr
    settings = json.loads(result.stdout)
    assert settings["RunId"] == "run-321-adv"
    assert settings["ObserveOnly"] is False
    assert settings["ReflexKill"] == "0"
    assert settings["ReflexDryRun"] == "0"
    assert "--advise" in settings["Arguments"]

    active.write_text("partial json", encoding="utf-8")
    result = _run(
        "sh", repo / "watchdog-monitor.sh", ["--print-restart-settings"], cwd=tmp_path, env=env
    )
    assert result.returncode == 0, result.stdout + result.stderr
    settings = json.loads(result.stdout)
    assert settings["ObserveOnly"] is True
    assert settings["ReflexKill"] == "1"
    assert settings["ReflexDryRun"] == "1"


def test_launchers_do_not_use_unsafe_network_or_process_sweep_defaults():
    monitor_scripts = [
        (ROOT / f"start-monitor{suffix}").read_text(encoding="utf-8") for suffix in (".ps1", ".sh")
    ]
    watchdog_scripts = [
        (ROOT / f"watchdog-monitor{suffix}").read_text(encoding="utf-8")
        for suffix in (".ps1", ".sh")
    ]
    for text in monitor_scripts:
        assert "from smartrim.mod_client import ModClient" in text
        assert '"mod.health"' in text
        assert '"counselor.mode.get"' in text
        assert "http://localhost:8788/" in text
        assert "0.0.0.0" not in text
    for text in watchdog_scripts:
        assert "MOD_URL" in text
        assert "http://localhost:8788/" in text
    stop_ps = (ROOT / "stop-monitor.ps1").read_text(encoding="utf-8")
    assert 'Get-CimInstance Win32_Process -Filter "Name=\'python.exe\'"' not in stop_ps + watchdog_scripts[0]
    assert "monitor.py*" not in stop_ps + watchdog_scripts[0]
    dashboard = (ROOT / "start-dashboard.ps1").read_text(encoding="utf-8")
    assert "--server.address 127.0.0.1" in dashboard
    ollama = (ROOT / "start-ollama.ps1").read_text(encoding="utf-8")
    assert 'Set-EnvironmentDefault "OLLAMA_HOST" "127.0.0.1:11434"' in ollama
    assert 'Set-EnvironmentDefault "OLLAMA_ORIGINS" "http://127.0.0.1:*"' in ollama
