"""Heuristic resolution detection for active advice/player tasks.

Phase 2: detect likely improvement and emit verify_pending candidates.
This module is pure (no RPC, no disk) so it is testable.

Safety: the monitor only calls this when RESOLUTION_DETECTOR=1 (default off)
and only for tasks older than a minimum age.
"""

from __future__ import annotations

from typing import Any


def _norm(text: Any) -> str:
    return str(text or "").strip().lower()


def _active_alert_labels(alerts: list[dict[str, Any]] | None) -> list[str]:
    out: list[str] = []
    for a in alerts or []:
        if not isinstance(a, dict):
            continue
        label = _norm(a.get("label") or a.get("message") or a.get("name"))
        if label:
            out.append(label)
    return out


def _has_keyword(labels: list[str], *keywords: str) -> bool:
    keys = [_norm(k) for k in keywords if _norm(k)]
    return any(any(k in label for k in keys) for label in labels)


def _label_matches(task_label: str, labels: list[str]) -> bool:
    """Bidirectional containment so truncated/renamed alert labels still match."""
    if not task_label:
        return False
    for label in labels:
        if not label:
            continue
        if task_label in label or label in task_label:
            return True
    return False


def _num(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def detect_verify_pending(
    tasks: list[dict[str, Any]] | None,
    *,
    conditions: dict[str, Any] | None = None,
    alerts: list[dict[str, Any]] | None = None,
    summary: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return verify_pending proposals for active tasks that look improved.

    Each proposal: {"id": task_id, "state": "verify_pending", "evidence": "...", "reason": "..."}
    """
    conditions = conditions or {}
    summary = summary or {}
    labels = _active_alert_labels(alerts)
    proposals: list[dict[str, Any]] = []

    # Snapshot summaries use food_days; accept foodDays for callers/tests.
    food_days_f = _num(summary.get("food_days", summary.get("foodDays")))
    threats_f = _num(summary.get("threats"))

    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        if _norm(task.get("state")) != "active":
            continue
        task_id = str(task.get("id") or "").strip()
        if not task_id:
            continue

        title = _norm(task.get("title"))
        category = _norm(task.get("category"))
        evidence = _norm(task.get("evidence"))
        haystack = " ".join([title, category, evidence])

        reason = None
        detail = None

        if any(k in haystack for k in ("food", "starvation", "hunger", "meal")):
            # Require a positive signal; do not treat "unknown" as improved.
            if not _has_keyword(labels, "starvation", "need food", "food") and food_days_f is not None and food_days_f >= 2.0:
                reason = "food_improved"
                detail = f"Food alerts cleared; food_days={food_days_f:g}."
        elif any(k in haystack for k in ("threat", "raid", "hostile", "defense")):
            if not _has_keyword(labels, "raid", "threat", "hostile") and (threats_f is None or threats_f <= 0):
                reason = "threat_cleared"
                detail = f"No threat/raid alerts; threats={threats_f!r}."
        elif any(k in haystack for k in ("power", "battery", "electric", "zzt")):
            if not _has_keyword(labels, "power", "brownout", "blackout", "battery", "zzt"):
                reason = "power_stable"
                detail = "No active power-related alerts detected."
        elif category == "alert":
            # Generic alert task: only when the exact alert label is gone.
            task_label = _norm(task.get("title"))
            if task_label and not _label_matches(task_label, labels):
                reason = "alert_cleared"
                detail = f"Alert no longer active: {task.get('title')}"

        if reason:
            proposals.append({
                "id": task_id,
                "state": "verify_pending",
                "reason": reason,
                "evidence": detail or "Condition appears improved.",
            })
    return proposals
