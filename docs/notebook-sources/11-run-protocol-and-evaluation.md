# SmartRim — Run Protocol and Evaluation

## The unit of evaluation

A run is **11 in-game days**: day 1, then 10 full days (`RUN_DAYS=11`, because
the monitor's normalized `daysPassed` counts 0 on day 1). A fixed length is what makes runs
comparable; a colony that "keeps going" cannot be compared with one that
collapsed on day 4 unless both were measured on the same yardstick.

## Arms

The monitor allocates its run id at startup and publishes it:

| Arm | When | Id | Behaviour |
|---|---|---|---|
| `adv` | Normal start | `run-NNN-adv` | Full sidecar: advice, reflex (if enabled), planner |
| `obs` | `--observe-only` | `run-NNN-obs` | Observation and display only; no intervention of any kind |
| `off` | Observe-only marker | — | The arm recorded on `end.json` |
| `reflex` | `REFLEX_KILL=0` | — | The arm recorded on `end.json` |
| `on` | Adviser acts | — | The arm recorded on `end.json` |

`RUN_ID` is never hardcoded and never the `current-run` sentinel; every process
resolves the active run from `runtime/control/active.json`.

## What a run leaves behind

```
runtime/run-015-adv/
  snapshots/day-<date>.json   one per in-game day: full SmartRim mod state + summary
  alerts/current.json         the live alert set
  advice.jsonl                every advice record, outcome-updated later
  actions.jsonl               every action, refusal and intent
  tasks.json                  the planner board at its last state
  quests.json                 questing state
  timelapse/                 captured frames for the animated GIF
  debriefs/                   LLM debriefs and the bundle they came from
  candidates/                 candidate lessons extracted from debriefs
  meta.json / end.json        allocation record and the final marker
```

`end.json` carries the fields the protocol diffs between arms:

```json
{
  "run_id": "run-015-adv", "arm": "reflex", "observe_only": false,
  "days_passed": 11, "stop_reason": "run_length",
  "urgent_alerts": 7, "auto_pauses": 0, "reflex_snapshots": 3,
  "colony_alive": true, "colonist_count": 3
}
```

A run left without `end.json` (game closed, monitor stopped) is closed as
*abandoned* on the next monitor start, never counted as valid comparison data.

## The fixed procedure

1. Start RimWorld with the SmartRim mod running on `localhost:8788`.
2. Allocate a world and pick the storyteller/difficulty the protocol specifies.
3. Launch the monitor (`smartrim monitor start` / `smartrim monitor start`) and record
   the resolved flags it logs at startup.
4. Let it run to day 11 (or colony death). Do not intervene: human actions are
   recorded and defer reflexes by design.
5. Let the debrief run (`python -m smartrim.pipeline <run-id>`), which regenerates
   the prose debrief, builds the v3 bundle, runs the LLM analysis and emits
   candidate lessons. `python -m smartrim.debrief add-lessons <run-id>` is a
   separate, optional step that **archives** the run's runtime directory — it does
   not build a debrief and it does not merge lessons.
6. Diff the arms: deaths, food days, wealth, mood breaks, advice accuracy
   (`times_helped` vs `times_failed`), and reflex outcomes.

## Outcome tracking

`outcomes.close_outcomes(summary, run_id)` runs on the day roll and decides each
open advice record as *helped*, *failed* or *undecidable*, feeding the lesson
counters that retrieval uses. Reflex actions have the same treatment through
`close_action_outcomes`. Records that can no longer be judged are expired so the
next bundle is not polluted — and the planner's task expiry reuses those exact
thresholds, which is why the two never disagree about what "stale" means.

## v0.5.0 addition: human fact-check evidence

The v0.5.0 milestone adds in-game human attribution: yellow candidates -> red active tasks -> verify pending -> Yes/No/Not sure/Later. These ratings become first-class evidence in the debrief bundle. They improve attribution quality but do not directly mutate lesson confidence during play; lesson synthesis happens at debrief and promotion remains human-gated.

## Reproducibility

Everything needed to explain a run is in its directory: the snapshots that
justified each advice, the policy that gated each action, the lessons that were
retrieved, and the LLM's raw debrief. Deleting `runtime/` is always safe and
always tested; `memory/lessons.jsonl` is the only durable artifact, and it is
reviewed by git. The raw evidence stays in `runtime/<run>/` and disappears with
the run; only the distilled lesson survives.
