# schema_validation.py — Runtime and CI JSON validation

Validates SmartRim's Draft 2020-12 schemas without adding a runtime dependency.
Unknown provenance properties remain extensible; schemas can close specific
objects when required.

## Entry points

```python
validate_advice(record)
validate_end(record)
validate_lesson(record)
validate_snapshot(record)
validate_records(records, "advice")
validation_issues(record, "lesson")  # non-raising
validate_json(path, "end")
validate_jsonl(path, "lesson")
validate_tracked_data(root=None)
```

Invalid records raise `SchemaValidationError` with path, keyword, schema path,
source, and JSONL line details. Malformed or unsupported schemas raise
`SchemaError` instead of being silently accepted.

## Write integration

- `advice_log._atomic_write_jsonl` validates every advice batch.
- `JsonlLessonStore._serialize` and `append_many` validate lessons.
- `monitor.write_snapshot` and `write_run_end` validate before atomic publication.
- `runmarker.close_run` validates in addition to its evaluator-specific checks.
- Archive marker repointing validates before replacing `end.json`.

Candidate lessons are intentionally not validated as persisted lessons: their
`C-*` ids and candidate shape are promoted into real `L-XXXX` lessons first.

## CI

```bash
python -m smartrim.schema_validation
```

The command validates every tracked JSON/JSONL artifact listed in
`TRACKED_SCHEMA_FILES`. Runtime ledgers and ignored archives are excluded.
`SMARTRIM_DATA_DIR/schemas` is honored for wheel installs; editable installs use
the checkout's `schemas/` directory.
