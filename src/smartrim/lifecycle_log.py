"""Append-only advice/task lifecycle event log.

Play captures facts; debrief writes lessons; promotion activates memory.
This module records lifecycle transitions (candidate/active/verify_pending/rated/etc.)
as durable evidence for debrief and dashboard.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import UTC, datetime
from typing import Any

from smartrim import config
from smartrim.file_lock import exclusive_lock

_LOCK = threading.RLock()
FILE_NAME = "lifecycle.jsonl"


def _path(run_id: str | None = None, create: bool = False) -> str | None:
    rid = run_id or config.resolve_run_id()
    if not rid:
        return None
    path = config.run_file(FILE_NAME, rid, create=create)
    return path


def _read_all_unlocked(path: str) -> list[dict[str, Any]]:
    if not path or not os.path.exists(path):
        return []
    out: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _atomic_write(path: str, records: list[dict[str, Any]]) -> None:
    from smartrim.schema_validation import validate_records

    records = list(records)
    validate_records(records, "advice_lifecycle")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def log_event(
    *,
    event_type: str,
    advice_id: str,
    run_id: str | None = None,
    state: str,
    timestamp: str | None = None,
    task_id: str | None = None,
    previous_state: str | None = None,
    actor: str | None = None,
    rating: str | None = None,
    rating_note: str | None = None,
    outcome_signal: str | None = None,
    evidence: dict[str, Any] | None = None,
    resolution_evidence: dict[str, Any] | None = None,
    reported_to: list[str] | None = None,
    source: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    title: str | None = None,
    detail: str | None = None,
) -> dict[str, Any] | None:
    """Append a validated lifecycle event. Returns the event or None if no run path."""
    rid = run_id or config.resolve_run_id()
    path = _path(rid, create=True)
    if not path or not rid:
        return None
    event = {
        "event_type": event_type,
        "advice_id": advice_id,
        "task_id": task_id,
        "run_id": rid,
        "timestamp": timestamp or datetime.now(UTC).isoformat(),
        "state": state,
        "previous_state": previous_state,
        "actor": actor,
        "rating": rating,
        "rating_note": rating_note,
        "outcome_signal": outcome_signal,
        "evidence": evidence,
        "resolution_evidence": resolution_evidence,
        "reported_to": reported_to or [],
        "source": source,
        "category": category,
        "severity": severity,
        "title": title,
        "detail": detail,
    }
    # drop None optional fields? schema allows null for many; keep explicit nulls is fine.
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        records = _read_all_unlocked(path)
        records.append(event)
        _atomic_write(path, records)
    return event


def read_events(run_id: str | None = None, advice_id: str | None = None, task_id: str | None = None) -> list[dict[str, Any]]:
    path = _path(run_id, create=False)
    if not path:
        return []
    with _LOCK, exclusive_lock(path + ".lock", timeout=5):
        records = _read_all_unlocked(path)
    if advice_id:
        records = [r for r in records if r.get("advice_id") == advice_id]
    if task_id:
        records = [r for r in records if r.get("task_id") == task_id]
    return records
