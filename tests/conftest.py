"""Shared pytest setup.

The suite must never write into the repository's ``memory/`` or ``runtime/``
trees. Every test gets a private runtime root (control/ + one run dir) and the
modules that cache path constants are pointed at it.

Tests may still override individual paths; this is only the default.
"""

import os

import dotenv
import pytest

# Tests must never inherit the developer's .env. Patch the loader *before*
# smartrim imports it, so config/llm compute their documented defaults instead
# of whatever LLM/provider settings the local checkout happens to use.
dotenv.load_dotenv = lambda *args, **kwargs: False

# Drop provider/mod vars that may already be exported in the process env.
for _name in (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_MODEL_DAILY",
    "LLM_MODEL_DEBRIEF",
    "LLM_MODEL_CHAT",
    "LLM_MODEL_REFLEXION",
    "LLM_BASE_URL",
    "NVIDIA_API_KEY",
    "NVIDIA_BASE_URL",
    "NVIDIA_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "MOD_URL",
):
    os.environ.pop(_name, None)

from smartrim import (
    advice_log,
    config,
    debrief_llm,
    monitor,
    outcomes,
    quests,
    reflex_actor,
    registry,
    tasks,
    timelapse,
)


def _disabled_recipe_runner(recipe_id):
    return {
        "ok": False,
        "executed": False,
        "detail": f"recipe disabled by test isolation: {recipe_id}",
    }


@pytest.fixture(autouse=True)
def isolate_runtime(tmp_path, monkeypatch):
    runtime = tmp_path / "runtime"
    control = runtime / "control"
    control.mkdir(parents=True)

    paths = {
        "RUNTIME_DIR": runtime,
        "CONTROL_DIR": control,
        "ACTIVE_RUN_FILE": control / "active.json",
        "MONITOR_PID_FILE": control / "monitor.pid",
        "MONITOR_STARTUP_LOCK": control / "monitor.startup.lock",
        "MONITOR_LOCK_FILE": control / "monitor.lock",
        "MONITOR_STOP_FILE": control / "monitor.stop",
        "MONITOR_LOG_FILE": control / "monitor.log",
        "MONITOR_ERR_LOG_FILE": control / "monitor.err.log",
        "REFLEX_LOCK_FILE": control / "reflex.lock",
        "REFLEX_PAUSE_FILE": control / "reflex_pause.json",
        "HUMAN_ACTION_FILE": control / "last_human_action.json",
        "WATCHDOG_STOP_FILE": control / "monitor.watchdog.stop",
        "WATCHDOG_LOG_FILE": control / "monitor.watchdog.log",
        "CATALOG_CACHE_FILE": control / "catalog.json",
    }
    for name, value in paths.items():
        monkeypatch.setattr(config, name, str(value))

    # Modules that captured a path constant at import time.
    monkeypatch.setattr(monitor, "PID_FILE", str(control / "monitor.pid"))
    # outcomes writes the lesson store; never point it at the tracked file.
    monkeypatch.setattr(outcomes, "LESSONS_FILE", str(runtime / "lessons.jsonl"))

    # Per-module overrides default to "resolve from config".
    for module, attr in (
        (advice_log, "ADVICE_DIR"),
        (advice_log, "ADVICE_FILE"),
        (quests, "DEFAULT_REGISTRY"),
        (timelapse, "TIMELAPSE_DIR"),
        (debrief_llm, "DEBRIEFS_DIR"),
    ):
        monkeypatch.setattr(module, attr, None)

    # Deterministic, fail-closed behavior defaults. Tests that exercise an armed
    # or adviser-on path must opt in explicitly instead of inheriting developer
    # environment/import-time state.
    monkeypatch.delenv("RUN_ID", raising=False)
    monkeypatch.setenv("REFLEX_KILL", "1")
    monkeypatch.setenv("REFLEX_DRY_RUN", "1")
    monkeypatch.setenv("REFLEX_PAUSE", "1")
    monkeypatch.setattr(config, "RUN_ID", config.UNSET_RUN_ID)
    monkeypatch.setattr(monitor, "RUN_ID", config.UNSET_RUN_ID)
    monkeypatch.setattr(monitor, "OBSERVE_ONLY", True)
    monkeypatch.setattr(monitor, "REFLEX_ENABLED", False)
    monkeypatch.setattr(monitor, "TASK_BOARD", False)
    monkeypatch.setattr(monitor, "COUNSELOR_MODE", "off")
    monkeypatch.setattr(monitor, "SAY_THOUGHTS", False)
    monkeypatch.setattr(monitor, "SAY_DAILY_USE_LLM", False)
    monkeypatch.setattr(monitor, "SAY_DAILY_HOURS", ())
    monkeypatch.setattr(monitor, "RUN_DAYS", 11)
    monkeypatch.setattr(monitor, "_counselor_future", None)
    monkeypatch.setattr(monitor, "_counselor_last_poll", 0)
    monkeypatch.setattr(monitor, "_ADVICE_ROWS", [])
    monkeypatch.setattr(
        monitor.run_reflex_checks, "_seen_colonists", False, raising=False
    )

    # Process-wide registry and planner vocabulary caches must not leak between
    # tests or point at the real checkout's derived catalog.
    monkeypatch.setattr(registry, "_DEFAULT", None)
    monkeypatch.setattr(tasks, "_BUILD_DEF_CACHE", {"fetched_at": 0.0, "defs": {}})
    monkeypatch.setattr(tasks, "_RESEARCH_CACHE", {"fetched_at": 0.0, "projects": {}})
    monkeypatch.setattr(tasks, "_GEAR_CACHE", {"fetched_at": 0.0, "items": {}})
    monkeypatch.setattr(reflex_actor, "ATTEMPT_COOLDOWN_SECONDS", 600)

    # Never read the developer's real mod auth token during tests.
    monkeypatch.setattr(config, "MOD_TOKEN_FILE", str(tmp_path / "missing-mod-token.txt"))
    monkeypatch.setattr(config, "MOD_TOKEN", "")

    # The monitor's global actor is constructed at import time, before this
    # fixture. Patching the module factory alone does not replace its captured
    # production runner, so install a fresh actor with explicit isolated paths.
    safe_actor = reflex_actor.ReflexActor(
        run_id=config.UNSET_RUN_ID,
        actions_file=str(runtime / "actor-actions.jsonl"),
        human_action_file=str(control / "last_human_action.json"),
        lock_file=str(control / "reflex.lock"),
        pause_file=str(control / "reflex_pause.json"),
        recipe_runner=_disabled_recipe_runner,
    )
    monkeypatch.setattr(monitor, "_REFLEX_ACTOR", safe_actor)
    # Actors constructed later by individual tests get the same no-op default.
    monkeypatch.setattr(reflex_actor, "_default_recipe_runner", _disabled_recipe_runner)

    yield tmp_path

    # No background worker may outlive the test and execute against restored
    # production paths. Production shutdown remains non-blocking; tests wait.
    try:
        monitor.drain_background(timeout=5)
        assert monitor._BACKGROUND_FUTURES == []
    finally:
        monitor.shutdown_background(wait=True)
        safe_actor._release_lock()
    leaked_locks = list(monitor._MONITOR_LOCKS.values())
    for lock in leaked_locks:
        lock.release()
    monitor._MONITOR_LOCKS.clear()
    assert leaked_locks == [], "a test left a monitor OS lock held"
