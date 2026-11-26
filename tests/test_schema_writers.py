"""Runtime writers reject schema-invalid records before publishing them."""

from smartrim import advice_log, monitor
from smartrim.lesson_store import JsonlLessonStore
from smartrim.schema_validation import SchemaValidationError


def test_advice_writer_rejects_invalid_trigger_before_creating_file(tmp_path, monkeypatch):
    ledger = tmp_path / "advice.jsonl"
    monkeypatch.setattr(advice_log, "ADVICE_FILE", str(ledger))
    monkeypatch.setattr(advice_log, "ADVICE_DIR", None)

    try:
        advice_log.log_advice(
            "run-schema", "day-1", "not-a-trigger", "info", "Invalid", []
        )
    except SchemaValidationError:
        pass
    else:
        raise AssertionError("invalid advice was accepted")

    assert not ledger.exists()


def test_lesson_writer_rejects_invalid_id_before_creating_file(tmp_path):
    path = tmp_path / "lessons.jsonl"
    store = JsonlLessonStore(str(path))
    invalid = {
        "id": "L-1",
        "title": "Invalid id",
        "trigger": {"phases": [], "threats": [], "resources": []},
        "recommendation": "Do nothing",
        "rationale": "Test",
        "source": [],
        "confidence": 0.3,
        "status": "active",
    }

    try:
        store.append(invalid)
    except SchemaValidationError:
        pass
    else:
        raise AssertionError("invalid lesson was accepted")

    assert not path.exists()


def test_lesson_schema_accepts_classifier_combatant_threat(tmp_path):
    path = tmp_path / "lessons.jsonl"
    record = {
        "id": "L-0001",
        "title": "Arm the fighter",
        "trigger": {
            "phases": [],
            "threats": ["combatant_unarmed"],
            "resources": [],
        },
        "recommendation": "Equip an owned weapon",
        "rationale": "An unarmed colonist cannot defend the colony",
        "source": ["day-1"],
        "confidence": 0.3,
        "status": "active",
    }
    JsonlLessonStore(str(path)).append(record)
    assert path.exists()


class _SnapshotClient:
    def call_tool(self, name, arguments=None):
        return {}


def test_snapshot_writer_rejects_invalid_normalized_record_before_writing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        monitor,
        "normalize_snapshot",
        lambda snapshot: snapshot.update(day=None),
    )

    try:
        monitor.write_snapshot(_SnapshotClient(), "day-1", run_id="run-schema")
    except SchemaValidationError:
        pass
    else:
        raise AssertionError("invalid snapshot was accepted")

    assert not (tmp_path / "runtime" / "run-schema" / "snapshots").exists()
