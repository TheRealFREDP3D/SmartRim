# debrief.py — Debrief Generation

Generate markdown debrief from snapshots and advice logs.

## Function
```python
generate_debrief(snapshots_dir, debriefs_dir, run_name=None) -> str | None
    # Writes <debriefs_dir>/<run_name>.md and a candidate-lessons template;
    # returns the debrief path, or None when no valid snapshots were found.

archive_runtime_artifacts(run_name) -> str | None
    # Move one run's runtime directory to runtime/archive/<run>-<stamp>/.
```

## Process
1. Load all daily snapshots for run (`day-*.json`, sorted by `_day_key` — year, month, day)
2. Read advice records for the run (`advice_log.read_advice(run_id=run_name)`)
3. Build timeline with day-by-day summary: date, season/weather, colonists + HP/mood,
   alerts, danger ratings, resources, research
4. Append an `## Advice log` section listing every record's id/trigger/severity/status
5. Write markdown to `<run>/debriefs/<run>.md`, plus a candidate-lessons template to
   `<run>/candidates/<run>.md`

## Output Sections
- Run metadata (title, generated timestamp, snapshot count)
- Colony timeline (per day)
- Advice log
- Analysis request (the four questions handed to the LLM)

## CLI
```bash
python -m smartrim.debrief run-005          # debrief + v3 bundle for one run
python -m smartrim.debrief                  # active run
python -m smartrim.debrief add-lessons run-005   # archive the run's runtime directory
```
Argument parsing is positional (`sys.argv`), not argparse: `--run` is not an option.
`add-lessons` only archives; the debrief+bundle step is `python -m smartrim.pipeline <run-id>`.

## Notes
- 227 lines
- Template-based, no LLM
- The v3 bundle is built here by `debrief_bundle.build_bundle(snapshots_dir,
  debriefs_dir, run_id, advice_records)` after the markdown is written
