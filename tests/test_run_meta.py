"""The run's map context: biome, name and size.

``summary.biome`` was hardcoded to ``None`` for every run, which meant
biome-scoped lessons could never match and the debrief bundle reported
``biome: unknown`` for a run whose map the monitor could have read in one call.
``meta.json`` (written at startup from ``get_map``) is the fix, and
``normalize_snapshot`` already falls back to it — these tests pin the whole loop.
"""

import json

from smartrim import config, monitor


class FakeClient:
    def __init__(self, map_info=None, error=None):
        self.map_info = map_info or {}
        self.error = error
        self.calls = []

    def call_tool(self, name, arguments=None):
        self.calls.append(name)
        if name == "get_map":
            if self.error:
                raise self.error
            return dict(self.map_info)
        return {}


MAP = {"biome": "temperate forest", "name": "Affection Hamlet",
       "sizeX": 250, "sizeZ": 250}


def test_run_meta_records_the_map(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "CONTROL_DIR", str(tmp_path / "runtime" / "control"))
    monkeypatch.setattr(config, "RUN_ID", "run-meta-test")

    path = monitor._write_run_meta(FakeClient(MAP), "run-meta-test")

    assert path and path.endswith("meta.json")
    meta = json.load(open(path, encoding="utf-8"))
    assert meta["biome"] == "temperate forest"
    assert meta["map_name"] == "Affection Hamlet"
    assert meta["map_size"] == [250, 250]
    assert meta["run_id"] == "run-meta-test"
    assert meta["created_by"] == "smartrim.monitor"


def test_run_meta_survives_an_unreachable_game(tmp_path, monkeypatch):
    """Degrade, never block: a failed get_map still writes the metadata."""
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "CONTROL_DIR", str(tmp_path / "runtime" / "control"))
    monkeypatch.setattr(config, "RUN_ID", "run-meta-offline")

    path = monitor._write_run_meta(
        FakeClient(error=ConnectionError("game closed")), "run-meta-offline")

    assert path
    meta = json.load(open(path, encoding="utf-8"))
    assert meta["biome"] is None
    assert meta["map_name"] is None


def test_no_run_id_means_no_meta(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RUN_ID", config.UNSET_RUN_ID)
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    assert monitor._write_run_meta(FakeClient(MAP), None) is None


def test_snapshots_pick_the_biome_up_from_meta(tmp_path, monkeypatch):
    """The loop's purpose: normalize_snapshot is already biome-aware."""
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "CONTROL_DIR", str(tmp_path / "runtime" / "control"))
    rid = "run-meta-snap"
    monitor._write_run_meta(FakeClient(MAP), rid)

    snapshot = monitor.normalize_snapshot({
        "run_id": rid,
        "status": {"colonistCount": 3, "daysPassed": 2, "loaded": True},
        "conditions": {"date": "1st of Aprimay, 5500", "hour": 6},
        "colonists": {"colonists": [{"name": "Ana", "mood": 80, "health": 100}]},
        "resources": {"resources": []},
        "alerts": {"activeAlerts": []},
    })

    assert snapshot["summary"]["biome"] == "temperate forest"


def test_the_end_marker_carries_the_biome(monkeypatch, tmp_path):
    """So a bundle built from the marker alone still knows the map."""
    monkeypatch.setattr(config, "RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setattr(config, "CONTROL_DIR", str(tmp_path / "runtime" / "control"))
    rid = "run-meta-end"
    monitor._write_run_meta(FakeClient(MAP), rid)

    assert monitor._run_meta_field(rid, "biome") == "temperate forest"
    assert monitor._run_meta_field(rid, "map_name") == "Affection Hamlet"
    assert monitor._run_meta_field("run-without-meta", "biome") is None
