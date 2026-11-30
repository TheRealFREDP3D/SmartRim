# evaluate.py — Phase 2 Evaluation Harness

Summarize and compare runs for evaluation protocol.

## Commands
```bash
python -m smartrim.evaluate summarize          # every completed run under runtime/
python -m smartrim.evaluate compare --runs run-001 run-002 run-003
python -m smartrim.evaluate lessons [--dupes]  # per-lesson effectiveness report
```
`summarize` takes no run id: it scans `--runs-dir` (default `runtime/`) for run
directories that carry an `end.json`. Optional flags on both run subcommands:
`--advice`, `--snapshots-dir`, `--write`, `--include-inconclusive`,
`--include-any-protocol`.

## Functions

| Function | Purpose |
|----------|---------|
| `summarize_run(run_id, runs_dir, advice_file, snapshots_root=None)` | Single run summary |
| `arm_summary(rows)` | Descriptive medians/ranges per arm (on/off/reflex) |
| `format_table(rows)` | Render comparison table |
| `render_report(rows)` | Full evaluation report |
| `cmd_summarize(args)` / `cmd_compare(args)` / `cmd_lessons(args)` | CLI subcommands |

## Summary Metrics
- Days survived
- Colonists alive at day 10 (`daysPassed == 10`, or a `10th`/`10 ` date label)
- Lowest mood, downed events, break events
- First low-food day, first medicine-shortage day
- Urgent alerts, auto-pauses
- Advice helped / failed / ignored (open, dismissed, expired)
- Stop reason (run_length / colony_death), conclusive flag
- Arm (on/off/reflex), protocol conformance

## Data Sources
- `runtime/{run_id}/end.json` — run marker (`<run_id>.end.json` is the legacy fallback)
- `runtime/<run>/snapshots/day-*.json` — daily snapshots
- `runtime/<run>/advice.jsonl` — advice log (filtered by run_id)

## Notes
- 626 lines
- Used by `RUN-PROTOCOL.md` evaluation
- Outputs markdown tables for comparison
- Descriptive only: medians and ranges, no significance test