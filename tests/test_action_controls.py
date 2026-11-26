"""Atomic human-action records and fail-closed deferral reads."""

import json
from datetime import datetime, timedelta
from pathlib import Path

from smartrim import action_controls, config


def test_atomic_human_action_write_leaves_no_temp_file():
    action_controls.atomic_write_json(
        config.HUMAN_ACTION_FILE,
        {"action": "build", "timestamp": datetime.now().isoformat()},
    )
    data = json.loads(open(config.HUMAN_ACTION_FILE, encoding="utf-8").read())
    assert data["action"] == "build"
    assert not list(Path(config.CONTROL_DIR).glob("*.tmp"))


def test_missing_human_action_is_not_recent():
    assert action_controls.human_recent() is False


def test_recent_human_action_blocks():
    action_controls.atomic_write_json(
        config.HUMAN_ACTION_FILE,
        {"timestamp": datetime.now().isoformat()},
    )
    assert action_controls.human_recent() is True


def test_expired_human_action_allows():
    action_controls.atomic_write_json(
        config.HUMAN_ACTION_FILE,
        {"timestamp": (datetime.now() - timedelta(seconds=120)).isoformat()},
    )
    assert action_controls.human_recent() is False


def test_malformed_human_action_fails_closed():
    with open(config.HUMAN_ACTION_FILE, "w", encoding="utf-8") as f:
        f.write("not json")
    assert action_controls.human_recent() is True
