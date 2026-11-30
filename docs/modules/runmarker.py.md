# runmarker.py — Run-End Markers

The single owner of `runtime/<run-id>/end.json`. A run ends three ways in code:
`run_length` (monitor saw `daysPassed >= RUN_DAYS`) and `colony_death` are
**definitive**; `manual_close` and `monitor_abort` are **inconclusive**. The
monitor keeps writing its own definitive markers unchanged; this module mirrors
their field shape, derives what it can from the run's own artifacts, and closes the
runs the monitor never got to finish.

## Key functions
```python
is_inconclusive(marker) -> bool
    # True for a non-dict marker, an explicit `inconclusive: True`, a
    # manual_close/monitor_abort reason, or any unknown/garbage reason.

validate_marker(marker) -> list[str]
    # Structural checks: run_id present, stop_reason in STOP_REASONS,
    # days_passed a non-negative int, created_by a string.

derive_end_state(run_dir) -> dict
    # days_passed, difficulty, storyteller, final_snapshot, reflex_snapshots,
    # urgent_alerts, auto_pauses — all read off the run's own artifacts.

has_run_data(run_dir) -> bool
    # A directory counts as a run only if it produced real artifacts.

find_unfinished_runs(exclude=None) -> list[str]
    # Run ids with artifacts but no end.json, newest allocation last.

close_run(run_id, *, stop_reason, note=None, overwrite=False) -> str
    # Write an inconclusive end.json. Returns the marker path.

close_abandoned_runs(exclude=None, *, stop_reason="monitor_abort", note=None, log=None) -> list[str]
    # Sweep every unfinished run into an inconclusive marker.

main(argv=None) -> int    # list | close | status | sweep
```

## Stop reasons
```python
STOP_REASONS = ("run_length", "colony_death", "manual_close", "monitor_abort")
DEFINITIVE_STOP_REASONS = frozenset({"run_length", "colony_death"})
INCONCLUSIVE_STOP_REASONS = frozenset({"manual_close", "monitor_abort"})
```

## Data files
- Reads: `runtime/<run>/snapshots/day-*.json` (latest by day, via
  `_snapshot_day_key` preferring `status.daysPassed` over `summary.days_passed`
  over the filename), `runtime/<run>/snapshots/reflex-*.json`,
  `runtime/<run>/advice.jsonl`, `runtime/<run>/meta.json`, `runtime/run-*/`
- Writes: `runtime/<run>/end.json` (via `protocol.stamp`)

## Callers
- `monitor.main` — sweeps abandoned runs at startup, so a run the previous session
  never closed is quarantined before a new one starts
- `evaluate._load_end_marker` / `_is_inconclusive` — the evaluator reads the marker
  and quarantines inconclusive runs unless `--include-inconclusive` is passed

## Gotchas
- **`close_run` is inconclusive-only.** A definitive reason raises `ValueError`
  rather than writing a marker that would crowd the comparison set.
- **It never captures a live snapshot**: the game may be closed, or may hold a
  *different* colony than the one being closed.
- `close_run` raises `FileNotFoundError` for a run with no artifacts and
  `FileExistsError` when a marker already exists (unless `overwrite=True`).
- `validate_marker` runs before the write as a defensive gate: an invalid marker is
  refused rather than emitted for the evaluator to choke on.
- Biome comes from the run's `meta.json`, so an abandoned-run marker still carries
  the map the run actually played on and biome-scoped lessons still match.

## CLI
```bash
python -m smartrim.runmarker list                      # runs with no end.json
python -m smartrim.runmarker close <run-id> --reason manual_close [--note TEXT] [--force]
python -m smartrim.runmarker status <run-id>
python -m smartrim.runmarker sweep --reason monitor_abort [--note TEXT]
```

## Notes
- 343 lines
- Inconclusive markers are legitimate history, not valid comparison datapoints:
  the run happened and its artifacts are real, but it must not be scored against
  protocol-conformant runs
