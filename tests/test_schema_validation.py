"""Schema contracts, dependency-free validation, and tracked-data CI checks."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from smartrim import advice_log, config, lesson_store, monitor, runmarker
from smartrim import schema_validation as schemas

ROOT = Path(__file__).resolve().parents[1]
LOCAL_TIMESTAMP = "2026-11-25T12:34:56.123456"


def _advice(**changes):
    record = {
        "advice_id": "adv-20261125-123456-abcdef",
        "run_id": "run-001-adv",
        "timestamp": LOCAL_TIMESTAMP,
        "snapshot_day": "1st of Aprimay, 5500",
        "trigger": "scheduled",
        "severity": "info",
        "status": "open",
        "situation": "Food stock is low.",
        "actions": [
            {
                "rank": 1,
                "action": "Cook more meals",
                "rationale": "The colony needs a buffer.",
                "estimated_time": "immediate",
                "auto_paused": False,
                "lesson_id": "L-0001",
            }
        ],
        "risks": [{"label": "Low food", "severity": "warning", "evidence": "2 days"}],
        "watch_next": ["Food days"],
        "linked_lessons": ["L-0001"],
        "auto_paused": False,
        "llm_model": None,
        "context_tokens": 0,
        "days_passed": 3,
        "event_cause": "food_exhaustion",
        "event_cause_source": "auto:alerts",
    }
    record.update(changes)
    return record


def _end(**changes):
    record = {
        "run_id": "run-001-adv",
        "created_by": "smartrim.monitor",
        "arm": "on",
        "observe_only": False,
        "run_days": 11,
        "days_passed": 11,
        "stop_reason": "run_length",
        "inconclusive": False,
        "urgent_alerts": 2,
        "auto_pauses": 1,
        "reflex_snapshots": 3,
        "difficulty": "Adventure story",
        "storyteller": "Cassandra Classic",
        "biome": "temperate forest",
        "map_name": "Home",
        "biome_source": "monitor",
        "protocol": {
            "storyteller": "Cassandra Classic",
            "difficulty": "Adventure story",
            "run_days": 11,
        },
        "ended_at": LOCAL_TIMESTAMP,
        "snapshots_dir": "runtime/run-001-adv/snapshots",
        "final_snapshot": "runtime/run-001-adv/snapshots/end-day-11.json",
    }
    record.update(changes)
    return record


def _lesson(**changes):
    record = {
        "id": "L-9000",
        "title": "Keep cooked food in reserve",
        "trigger": {
            "phases": ["early_survival", "any"],
            "threats": "low_food",
            "resources": [],
            "difficulty": "any",
            "storyteller": ["Cassandra Classic", "any"],
            "biome": "temperate forest",
        },
        "recommendation": "Cook meals before expanding.",
        "rationale": "A colony with raw food can still starve.",
        "source": ["wiki:Food"],
        "confidence": 0.5,
        "times_applied": 2,
        "times_helped": 1,
        "times_failed": 0,
        "status": "active",
        "source_runs": ["run-001-adv"],
        "last_updated": "2026-11-25",
        "cause_chain": ["Low food", "No cooked meals"],
        "wiki_pages_used": ["wiki:Food"],
        "unverified_claims": [],
        "_verdict_ids": ["advice:a1:helped"],
        "rimsage": {"verified": "partial", "details": ["FoodDef"], "corrections": []},
    }
    record.update(changes)
    return record


def _snapshot(**changes):
    record = {
        "run_id": "run-001-adv",
        "day": "1st of Aprimay, 5500",
        "timestamp": LOCAL_TIMESTAMP,
        "status": {"loaded": True, "daysPassed": 3, "colonistCount": 2},
        "conditions": {"date": "1st of Aprimay, 5500", "hour": 23},
        "colonists": {"loaded": True, "colonists": []},
        "resources": {"loaded": True, "resources": [], "wealthTotal": 0},
        "research": {"loaded": True},
        "alerts": {"loaded": True, "activeAlerts": []},
        "quests": [
            {
                "id": 1,
                "name": "The Hunted Knight",
                "description": None,
                "accepter": "A",
                "states": ["Offered", "Accepted"],
                "first_day": "1st of Aprimay, 5500",
                "last_day": "1st of Aprimay, 5500",
                "last_state": "Accepted",
                "first_seen": LOCAL_TIMESTAMP,
            }
        ],
        "summary": {
            "day": "1st of Aprimay, 5500",
            "days_passed": 3,
            "hour": 23,
            "season": "Spring",
            "temp": 20.5,
            "colonist_count": 2,
            "min_mood": 40,
            "min_health": 100,
            "downed": [None],
            "alerts": ["Low food", None],
            "resources": {"WoodLog": 0, "MealSimple": 4},
            "food_days": 1.0,
            "medicine_count": 0,
            "wealth": 0,
            "difficulty": "Adventure story",
            "storyteller": "Cassandra Classic",
            "biome": "temperate forest",
        },
    }
    record.update(changes)
    return record


def _advice_lifecycle(**changes):
    record = {
        "event_type": "advice.candidate",
        "advice_id": "adv-20261127-120000-ab12cd",
        "task_id": "task-adv-20261127-120000-ab12cd",
        "run_id": "run-066-adv",
        "timestamp": LOCAL_TIMESTAMP,
        "state": "candidate",
        "previous_state": None,
        "actor": "counselor",
        "source": "counselor",
        "category": "food",
        "severity": "warning",
        "title": "Food runway dropping",
        "detail": "Food fell from 2.4d to 1.1d over 2 snapshots.",
        "evidence": {"food_days_before": 2.4, "food_days_after": 1.1},
        "reported_to": ["game_ui.tasklist", "advice_log"],
    }
    record.update(changes)
    return record


def _set_path(record, path, value):
    target = record
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = value


@pytest.mark.parametrize(
    ("validator", "factory"),
    [
        (schemas.validate_advice, _advice),
        (schemas.validate_end, _end),
        (schemas.validate_lesson, _lesson),
        (schemas.validate_snapshot, _snapshot),
    ],
)
def test_valid_records(validator, factory):
    validator(factory())


def test_all_bundled_schemas_are_valid_and_loadable():
    for name in schemas.SCHEMA_NAMES:
        schema = schemas.load_schema(name)
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        schemas.check_schema(schema)


def test_rfc3339_timestamps_are_accepted_alongside_local_writer_timestamps():
    schemas.validate_advice(_advice(timestamp="2026-11-25T12:34:56Z"))
    schemas.validate_end(_end(ended_at="2026-11-25T12:34:56+05:30"))
    snap = _snapshot(timestamp="2026-11-25t12:34:56z")
    snap["quests"][0]["first_seen"] = "2026-11-25T12:34:56-04:00"
    schemas.validate_snapshot(snap)


def test_counselor_and_planner_triggers_and_planner_action_shape_are_supported():
    schemas.validate_advice(_advice(trigger="counselor"))
    schemas.validate_advice(
        _advice(
            trigger="planner",
            actions=[{"action": "ensure-beds", "task_id": "abc", "lesson_id": "L-0001"}],
        )
    )


def test_documented_structured_watch_items_are_supported():
    schemas.validate_advice(_advice(watch_next=[{"label": "Food", "check": "days >= 5"}]))
    with pytest.raises(schemas.SchemaValidationError):
        schemas.validate_advice(_advice(watch_next=[{"label": "Food"}]))


def test_manual_end_marker_id_is_not_forced_to_the_allocated_run_pattern():
    schemas.validate_end(_end(run_id="manual-check", stop_reason="manual_close"))


def test_lesson_omitted_tags_empty_date_and_unknown_provenance_are_supported():
    lesson = _lesson(last_updated="", provenance={"observer": "human"})
    lesson["trigger"]["custom_scope"] = {"source": "future-schema"}
    assert "tags" not in lesson
    schemas.validate_lesson(lesson)


def test_empty_lesson_source_is_allowed_only_at_low_confidence():
    schemas.validate_lesson(_lesson(source=[], confidence=0.3))
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_lesson(_lesson(source=[], confidence=0.31))
    assert any("confidence" in str(issue) for issue in caught.value.issues)


def test_normalization_failure_and_legacy_fixture_are_valid_snapshots():
    schemas.validate_snapshot(_snapshot(summary={"error": "normalization failed"}))
    fixture = json.loads((ROOT / "tests/fixtures/snapshot_day13.json").read_text(encoding="utf-8"))
    assert "run_id" not in fixture
    schemas.validate_snapshot(fixture)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("advice_id",), ""),
        (("trigger",), "automated"),
        (("severity",), "high"),
        (("status",), "bogus"),
        (("timestamp",), "2026-13-40T99:00:00"),
        (("actions",), [{"rank": 1, "rationale": "missing action"}]),
        (("actions",), [{"action": "x", "rank": 0}]),
        (("risks",), [{"label": "x", "severity": "high"}]),
        (("context_tokens",), -1),
        (("event_cause_source",), "auto:unknown"),
    ],
)
def test_invalid_advice_records(path, value):
    record = _advice()
    _set_path(record, path, value)
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_advice(record)
    assert caught.value.issues
    assert path[-1] in str(caught.value)


def test_resolved_is_a_valid_advice_status():
    # "resolved" is the terminal fact-check outcome (see advice.schema.json);
    # it must be accepted, not treated as an unknown status.
    record = _advice()
    _set_path(record, ("status",), "resolved")
    schemas.validate_advice(record)


def test_advice_requires_core_fields():
    record = _advice()
    del record["situation"]
    with pytest.raises(schemas.SchemaValidationError, match="missing required property"):
        schemas.validate_advice(record)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("run_id",), ""),
        (("stop_reason",), "shutdown"),
        (("arm",), "ADV"),
        (("days_passed",), -1),
        (("urgent_alerts",), True),
        (("biome_source",), "player"),
        (("protocol", "run_days"), -1),
        (("protocol", "scenario"), "Crashlanded"),
        (("ended_at",), "yesterday"),
    ],
)
def test_invalid_end_records(path, value):
    record = _end()
    _set_path(record, path, value)
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_end(record)
    assert caught.value.issues
    assert path[-1] in str(caught.value)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("id",), "L-1"),
        (("trigger", "phases"), ["unknown"]),
        (("trigger", "threats"), "invented_threat"),
        (("trigger", "resources"), ["any", "invented"]),
        (("trigger", "difficulty"), "adventure story"),
        (("confidence",), 1.01),
        (("confidence",), True),
        (("times_helped",), -1),
        (("status",), "promoted"),
        (("tags",), "food"),
        (("last_updated",), "2026-02-30"),
        (("cause_chain",), "not a list"),
        (("rimsage", "verified"), "yes"),
    ],
)
def test_invalid_lesson_records(path, value):
    record = _lesson()
    _set_path(record, path, value)
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_lesson(record)
    assert caught.value.issues
    assert path[-1] in str(caught.value)


def test_lesson_requires_all_primary_trigger_slices():
    record = _lesson()
    del record["trigger"]["resources"]
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_lesson(record)
    assert any(issue.path == ("trigger", "resources") for issue in caught.value.issues)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("timestamp",), "2026-11-25 12:34:56"),
        (("status",), []),
        (("summary", "hour"), 24),
        (("summary", "colonist_count"), -1),
        (("summary", "resources", "WoodLog"), -1),
        (("summary", "downed"), [3]),
        (("quests",), [{"id": 1, "name": "missing states"}]),
        (("quests",), [{"id": True, "name": "bad id", "states": []}]),
    ],
)
def test_invalid_snapshot_records(path, value):
    record = _snapshot()
    _set_path(record, path, value)
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_snapshot(record)
    assert caught.value.issues
    assert path[-1] in str(caught.value)


def test_snapshot_requires_day_and_timestamp_but_not_legacy_run_id():
    for field in ("day", "timestamp"):
        record = _snapshot()
        del record[field]
        with pytest.raises(schemas.SchemaValidationError):
            schemas.validate_snapshot(record)
    record = _snapshot()
    del record["run_id"]
    schemas.validate_snapshot(record)


def test_validation_errors_have_precise_paths_and_all_issues():
    record = _advice(actions=[{"action": "x", "rank": 0}, {"rationale": "missing action"}])
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_advice(record)
    issues = caught.value.issues
    assert [issue.path for issue in issues] == [
        ("actions", 0, "rank"),
        ("actions", 1, "action"),
    ]
    assert "$.actions[0].rank" in str(caught.value)
    assert "$.actions[1].action" in str(caught.value)


def test_batch_validation_reports_record_indices():
    with pytest.raises(schemas.SchemaValidationError) as caught:
        schemas.validate_records([_advice(), _advice(severity="high")], "advice")
    assert caught.value.issues[0].path == (1, "severity")


def test_generic_validator_distinguishes_booleans_from_json_numbers():
    schema = {
        "type": "object",
        "required": ["value"],
        "properties": {"value": {"type": "integer", "minimum": 1}},
        "additionalProperties": False,
    }
    assert schemas.is_valid({"value": 1}, schema)
    assert schemas.is_valid({"value": 1.0}, schema)
    assert not schemas.is_valid({"value": True}, schema)
    assert not schemas.is_valid({"value": 0}, schema)
    assert not schemas.is_valid({"value": 1, "extra": 2}, schema)
    assert not schemas.is_valid(True, {"enum": [1]})
    assert schemas.is_valid(1.0, {"enum": [1]})
    assert schemas.is_valid(10**1000, {"type": "integer", "multipleOf": 2})


def test_generic_validator_supports_batch_keywords_and_rejects_unknown_ones():
    schema = {
        "type": "array",
        "minItems": 1,
        "uniqueItems": True,
        "items": {"anyOf": [{"const": "a"}, {"type": "integer", "multipleOf": 2}]},
    }
    assert schemas.is_valid(["a", 2], schema)
    assert not schemas.is_valid([], schema)
    assert not schemas.is_valid(["a", "a"], schema)
    assert not schemas.is_valid([3], schema)
    with pytest.raises(schemas.SchemaError, match="unsupported schema keyword"):
        schemas.check_schema({"type": "string", "contains": {"const": "x"}})
    with pytest.raises(schemas.SchemaError, match="invalid regular expression"):
        schemas.check_schema({"pattern": "["})
    with pytest.raises(schemas.SchemaError, match="keyword names must be strings"):
        schemas.check_schema({1: "not a keyword"})
    with pytest.raises(schemas.SchemaError, match="unsupported format"):
        schemas.check_schema({"format": []})


def test_schema_directory_override_and_missing_schema_errors(tmp_path):
    directory = tmp_path / "schemas"
    directory.mkdir()
    (directory / "lesson.schema.json").write_text(
        json.dumps({"type": "object", "required": ["id"]}), encoding="utf-8"
    )
    schemas.validate_lesson({"id": "anything"}, schemas_dir=directory)
    with pytest.raises(schemas.SchemaError, match="cannot read schema"):
        schemas.load_schema("snapshot", schemas_dir=directory)


def test_jsonl_validation_reports_physical_lines_and_continues(tmp_path):
    path = tmp_path / "advice.jsonl"
    path.write_text(
        "\n"
        + json.dumps(_advice())
        + "\nnot json\n"
        + json.dumps(_advice(trigger="invalid"))
        + "\n",
        encoding="utf-8",
    )
    issues = schemas.validate_jsonl(path, "advice")
    assert [(issue.line, issue.keyword) for issue in issues] == [(3, "json"), (4, "enum")]
    assert all(issue.source == str(path) for issue in issues)
    assert issues[1].path == ("trigger",)
    assert "line 3" not in str(issues[0])  # source uses the conventional :line form
    assert f"{path}:3:" in str(issues[0])


def test_json_parsers_reject_duplicate_keys_and_nonstandard_constants(tmp_path):
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text('{"day": "a", "day": "b", "timestamp": "2026-01-01T00:00:00"}', encoding="utf-8")
    issues = schemas.validate_json(duplicate, "snapshot")
    assert len(issues) == 1
    assert issues[0].keyword == "json"
    assert "duplicate object key" in issues[0].message

    constant = tmp_path / "constant.jsonl"
    constant.write_text('{"confidence": NaN}\n', encoding="utf-8")
    issues = schemas.validate_jsonl(constant, "lesson")
    assert len(issues) == 1
    assert "non-standard JSON constant" in issues[0].message


def test_missing_files_are_reported_instead_of_raising(tmp_path):
    issues = schemas.validate_json(tmp_path / "missing.json", "snapshot")
    assert len(issues) == 1
    assert issues[0].keyword == "read"
    assert issues[0].source == str(tmp_path / "missing.json")


def test_tracked_schema_bearing_data_validates():
    results = schemas.validate_tracked_data(ROOT)
    assert set(results) == set(schemas.TRACKED_SCHEMA_FILES)
    assert all(not issues for issues in results.values()), results


def test_cli_validates_tracked_data_and_fails_on_bad_data(tmp_path, capsys):
    assert schemas.main(["--root", str(ROOT)]) == 0
    assert "Validated 2 tracked schema-bearing file(s)." in capsys.readouterr().out

    (tmp_path / "memory").mkdir()
    (tmp_path / "memory/lessons.jsonl").write_text("{}\n", encoding="utf-8")
    assert schemas.main(["--root", str(tmp_path)]) == 1
    output = capsys.readouterr()
    assert f"{tmp_path / 'memory/lessons.jsonl'}:1:" in output.err
    assert "missing required property" in output.err


def test_current_advice_writer_shapes_validate(monkeypatch):
    monkeypatch.setattr(config, "RUN_ID", "run-902-adv")
    advice_log.log_advice(
        run_id="run-902-adv",
        snapshot_day="day 1",
        trigger="scheduled",
        severity="info",
        situation="Daily assessment",
        actions=[{"rank": 1, "action": "cook", "rationale": "low food"}],
    )
    advice_log.log_advice(
        run_id="run-902-adv",
        snapshot_day="day 1",
        trigger="planner",
        severity="info",
        situation="Task outcome",
        actions=[{"action": "ensure-beds", "task_id": "task-1", "lesson_id": "L-0001"}],
    )
    records = advice_log.read_advice(run_id="run-902-adv")
    assert len(records) == 2
    schemas.validate_records(records, "advice")


def test_lesson_dataclass_default_date_validates():
    lesson = lesson_store.Lesson(
        id="L-9001",
        title="Default date",
        trigger={"phases": ["any"], "threats": [], "resources": []},
        recommendation="Do X",
        rationale="Because Y",
        source=["observation"],
        confidence=0.3,
        status="needs_review",
        tags=[],
    )
    assert lesson.to_dict()["last_updated"] == ""
    schemas.validate_lesson(lesson.to_dict())


class _SnapshotClient:
    def call_tool(self, name, arguments=None):
        del arguments
        return {
            "get_status": {
                "loaded": True,
                "daysPassed": 11,
                "colonistCount": 2,
                "difficulty": "Adventure story",
                "storyteller": "Cassandra Classic",
            },
            "get_conditions": {"date": "11th of Aprimay, 5500", "hour": 12},
            "list_colonists": {"loaded": True, "colonists": []},
            "get_resources": {"loaded": True, "resources": [], "wealthTotal": 0},
            "get_research": {"loaded": True},
            "get_alerts": {"loaded": True, "activeAlerts": []},
            "get_quest": {"quests": []},
        }.get(name, {})


def test_current_snapshot_and_both_end_writers_validate():
    run_id = "run-901-adv"
    path = monitor.write_snapshot(
        _SnapshotClient(), "11th of Aprimay, 5500", run_id=run_id, filename_stem="day-11"
    )
    assert path is not None
    assert schemas.validate_json(path, "snapshot") == []

    marker_path = monitor.write_run_end(
        _SnapshotClient(), run_id, 11, observe_only=True, urgent_alerts=0, auto_pauses=0
    )
    assert marker_path is not None
    assert schemas.validate_json(marker_path, "end") == []

    manual_path = runmarker.close_run(
        run_id, stop_reason="manual_close", note="schema writer check", overwrite=True
    )
    assert schemas.validate_json(manual_path, "end") == []


def test_current_end_writer_accepts_noncanonical_safe_id():
    marker_path = monitor.write_run_end(_SnapshotClient(), "test-run", 11, observe_only=True)
    assert marker_path is not None
    assert schemas.validate_json(marker_path, "end") == []


def test_validators_do_not_mutate_records():
    for validator, record in (
        (schemas.validate_advice, _advice()),
        (schemas.validate_advice_lifecycle, _advice_lifecycle()),
        (schemas.validate_end, _end()),
        (schemas.validate_lesson, _lesson()),
        (schemas.validate_snapshot, _snapshot()),
    ):
        before = copy.deepcopy(record)
        validator(record)
        assert record == before


def test_advice_lifecycle_schema_validates_core_states():
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="candidate", event_type="advice.candidate"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="active", previous_state="candidate", event_type="advice.activated", actor="player"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="verify_pending", previous_state="active", event_type="advice.verify_pending", actor="monitor"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="resolved", previous_state="verify_pending", event_type="advice.rated", rating="yes", outcome_signal="positive"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="unrelated", previous_state="verify_pending", event_type="advice.rated", rating="no", outcome_signal="negative"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="dismissed", previous_state="candidate", event_type="advice.dismissed", actor="player"))
    schemas.validate_advice_lifecycle(_advice_lifecycle(state="expired", previous_state="candidate", event_type="advice.expired", actor="system"))


def test_advice_lifecycle_schema_rejects_invalid_state_and_missing_core():
    with pytest.raises(schemas.SchemaValidationError):
        schemas.validate_advice_lifecycle(_advice_lifecycle(state="bogus"))
    with pytest.raises(schemas.SchemaValidationError):
        schemas.validate_advice_lifecycle(_advice_lifecycle(event_type="not-a-lifecycle-event"))
    bad = _advice_lifecycle()
    bad.pop("advice_id")
    with pytest.raises(schemas.SchemaValidationError):
        schemas.validate_advice_lifecycle(bad)
