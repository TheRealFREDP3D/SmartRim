# monitor.py — Colony Monitoring Loop (Heart of Sidecar)

**860 lines — the main polling loop. Does too many things (god module).**

## Main Entry
```python
def main() -> None:
    # 1. Setup logging
    # 2. Parse --observe-only / OBSERVE_ONLY env
    # 3. Acquire PID lock (runtime/control/monitor.pid)
    # 4. Create McpClient
    # 5. Loop: poll_once() every POLL_INTERVAL seconds
```

## State: `PollResult` (dataclass)
Mutated and returned each poll iteration:
```python
last_day: str | None
snapshotted_day: str | None
last_say_day: str | None
last_say_hour: int | None
consecutive_errors: int
poll_count: int
urgent_alerts: int
auto_pauses: int
reflex_snapshots: int
run_ended: bool
last_sig: Any | None  # alert signature for dedup
planner_future: Any | None      # in-flight reflect turn (Phase 4)
planner_inputs: Any | None      # the gaps/board/vocabulary that turn was built from
last_plan_top: str | None       # top task id already said in-game
last_plan_say_day: str | None
```

## `poll_once(client, state) → PollResult`

### Flow
1. **Ensure dirs** → `ensure_dirs()`
2. **Get conditions** → if MCP unreachable, increment errors, write alert after 5 failures
3. **Check run end** → if `daysPassed >= RUN_DAYS`, write run-end marker, pause (if not observe-only), stop
4. **Daily say** → at `SAY_DAILY_HOURS`, call `_say_daily_message()` (briefly unpauses to render)
5. **Day roll** → new day → write snapshot, close outcomes (advice + reflex), log scheduled advice
6. **Reflex checks** → `run_reflex_checks(client)` → writes `runtime/<run>/alerts/current.json`
   6a. **Planner apply** (Phase 4, `TASK_BOARD=1`) → `_apply_planner()` merges a
   finished reflect turn into `runtime/<run>/tasks.json`, auto-resolves cleared
   gaps, expires stale tasks, dispatches top actions through the same
   kill-switch/dry-run gate as reflex, and says the plan on a top-task change.
7. **Alert signature dedup** → compare to `last_sig`, save new
8. **Urgent alerts** → if any:
   - Display via `_say_visible()` (unpauses briefly)
   - Log urgent advice (`_log_urgent()`)
   - Auto-pause game (`set_speed pause`)
   - Write reflex snapshot (`write_reflex_snapshot()`)
   - Invoke reflex actor (`_REFLEX_ACTOR.evaluate()`)
   - Check for colony death → write run-end marker

## Key Functions

| Function | Purpose |
|----------|---------|
| `run_reflex_checks(client)` | Health/mood/downed/alerts/resources checks → list of alert dicts |
| `normalize_snapshot(snapshot)` | Add computed `summary` dict (food_days, min_mood, etc.) |
| `write_snapshot(client, day_label, ...)` | Full MCP snapshot to JSON |
| `write_reflex_snapshot(client, ...)` | Incident snapshot (capped at 40/run) |
| `_say_visible(client, text)` | Unpause → say → restore pause |
| `_say_daily_message(client, conditions, slot)` | Build + display daily status+advice |
| `_log_scheduled / _log_urgent` | Write to advice_log |
| `_advice_context(client, ...)` | Build situation + ranked actions + linked lessons |
| `_planner_inputs / _submit_planner / _apply_planner` | Phase 4 planner halves: gather in the loop, compute off it, apply on the next poll |
| `write_run_end(client, ...)` | Final snapshot + run marker |
| `_write_run_meta(client, run_id)` / `_run_meta_field(run_id, field)` | `meta.json`: the run's map (biome, name, size), written once at startup |
| `run_length_reached(days_passed)` | Check if RUN_DAYS reached |
| `adviser_acts(observe_only)` | True if adviser mode (not observe-only) |
| `configure_observe_only(argv)` | Parse CLI --observe-only / --advise |

## Run metadata
At startup the monitor writes `runtime/<run>/meta.json` — the map it is playing
on (biome, name, size), read from one `get_map` call. `normalize_snapshot` already
falls back to it, so `summary.biome` is populated in **every** snapshot of a run,
and `write_run_end` copies it into the end marker. Before this,
`summary.biome` was hardcoded `None`: biome-scoped lessons could never match and
the debrief bundle reported `biome: unknown` for a run whose map was one call
away. A failed `get_map` degrades lesson scoping; it never blocks the run.

## Locking
- PID file: `runtime/control/monitor.pid`
- Stale PID detection (Windows via `ctypes`, Unix via `os.kill(pid, 0)`)

## Alert Categories (from `run_reflex_checks`)
- `downed`, `mood_extreme`, `mood_major`, `mood_minor`, `health`
- `danger_rating`, `idle_colonist`, `medical_treatment_needed`, `food_low`
- `game_alert` (with urgent keyword check), `medicine_low`, `sleeping_during_threat`, `colony_death`

## Notes
- **Too large** — split into: `monitor_loop.py`, `snapshotter.py`, `alert_analyzer.py`, `daily_say.py`, `reflex_coordinator.py`
- `SAY_DAILY_USE_LLM` accessed via `globals().get()` hack (not imported)
- Dual alert processing: here + `situation.build_threats()`