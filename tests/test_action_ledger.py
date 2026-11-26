"""Shared action-ledger rewrite and low-level control-file edge cases."""

import json

import pytest

from smartrim import action_controls, action_ledger
from smartrim.file_lock import FileLock, exclusive_lock


def test_action_ledger_rewrite_replaces_the_complete_file(tmp_path):
    path = tmp_path / "actions.jsonl"
    action_ledger.append(path, {"id": "old"})
    action_ledger.rewrite(path, [{"id": "new"}, {"id": "next"}])

    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [
        {"id": "new"},
        {"id": "next"},
    ]


def test_atomic_append_separates_an_unterminated_existing_record(tmp_path):
    path = tmp_path / "actions.jsonl"
    path.write_text('{"id":"old"}', encoding="utf-8")
    action_controls.atomic_append_jsonl(str(path), {"id": "new"})
    assert [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] == [
        {"id": "old"},
        {"id": "new"},
    ]


def test_human_recent_fails_closed_for_non_object_record(tmp_path):
    path = tmp_path / "human.json"
    path.write_text("[]", encoding="utf-8")
    assert action_controls.human_recent(str(path)) is True


def test_file_lock_reacquire_release_and_timeout_edges(tmp_path):
    path = str(tmp_path / "edge.lock")
    lock = FileLock(path)
    assert lock.acquire() is True
    assert lock.acquire() is True
    lock.release()
    lock.release()

    owner = FileLock(path)
    assert owner.acquire() is True
    try:
        with pytest.raises(BlockingIOError), exclusive_lock(path, timeout=0):
            pass
    finally:
        owner.release()
