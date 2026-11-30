# SmartRim — The Monitor Loop and Runtime Surface

## One poll at a time

`monitor.poll_once(client, state)` is the core runtime. It runs every `POLL_INTERVAL` (default 30s) and mutates a `PollResult` carried across iterations. The order is deliberate:

1. **Conditions.** Read SmartRim mod state/time methods; repeated failures raise a system alert and the poll returns early.
2. **Status and run end.** If `daysPassed` reaches `RUN_DAYS`, write end marker and stop.
3. **Daily say.** At `SAY_DAILY_HOURS` (default 06:00, 18:00), compose in-game status+advice message.
4. **Day roll.** New date writes snapshot, closes outcomes, logs scheduled advice.
5. **Reflex checks.** Classify alerts and write `runtime/<run>/alerts/current.json`.
6. **Planner apply.** If a background reflect turn finished, merge/apply/auto-resolve/expire/dispatch and say plan.
7. **Urgent alerts.** Say in-game, log advice, optional auto-pause, write reflex snapshot, end run on colony death.
8. **Reflex evaluation**, then **planner submit** for next refresh.
9. **Background work.** LLM-backed work goes through `submit_background()`.

## Mod UI push (current baseline)

The monitor now does best-effort pushes to the mod UI:

- **Advice history**: `_say_visible()` sends in-game message and also pushes to `counselor.advice.push` so the independent Advice Window gets a continuous feed.
- **Planner task board**: after planner board save, monitor pushes tasks via `tasks.push` so the mod Tasks tab updates.

These pushes are best-effort and must not break the poll loop.

## The background pool is a promise

A single `ThreadPoolExecutor(max_workers=1)` holds slow work. Guarantee: **no provider outage can delay the reflex or snapshot**.

- Worker exceptions are swallowed/logged.
- `submit_background()` resolves to worker return value so the loop can apply computed results safely.
- `drain_background()` supports tests/shutdown.

## The say channels

| Channel | When | Content |
|---|---|---|
| Daily say | configured hours | Status + advice |
| Urgent say | new urgent alert signature | `URGENT: ...` + ranked advice |
| Plan say | day-roll or top-task change | `Plan: 1. ...; 2. ...` |
| Thinking (`SAY_THOUGHTS=1`) | every poll | situation/actions; superseded by plan say when board is on |

All go through `_say_visible()`, which respects observe-only mode and uses the game's visible message path.

## Observe-only mode

`OBSERVE_ONLY=1` (or `--observe-only`) arms `run-NNN-obs` and suppresses interventions: no reflex, no planner dispatch, no action logging as interventions. Display still happens.

## Run directory

```
runtime/<run_id>/
  snapshots/    day-<date>.json
  alerts/       current.json
  advice.jsonl
  actions.jsonl
  tasks.json
  quests.json, timelapse/, debriefs/, candidates/
  meta.json, end.json
```

## Concurrency and locks

One monitor per machine enforced by PID lock. Reflex lock, reflex pause, and last-human-action defer are tracked. `active.json` publishes the active run.

## v0.5.0 planned additions

- **Snapshot-diff detector**: emit early-warning candidates before hard alerts.
- **Advice lifecycle events**: candidate/active/verify/rated with stable `advice_id`.
- **Resolution detection**: detect likely improvement and trigger player fact-check prompt.
- **Player-safe task projection**: planner pushes must not overwrite player-accepted tasks.

## What the loop deliberately does not do

- Never calls the game directly outside the mod client/registry boundaries.
- Never blocks reflex/snapshot on LLM providers.
- Never writes durable lessons during play; play captures evidence, debrief synthesizes lessons.
- Never guesses run IDs: monitor allocates and publishes `active.json`.