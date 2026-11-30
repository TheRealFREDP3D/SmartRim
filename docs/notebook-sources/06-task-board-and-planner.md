# SmartRim — The Task Board and Planner

## From one-shot advice to a plan

The adviser answered "what should I do right now". The planner answers "what are
we working on, in what order, and what got finished" — which requires state that
survives a restart. That state is the **task board** at
`runtime/<run>/tasks.json`.

## A task

```python
Task(id, title, category, tier, status, evidence, action, rationale,
     lesson_ids, day, created_at, updated_at, days_passed, retry_count,
     executed=False, outcome_logged=False, blueprint_ref="")
```

`id` is the dedupe key: a short hash of the normalized category plus the
normalized **evidence** (`gap:no_beds`, `food_days<2 (now 1.4)`). `action` is a
registry tool name or a recipe id — the same vocabulary the reflex layer and the
dispatch gate use. There is no parallel action list to keep in sync.
`executed` and `outcome_logged` carry the judging state and both default
conservatively, so a board written before they existed cannot claim a win;
`blueprint_ref` is the layout a plan follows when it builds on one.

## The merge rules (specified, not implied)

| Rule | Behaviour |
|---|---|
| Dedupe | Same key + open → update title/tier/rationale/lessons/action **in place**, keeping `retry_count` |
| Never reopen | A resolved task is not reopened by a fresh proposal |
| Cap | New tasks admitted highest-tier first, up to `MAX_OPEN_TASKS` (24) |
| Unknown action | The action is dropped, **the task survives** — a hallucinated tool can never reach dispatch |
| Auto-resolve | An `infrastructure` task whose key is absent from the current gaps becomes `resolved` (beds exist → the no-beds task closes) |
| Retry cap | `RETRY_CAP` (3) attempts closes the task as `expired` |
| Expiry | Same thresholds as stale advice: in-game days preferred (3), then wall-clock (7) |
| Rank | tier → age → id, fully deterministic |

Auto-resolution is the rule that keeps the board honest: the sidecar cannot
claim credit for work the game already did, because the task closes only when
its *evidence* disappears.

## The planner turn

```python
reflect(summary, alerts, lessons, board, gaps, action_vocabulary, generate=None)
       -> {"tasks": [...], "plan": str, "source": "llm"|"fallback", "errors": [...]}
```

**Pure compute.** No board writes, no dispatch. That split is what allows the LLM
turn to run off the poll loop while the loop stays the single writer to
`tasks.json`:

1. In the loop, `_planner_inputs()` gathers the cheap inputs (summary, alerts,
   lessons, vocabulary, gaps, board).
2. `submit_background(reflect, ...)` queues the LLM call on the single-worker
   pool. `poll_once()` does not wait for it.
3. On the next poll, `_apply_planner()` sees the future is done, applies the
   result, and says the plan.

A slow provider delays the next *refresh*, never the reflex.

## Validation and degradation

`validate_plan()` gates the model's reply: object shape, a `tasks` list,
non-empty titles, known actions, category/tier repair, `lesson_ids` type. An
unknown action in a proposal drops the action (the task survives). If nothing in
the payload is usable, the turn degrades to `deterministic_candidates()`: gap
tasks first (sharing `situation.infra_gaps` with the reflex layer), then live
alerts. The ranked-advice half of the fallback is **not** wired — `reflect()`
passes an empty lesson list to the ranker — so a fallback plan knows about the
map and the alerts, not about what the lessons used to say.

The prompt carries only what fits the context: the colony summary, alerts, gaps,
open tasks, recently-resolved tasks, lessons, and the action ids — never the
whole catalog.

## Dispatch: the same gate as reflex

`dispatch_plan()` walks the ranked board and, for each task with a known action:

| Gate | Record |
|---|---|
| policy `forbid` | `skipped_reason: policy_forbidden` |
| reflex pause (operator) | the planner writes to the game through the same reflex machinery, so it obeys the same one-in-game-day pause |
| human-action window | `human_window` |
| kill switch (`REFLEX_KILL=1`) | `kill_switch` |
| dry-run (`REFLEX_DRY_RUN=1`) or policy `dry-run` | dry-run intent, nothing sent |
| otherwise | live dispatch; `executed` only when the transport did not error and did not return a dry-run intent |

Registry tools go through `registry.dispatch(..., actor="planner")`; recipe ids
go through `recipes.run_recipe_id(...)`, whose own policy decides dry or live.
Every row — dispatched, deferred or refused — is appended to the run's
`actions.jsonl` with `actor= "planner"` and the `task_id`, and every *live*
attempt counts toward the task's retry cap. A failed dispatch records the real
reason on the audit row. `DISPATCH_BUDGET` (8) caps a turn.

## The board is saved after dispatch

`_apply_planner()` writes `tasks.json` **after** `dispatch_plan()`, never before:
`dispatch_plan` mutates the board it is handed (`task.executed`, `retry_count`,
`status`), and a mutation that never reaches the file would leave the next poll
reloading the pre-dispatch board — crediting nobody and resetting the retry cap
every turn.

## The say channel

The plan is said in-game at most once per day-roll **or** per change of top
task, never per poll — `monitor._apply_planner` compares `state.last_plan_say_day`
against the current day label and `state.last_plan_top` against the current top
task id, and only says when either differs:

```
Plan: 1. Food supply under 2 days; 2. No beds on map — build beds for colonists;
3. No walls on map — build a choke line
```

When the board is enabled it **replaces** `SAY_THOUGHTS` rather than adding a
second channel — one plan is more useful than a plan plus a thinking stream.

## v0.5.0 direction: unified planner + player task stream

The v0.5.0 learning/memory milestone treats planner tasks and player-accepted counselor tasks as one unified model with different sources/states. Key implication: `tasks.push`/planner refresh must **not** overwrite player-accepted active tasks. Player triage (yellow candidate -> red active -> verify pending -> rated) becomes first-class evidence for debrief learning.

## Configuration

| Env | Default | Meaning |
|---|---|---|
| `TASK_BOARD` | `0` | Master switch (opt-in, like `REFLEX_KILL`) |
| `PLANNER_EVERY_POLLS` | `6` | Reflect-turn cadence |
| `TASK_MAX_OPEN` | `24` | Open-task ceiling |
| `TASK_MAX_PROPOSALS` | `6` | Proposals per turn |
| `TASK_RETRY_CAP` | `3` | Attempts before a task expires |
| `PLANNER_DISPATCH_BUDGET` | `8` | Dispatches per turn |
| `LLM_MODEL_REFLEXION` | `qwen3-rimworld` | Model for the `reflexion` task |

With no LLM configured, the board still works: the deterministic ranker keeps
the gap tasks fresh, auto-resolution closes them, and the plan stays truthful.
