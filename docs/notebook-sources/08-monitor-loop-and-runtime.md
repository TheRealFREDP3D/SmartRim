# SmartRim — The Monitor Loop and Runtime Surface

## One poll at a time

`monitor.poll_once(client, state)` is the whole runtime. It runs every
`POLL_INTERVAL` (default 30 seconds) and mutates a `PollResult` carried across
iterations. The order is deliberate:

1. **Conditions.** Read the SmartRim mod state/time methods; five consecutive failures raise a system
   alert and the poll returns early.
2. **Status and run end.** If `daysPassed` reaches `RUN_DAYS` (11 = day 1 plus
   10 full days), write the run-end marker and stop.
3. **Daily say.** At `SAY_DAILY_HOURS` (default 06:00 and 18:00), an in-game
   status + advice message, rendered through `_say_visible()` which briefly
   unpauses the game if it is paused.
4. **Day roll.** A new date writes a snapshot, closes open advice and reflex
   outcomes, and logs scheduled advice.
5. **Reflex checks.** `run_reflex_checks()` classifies alerts (downed, mood
   tiers, health, food, danger rating, idle colonist, game alerts with urgent
   keywords, medicine, sleeping during a threat, colony death) and writes
   `runtime/<run>/alerts/current.json`.
6. **Planner apply.** If a background reflect turn finished, merge it into the
   board, auto-resolve, expire, dispatch and say the plan.
7. **Urgent alerts.** Say them in-game, log advice, (optionally) auto-pause when
   reflex is disabled, write a reflex snapshot, and end the run on colony death.
8. **Reflex evaluation**, then the **planner submit** for the next refresh.
9. **Background work.** Everything LLM-backed — daily say, scheduled advice,
   urgent advice, reflect, capability proposals — goes through
   `submit_background()`.

## The background pool is a promise, not a detail

A single `ThreadPoolExecutor(max_workers=1)` holds all slow work. The guarantee
it buys: **no provider outage can delay the reflex or the snapshot.** The daily
say and the planner turn are serialized with each other, which is the accepted
cost.

Two properties are load-bearing:

- `submit_background()` swallows worker exceptions and logs them — a background
  task can never kill the monitor.
- It resolves to the worker's *return value*, which is how the loop collects a
  computed planner turn without the worker writing anything.

## The say channels

| Channel | When | Content |
|---|---|---|
| Daily say | 06:00 / 18:00 | Status + advice, rendered in-game |
| Urgent say | On a new urgent alert signature | `URGENT: ...` plus ranked advice |
| Plan say | Day-roll or top-task change | `Plan: 1. ...; 2. ...; 3. ...` |
| Thinking (`SAY_THOUGHTS=1`) | Every poll | Situation + ranked actions — superseded by the plan say when the board is on |

All of them go through `_say_visible()`, which checks the mod-reported pause state,
briefly unpauses to render, and restores the pause state.

## Observe-only mode

`OBSERVE_ONLY=1` (or `--observe-only`) arms the run as `run-NNN-obs` and
suppresses every intervention: no reflex, no planner dispatch, no logging of
advice as actions. Display still happens, because watching the sidecar think is
the point of the arm. The `arm` recorded on the run-end marker is `off` /
`reflex` / `on`.

## The run directory

```
runtime/<run_id>/
  snapshots/    day-<date>.json      full SmartRim mod state per day
  alerts/       current.json         live alert set
  advice.jsonl                      every advice record, with outcome updates
  actions.jsonl                     every reflex/planner action and refusal
  tasks.json                        the planner board
  quests.json, timelapse/, debriefs/, candidates/
  meta.json, end.json               allocation and the run's final marker
```

`end.json` records the run length, urgent count, auto-pauses, reflex snapshot
count and the arm — the fields the evaluation protocol diffs.

## Concurrency and locks

One monitor per machine, enforced by a PID lock (`runtime/control/monitor.pid`,
with stale-PID detection on both Windows and Unix). The registrar also records
reflex locks, a one-in-game-day reflex pause, and the last human action (which
defers reflexes for 60 seconds). `drain_background()` lets tests and shutdown
wait for in-flight LLM work.

## What the loop deliberately does not do

- It never calls the game directly — only through `ModClient` → registry.
- It never blocks on a provider.
- It never writes to `memory/` (lessons are written by the debrief/outcome
  paths, not the loop).
- It never guesses a run id: `RUN_ID` is allocated at startup and published in
  `runtime/control/active.json`, and everything else resolves it from there.
