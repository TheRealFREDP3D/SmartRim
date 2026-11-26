"""Low-level autonomous-action control files (no monitor/reflex imports)."""

import contextlib
import json
import os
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


def atomic_write_json(path, payload) -> None:
    """Publish a complete JSON control record with one atomic replace."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)
