"""Unified SmartRim entrypoint.

Single command surface for operational tasks, session management, and the
existing game CLI. Default action launches the TUI.

Usage:
    smartrim                       # launch TUI
    smartrim tui                   # launch TUI
    smartrim monitor start [...]   # start reflex monitor
    smartrim monitor stop          # stop reflex monitor
    smartrim monitor status        # monitor status
    smartrim ollama start|stop|status
    smartrim dashboard [-- ...]
    smartrim notify [--once ...]
    smartrim watchdog [...]
    smartrim rimsage stop [...]
    smartrim session status|ready|archive|process
    smartrim <game-cli-command>    # delegated to smartrim.cli
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from smartrim import config

# Commands handled by the legacy game CLI.
_GAME_COMMANDS = None


def _game_commands() -> set[str]:
    global _GAME_COMMANDS
    if _GAME_COMMANDS is None:
        from smartrim import cli

        _GAME_COMMANDS = set(cli.COMMANDS)
    return _GAME_COMMANDS


def _repo_root() -> Path:
    return Path(config.BASE_DIR)


def _python_exe() -> str:
    configured = os.getenv("SMARTRIM_PYTHON", "").strip()
    if configured:
        p = Path(configured)
        if p.exists():
            return str(p.resolve())
        found = shutil.which(configured)
        if found:
            return found
        raise FileNotFoundError(f"SMARTRIM_PYTHON does not identify a Python executable: {configured}")
    # Prefer the current interpreter when it looks like the project venv.
    return sys.executable


def _src_env() -> dict[str, str]:
    env = dict(os.environ)
    src = str(_repo_root() / "src")
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src if not existing else src + os.pathsep + existing
    return env


def _check_import(module: str, python: str | None = None, env: dict | None = None) -> tuple[bool, str]:
    py = python or _python_exe()
    e = env or _src_env()
    proc = subprocess.run(
        [py, "-c", f"import {module}"],
        cwd=str(_repo_root()),
        env=e,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode == 0:
        return True, ""
    detail = (proc.stderr or proc.stdout or "").strip()
    return False, detail


def _print_err(msg: str) -> None:
    print(msg, file=sys.stderr)


# ---------- monitor ----------

_MONITOR_CMD_RE = re.compile(r'(^|\s)"?-m"?\s+"?smartrim\.monitor"?(\s|$)')


def _is_monitor_command_line(command_line: str | None) -> bool:
    if not command_line:
        return False
    m = _MONITOR_CMD_RE.search(command_line)
    if not m:
        return False
    prefix = command_line[: m.start()]
    return not re.search(r'(^|\s)"?(-c|-m)"?(\s|$)', prefix)


def _pid_alive(pid: int) -> bool:
    return config._pid_alive(pid)


def _read_pid_file(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        pid = int(text)
    except ValueError:
        return None
    return pid if pid > 0 else None


def _windows_command_line(pid: int) -> str | None:
    if os.name != "nt":
        return None
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter \"ProcessId = {pid}\").CommandLine"],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode != 0:
            return None
        out = proc.stdout.strip()
        return out or None
    except OSError:
        return None


def _verified_monitor_process(pid: int) -> bool:
    if not _pid_alive(pid):
        return False
    if os.name == "nt":
        cmd = _windows_command_line(pid)
        return _is_monitor_command_line(cmd)
    # POSIX: best effort - check /proc cmdline when available
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            raw = proc_cmdline.read_bytes().replace(b"\x00", " ").decode("utf-8", errors="ignore")
            return _is_monitor_command_line(raw)
        except OSError:
            return False
    return True  # cannot verify deeply; pid alive is weak signal


def _remove_pid_file_if_matches(pid_file: Path, expected: int | None) -> None:
    if not pid_file.exists():
        return
    current = _read_pid_file(pid_file)
    if expected is None or current == expected:
        with contextlib.suppress(OSError):
            pid_file.unlink()


def _acquire_startup_lock(lock_dir: Path) -> bool:
    owner_file = lock_dir / "owner.pid"
    try:
        lock_dir.mkdir(parents=False, exist_ok=False)
        owner_file.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except FileExistsError:
        pass
    except OSError:
        return False

    # stale lock recovery
    try:
        owner_text = owner_file.read_text(encoding="utf-8").strip()
        owner_pid = int(owner_text)
    except Exception:
        owner_pid = 0
    if owner_pid > 0 and _pid_alive(owner_pid):
        return False
    try:
        age = time.time() - lock_dir.stat().st_ctime
    except OSError:
        age = 0
    if age < 30:
        return False
    quarantine = lock_dir.with_name(f"{lock_dir.name}.stale.{os.getpid()}.{int(time.time() * 1000)}")
    try:
        lock_dir.rename(quarantine)
        shutil.rmtree(quarantine, ignore_errors=True)
    except OSError:
        return False
    try:
        lock_dir.mkdir(parents=False, exist_ok=False)
        owner_file.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except OSError:
        return False


def _release_startup_lock(lock_dir: Path) -> None:
    owner_file = lock_dir / "owner.pid"
    try:
        owner = owner_file.read_text(encoding="utf-8").strip()
    except OSError:
        owner = ""
    if owner == str(os.getpid()):
        shutil.rmtree(lock_dir, ignore_errors=True)


def _monitor_preflight(mod_url: str) -> tuple[bool, str]:
    from smartrim.mod_client import ModClient

    try:
        client = ModClient(url=mod_url, delay=0, max_retries=1)
        for method in ("mod.health", "counselor.mode.get"):
            response = client.call(method, timeout=2)
            if not isinstance(response, dict) or not response.get("ok"):
                detail = response.get("error") if isinstance(response, dict) else "invalid response"
                return False, f"{method} failed: {detail}"
    except Exception as exc:
        return False, f"SmartRim mod endpoint {mod_url} is unreachable or unauthenticated: {exc}"
    return True, ""


def _monitor_stop_timeout() -> float:
    """Seconds to wait for a cooperative shutdown before falling back to a kill."""
    raw = os.getenv("MONITOR_STOP_TIMEOUT", "").strip()
    try:
        value = float(raw)
    except ValueError:
        return 15.0
    return max(1.0, min(120.0, value))


def _request_monitor_shutdown(stop_file: Path) -> bool:
    """Ask the poll loop to return through its `finally`; False if unsupported."""
    try:
        stop_file.parent.mkdir(parents=True, exist_ok=True)
        stop_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
        return True
    except OSError as e:
        _print_err(f"Could not write shutdown request ({e}); falling back to SIGTERM")
        return False


def cmd_monitor_start(args: argparse.Namespace) -> int:
    repo = _repo_root()
    control = Path(config.CONTROL_DIR)
    control.mkdir(parents=True, exist_ok=True)
    pid_file = Path(config.MONITOR_PID_FILE)
    log_file = Path(config.MONITOR_LOG_FILE)
    err_log_file = Path(config.MONITOR_ERR_LOG_FILE)
    startup_lock = Path(config.MONITOR_STARTUP_LOCK)

    if not _acquire_startup_lock(startup_lock):
        _print_err(f"Another startup is in progress or lock is not stale: {startup_lock}")
        return 1
    try:
        # existing monitor?
        existing = _read_pid_file(pid_file)
        if existing and _verified_monitor_process(existing):
            print(f"Monitor is already running (PID {existing})")
            print(f"View log: {log_file}")
            return 0
        if existing is not None:
            _remove_pid_file_if_matches(pid_file, existing)
        # A monitor that was killed outright leaves active.json behind. Other
        # processes resolve the run from it, so a dead pid must not keep naming
        # a run that is no longer producing snapshots.
        active = config.read_active_run()
        if isinstance(active, dict):
            recorded_pid = active.get("pid")
            try:
                recorded_pid = int(recorded_pid) if recorded_pid is not None else None
            except (TypeError, ValueError):
                recorded_pid = None
            if recorded_pid is not None and not _pid_alive(recorded_pid):
                config.clear_active_run(pid=recorded_pid)
                print(f"Cleared stale active run (dead PID {recorded_pid})")
        # A stop request for a monitor that is already gone must not stop the
        # one we are about to start. The monitor also discards it on startup;
        # clearing here keeps the "start" output honest.
        with contextlib.suppress(OSError):
            Path(config.MONITOR_STOP_FILE).unlink()

        py = _python_exe()
        ok, detail = _check_import("smartrim.monitor", py)
        if not ok:
            _print_err("SmartRim monitor dependencies are missing. Run install.ps1/install.sh first.")
            if detail:
                _print_err(detail)
            return 1

        mod_url = args.mod_url or os.getenv("MOD_URL") or "http://localhost:8788/"
        env = _src_env()
        env["MOD_URL"] = mod_url

        observe_only = bool(args.observe_only)
        env["OBSERVE_ONLY"] = "1" if observe_only else "0"

        preflight_ok, preflight_err = _monitor_preflight(mod_url)
        if not preflight_ok:
            print("[OFFLINE] " + preflight_err)
            if not args.force:
                if not sys.stdin.isatty():
                    _print_err("Startup aborted: mod unreachable and no TTY for prompt. Use --force.")
                    return 1
                answer = input("Start monitor anyway (it will retry every 30s)? (y/N) ").strip().lower()
                if answer not in ("y", "yes"):
                    print("Startup aborted.")
                    return 1
            else:
                print("[-Force specified: proceeding with monitor startup]")

        # rotate oversized log
        try:
            if log_file.exists() and log_file.stat().st_size > 5 * 1024 * 1024:
                archive = control / f"monitor.{datetime.now().strftime('%Y%m%d-%H%M%S')}.log"
                log_file.rename(archive)
                print(f"Rotated oversized log to {archive}")
        except OSError:
            pass

        py_args = [py, "-u", "-m", "smartrim.monitor"]
        if observe_only:
            py_args.append("--observe-only")
        else:
            py_args.append("--advise")
        forwarded = list(getattr(args, "forwarded", []) or [])
        py_args.extend(forwarded)

        with log_file.open("a", encoding="utf-8") as out, err_log_file.open("a", encoding="utf-8") as err:
            creationflags = 0
            popen_kwargs = {
                "cwd": str(repo),
                "env": env,
                "stdout": out,
                "stderr": err,
                "stdin": subprocess.DEVNULL,
            }
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                popen_kwargs["creationflags"] = creationflags
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(py_args, **popen_kwargs)

        time.sleep(0.75)
        if proc.poll() is not None:
            detail = ""
            with contextlib.suppress(OSError):
                detail = err_log_file.read_text(encoding="utf-8", errors="ignore").strip()
            _print_err(f"Monitor failed to start (exit {proc.returncode}).")
            if detail:
                _print_err(detail[-2000:])
            _remove_pid_file_if_matches(pid_file, proc.pid)
            return 1

        # The launcher is not always the process that runs the loop: a venv
        # ``python.exe`` shim re-execs the real interpreter, so ``proc.pid`` can
        # be a parent that exits with its child. The monitor records the PID it
        # actually runs as, and stop/status resolve that record, so report it.
        monitor_pid = _read_pid_file(pid_file) or proc.pid
        if not pid_file.exists():
            with contextlib.suppress(OSError):
                pid_file.write_text(str(proc.pid), encoding="utf-8")
        mode = "adviser OFF (observe only)" if observe_only else "adviser ON"
        print(f"Monitor started (PID {monitor_pid}, {mode}). Runtime: runtime/<run-id>")
        print(f"Log: {log_file}")
        print("Stop with: smartrim monitor stop")
        return 0
    finally:
        _release_startup_lock(startup_lock)


def cmd_monitor_stop(args: argparse.Namespace) -> int:
    pid_file = Path(config.MONITOR_PID_FILE)
    pid = _read_pid_file(pid_file)
    if pid is None:
        print("Monitor is not running (no/invalid PID file)")
        _remove_pid_file_if_matches(pid_file, None)
        return 0
    if not _verified_monitor_process(pid):
        if _pid_alive(pid):
            _print_err(f"PID {pid} exists but is not a SmartRim monitor; leaving it running")
            _remove_pid_file_if_matches(pid_file, pid)
            return 1
        print("Monitor is not running (stale PID file)")
        _remove_pid_file_if_matches(pid_file, pid)
        return 0

    active = config.read_active_run()
    active_run_id = None
    if isinstance(active, dict) and active.get("pid") in (None, pid):
        rid = str(active.get("run_id") or "").strip()
        if rid and rid != config.UNSET_RUN_ID:
            active_run_id = rid

    print(f"Stopping monitor (PID {pid})...")
    stop_file = Path(config.MONITOR_STOP_FILE)
    timeout = _monitor_stop_timeout()
    graceful = _request_monitor_shutdown(stop_file)
    if graceful:
        print("Requested a clean shutdown (control file)...")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and _pid_alive(pid):
            time.sleep(0.1)
    if _pid_alive(pid):
        if graceful:
            _print_err(
                f"Monitor did not stop within {timeout:.0f}s; falling back to SIGTERM"
            )
        if not _verified_monitor_process(pid):
            _print_err(f"PID {pid} no longer identifies the monitor; leaving it running")
            return 1
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as e:
            _print_err(f"Failed to stop monitor: {e}")
            return 1
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.25)
    if _pid_alive(pid):
        if not _verified_monitor_process(pid):
            _print_err(f"PID {pid} no longer identifies the monitor; leaving it running")
            return 1
        try:
            sig = signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM
            os.kill(pid, sig)
        except OSError:
            pass
    # The loop removes the request when it consumes it; a file left here means
    # the monitor never saw it (old build, hard kill). Do not strand it.
    with contextlib.suppress(OSError):
        stop_file.unlink()
    _remove_pid_file_if_matches(pid_file, pid)

    if active_run_id:
        try:
            run_dir = config.run_dir(active_run_id)
            end_path = os.path.join(run_dir, "end.json")
            if not os.path.isfile(end_path):
                from smartrim import runmarker

                runmarker.close_run(
                    active_run_id,
                    stop_reason="manual_close",
                    note="monitor stopped by user",
                )
                print(f"Finalized run marker: {active_run_id} (manual_close)")
        except FileNotFoundError:
            # The monitor was stopped before its first successful poll, so the
            # run produced no snapshots, advice or actions. There is nothing to
            # finalize; reporting that as a failed finalize read as a real error.
            print(f"Run {active_run_id} never polled (no artifacts); no end marker needed")
        except FileExistsError:
            pass
        except Exception as e:
            _print_err(f"Monitor stopped but failed to finalize run marker for {active_run_id}: {e}")

    print("Monitor stopped")
    return 0


def cmd_monitor_status(args: argparse.Namespace) -> int:
    pid_file = Path(config.MONITOR_PID_FILE)
    pid = _read_pid_file(pid_file)
    active = config.read_active_run()
    if pid and _verified_monitor_process(pid):
        print(f"monitor: running (PID {pid})")
    elif pid and _pid_alive(pid):
        print(f"monitor: pid {pid} alive but not verified as SmartRim monitor")
    else:
        print("monitor: not running")
    if active:
        print(f"active_run: {active.get('run_id')} arm={active.get('arm')} observe_only={active.get('observe_only')}")
    else:
        print("active_run: none")
    print(f"log: {config.MONITOR_LOG_FILE}")
    return 0


# ---------- ollama ----------

def _ollama_host() -> str:
    return os.getenv("OLLAMA_HOST", "127.0.0.1:11434")


def _ollama_health_url() -> str:
    host = _ollama_host()
    base = host.rstrip("/") if host.startswith(("http://", "https://")) else f"http://{host}"
    return base + "/api/version"


def _ollama_version() -> str | None:
    try:
        import urllib.request
        with urllib.request.urlopen(_ollama_health_url(), timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        v = data.get("version")
        return str(v) if v else None
    except Exception:
        return None


def _find_ollama_exe() -> str | None:
    configured = os.getenv("OLLAMA_EXE")
    if configured and (Path(configured).exists() or shutil.which(configured)):
        return configured
    found = shutil.which("ollama")
    if found:
        return found
    if os.name == "nt":
        local = os.getenv("LOCALAPPDATA")
        if local:
            cand = Path(local) / "Programs" / "Ollama" / "ollama.exe"
            if cand.exists():
                return str(cand)
    return None


def cmd_ollama_start(args: argparse.Namespace) -> int:
    exe = _find_ollama_exe()
    if not exe:
        _print_err("ollama was not found. Install it or set OLLAMA_EXE.")
        return 1
    env = dict(os.environ)
    defaults = {
        "OLLAMA_HOST": "127.0.0.1:11434",
        "OLLAMA_FLASH_ATTENTION": "1",
        "OLLAMA_KV_CACHE_TYPE": "q8_0",
        "OLLAMA_NUM_PARALLEL": "1",
        "OLLAMA_MAX_LOADED_MODELS": "2",
        "OLLAMA_KEEP_ALIVE": "30m",
        "OLLAMA_NUM_GPU": "999",
        "OLLAMA_ORIGINS": "http://127.0.0.1:*",
        "OLLAMA_DEBUG": "1",
    }
    for k, v in defaults.items():
        env.setdefault(k, v)
    ver = _ollama_version()
    if ver:
        print(f"Ollama server already running: {ver}")
        return 0
    control = Path(config.CONTROL_DIR)
    control.mkdir(parents=True, exist_ok=True)
    out_log = control / "ollama-serve.out.log"
    err_log = control / "ollama-serve.err.log"
    for p in (out_log, err_log):
        with contextlib.suppress(OSError):
            p.unlink()
    with out_log.open("w", encoding="utf-8") as out, err_log.open("w", encoding="utf-8") as err:
        kwargs = {"cwd": str(_repo_root()), "env": env, "stdout": out, "stderr": err, "stdin": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen([exe, "serve"], **kwargs)
    for _ in range(40):
        time.sleep(0.5)
        if proc.poll() is not None:
            detail = ""
            with contextlib.suppress(OSError):
                detail = err_log.read_text(encoding="utf-8", errors="ignore").strip()
            _print_err(f"Ollama exited before ready. stderr:\n{detail}")
            return 1
        ver = _ollama_version()
        if ver:
            print(f"Ollama server started: {ver}")
            return 0
    with contextlib.suppress(OSError):
        proc.terminate()
    _print_err("Ollama server did not become ready.")
    return 1


def cmd_ollama_stop(args: argparse.Namespace) -> int:
    if os.name == "nt":
        proc = subprocess.run(["taskkill", "/IM", "ollama.exe", "/F"], capture_output=True, text=True)
        if proc.returncode == 0:
            print("Stopped Ollama server")
        else:
            print("No Ollama server process running")
        return 0
    proc = subprocess.run(["pkill", "-f", "ollama serve"], capture_output=True, text=True)
    print("Stopped Ollama server" if proc.returncode == 0 else "No Ollama server process running")
    return 0


def cmd_ollama_status(args: argparse.Namespace) -> int:
    ver = _ollama_version()
    if ver:
        print(f"ollama: running ({ver}) at {_ollama_host()}")
        return 0
    print(f"ollama: not running at {_ollama_host()}")
    return 1


# ---------- dashboard / notify / tui / rimsage ----------

def cmd_dashboard(args: argparse.Namespace) -> int:
    py = _python_exe()
    env = _src_env()
    ok, _ = _check_import("streamlit", py, env)
    ok2, _ = _check_import("smartrim.dashboard", py, env)
    if not ok or not ok2:
        _print_err('Dashboard dependencies are missing. Run: python -m pip install -e ".[dashboard]"')
        return 1
    dash = _repo_root() / "src" / "smartrim" / "dashboard.py"
    cmd = [py, "-m", "streamlit", "run", str(dash), "--server.address", "127.0.0.1", "--server.port", "8501"]
    cmd.extend(getattr(args, "forwarded", []) or [])
    return subprocess.call(cmd, cwd=str(_repo_root()), env=env)


def cmd_notify(args: argparse.Namespace) -> int:
    py = _python_exe()
    env = _src_env()
    ok, _ = _check_import("smartrim.notify", py, env)
    if not ok:
        _print_err("SmartRim dependencies are missing. Run install first.")
        return 1
    cmd = [py, "-m", "smartrim.notify", *(getattr(args, "forwarded", []) or [])]
    return subprocess.call(cmd, cwd=str(_repo_root()), env=env)


def cmd_tui(args: argparse.Namespace) -> int:
    py = _python_exe()
    env = _src_env()
    ok, _ = _check_import("textual", py, env)
    ok2, _ = _check_import("smartrim.tui.app", py, env)
    if not ok or not ok2:
        _print_err('TUI dependencies are missing. Run: python -m pip install -e ".[tui]"')
        return 1
    cmd = [py, "-m", "smartrim.tui.app", *(getattr(args, "forwarded", []) or [])]
    return subprocess.call(cmd, cwd=str(_repo_root()), env=env)


def cmd_rimsage_stop(args: argparse.Namespace) -> int:
    repo = _repo_root()
    pid_file = args.pid_file or os.getenv("RIMSAGE_PID_FILE")
    if not pid_file:
        candidates = [
            repo / ".DEV" / "RimSage" / "rimsage.pid",
            repo / "RimSage" / "rimsage.pid",
            repo.parent / "RimSage" / "rimsage.pid",
        ]
        for c in candidates:
            if c.exists():
                pid_file = str(c)
                break
    if not pid_file or not Path(pid_file).exists():
        print("RimSage PID file not found. Set RIMSAGE_PID_FILE or pass --pid-file.")
        return 0
    pf = Path(pid_file)
    pid = _read_pid_file(pf)
    if not pid:
        _print_err(f"Invalid PID in RimSage PID file: {pf}")
        pf.unlink(missing_ok=True)
        return 1
    if not _pid_alive(pid):
        print("RimSage process not found; cleaning up stale PID file")
        pf.unlink(missing_ok=True)
        return 0
    cmdline = _windows_command_line(pid) if os.name == "nt" else None
    if cmdline is not None and "rimsage" not in cmdline.lower():
        _print_err(f"PID {pid} is not a recognizable RimSage process; leaving it running")
        pf.unlink(missing_ok=True)
        return 1
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError as e:
        _print_err(f"Failed to stop RimSage: {e}")
        return 1
    pf.unlink(missing_ok=True)
    print(f"RimSage stopped (PID {pid})")
    return 0

# ---------- watchdog ----------

def _watchdog_log(log_file: Path, msg: str) -> None:
    line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  {msg}"
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    print(line)


def _watchdog_restart_settings() -> dict:
    active_file = Path(config.ACTIVE_RUN_FILE)
    active = config.read_active_run()
    if active_file.exists() and not active:
        return {"RunId": "", "ObserveOnly": True, "ReflexKill": "1", "ReflexDryRun": "1",
                "Arguments": ["-u", "-m", "smartrim.monitor", "--observe-only"]}
    if active:
        run_id = str(active.get("run_id") or "")
        arm = str(active.get("arm") or "").lower()
        has_obs = "observe_only" in active
        if arm in ("off", "obs", "observe", "observe-only", "observe_only"):
            observe_only = True
        elif has_obs:
            observe_only = bool(active.get("observe_only"))
        elif arm in ("on", "adv", "advice", "adviser", "advisor", "reflex"):
            observe_only = False
        else:
            observe_only = True
        reflex_kill = "1"
        reflex_dry_run = str(active.get("reflex_dry_run", "1"))
        rk = str(active.get("reflex_kill", "1"))
        if arm == "reflex" and rk in ("0", ""):
            reflex_kill = "0"
        if reflex_dry_run not in ("0", "1"):
            reflex_dry_run = "1"
    else:
        run_id = os.getenv("RUN_ID", "")
        observe_only = os.getenv("OBSERVE_ONLY", "0") == "1"
        reflex_kill = os.getenv("REFLEX_KILL", "1") if os.getenv("REFLEX_KILL") in ("0", "1") else "1"
        reflex_dry_run = os.getenv("REFLEX_DRY_RUN", "1") if os.getenv("REFLEX_DRY_RUN") in ("0", "1") else "1"
    args = ["-u", "-m", "smartrim.monitor", "--observe-only" if observe_only else "--advise"]
    return {"RunId": run_id, "ObserveOnly": observe_only, "ReflexKill": reflex_kill,
            "ReflexDryRun": reflex_dry_run, "Arguments": args}


def cmd_watchdog(args: argparse.Namespace) -> int:
    stop_file = Path(config.WATCHDOG_STOP_FILE)
    log_file = Path(config.WATCHDOG_LOG_FILE)
    pid_file = Path(config.MONITOR_PID_FILE)
    interval = max(1, int(args.check_interval))
    if args.print_restart_settings:
        print(json.dumps(_watchdog_restart_settings()))
        return 0
    if args.detached:
        py = _python_exe()
        env = _src_env()
        cmd = [py, "-m", "smartrim.app", "watchdog", "--check-interval", str(interval)]
        kwargs = {"cwd": str(_repo_root()), "env": env, "stdin": subprocess.DEVNULL,
                  "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
        print(f"Watchdog started (detached). Log: {log_file}")
        return 0

    stop_file.unlink(missing_ok=True) if hasattr(Path, "unlink") else None
    with contextlib.suppress(OSError):
        stop_file.unlink()
    _watchdog_log(log_file, f"Watchdog started. RUN_ID={os.getenv('RUN_ID','')}")
    while True:
        if stop_file.exists():
            _watchdog_log(log_file, "Stop file found. Exiting.")
            with contextlib.suppress(OSError):
                stop_file.unlink()
            return 0
        settings = _watchdog_restart_settings()
        run_id = settings.get("RunId") or ""
        env = _src_env()
        if run_id:
            env["RUN_ID"] = run_id
        else:
            env.pop("RUN_ID", None)
        env["OBSERVE_ONLY"] = "1" if settings.get("ObserveOnly") else "0"
        env["REFLEX_KILL"] = str(settings.get("ReflexKill", "1"))
        env["REFLEX_DRY_RUN"] = str(settings.get("ReflexDryRun", "1"))
        env.setdefault("MOD_URL", "http://localhost:8788/")
        if run_id:
            end_marker = _repo_root() / "runtime" / run_id / "end.json"
            if end_marker.exists():
                _watchdog_log(log_file, f"Run-end marker present for {run_id}. Exiting.")
                return 0
        existing = _read_pid_file(pid_file)
        if not (existing and _verified_monitor_process(existing)):
            _watchdog_log(log_file, f"Monitor not running. Restarting run={run_id or '<auto>'} observe_only={settings.get('ObserveOnly')} kill={env['REFLEX_KILL']} dry={env['REFLEX_DRY_RUN']}")
            py = _python_exe()
            ok, _ = _check_import("smartrim.monitor", py, env)
            if not ok:
                _watchdog_log(log_file, "Monitor restart skipped: dependencies missing.")
            else:
                cmd = [py, "-u", "-m", "smartrim.monitor", *settings.get("Arguments", ["-u", "-m", "smartrim.monitor", "--advise"])[3:]]
                with Path(config.MONITOR_LOG_FILE).open("a", encoding="utf-8") as out, Path(config.MONITOR_ERR_LOG_FILE).open("a", encoding="utf-8") as err:
                    kwargs = {"cwd": str(_repo_root()), "env": env, "stdout": out, "stderr": err, "stdin": subprocess.DEVNULL}
                    if os.name == "nt":
                        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    else:
                        kwargs["start_new_session"] = True
                    try:
                        proc = subprocess.Popen(cmd, **kwargs)
                        time.sleep(5)
                        if proc.poll() is None and _verified_monitor_process(proc.pid):
                            if not pid_file.exists():
                                with contextlib.suppress(OSError):
                                    pid_file.write_text(str(proc.pid), encoding="utf-8")
                            _watchdog_log(log_file, f"Monitor restarted (PID {proc.pid}).")
                        else:
                            _watchdog_log(log_file, "Monitor restart FAILED. Will retry.")
                    except Exception as e:
                        _watchdog_log(log_file, f"Monitor restart FAILED: {e}. Will retry.")
        time.sleep(interval)


# ---------- session management (MVP) ----------

def _run_artifacts(run_id: str) -> dict:
    run_dir = Path(config.RUNTIME_DIR) / run_id
    return {
        "run_dir": str(run_dir),
        "exists": run_dir.exists(),
        "end": (run_dir / "end.json").exists(),
        "snapshots": any((run_dir / "snapshots").glob("*.json")) if (run_dir / "snapshots").exists() else False,
        "advice": (run_dir / "advice.jsonl").exists(),
        "actions": (run_dir / "actions.jsonl").exists(),
        "tasks": (run_dir / "tasks.json").exists(),
        "debrief_bundle": any((run_dir / "debriefs").glob("*.bundle.md")) if (run_dir / "debriefs").exists() else False,
        "debrief_llm": any((run_dir / "debriefs").glob("*llm*.md")) if (run_dir / "debriefs").exists() else False,
        "candidates": any((run_dir / "candidates").glob("*.jsonl")) if (run_dir / "candidates").exists() else False,
    }


def _session_state(run_id: str | None) -> dict:
    if not run_id:
        return {"run_id": None, "state": "no-run", "next": "Start a monitor run: smartrim monitor start", "blockers": [], "artifacts": {}}
    art = _run_artifacts(run_id)
    blockers = []
    if not art["exists"]:
        return {"run_id": run_id, "state": "missing", "next": "Check run id / runtime archive", "blockers": ["run directory missing"], "artifacts": art}
    active = config.read_active_run()
    pid = _read_pid_file(Path(config.MONITOR_PID_FILE))
    monitor_running = bool(pid and _verified_monitor_process(pid))
    if monitor_running and active and active.get("run_id") == run_id:
        state = "running"
        nxt = "Let run complete, or stop monitor: smartrim monitor stop"
    elif not art["end"]:
        state = "incomplete"
        blockers.append("end.json missing (run not definitively ended)")
        nxt = "Close run marker if abandoned: python -m smartrim.runmarker close <run_id> --reason manual_close"
    elif not art["debrief_bundle"]:
        state = "ended"
        nxt = f"Process run: smartrim session process {run_id} (or python -m smartrim.pipeline {run_id})"
    elif art["candidates"]:
        state = "candidates-ready"
        nxt = f"Review/promote candidates, then archive: smartrim session archive {run_id}"
    else:
        state = "processed"
        nxt = f"Archive run: smartrim session archive {run_id}"
    return {"run_id": run_id, "state": state, "monitor_running": monitor_running, "next": nxt, "blockers": blockers, "artifacts": art}


def cmd_session_status(args: argparse.Namespace) -> int:
    run_id = args.run_id or config.resolve_run_id()
    st = _session_state(run_id)
    print(f"Run: {st.get('run_id')}")
    print(f"State: {st.get('state')}")
    if st.get("monitor_running"):
        print("Monitor: running")
    blockers = st.get("blockers") or []
    if blockers:
        print("Blockers:")
        for b in blockers:
            print(f"  - {b}")
    art = st.get("artifacts") or {}
    if art:
        keys = ["end", "snapshots", "advice", "actions", "tasks", "debrief_bundle", "debrief_llm", "candidates"]
        present = [k for k in keys if art.get(k)]
        missing = [k for k in keys if not art.get(k)]
        print(f"Artifacts present: {', '.join(present) if present else '(none)'}")
        print(f"Artifacts missing: {', '.join(missing) if missing else '(none)'}")
    print(f"Next: {st.get('next')}")
    return 0


def cmd_session_ready(args: argparse.Namespace) -> int:
    pid = _read_pid_file(Path(config.MONITOR_PID_FILE))
    monitor_running = bool(pid and _verified_monitor_process(pid))
    active = config.read_active_run()
    problems = []
    if monitor_running:
        problems.append(f"monitor is running (PID {pid})")
    if active and _pid_alive(active.get("pid")):
        problems.append(f"active.json points to live pid {active.get('pid')} run {active.get('run_id')}")
    # check unfinished/ended-unarchived ambiguity lightly
    run_id = config.resolve_run_id()
    if run_id:
        st = _session_state(run_id)
        if st["state"] in ("incomplete", "ended", "candidates-ready", "processed"):
            problems.append(f"run {run_id} is in state '{st['state']}' - process/archive before new clean session")
    if problems:
        print("NOT READY")
        for p in problems:
            print(f" - {p}")
        return 1
    print("READY")
    print("No live monitor, active run pointer is clean, and no ended run is blocking a clean start.")
    return 0


def cmd_session_archive(args: argparse.Namespace) -> int:
    run_id = args.run_id or config.resolve_run_id()
    if not run_id:
        _print_err("No run id resolved. Pass a run id.")
        return 1
    run_dir = Path(config.RUNTIME_DIR) / run_id
    if not run_dir.exists():
        _print_err(f"Run directory not found: {run_dir}")
        return 1
    if not (run_dir / "end.json").exists():
        _print_err(f"Refusing to archive {run_id}: end.json missing. Close the run first.")
        return 1
    archive_root = Path(config.RUNTIME_DIR) / "archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = archive_root / f"{run_id}-{stamp}"
    if dest.exists():
        _print_err(f"Archive destination already exists: {dest}")
        return 1
    manifest = {
        "run_id": run_id,
        "archived_at": datetime.now(UTC).isoformat(),
        "source": str(run_dir),
        "destination": str(dest),
        "artifacts": _run_artifacts(run_id),
    }
    shutil.move(str(run_dir), str(dest))
    with contextlib.suppress(OSError):
        (dest / "archive-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # clear active pointer if it referenced this run
    active = config.read_active_run()
    if active and active.get("run_id") == run_id:
        with contextlib.suppress(OSError):
            Path(config.ACTIVE_RUN_FILE).unlink()
    print(f"Archived {run_id} -> {dest}")
    return 0


def cmd_session_process(args: argparse.Namespace) -> int:
    run_id = args.run_id or config.resolve_run_id()
    if not run_id:
        _print_err("No run id resolved.")
        return 1
    cmd = [sys.executable, "-m", "smartrim.pipeline", run_id]
    if args.skip_llm:
        cmd.append("--skip-llm")
    if args.no_promote:
        cmd.append("--no-promote")
    return subprocess.call(cmd, cwd=str(_repo_root()), env=_src_env())

# ---------- arg parsing / dispatch ----------

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="smartrim", description="SmartRim unified command-line interface")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("tui", help="Launch the Textual TUI (default)")

    mon = sub.add_parser("monitor", help="Manage the reflex monitor")
    mon_sub = mon.add_subparsers(dest="monitor_cmd")
    mon_start = mon_sub.add_parser("start", help="Start the monitor")
    mon_start.add_argument("--observe-only", action="store_true")
    mon_start.add_argument("--force", action="store_true")
    mon_start.add_argument("--mod-url", default=None)
    mon_start.add_argument("forwarded", nargs=argparse.REMAINDER)
    mon_sub.add_parser("stop", help="Stop the monitor")
    mon_sub.add_parser("status", help="Show monitor status")

    ol = sub.add_parser("ollama", help="Manage local Ollama server")
    ol_sub = ol.add_subparsers(dest="ollama_cmd")
    ol_sub.add_parser("start")
    ol_sub.add_parser("stop")
    ol_sub.add_parser("status")

    dash = sub.add_parser("dashboard", help="Launch Streamlit dashboard")
    dash.add_argument("forwarded", nargs=argparse.REMAINDER)

    noti = sub.add_parser("notify", help="Launch desktop notifier")
    noti.add_argument("forwarded", nargs=argparse.REMAINDER)

    wd = sub.add_parser("watchdog", help="Run monitor watchdog")
    wd.add_argument("--check-interval", type=int, default=15)
    wd.add_argument("--detached", action="store_true")
    wd.add_argument("--print-restart-settings", action="store_true")

    rs = sub.add_parser("rimsage", help="RimSage helpers")
    rs_sub = rs.add_subparsers(dest="rimsage_cmd")
    rs_stop = rs_sub.add_parser("stop")
    rs_stop.add_argument("--pid-file", default=None)

    sess = sub.add_parser("session", help="Session/run lifecycle management")
    sess_sub = sess.add_subparsers(dest="session_cmd")
    ss = sess_sub.add_parser("status", help="Show run/session status and next action")
    ss.add_argument("run_id", nargs="?")
    sess_sub.add_parser("ready", help="Check whether environment is clean for a new session")
    sa = sess_sub.add_parser("archive", help="Archive an ended run into runtime/archive")
    sa.add_argument("run_id", nargs="?")
    sp = sess_sub.add_parser("process", help="Run post-run pipeline (debrief/bundle/llm/promote/render)")
    sp.add_argument("run_id", nargs="?")
    sp.add_argument("--skip-llm", action="store_true")
    sp.add_argument("--no-promote", action="store_true")

    # convenience aliases
    sub.add_parser("status", help="Alias: session status")
    sub.add_parser("ready", help="Alias: session ready")

    return p


def _normalize_forwarded(values: list[str] | None) -> list[str]:
    vals = list(values or [])
    if vals and vals[0] == "--":
        vals = vals[1:]
    return vals


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if not argv:
        return cmd_tui(argparse.Namespace(forwarded=[]))

    # Backward compat: game CLI commands go straight to smartrim.cli
    if argv[0] in _game_commands():
        from smartrim import cli

        cli.main(argv)
        return 0  # cli.main sys.exits on error; return 0 if it returns

    # Also allow: smartrim game <cli-command...>
    if argv[0] == "game":
        from smartrim import cli

        cli.main(argv[1:])
        return 0

    parser = _build_parser()
    # Parse known management commands; if argparse fails because it's a game-ish unknown, give helpful error.
    try:
        args, unknown = parser.parse_known_args(argv)
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 2

    cmd = args.command
    if cmd == "tui":
        return cmd_tui(argparse.Namespace(forwarded=unknown))
    if cmd == "status":
        return cmd_session_status(argparse.Namespace(run_id=None))
    if cmd == "ready":
        return cmd_session_ready(argparse.Namespace())
    if cmd == "monitor":
        mc = getattr(args, "monitor_cmd", None)
        if mc == "start":
            args.forwarded = _normalize_forwarded(args.forwarded) + unknown
            return cmd_monitor_start(args)
        if mc == "stop":
            return cmd_monitor_stop(args)
        if mc == "status":
            return cmd_monitor_status(args)
        parser.parse_args(["monitor", "--help"])
        return 2
    if cmd == "ollama":
        oc = getattr(args, "ollama_cmd", None)
        if oc == "start":
            return cmd_ollama_start(args)
        if oc == "stop":
            return cmd_ollama_stop(args)
        if oc == "status":
            return cmd_ollama_status(args)
        parser.parse_args(["ollama", "--help"])
        return 2
    if cmd == "dashboard":
        args.forwarded = _normalize_forwarded(getattr(args, "forwarded", None)) + unknown
        return cmd_dashboard(args)
    if cmd == "notify":
        args.forwarded = _normalize_forwarded(getattr(args, "forwarded", None)) + unknown
        return cmd_notify(args)
    if cmd == "watchdog":
        return cmd_watchdog(args)
    if cmd == "rimsage":
        rc = getattr(args, "rimsage_cmd", None)
        if rc == "stop":
            return cmd_rimsage_stop(args)
        parser.parse_args(["rimsage", "--help"])
        return 2
    if cmd == "session":
        sc = getattr(args, "session_cmd", None)
        if sc == "status":
            return cmd_session_status(args)
        if sc == "ready":
            return cmd_session_ready(args)
        if sc == "archive":
            return cmd_session_archive(args)
        if sc == "process":
            return cmd_session_process(args)
        parser.parse_args(["session", "--help"])
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
