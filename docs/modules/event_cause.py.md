# event_cause.py — Event Cause Tagging

Auto-tag urgent advice with a best-effort cause slug derived from the game's own
alerts. The debrief bundle can show *what happened* (alerts, moods, stockpiles) but
not *why* (fire vs. raider arson vs. construction accident); instead of asking a
human to tag every incident by hand — which never happened — this derives a stable,
greppable slug from the alerts the monitor itself saw at the moment the advice was
logged. The slug is deliberately coarse: a floor, not a ceiling.

## Key functions
```python
derive_event_cause(alerts=None, *, text=None, categories=None) -> str | None
    # Either the monitor's alert dicts, or a pre-joined situation text plus the
    # comma-joined category list stored on the record as `reflex_name`.
    # Returns None when there is nothing derivable (empty input).

backfill(run_id=None, *, all_runs=False, dry_run=False) -> int
    # Fill `event_cause` on records that lack it; returns the number tagged.

_backfill_file(path, *, dry_run=False) -> tuple[int, int]   # (changed, total)
```

## Cause slugs
`colony_death`, `fire_during_raid`, `fire_unknown`, `hostile_raid`,
`predator_attack`, `mood_break_risk`, `colonist_downed`, `food_exhaustion`,
`medicine_shortage`, `medical_emergency`, `threat_response_failure`,
`high_danger`, `idle_colonists`, `unclassified`.

Slugs come from alert text keywords (`raid/attack/enem/hostile`, `fire/burn`,
`predator/beast`) and from the record's `category` list, with `colony_death` and
`fire_during_raid` taking precedence.

## Data files
- Reads: `runtime/<run>/advice.jsonl` (via `config.advice_file`)
- Writes: the same file, through `advice_log.save_atomic_at(path, records)` — the
  single owner of the atomic write
- Backfill over every run globs `runtime/run-*/advice.jsonl`

## Callers
- `advice_log.log_advice()` — automatic tagging at log time
- `backfill` — the `python -m smartrim.event_cause backfill` CLI

## Gotchas
- **Auto-tags are never overwritten.** `_backfill_file()` skips any record that
  already has an `event_cause`, and `set_event_cause`/`set_cause_matching` set
  `event_cause_source: "human"`, which re-tagging leaves alone.
- Only `trigger == "reflex"` or `severity` in `("urgent", "critical")` records are
  backfilled: a scheduled advice line about mood is not an incident.
- `--dry-run` reports the count without writing.

## CLI
```bash
python -m smartrim.event_cause backfill                     # active run
python -m smartrim.event_cause backfill --run run-005
python -m smartrim.event_cause backfill --all [--dry-run]
```

## Notes
- 174 lines
- Idempotent: re-running backfill changes nothing that was already tagged
