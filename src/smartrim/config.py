import contextlib
import ntpath
import os
import re

_RUN_NUMBER_RE = re.compile(r"^run-(\d+)(?:-|$)")


def _run_number(name) -> int | None:
    """Canonical run number at the start of a live or archived directory name."""
    match = _RUN_NUMBER_RE.match(str(name))
    return int(match.group(1)) if match else None


def _validate_path_component(value, label: str) -> str:
    """Return one safe path component, rejecting traversal on every platform."""
    try:
        text = os.fspath(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be a path component") from exc
    if not isinstance(text, str) or not text:
        raise ValueError(f"{label} must be a non-empty path component")
    if (
        text != text.strip()
        or "\x00" in text
        or "/" in text
        or "\\" in text
        or os.path.isabs(text)
        or ntpath.isabs(text)
        or ntpath.splitdrive(text)[0]
        or text.rstrip(" .") in ("", ".", "..")
    ):
        raise ValueError(f"invalid {label}: {value!r}")
    return text


def validate_run_id(run_id) -> str:
    """Validate a run id without requiring the canonical ``run-NNN-arm`` shape."""
    rid = _validate_path_component(run_id, "run id")
    if rid == globals().get("UNSET_RUN_ID", "current-run"):
        raise ValueError("the current-run sentinel is not a concrete run id")
    if rid.startswith("-"):
        raise ValueError("run id may not start with '-'")
    return rid


def normalize_arm(arm=None, *, observe_only=None, run_id=None) -> str:
    """Normalize marker/id arm labels to the evaluator's on/off/reflex set."""
    aliases = {
        "on": "on", "adv": "on", "advice": "on", "adviser": "on", "advisor": "on",
        "off": "off", "obs": "off", "observe": "off", "observation": "off",
        "observe-only": "off", "observe_only": "off",
        "reflex": "reflex",
    }
    normalized = aliases.get(str(arm or "").strip().lower())
    if normalized:
        return normalized
    if isinstance(observe_only, str):
        lowered = observe_only.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            observe_only = True
        elif lowered in ("0", "false", "no", "off"):
            observe_only = False
    if observe_only is True:
        return "off"
    if observe_only is False:
        return "on"
    if run_id:
        match = re.search(r"(?:^|-)(adv|obs)(?:-|$)", str(run_id).lower())
        if match:
            return "on" if match.group(1) == "adv" else "off"
    return "unknown"


def _normalized_realpath(path) -> str:
    """realpath without Windows' optional extended-length ``\\\\?\\`` prefix."""
    real = os.path.realpath(path)
    if os.name == "nt" and real.startswith("\\\\?\\"):
        real = real[4:]
        if real.startswith("UNC\\"):
            real = "\\\\" + real[4:]
    return real


def _contained_run_path(*parts: str) -> str:
    """Join a path under RUNTIME_DIR and reject lexical or symlink escapes."""
    root = _normalized_realpath(RUNTIME_DIR)
    path = os.path.abspath(os.path.join(RUNTIME_DIR, *parts))
    try:
        contained = os.path.commonpath((root, _normalized_realpath(path)))
    except ValueError as exc:
        raise ValueError(f"run path escapes runtime directory: {path!r}") from exc
    if os.path.normcase(contained) != os.path.normcase(root):
        raise ValueError(f"run path escapes runtime directory: {path!r}")
    return path


def allocate_run_id(arm="adv"):
    """Next run id, based on run directories already present.

    Every place a run can live counts, not just ``runtime/``: archiving a run
    *moves* it into ``runtime/archive/``, so scanning only the live tree
    reissued the newest number and put a second colony's artifacts under an id
    that already belonged to a finished run. Found live: run-017 completed and
    was archived, then a fresh colony was allocated ``run-017-adv`` again -
    two colonies sharing one id, which ``evaluate compare`` cannot tell apart.
    """
    arm = _validate_path_component(arm, "arm")
    roots = (RUNTIME_DIR,
             os.path.join(RUNTIME_DIR, "archive"),
             os.path.join(BASE_DIR, "memory", "runs"))
    nums = []
    for root in roots:
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for name in names:
            number = _run_number(name)
            if number is not None:
                nums.append(number)
    n = (max(nums) + 1) if nums else 1
    return f"run-{n:03d}-{arm}"

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

MOD_URL: str = os.getenv("MOD_URL", "http://localhost:8788/")
MOD_TOKEN_FILE: str = os.getenv(
    "SMARTRIM_MOD_TOKEN_FILE",
    os.path.join(os.path.expanduser("~"), ".smartrim", "mod-token.txt"),
)


def load_mod_token() -> str:
    configured = os.getenv("SMARTRIM_MOD_TOKEN", "").strip()
    if configured:
        return configured
    try:
        with open(MOD_TOKEN_FILE, encoding="utf-8") as f:
            return f.read().strip()
    except (OSError, UnicodeError):
        return ""


MOD_TOKEN: str = load_mod_token()
POLL_INTERVAL: int = int(os.getenv("POLL_INTERVAL", "30"))
MOD_DELAY: float = float(os.getenv("MOD_DELAY", "0.15"))

# Editable/source installs keep durable data next to the checkout. Wheel installs
# deliberately do not copy mutable lesson/wiki/capability stores into site-packages:
# point SMARTRIM_DATA_DIR at a writable checkout/data directory instead.
_SOURCE_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_configured_data_dir = os.getenv("SMARTRIM_DATA_DIR", "").strip()
BASE_DIR: str = os.path.abspath(_configured_data_dir) if _configured_data_dir else _SOURCE_BASE_DIR


def display_path(path) -> str:
    """A short path for messages, relative to BASE_DIR when that is possible.

    ``os.path.relpath`` raises on Windows when the two paths live on different
    drives (a CI checkout on ``D:`` and a ``tmp_path`` on ``C:``). A message is
    not worth an exception, so fall back to the absolute path.
    """
    try:
        return os.path.relpath(path, BASE_DIR)
    except ValueError:
        return os.path.abspath(path)

# ---------- Storage layout ----------
# memory/  = durable knowledge (committed): lessons, wiki cache, docs, rubrics.
# runtime/ = disposable state, safe to delete: control/ plus one dir per run.
RUNTIME_DIR: str = os.path.join(BASE_DIR, "runtime")
CONTROL_DIR: str = os.path.join(RUNTIME_DIR, "control")

ACTIVE_RUN_FILE: str = os.path.join(CONTROL_DIR, "active.json")
MONITOR_PID_FILE: str = os.path.join(CONTROL_DIR, "monitor.pid")
MONITOR_LOG_FILE: str = os.path.join(CONTROL_DIR, "monitor.log")
MONITOR_ERR_LOG_FILE: str = os.path.join(CONTROL_DIR, "monitor.err.log")
MONITOR_STARTUP_LOCK: str = os.path.join(CONTROL_DIR, "monitor.startup.lock")
MONITOR_LOCK_FILE: str = os.path.join(CONTROL_DIR, "monitor.lock")
# Cooperative shutdown. `smartrim monitor stop` creates this file; the poll loop
# consumes it and returns through its `finally`, so the lock, active.json and the
# background pool are released instead of dying with TerminateProcess.
MONITOR_STOP_FILE: str = os.path.join(CONTROL_DIR, "monitor.stop")
REFLEX_LOCK_FILE: str = os.path.join(CONTROL_DIR, "reflex.lock")
REFLEX_PAUSE_FILE: str = os.path.join(CONTROL_DIR, "reflex_pause.json")
HUMAN_ACTION_FILE: str = os.path.join(CONTROL_DIR, "last_human_action.json")
WATCHDOG_STOP_FILE: str = os.path.join(CONTROL_DIR, "monitor.watchdog.stop")
WATCHDOG_LOG_FILE: str = os.path.join(CONTROL_DIR, "monitor.watchdog.log")

LESSONS_FILE: str = os.path.join(BASE_DIR, "memory", "lessons.jsonl")
LESSONS_DB: str = os.path.join(BASE_DIR, "memory", "lessons.sqlite")
WIKI_DIR: str = os.path.join(BASE_DIR, "memory", "wiki")
WIKI_FACTS_FILE: str = os.path.join(BASE_DIR, "memory", "wiki_facts.yaml")
# Declarative capability store (committed): the reflex whitelist and, later,
# recipes and proposed capabilities.
CAPABILITIES_DIR: str = os.path.join(BASE_DIR, "memory", "capabilities")
REFLEX_ACTIONS_FILE: str = os.path.join(CAPABILITIES_DIR, "reflex.yaml")
RECIPES_DIR: str = os.path.join(CAPABILITIES_DIR, "recipes")
# Proposed capabilities wait here (dry-run by construction) until a human
# promotes them; rejected ones are kept with their reason.
CAPABILITY_PENDING_DIR: str = os.path.join(CAPABILITIES_DIR, "pending")
CAPABILITY_REJECTED_DIR: str = os.path.join(CAPABILITIES_DIR, "rejected")
# Tool-policy overlay for the explicit supported-tool catalog (committed).
CAPABILITY_POLICY_FILE: str = os.path.join(BASE_DIR, "memory", "capability_policy.yaml")
# Derived catalog cache (runtime/, disposable): offline fallback for the registry.
CATALOG_CACHE_FILE: str = os.path.join(CONTROL_DIR, "catalog.json")

HEALTH_THRESHOLD: int = int(os.getenv("HEALTH_THRESHOLD", "50"))
# Wiki base values for a normal colonist: minor break 35%, major 20%, extreme 5% (Mental_break page).
# Traits shift these; this is an approximation.
MOOD_MINOR_THRESHOLD: int = int(os.getenv("MOOD_MINOR_THRESHOLD", "35"))
MOOD_MAJOR_THRESHOLD: int = int(os.getenv("MOOD_MAJOR_THRESHOLD", "20"))
MOOD_EXTREME_THRESHOLD: int = int(os.getenv("MOOD_EXTREME_THRESHOLD", "5"))

# (Threshold names standardized: MOOD_*_THRESHOLD / HEALTH_THRESHOLD)

URGENT_KEYWORDS: list[str] = [
    "fire", "predator", "raid", "attack", "downed", "berserk", "pyromaniac",
    "enemy", "enemies", "hostile",
]

# Optional LLM provider for debrief generation (Phase 1 optional)
# Providers: openai | anthropic | ollama | nvidia
LLM_API_KEY: str | None = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "ollama")  # openai | anthropic | ollama | nvidia
LLM_MODEL: str | None = os.getenv("LLM_MODEL")
OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

# NVIDIA NIM (OpenAI-compatible API). Free tier; no local GPU needed.
NVIDIA_BASE_URL: str = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
NVIDIA_API_KEY: str | None = os.getenv("NVIDIA_API_KEY")
NVIDIA_MODEL: str = os.getenv("NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")

# Per-task model selection (ModelRegistry). Override via env vars.
LLM_MODEL_DAILY: str = os.getenv("LLM_MODEL_DAILY", "llama3.2:1b-instruct-q4_K_M")
LLM_MODEL_DEBRIEF: str = os.getenv("LLM_MODEL_DEBRIEF", "gemma4-e2b-rimworld")
LLM_MODEL_CHAT: str = os.getenv("LLM_MODEL_CHAT", "qwen3-rimworld")
LLM_MODEL_REFLEXION: str = os.getenv("LLM_MODEL_REFLEXION", "qwen3-rimworld")

# Run identity for advice logging.
# UNSET_RUN_ID is a sentinel meaning "the monitor has not allocated a run yet".
# It must never be used to name a snapshot/timelapse directory.
UNSET_RUN_ID: str = "current-run"
RUN_ID: str = os.getenv("RUN_ID", UNSET_RUN_ID)

# Daily in-game status message (say command) — comma-separated hours (0-23)
SAY_DAILY_HOURS: list[int] = [int(h.strip()) for h in os.getenv("SAY_DAILY_HOURS", "6,18").split(",") if h.strip().isdigit()]
# Use local LLM (Ollama) for daily advice instead of rule-based heuristics
SAY_DAILY_USE_LLM: bool = os.getenv("SAY_DAILY_USE_LLM", "0") == "1"
# Verbose in-game "thinking": say the situation + ranked actions every poll.
SAY_THOUGHTS: bool = os.getenv("SAY_THOUGHTS", "0") == "1"
# Planner task board (Phase 4). When on, the monitor keeps a deduped, auto-resolving
# task board (runtime/<run>/tasks.json), reflects on it every PLANNER_EVERY_POLLS
# polls, and says the resulting plan. Subsumes SAY_THOUGHTS (the plan replaces the
# raw thinking line). Dispatch still obeys REFLEX_DRY_RUN / REFLEX_KILL.
TASK_BOARD: bool = os.getenv("TASK_BOARD", "0") == "1"
PLANNER_EVERY_POLLS: int = int(os.getenv("PLANNER_EVERY_POLLS", "6"))

# Counselor LLM mode (Phase 6). Offloads colony assessment to an LLM.
# COUNSELOR_MODE: "off" | "counselor" | "direct_control"
#   "off" - disabled (default)
#   "counselor" - LLM provides recommendations only (advisory, shown via say)
#   "direct_control" - LLM proposes actions for the SmartRim dispatcher
COUNSELOR_MODE: str = os.getenv("COUNSELOR_MODE", "off").lower()
COUNSELOR_EVERY_POLLS: int = int(os.getenv("COUNSELOR_EVERY_POLLS", "10"))

# Run length limit for comparable evaluation runs (see RUN-PROTOCOL.md).
# Default 11 = Day 1 + 10 full days (get_status.daysPassed reaches 11).
# Set RUN_DAYS=0 to disable the time limit and run until colony death/manual stop.
RUN_DAYS: int = int(os.getenv("RUN_DAYS", "11"))
# For unlimited runs (RUN_DAYS=0), keep only the newest N daily snapshots to bound disk use.
# Default 500 provides a storage quota for survival runs; reflex/end/incident snapshots are kept.
# Set to 0 to disable pruning (not recommended for long survival runs).
SNAPSHOT_RETENTION: int = int(os.getenv("SNAPSHOT_RETENTION", "500"))


# ---------- Run directories and id resolution ----------
#
# The monitor allocates a real id ("run-010-adv") at startup, writes it to
# runtime/control/active.json and patches ``smartrim.config.RUN_ID`` in its own
# process. Other processes (TUI, dashboard, CLI) resolve the active run from
# active.json instead of guessing. The UNSET_RUN_ID sentinel never names a dir.


def run_dir(run_id) -> str:
    """Absolute, runtime-contained path of a run's directory."""
    return _contained_run_path(validate_run_id(run_id))


def run_subdir(name: str, run_id=None, create: bool = False) -> str | None:
    """A subdirectory inside a run. Returns None when no run id is known.

    Only creates the directory when ``create`` is True; reads must not have
    side effects. Both the run id and subdirectory must be single safe path
    components, and symlinks may not redirect the result outside runtime/.
    """
    rid = run_id or resolve_run_id()
    if not rid:
        return None
    path = _contained_run_path(validate_run_id(rid), _validate_path_component(name, "subdirectory"))
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def run_file(name: str, run_id=None, create: bool = False) -> str | None:
    """A file at the root of a run directory. Returns None when no run is known."""
    rid = run_id or resolve_run_id()
    if not rid:
        return None
    path = _contained_run_path(validate_run_id(rid), _validate_path_component(name, "file name"))
    if create:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def alerts_dir(run_id=None, create: bool = False):
    return run_subdir("alerts", run_id, create)


def snapshots_dir(run_id=None, create: bool = False):
    return run_subdir("snapshots", run_id, create)


def debriefs_dir(run_id=None, create: bool = False):
    return run_subdir("debriefs", run_id, create)


def candidates_dir(run_id=None, create: bool = False):
    return run_subdir("candidates", run_id, create)


def timelapse_dir(run_id=None, create: bool = False):
    return run_subdir("timelapse", run_id, create)


def advice_file(run_id=None, create: bool = False):
    return run_file("advice.jsonl", run_id, create)


def actions_file(run_id=None, create: bool = False):
    return run_file("actions.jsonl", run_id, create)


def quests_file(run_id=None, create: bool = False):
    return run_file("quests.json", run_id, create)


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":  # os.kill(pid, 0) would terminate the process on Windows
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def write_active_run(run_id, pid=None, arm=None, observe_only: bool = False,
                     reflex_kill=None, reflex_dry_run=None) -> None:
    """Record the run the monitor is writing. Read by every other process."""
    if not run_id or run_id == UNSET_RUN_ID:
        return
    run_id = validate_run_id(run_id)
    from datetime import datetime

    os.makedirs(CONTROL_DIR, exist_ok=True)
    payload = {
        "run_id": run_id,
        "pid": int(pid) if pid is not None else os.getpid(),
        "arm": arm,
        "observe_only": bool(observe_only),
        "reflex_kill": str(reflex_kill if reflex_kill is not None else os.getenv("REFLEX_KILL", "1")),
        "reflex_dry_run": str(reflex_dry_run if reflex_dry_run is not None else os.getenv("REFLEX_DRY_RUN", "1")),
        "started_at": datetime.now().isoformat(),
    }
    # Watchdogs and launchers use this record to preserve safety mode. Publish
    # it atomically so a crash cannot replace a valid armed/observe-only record
    # with an empty or half-written file.
    from smartrim.action_controls import atomic_write_json

    atomic_write_json(ACTIVE_RUN_FILE, payload)


def read_active_run() -> dict | None:
    """Active-run record, or None when absent/unreadable."""
    import json

    try:
        with open(ACTIVE_RUN_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("run_id") else None
    except (OSError, json.JSONDecodeError):
        return None


def clear_active_run(pid=None) -> None:
    """Remove active.json, but only if it still describes ``pid`` (when given)."""
    data = read_active_run()
    if data is None:
        return
    if pid is not None and data.get("pid") not in (None, pid):
        return
    with contextlib.suppress(OSError):
        os.remove(ACTIVE_RUN_FILE)


def _dir_has_run_data(path: str) -> bool:
    for name, marker in (("snapshots", "day-"), ("timelapse", None)):
        sub = os.path.join(path, name)
        try:
            entries = os.listdir(sub)
        except OSError:
            continue
        if marker:
            if any(
                n.startswith((marker, "end-day-")) and n.endswith(".json")
                for n in entries
            ):
                return True
        elif any(n.lower().endswith(".png") for n in entries):
            return True
    return os.path.exists(os.path.join(path, "end.json"))


def latest_run_id() -> str | None:
    """Newest run with real data on disk; None on a fresh checkout.

    Run ids are allocated monotonically (run-NNN), so the highest number wins.
    Directory mtime is only a tie-breaker: Windows directory timestamps are not
    reliable enough to order runs on their own.
    """
    try:
        names = os.listdir(RUNTIME_DIR)
    except OSError:
        return None
    candidates: list[tuple[int, float, str]] = []
    for name in names:
        if (
            name in ("control", "archive")
            or name == UNSET_RUN_ID
            or name.startswith(UNSET_RUN_ID + "-")
        ):
            continue
        try:
            path = _contained_run_path(name)
        except ValueError:
            continue
        if not os.path.isdir(path) or not _dir_has_run_data(path):
            continue
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        number = _run_number(name)
        candidates.append((number if number is not None else -1, mtime, name))
    if not candidates:
        return None
    highest = max(c[0] for c in candidates)
    if highest >= 0:
        return max((c for c in candidates if c[0] == highest), key=lambda c: c[1])[2]
    return max(candidates, key=lambda c: c[1])[2]


def _live_run_from_active() -> str | None:
    data = read_active_run()
    if not data:
        return None
    pid = data.get("pid")
    if pid is not None and not _pid_alive(pid):
        return None
    rid = str(data.get("run_id") or "").strip()
    try:
        return validate_run_id(rid) if rid and rid != UNSET_RUN_ID else None
    except ValueError:
        return None


def resolve_run_id() -> str | None:
    """Concrete run id for this process, or None when no run is known.

    Order: explicit RUN_ID env var, an id the monitor patched into this module
    (same process), runtime/control/active.json (live monitor), then the newest
    run with data on disk.
    """
    env_id = os.getenv("RUN_ID", "").strip()
    if env_id and env_id != UNSET_RUN_ID:
        return validate_run_id(env_id)
    cfg_id = str(globals().get("RUN_ID") or "").strip()
    if cfg_id and cfg_id != UNSET_RUN_ID:
        return validate_run_id(cfg_id)
    active = _live_run_from_active()
    if active:
        return active
    return latest_run_id()
