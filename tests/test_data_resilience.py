"""Dashboard data readers survive partial JSON/JSONL writes and bad records."""

import json
import threading

import pytest

from smartrim import action_ledger, config, data


def _jsonl(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


@pytest.mark.parametrize("loader_name", [
    "load_dismissed_alerts", "load_lessons", "load_edits",
    "load_reflex_actions", "load_all_advice",
])
def test_jsonl_loaders_keep_valid_records_around_malformed_lines(
    loader_name, monkeypatch, tmp_path,
):
    runtime_run = tmp_path / "runtime" / "run-resilient"
    runtime_run.mkdir(parents=True)
    first = {"id": "first", "message": "complete"}
    second = {"id": "second", "message": "also complete"}

    if loader_name == "load_dismissed_alerts":
        path = tmp_path / "dismissed.jsonl"
        monkeypatch.setattr(config, "alerts_dir", lambda create=False: str(tmp_path))
    elif loader_name == "load_lessons":
        path = tmp_path / "lessons.jsonl"
        monkeypatch.setattr(config, "LESSONS_FILE", str(path))
    elif loader_name == "load_edits":
        path = tmp_path / "runtime" / "control" / "memory-edits.jsonl"
    elif loader_name == "load_reflex_actions":
        path = tmp_path / "actions.jsonl"
        monkeypatch.setattr(config, "actions_file", lambda: str(path))
    else:
        path = runtime_run / "advice.jsonl"

    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        json.dumps(first) + "\n"
        '{"malformed":\n'
        "42\n[]\n"
        + json.dumps(second) + "\n"
        '{"partial-tail":'
    ).encode("utf-8") + b"\xff\n"
    path.write_bytes(content)

    loaded = getattr(data, loader_name)()
    expected = [second, first] if loader_name == "load_reflex_actions" else [first, second]
    assert loaded == expected


def test_partial_current_alerts_json_recovers_on_a_later_read(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "alerts_dir", lambda create=False: str(tmp_path))
    path = tmp_path / "current.json"
    path.write_text('[{"message":', encoding="utf-8")
    assert data.load_current_alerts() == []

    alert = {"type": "warning", "message": "complete now"}
    path.write_text(json.dumps([alert, "not an object"]), encoding="utf-8")
    assert data.load_current_alerts() == [alert]


def test_run_metadata_skips_a_partial_file_without_hiding_other_runs(tmp_path):
    good = tmp_path / "runtime" / "run-good"
    bad = tmp_path / "runtime" / "run-bad"
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    marker = {"run_id": "run-good", "days_passed": 3}
    (good / "end.json").write_text(json.dumps(marker), encoding="utf-8")
    (bad / "end.json").write_text('{"run_id": "run-bad"', encoding="utf-8")

    assert data.load_runs_metadata() == [marker]


def test_snapshot_loader_skips_truncated_json_and_still_sorts(monkeypatch, tmp_path):
    snapshots = tmp_path / "snapshots"
    snapshots.mkdir()
    monkeypatch.setattr(config, "snapshots_dir", lambda run_id=None, create=False: str(snapshots))
    (snapshots / "day-2nd of Aprimay, 5500.json").write_text(
        json.dumps({"day": "2nd of Aprimay, 5500"}), encoding="utf-8",
    )
    (snapshots / "day-9th of Septober, 5500.json").write_text(
        json.dumps({"day": "9th of Septober, 5500"}), encoding="utf-8",
    )
    (snapshots / "day-10th of Septober, 5500.json").write_text(
        '{"day": "10th of Septober', encoding="utf-8",
    )

    assert [row["day"] for row in data.load_run_snapshots("run-test")] == [
        "2nd of Aprimay, 5500", "9th of Septober, 5500",
    ]


def test_advice_in_one_bad_run_does_not_hide_advice_in_another(tmp_path):
    good = tmp_path / "runtime" / "run-good"
    bad = tmp_path / "runtime" / "run-bad"
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    _jsonl(good / "advice.jsonl", {"situation": "good"})
    (bad / "advice.jsonl").write_text('{"situation": "incomplete"', encoding="utf-8")

    assert data.load_all_advice() == [{"situation": "good"}]


def test_jsonl_reader_tolerates_a_writer_paused_mid_record(monkeypatch, tmp_path):
    path = tmp_path / "actions.jsonl"
    _jsonl(path, {"id": "existing"})
    monkeypatch.setattr(config, "actions_file", lambda: str(path))
    record = json.dumps({"id": "concurrent"})
    split = len(record) // 2
    writer_paused = threading.Event()
    finish_write = threading.Event()
    errors = []

    def writer():
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(record[:split])
                f.flush()
                writer_paused.set()
                if not finish_write.wait(timeout=5):
                    raise TimeoutError("test writer was not released")
                f.write(record[split:] + "\n")
        except Exception as exc:  # surfaced in the main thread below
            errors.append(exc)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert writer_paused.wait(timeout=5)
        assert data.load_reflex_actions() == [{"id": "existing"}]
    finally:
        finish_write.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert errors == []
    assert data.load_reflex_actions() == [{"id": "concurrent"}, {"id": "existing"}]


def test_json_reader_tolerates_a_writer_paused_mid_document(monkeypatch, tmp_path):
    path = tmp_path / "current.json"
    monkeypatch.setattr(config, "alerts_dir", lambda create=False: str(tmp_path))
    document = json.dumps([{"message": "complete"}])
    split = len(document) // 2
    writer_paused = threading.Event()
    finish_write = threading.Event()
    errors = []

    def writer():
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(document[:split])
                f.flush()
                writer_paused.set()
                if not finish_write.wait(timeout=5):
                    raise TimeoutError("test writer was not released")
                f.write(document[split:])
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        assert writer_paused.wait(timeout=5)
        assert data.load_current_alerts() == []
    finally:
        finish_write.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert errors == []
    assert data.load_current_alerts() == [{"message": "complete"}]


def test_debrief_reader_tolerates_invalid_utf8_in_one_file(tmp_path):
    run = tmp_path / "runtime" / "run-debrief"
    debriefs = run / "debriefs"
    debriefs.mkdir(parents=True)
    (debriefs / "day-1.md").write_bytes(b"# Debrief\nvalid \xff text")
    (debriefs / "day-2.md").write_text("# Second", encoding="utf-8")

    loaded = {row["filename"]: row["content"] for row in data.load_debriefs()}
    assert loaded["day-1.md"] == "# Debrief\nvalid \ufffd text"
    assert loaded["day-2.md"] == "# Second"


def test_dismiss_alert_uses_the_shared_locked_ledger(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(config, "alerts_dir", lambda create=False: str(tmp_path))
    monkeypatch.setattr(action_ledger, "append", lambda path, record: calls.append((path, record)))

    data.dismiss_alert("dismiss me", "warning")

    assert len(calls) == 1
    path, record = calls[0]
    assert path == str(tmp_path / "dismissed.jsonl")
    assert record["message"] == "dismiss me"
    assert record["type"] == "warning"
    assert record["dismissed_at"]


def test_record_edit_uses_the_shared_locked_ledger(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(action_ledger, "append", lambda path, record: calls.append((path, record)))

    path = data.record_edit("lesson", "L-0001", {"title": "new"}, note="operator edit")

    assert path == str(tmp_path / "runtime" / "control" / "memory-edits.jsonl")
    assert len(calls) == 1
    assert calls[0][0] == path
    assert calls[0][1]["kind"] == "lesson"
    assert calls[0][1]["fields"] == ["title"]


@pytest.mark.parametrize("failure", [
    BlockingIOError("lock is held"),
    UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid trailing byte"),
])
def test_dashboard_jsonl_writes_degrade_when_the_ledger_is_unusable(
    failure, monkeypatch, tmp_path,
):
    def unusable(path, record):
        raise failure

    monkeypatch.setattr(config, "alerts_dir", lambda create=False: str(tmp_path))
    monkeypatch.setattr(action_ledger, "append", unusable)
    data.dismiss_alert("dismiss me", "urgent")
    assert data.record_edit("lesson", "L-0001", {"title": "new"}) is None


def test_survey_loaders_filter_non_object_records_and_catch_decode_errors(monkeypatch):
    from smartrim import survey

    monkeypatch.setattr(survey, "load_surveys", lambda limit=20: [{"day": 1}, "bad", None])
    assert data.load_surveys() == [{"day": 1}]

    def broken(limit=20):
        raise json.JSONDecodeError("partial", "{", 0)

    monkeypatch.setattr(survey, "load_surveys", broken)
    assert data.load_latest_survey()["available"] is False
    assert data.load_surveys() == []
