"""Shared data loaders and helpers for SmartRim frontends (dashboard, TUI).

This module is intentionally free of any UI framework (no Streamlit, no Textual).
Both frontends import from here and apply their own caching/refresh strategy.
"""

from __future__ import annotations

import glob
import json
import os
import re
from datetime import datetime
from typing import Any

from smartrim import config
from smartrim.config import (
    BASE_DIR,
    MCP_DELAY,
    MCP_URL,
    resolve_run_id,
)

try:
    from smartrim.mcp_client import McpClient, McpError
except ImportError:  # pragma: no cover - optional dependency
    McpClient = None  # type: ignore[assignment]
    McpError = Exception  # type: ignore[assignment]


# ---------- Pure helpers ----------


def mood_color(mood: Any) -> str:
    try:
        m = float(mood)
    except (TypeError, ValueError):
        return "#6b7280"
    if m < 5:
        return "#dc2626"
    if m < 20:
        return "#f59e0b"
    if m < 35:
        return "#eab308"
    return "#16a34a"


def reflex_enabled() -> bool:
    return os.getenv("REFLEX_KILL", "1") != "1"


def reflex_dry_run() -> bool:
    return os.getenv("REFLEX_DRY_RUN", "1") != "0"


def game_colonists(game_state: Any) -> list[dict[str, Any]]:
    if not game_state:
        return []
    bundled = (game_state.get("bundled") or {}).get("list_colonists") or {}
    return bundled.get("colonists", []) or []


def game_alerts(game_state: Any) -> tuple[list[Any], list[Any]]:
    if not game_state:
        return [], []
    bundled = (game_state.get("bundled") or {}).get("get_alerts") or {}
    active = bundled.get("activeAlerts", []) or []
    recent_msgs = bundled.get("recentMessages", []) or []
    return active, recent_msgs


# ---------- File loaders (uncached) ----------


def load_current_alerts() -> list[Any]:
    alert_dir = config.alerts_dir()
    if not alert_dir:
        return []
    alert_path = os.path.join(alert_dir, "current.json")
    if os.path.exists(alert_path):
        with open(alert_path, encoding="utf-8") as f:
            return json.load(f)
    return []


def load_dismissed_alerts() -> list[dict[str, Any]]:
    alert_dir = config.alerts_dir()
    if not alert_dir:
        return []
    dismissed_path = os.path.join(alert_dir, "dismissed.jsonl")
    dismissed: list[dict[str, Any]] = []
    if os.path.exists(dismissed_path):
        with open(dismissed_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    dismissed.append(json.loads(line))
    return dismissed


def dismiss_alert(alert_message: str, alert_type: str) -> None:
    alert_dir = config.alerts_dir(create=True)
    if not alert_dir:
        return
    dismissed_path = os.path.join(alert_dir, "dismissed.jsonl")
    dismissed_entry = {
        "message": alert_message,
        "type": alert_type,
        "dismissed_at": datetime.now().isoformat(),
    }
    os.makedirs(os.path.dirname(dismissed_path), exist_ok=True)
    with open(dismissed_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(dismissed_entry) + "\n")


def _run_dirs() -> list[str]:
    """Every runtime run directory (control/ and archive/ excluded)."""
    try:
        names = os.listdir(config.RUNTIME_DIR)
    except OSError:
        return []
    return [
        os.path.join(config.RUNTIME_DIR, n)
        for n in sorted(names)
        if n not in ("control", "archive") and os.path.isdir(os.path.join(config.RUNTIME_DIR, n))
    ]


def load_all_advice() -> list[dict[str, Any]]:
    """Advice records from every run, newest run last."""
    advice_list: list[dict[str, Any]] = []
    for run_path in _run_dirs():
        advice_path = os.path.join(run_path, "advice.jsonl")
        if not os.path.exists(advice_path):
            continue
        with open(advice_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    advice_list.append(json.loads(line))
    return advice_list


def load_lessons() -> list[dict[str, Any]]:
    lessons_path = config.LESSONS_FILE
    lessons_list: list[dict[str, Any]] = []
    if os.path.exists(lessons_path):
        with open(lessons_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    lessons_list.append(json.loads(line))
    return lessons_list


# ---------- Editing committed memory ----------
#
# Lessons and blueprints are committed, git-reviewed artifacts that the learning
# loop consumes. Editing them from a UI is legitimate - they are the operator's
# - but it must be traceable, so every edit is appended to
# runtime/control/memory-edits.jsonl with who, what, when, and the before/after
# of the fields that changed.

EDIT_LOG_FILE = "memory-edits.jsonl"


def record_edit(kind: str, ident: str, fields: dict, actor: str = "dashboard",
                note: str = "") -> str | None:
    """Append one edit record. Returns the path, or None when unwritable."""
    path = os.path.join(config.CONTROL_DIR, EDIT_LOG_FILE)
    try:
        os.makedirs(config.CONTROL_DIR, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp": datetime.now().isoformat(),
                "kind": kind,           # "lesson" | "blueprint"
                "id": ident,
                "actor": actor,
                "fields": sorted(fields or {}),
                "note": note,
            }, default=str) + "\n")
    except OSError:
        return None
    return path


def load_edits(limit: int = 50) -> list[dict[str, Any]]:
    """The edit trail, newest last."""
    path = os.path.join(config.CONTROL_DIR, EDIT_LOG_FILE)
    if not os.path.exists(path):
        return []
    out: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    except (OSError, json.JSONDecodeError):
        return []
    return out[-limit:]


def load_runs_metadata() -> list[dict[str, Any]]:
    """Run-end markers: runtime/<run_id>/end.json for every run."""
    runs: list[dict[str, Any]] = []
    for run_path in _run_dirs():
        marker = os.path.join(run_path, "end.json")
        if os.path.exists(marker):
            with open(marker, encoding="utf-8") as f:
                runs.append(json.load(f))
    return runs


def _snapshot_day_key(snapshot) -> tuple[int, str]:
    """Sort snapshots by the day they are numbered, not alphabetically.

    ``day`` is an in-game date string ("10th of Septober, 5500") and the
    snapshots live under ``day-*.json``; a plain string sort put day-10 before
    day-9 and scrambled the dashboard's charts.
    """
    text = str(snapshot.get("day") or "")
    match = re.match(r"(\d+)", text)
    return (int(match.group(1)) if match else 0, text)


def load_run_snapshots(run_id: str) -> list[dict[str, Any]]:
    snapshot_dir = config.snapshots_dir(run_id)
    snapshots: list[dict[str, Any]] = []
    if snapshot_dir and os.path.exists(snapshot_dir):
        for file in glob.glob(os.path.join(snapshot_dir, "day-*.json")):
            with open(file, encoding="utf-8") as f:
                snapshots.append(json.load(f))
        snapshots.sort(key=_snapshot_day_key)
    return snapshots


def load_debriefs() -> list[dict[str, Any]]:
    """Debrief markdown files from every run."""
    debriefs: list[dict[str, Any]] = []
    for run_path in _run_dirs():
        run_debriefs = os.path.join(run_path, "debriefs")
        if not os.path.exists(run_debriefs):
            continue
        for file in glob.glob(os.path.join(run_debriefs, "*.md")):
            with open(file, encoding="utf-8") as f:
                debriefs.append({"filename": os.path.basename(file), "content": f.read()})
    return debriefs


def load_reflex_actions(limit: int = 8) -> list[dict[str, Any]]:
    path = config.actions_file()
    out: list[dict[str, Any]] = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    out.append(json.loads(line))
    out.reverse()
    return out[:limit]


# ---------- Capability surface (registry, recipes, proposals, board) ----------


def load_capability_registry() -> dict[str, Any]:
    """The introspected catalog with its policy overlay.

    Prefers the live server (what the monitor would see right now), falls back
    to the derived cache, and degrades to an empty registry — the caller shows
    "not available" rather than an error, because a dashboard with no game
    running is the normal case.
    """
    from smartrim import registry as _registry

    reg = None
    if McpClient is not None:
        try:
            client = McpClient(MCP_URL, delay=MCP_DELAY)
            reg = _registry.bootstrap(client)
        except (McpError, ValueError, KeyError, TypeError, OSError, AttributeError):
            reg = None
    if reg is None or len(reg) == 0:
        try:
            # Policy-aware: a cache registry built without the overlay reports
            # every write as dry-run and nothing as forbid.
            reg = _registry.CapabilityRegistry.load_cache(
                policy=_registry.load_policy())
        except (ValueError, KeyError, TypeError, AttributeError):
            reg = None
    if reg is None:
        return {"available": False, "tools": [], "counts": {}, "source": "none"}
    counts = _policy_counts(reg)
    tools = []
    for spec in reg.tools():
        policy = reg.policy_for(spec.name)
        tools.append(dict(spec.to_dict(), policy=policy))
    return {
        "available": True,
        "tools": tools,
        "counts": counts,
        "source": "live" if McpClient is not None else "cache",
    }


def _policy_counts(reg) -> dict[str, int]:
    counts = {"read": 0, "allow": 0, "dry-run": 0, "forbid": 0}
    for spec in reg.tools():
        policy = reg.policy_for(spec.name)
        counts[policy] = counts.get(policy, 0) + 1
    return counts


def load_capability_recipes() -> list[dict[str, Any]]:
    """Shipped declarative capabilities with their policy."""
    from smartrim import recipes as _recipes

    try:
        loaded = _recipes.load_recipes()
    except (ValueError, OSError):
        return []
    return [{
        "id": recipe.id,
        "description": recipe.description,
        "policy": recipe.policy,
        "tools": list(recipe.tools),
        "guards": len(recipe.guards),
        "steps": len(recipe.steps),
        "path": recipe.path,
    } for recipe in loaded.values()]


def load_capability_proposals() -> list[dict[str, Any]]:
    """Pending capability proposals, with their validation verdict."""
    from smartrim import capability_store

    try:
        proposals = capability_store.list_proposals()
    except (ValueError, OSError):
        return []
    out = []
    for proposal in proposals:
        row = proposal.to_dict()
        row["errors"] = capability_store.validate(proposal)
        out.append(row)
    return out


def load_task_board() -> dict[str, Any]:
    """The planner's board: status counts plus the ranked open tasks."""
    from smartrim import tasks as _tasks

    board = _tasks.load_board()
    if not board:
        return {"available": True, "tasks": [], "summary": {}, "plan": "Plan: nothing open."}
    return {
        "available": True,
        "tasks": [task.to_dict() for task in _tasks.rank(board, limit=12)],
        "summary": _tasks.board_summary(board),
        "plan": _tasks.plan_text(board),
    }


# ---------- Surveys (the agent's spatial model) ----------


def load_latest_survey() -> dict[str, Any]:
    """The newest colony survey, or an empty payload when there is none."""
    from smartrim import survey as _survey

    survey = _survey.latest_survey()
    if not survey:
        return {"available": False, "reason": "no survey yet", "sections": {}}
    return survey


def load_surveys(limit: int = 20) -> list[dict[str, Any]]:
    from smartrim import survey as _survey

    try:
        return _survey.load_surveys(limit=limit)
    except (OSError, ValueError):
        return []


def load_survey_text(survey: dict[str, Any]) -> str:
    """The ASCII companion of a survey (also derivable from the JSON alone)."""
    from smartrim import survey as _survey

    if not isinstance(survey, dict):
        return ""
    path = survey.get("ascii_path")
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            pass
    return _survey.ascii_text_from(survey)


def load_reflex_whitelist() -> list[dict[str, Any]]:
    """The reflex whitelist with the registry's verdict for each declared tool."""
    from smartrim import registry as _registry

    try:
        with open(config.REFLEX_ACTIONS_FILE, encoding="utf-8") as f:
            payload = yaml_safe_load(f) or {}
    except (OSError, ValueError):
        return []
    if isinstance(payload, dict):
        actions = payload.get("reflex_actions") or payload.get("actions") or []
    else:
        actions = payload
    reg = _registry.get_default() or _registry.CapabilityRegistry.load_cache(
        policy=_registry.load_policy())
    out = []
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict):
            continue
        tools = [str(t) for t in (action.get("tools") or [])]
        verdicts = []
        blocked = False
        if reg is not None:
            for tool in tools:
                policy = reg.policy_for(tool) if reg.knows(tool) else "unknown"
                verdicts.append(f"{tool}:{policy}")
                if policy in ("forbid", "unknown"):
                    blocked = True
        alerts = []
        match = action.get("alert_match")
        if isinstance(match, dict):
            alerts = [str(x) for x in (match.get("label_contains") or [])]
        out.append({
            "id": action.get("id") or action.get("action_type") or "?",
            "action": action.get("action_type") or "",
            "alerts": alerts,
            "tools": tools,
            "verdicts": verdicts,
            "dry_run": bool(action.get("dry_run", False)),
            "gated": blocked,
        })
    return out


def yaml_safe_load(text: str):
    """Parse YAML text, tolerating a missing PyYAML (returns None)."""
    try:
        import yaml
    except ImportError:  # pragma: no cover - pyyaml is a dependency
        return None
    try:
        return yaml.safe_load(text)
    except (ValueError, yaml.YAMLError):
        return None


# ---------- Live MCP ----------


def get_live_game_state() -> dict[str, Any] | None:
    if McpClient is None:
        return None
    try:
        client = McpClient(MCP_URL, delay=MCP_DELAY)
        status = client.call_tool("get_status")
        if status and not (isinstance(status, dict) and status.get("error")):
            return status
    except (McpError, ValueError, KeyError, TypeError, OSError, AttributeError):
        return None
    return None


def fetch_colonists() -> Any:
    if McpClient is None:
        return None
    try:
        client = McpClient(MCP_URL, delay=MCP_DELAY)
        return client.call_tool("list_colonists")
    except (McpError, ValueError, KeyError, TypeError, OSError, AttributeError):
        return None


def fetch_resources() -> Any:
    if McpClient is None:
        return None
    try:
        client = McpClient(MCP_URL, delay=MCP_DELAY)
        return client.call_tool("get_resources")
    except (McpError, ValueError, KeyError, TypeError, OSError, AttributeError):
        return None


__all__ = [
    "BASE_DIR",
    "MCP_DELAY",
    "MCP_URL",
    "dismiss_alert",
    "fetch_colonists",
    "fetch_resources",
    "game_alerts",
    "game_colonists",
    "get_live_game_state",
    "load_all_advice",
    "load_current_alerts",
    "load_debriefs",
    "load_dismissed_alerts",
    "load_lessons",
    "load_reflex_actions",
    "load_run_snapshots",
    "load_runs_metadata",
    "mood_color",
    "reflex_dry_run",
    "reflex_enabled",
    "resolve_run_id",
]
