"""Serialized append/rewrite API for the shared actions.jsonl ledger."""

import contextlib
import json
import os

from smartrim import action_controls
from smartrim.file_lock import exclusive_lock


def append(path, record) -> None:
    action_controls.atomic_append_jsonl(path, record)


def rewrite(path, records) -> None:
    path = os.fspath(path)
    content = "".join(json.dumps(record, default=str, sort_keys=True) + "\n" for record in records)
    with exclusive_lock(path + ".lock", timeout=5):
        action_controls.atomic_write_text(path, content)


@contextlib.contextmanager
def transaction(path):
    """Hold the ledger lock across a complete read/modify/replace cycle."""
    path = os.fspath(path)
    with exclusive_lock(path + ".lock", timeout=5):
        records = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        records.append(json.loads(line))
        yield records
        action_controls.atomic_write_text(
            path,
            "".join(json.dumps(record, default=str, sort_keys=True) + "\n" for record in records),
        )
