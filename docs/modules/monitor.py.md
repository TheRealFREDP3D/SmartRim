# monitor.py — Colony Monitoring Loop (Heart of Sidecar)

**1396 lines — the main polling loop. Does too many things (god module).**

## Main Entry
```python
def main() -> None:
    # 1. Setup logging
    # 2. Parse --observe-only / OBSERVE_ONLY env
    # 3. Acquire PID lock (runtime/control/monitor.pid)
    # 4. Create ModClient for the SmartRim mod on localhost:8788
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
2. **Get conditions** → if the SmartRim mod is unreachable, increment errors, write alert after 5 failures
3. **Check run end** → if `daysPassed >= RUN_DAYS`, write run-end marker, pause (if not observe-only), stop
4. **Daily say** → at `SAY_DAILY_HOURS`, call `_say_daily_message()` (briefly unpauses to render)
5. **Day roll** → new day → write snapshot, close outcomes (advice + reflex), log scheduled advice
6. **Reflex checks** → `run_reflex_checks(client)` returns a list of alert dicts; `poll_once` then writes them to `runtime/<run>/alerts/current.json`
   6a. **Planner apply** (Phase 4, `TASK_BOARD=1`) → `_apply_planner()` merges a
   finished reflect turn into `runtime/<run>/tasks.json`, auto-resolves cleared
   gaps, expires stale tasks, closes finished tasks' outcomes, dispatches top
   actions through the same kill-switch/dry-run/pause gate as reflex, saves the
   board **after** dispatch, and says the plan on a top-task change or a day roll.
7. **Reflex actor** → `_REFLEX_ACTOR.evaluate(alerts, situation, game_state)`, gated on `adviser_acts(observe_only)`; runs **before** the urgent-alert branch below, and on any new alert signature rather than only "urgent" ones (each action has its own `alert_match` and preconditions)
8. **Alert signature dedup** → compare to `last_sig`, save new
9. **Urgent alerts** → if any:
   - Display via `_say_visible()` (unpauses briefly)
   - Log urgent advice (`_log_urgent()`)
   - Auto-pause game through SmartRim mod `time.speed` — only when reflex is disabled (`not REFLEX_ENABLED`)
   - Write reflex snapshot (`write_reflex_snapshot()`)
   - Check for colony death → write run-end marker

## Key Functions

| Function | Purpose |
|----------|---------|
| `run_reflex_checks(client)` | Health/mood/downed/alerts/resources checks → list of alert dicts (it never writes anything) |
| `normalize_snapshot(snapshot)` | Add computed `summary` dict (food_days, min_mood, etc.) |
| `write_snapshot(client, day_label, ...)` | Full SmartRim mod state snapshot to JSON |
| `write_reflex_snapshot(client, ...)` | Incident snapshot (capped at 40/run) |
| `_say_visible(client, text)` | Unpause → say → restore pause |
| `_say_daily_message(client, conditions, slot)` | Build + display daily status+advice |
| `_log_scheduled / _log_urgent` | Write to advice_log |
| `_advice_context(client, ...)` | Build situation + ranked actions + linked lessons |
| `_planner_inputs / _submit_planner / _apply_planner` | Phase 4 planner halves: gather in the loop, compute off it, apply on the next poll |
| `write_run_end(client, ...)` | Final snapshot + run marker |
| `_write_run_meta(client, run_id)` / `_run_meta_field(run_id, field)` | `meta.json`: the run's map (biome, name, size), written once at startup |
| `run_length_reached(days_passed)` | Check if RUN_DAYS reached |
| `adviser_acts(observe_only)` | Returns `not observe_only`: true when the adviser may act (pause, log, dispatch) |
| `configure_observe_only(argv)` | Parse CLI --observe-only / --advise |

## Run metadata
At startup the monitor writes `runtime/<run>/meta.json` — the map it is playing
on (biome, name, size), read from the SmartRim mod map/state data. `normalize_snapshot` already
falls back to it, so `summary.biome` is populated in **every** snapshot of a run,
and `write_run_end` copies it into the end marker. Before this,
`summary.biome` was hardcoded `None`: biome-scoped lessons could never match and
the debrief bundle reported `biome: unknown` for a run whose map was one call
away. A failed map/state read degrades lesson scoping; it never blocks the run.

## Locking
- Launchers use `runtime/control/monitor.startup.lock` as a short-lived directory.
- The running monitor uses the separate OS-backed `runtime/control/monitor.lock`.
- `runtime/control/monitor.pid` records status/diagnostics; stale PID detection is
  Windows-safe (`ctypes`) and uses `os.kill(pid, 0)` on Unix.

## Alert Categories (from `run_reflex_checks`)
- `downed`, `mood_extreme`, `mood_major`, `mood_minor`, `health`
- `danger_rating`, `idle_colonist`, `medical_treatment_needed`, `food_low`
- `game_alert` (with urgent keyword check), `medicine_low`, `sleeping_during_threat`, `colony_death`

## Notes
- **Too large** — split into: `monitor_loop.py`, `snapshotter.py`, `alert_analyzer.py`, `daily_say.py`, `reflex_coordinator.py`
- `SAY_DAILY_USE_LLM` is imported at module scope (`from smartrim.config import ... SAY_DAILY_USE_LLM ...`), not reached for with a `globals().get()` fallback
- The food metric counts **ready-to-eat meals only** (`_ready_to_eat_food`): meal,
  pemmican, kibble, packaged-survival and nutrient-paste items. Raw ingredients
  (rice, corn, potatoes, berries, meat) are measured in harvest units, not meals, and
  must not be mixed into the count — `normalize_snapshot` and `run_reflex_checks`
  now share that rule, so a colony with 100 rice and 0 cooked meals no longer reads
  as "plenty" to one half of the monitor and starvation to the other.
- Dual alert processing: here + `situation.build_threats()`