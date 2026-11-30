"""Capture-state, filename, and index regressions for timelapse task #7."""

import base64
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pytest

from smartrim import config, game_client, registry, timelapse
from smartrim.registry import CapabilityRegistry

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class FakeClient:
    def __init__(self, tmp_path, *, paused=False, speed="Superfast", windows=()):
        self.status = {"loaded": True, "paused": paused, "timeSpeed": speed, "daysPassed": 4}
        self.windows = copy.deepcopy(list(windows))
        self.source = tmp_path / "screenshot-source.png"
        self.source.write_bytes(_PNG)
        self.resume_speed = speed if not paused else "Superfast"
        self.calls = []
        self.screenshot_effect = None
        self.screenshot_mode = "ok"
        self.fail_status = False

    def call_tool(self, name, arguments=None):
        self.calls.append((name, copy.deepcopy(arguments or {})))
        if name == "get_status":
            if self.fail_status:
                raise RuntimeError("status unavailable")
            return copy.deepcopy(self.status)
        if name == "list_windows":
            return {"windows": copy.deepcopy(self.windows)}
        if name == "list_colonists":
            return {"colonists": []}
        if name == "get_map":
            return {"sizeX": 250, "sizeZ": 250}
        if name == "screenshot":
            if self.screenshot_effect is not None:
                self.screenshot_effect(self)
            if self.screenshot_mode == "raise":
                raise RuntimeError("screenshot exploded")
            if self.screenshot_mode == "error":
                return {"error": "screenshot rejected"}
            if self.screenshot_mode == "missing":
                return {"path": str(self.source.parent / "missing.png")}
            return {"path": str(self.source)}
        if name == "window_action":
            index = arguments["index"]
            self.windows = [window for window in self.windows if window.get("index") != index]
            return {"ok": True, "closed": index}
        if name == "set_speed":
            if arguments["action"] == "pause":
                self.status.update(paused=True, timeSpeed="Paused")
            else:
                self.status.update(paused=False, timeSpeed=self.resume_speed)
            return {"ok": True, **copy.deepcopy(self.status)}
        if name == "get_conditions":
            return {"hour": 18}
        raise AssertionError(f"unexpected tool call: {name}")


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = FakeClient(tmp_path)
    policy_registry = CapabilityRegistry(
        tools=[
            {
                "name": "set_speed",
                "inputSchema": {
                    "type": "object",
                    "properties": {"action": {"type": "string"}},
                    "required": ["action"],
                },
            },
            {
                "name": "window_action",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "close": {"type": "boolean"},
                    },
                    "required": ["index", "close"],
                },
            },
        ],
        policy={"allow": ["set_speed", "window_action"], "forbid": []},
    )
    fake.registry = policy_registry
    monkeypatch.setattr(registry, "get_default", lambda: policy_registry)
    monkeypatch.setattr(
        game_client.SmartRimClient,
        "_call_tool_raw",
        lambda _self, name, arguments=None: fake.call_tool(name, arguments),
    )
    return fake


def _calls(client, tool):
    return [arguments for name, arguments in client.calls if name == tool]


def _disturb_screenshot(client):
    client.status.update(paused=True, timeSpeed="Paused")
    client.windows.append(
        {
            "index": len(client.windows),
            "type": "Dialog_SaveFileList_Save",
            "title": "Screenshot save",
            "forcePause": True,
        }
    )


def test_capture_restores_pause_and_closes_only_new_screenshot_dialog(client):
    client.status.update(paused=True, timeSpeed="Paused")
    client.windows = [
        {
            "index": 0,
            "type": "Dialog_SaveFileList_Save",
            "title": "Player's existing save dialog",
            "forcePause": True,
        },
        {
            "index": 1,
            "type": "Dialog_NodeTree",
            "title": "Research finished",
            "forcePause": True,
        },
    ]

    def disturb(fake):
        fake.status.update(paused=False, timeSpeed="Normal")
        fake.windows.append(
            {
                "index": 2,
                "type": "Dialog_SaveFileList_Save",
                "title": "Screenshot save",
                "forcePause": True,
            }
        )

    client.screenshot_effect = disturb
    result = timelapse.capture("run-state", label="state")

    assert result["ok"] is True
    assert "cleanup_error" not in result
    assert client.status["paused"] is True
    assert client.status["timeSpeed"] == "Paused"
    assert _calls(client, "window_action") == [{"index": 2, "close": True}]
    assert _calls(client, "set_speed") == [{"action": "pause"}]
    assert [window["title"] for window in client.windows] == [
        "Player's existing save dialog",
        "Research finished",
    ]


def test_capture_restores_running_speed_without_closing_unrelated_windows(client):
    client.windows = [
        {"index": 0, "type": "Dialog_NodeTree", "title": "Letter", "forcePause": True},
        {"index": 1, "type": "MainTabWindow_Menu", "title": "Menu", "forcePause": False},
    ]
    client.screenshot_effect = lambda fake: fake.status.update(paused=True, timeSpeed="Paused")

    result = timelapse.capture("run-state", label="running")

    assert result["ok"] is True
    assert client.status["paused"] is False
    assert client.status["timeSpeed"] == "Superfast"
    assert _calls(client, "set_speed") == [{"action": "unpause"}]
    assert _calls(client, "window_action") == []
    assert len(client.windows) == 2


def test_capture_restores_a_changed_running_speed(client):
    client.screenshot_effect = lambda fake: fake.status.update(timeSpeed="Normal")

    result = timelapse.capture("run-state", label="speed-changed")

    assert result["ok"] is True
    assert "cleanup_error" not in result
    assert client.status["paused"] is False
    assert client.status["timeSpeed"] == "Superfast"
    assert _calls(client, "set_speed") == [{"action": "unpause"}]


def test_capture_leaves_an_ambiguous_preexisting_screenshot_dialog_open(client):
    client.windows = [
        {
            "index": 0,
            "type": "Dialog_SaveFileList_Save",
            "title": "Title before capture",
            "forcePause": True,
        }
    ]
    client.screenshot_effect = lambda fake: fake.windows[0].update(title="Title changed")

    result = timelapse.capture("run-state", label="ambiguous")

    assert result["ok"] is True
    assert _calls(client, "window_action") == []
    assert client.windows[0]["title"] == "Title changed"


def test_capture_does_not_blindly_unpause_a_paused_player(client):
    client.status.update(paused=True, timeSpeed="Paused")

    result = timelapse.capture("run-state", label="still-paused")

    assert result["ok"] is True
    assert client.status["paused"] is True
    assert _calls(client, "set_speed") == []


@pytest.mark.parametrize("failure", ["raise", "error", "missing"])
def test_screenshot_failure_still_restores_windows_and_time(client, failure):
    client.screenshot_mode = failure
    client.screenshot_effect = _disturb_screenshot

    result = timelapse.capture("run-errors", label="failed")

    assert "error" in result
    assert "cleanup_error" not in result
    assert client.status["paused"] is False
    assert client.status["timeSpeed"] == "Superfast"
    assert client.windows == []
    assert _calls(client, "window_action") == [{"index": 0, "close": True}]
    assert _calls(client, "set_speed") == [{"action": "unpause"}]
    assert timelapse.list_captures("run-errors")["files"] == []


@pytest.mark.parametrize(
    "label",
    [
        "../escape",
        "..\\escape",
        "/tmp/escape",
        "C:\\temp\\escape",
        "C:escape",
        "\\\\server\\share\\escape",
        ".",
        "..",
        "CON",
        "con.txt",
        "NUL",
        "COM1.png",
        "LPT9",
        "bad\x00name",
    ],
)
def test_malicious_labels_are_rejected_before_transport_or_filesystem(label, tmp_path):
    with mock.patch("smartrim.game_client.SmartRimClient") as constructor:
        result = timelapse.capture("run-labels", label=label)

    assert "error" in result
    constructor.assert_not_called()
    assert not Path(config.timelapse_dir("run-labels", create=False)).exists()


def test_safe_label_is_sanitized_and_collisions_never_overwrite(client):
    first = timelapse.capture("run-labels", label="  Summer: phase?  ")
    first_bytes = (Path(config.timelapse_dir("run-labels")) / "Summer-phase.png").read_bytes()
    second = timelapse.capture("run-labels", label="  Summer: phase?  ")

    assert first["ok"] is True
    assert second["ok"] is True
    assert first["path"].endswith("Summer-phase.png")
    assert second["path"].endswith("Summer-phase-1.png")
    assert first["path"] != second["path"]
    assert (Path(config.timelapse_dir("run-labels")) / "Summer-phase.png").read_bytes() == first_bytes
    entries = timelapse._load_index("run-labels")
    assert [entry["file"] for entry in entries] == ["Summer-phase.png", "Summer-phase-1.png"]


def test_long_label_is_bounded_to_one_safe_component(client):
    result = timelapse.capture("run-labels", label="x" * 500)

    assert result["ok"] is True
    filename = result["path"].rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    assert filename == "x" * 100 + ".png"


def test_failed_atomic_index_replace_keeps_previous_complete_index(tmp_path, monkeypatch):
    run_id = "run-atomic"
    timelapse._save_index([{"file": "old.png"}], run_id)
    index_path = Path(config.timelapse_dir(run_id)) / "index.json"
    original = index_path.read_text(encoding="utf-8")

    def fail_replace(_source, _destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(timelapse.os, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        timelapse._save_index([{"file": "new.png"}], run_id)

    assert index_path.read_text(encoding="utf-8") == original
    assert not list(Path(config.timelapse_dir(run_id)).glob("*.tmp"))


def test_concurrent_index_appends_are_serialized():
    run_id = "run-concurrent"
    barrier = threading.Barrier(8)

    def append(number):
        barrier.wait(timeout=10)
        timelapse._append_index_entry({"file": f"capture-{number}.png"}, run_id)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(append, range(8)))

    entries = timelapse._load_index(run_id)
    assert len(entries) == 8
    assert {entry["file"] for entry in entries} == {f"capture-{number}.png" for number in range(8)}
    index_path = Path(config.timelapse_dir(run_id)) / "index.json"
    assert isinstance(json.loads(index_path.read_text()), list)


def test_cleanup_respects_dry_run_gate_and_reports_failure(client):
    client.registry.allow.discard("set_speed")
    client.screenshot_effect = lambda fake: fake.status.update(paused=True, timeSpeed="Paused")

    result = timelapse.capture("run-policy", label="gated")

    assert result["ok"] is True
    assert "set_speed did not execute" in result["cleanup_error"]
    assert client.status["paused"] is True
    assert _calls(client, "set_speed") == []


def test_window_cleanup_failure_does_not_skip_time_restoration(client):
    client.registry.allow.discard("window_action")
    client.screenshot_effect = _disturb_screenshot

    result = timelapse.capture("run-policy", label="window-gated")

    assert result["ok"] is True
    assert "window_action did not execute" in result["cleanup_error"]
    assert client.status["paused"] is False
    assert len(client.windows) == 1
    assert _calls(client, "window_action") == []
    assert _calls(client, "set_speed") == [{"action": "unpause"}]


def test_state_snapshot_failure_prevents_screenshot(client):
    client.fail_status = True

    result = timelapse.capture("run-errors", label="no-snapshot")

    assert "status unavailable" in result["error"]
    assert _calls(client, "screenshot") == []
    assert _calls(client, "set_speed") == []
