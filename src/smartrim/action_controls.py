"""Low-level autonomous-action control files (no monitor/reflex imports)."""

import contextlib
import json
import os
import time
import uuid
from datetime import datetime

from smartrim import config

HUMAN_WINDOW_SECONDS = 60


def human_recent(path=None, now=None) -> bool:
    """Whether a human action is inside the deferral window.

    Missing means no recorded action. An existing but unreadable record fails
    closed rather than silently disabling deferral.
    """
    path = path or config.HUMAN_ACTION_FILE
    if not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return True
        stamp = datetime.fromisoformat(str(data.get("timestamp", "")))
        return ((now or datetime.now()) - stamp).total_seconds() < HUMAN_WINDOW_SECONDS
    except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError):
        return True


def atomic_write_text(path, content: str) -> None:
    """Publish complete text with one same-directory atomic replace."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        # Windows readers can briefly deny delete-sharing while they parse the
        # previous complete file. Retry the atomic replace instead of failing a
        # serialized writer or falling back to an in-place truncating write.
        deadline = time.monotonic() + 2.0
        while True:
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def atomic_write_json(path, payload) -> None:
    """Publish a complete JSON control record with one atomic replace."""
    atomic_write_text(path, json.dumps(payload, sort_keys=True, default=str) + "\n")


def atomic_append_jsonl(path, record) -> None:
    """Append one complete JSONL record under a cross-process lock."""
    from smartrim.file_lock import exclusive_lock

    path = os.fspath(path)
    line = json.dumps(record, default=str, sort_keys=True) + "\n"
    with exclusive_lock(path + ".lock", timeout=5):
        existing = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8", newline="") as f:
                existing = f.read()
        if existing and not existing.endswith("\n"):
            existing += "\n"
        atomic_write_text(path, existing + line)
