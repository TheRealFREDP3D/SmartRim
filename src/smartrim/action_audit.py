"""Append-only audit ledger for low-level game tool calls."""

import json
import os
import threading
from datetime import datetime

from smartrim import config
from smartrim.logging_config import get_logger

logger = get_logger(__name__)
_LOCK = threading.Lock()


def record_action(
    *,
    tool,
    arguments=None,
    result=None,
    actor="mcp",
    correlation_id=None,
    policy=None,
    dry_run=False,
    executed=False,
    human_override=False,
    run_id=None,
) -> None:
    """Record one dispatch attempt without allowing audit I/O to mask its result."""
    path = config.actions_file(create=True)
    if not path:
        # CLI/tools can run before a monitor allocates a run. Keep their audit in
        # control/ rather than dropping it or using the current-run sentinel.
        path = os.path.join(config.CONTROL_DIR, "actions.jsonl")
    record = {
        "timestamp": datetime.now().isoformat(),
        "run_id": run_id or config.resolve_run_id(),
        "actor": actor,
        "tool": tool,
        "arguments": arguments or {},
        "correlation_id": correlation_id,
        "policy": policy,
        "dry_run": bool(dry_run),
        "executed": bool(executed),
        "human_override": bool(human_override),
        "result": result,
    }
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = json.dumps(record, default=str, sort_keys=True)
        with _LOCK, open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except (OSError, TypeError, ValueError) as exc:
        logger.warning("action audit write failed for %s: %s", tool, exc)
