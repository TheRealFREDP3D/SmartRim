# tasks.py — Planner Task Board

**A durable work queue with real merge semantics, and the planner turn that
fills it.**

Phase 4 gives the sidecar a plan instead of a stream of one-shot suggestions.
The board is where that plan lives between polls; `tasks.py` owns it, and the
monitor's `poll_once` is its only writer.

## Files
- Board: `runtime/<run>/tasks.json` (`board_file()`), written atomically,
  disposable like everything else under `runtime/`.
- `board_file()` refuses the unallocated-run sentinel, so no board is ever
  written to a directory named `current-run`.

## The task
```python
Task(id, title, category, tier, status, evidence, action, rationale,
     lesson_ids, day, created_at, updated_at, days_passed, retry_count,
     executed=False, outcome_logged=False, blueprint_ref="")
```
`id` is the **dedupe key**: `evidence_key(category, evidence)` — a short hash of
the normalized category plus the normalized evidence, so the same gap proposed
twice is one task and the id survives restarts. `executed` and `outcome_logged`
carry the judging state; both default conservatively, so a board written before
they existed cannot claim a win.

`action` is a **registry tool name or a recipe id** (see
`action_vocabulary()`); there is no parallel action vocabulary. `evidence` is
the human-readable fact behind the task (`gap:no_beds`,
`food_days<2 (now 1.4)`), and it is what auto-resolution compares.

## Board semantics (the part v1 got wrong by implication)
| Rule | Function | Behaviour |
|---|---|---|
| Dedupe | `merge_board` | Same key + open → update title/tier/rationale/lessons/action in place, keep `retry_count` |
| Never reopen | `merge_board` | A resolved task is not reopened by a fresh proposal |
| Cap | `merge_board` | New tasks admitted highest-tier first, up to `MAX_OPEN_TASKS` |
| Unknown action | `merge_board` | The action is dropped, the **task survives** — a hallucinated tool can never reach dispatch |
| Auto-resolve | `close_cleared` | An `infrastructure` task whose key is absent from the current gaps becomes `resolved` (beds exist → the no-beds task closes) |
| Retry cap | `mark_attempted` | `RETRY_CAP` attempts closes the task as `expired` |
| Expiry | `expire_stale` | Same thresholds as `advice_log.expire_stale` (in-game days preferred, then wall-clock) |
| Rank | `rank`/`top_task` | tier → age → id, deterministic |

## The planner turn
```python
reflect(summary, alerts, lessons, board, gaps, action_vocabulary, generate=None)
       -> {"tasks": [...], "plan": str, "source": "llm"|"fallback", "errors": [...]}
```
Pure compute: no board writes, no dispatch.

- `generate=None` uses the configured LLM (`MODEL_REGISTRY["reflexion"]`);
  pass a callable or `False` to force a path (tests do exactly that).
- `build_prompt()` sends only what fits: colony summary, alerts, gaps, open
  tasks, recently resolved tasks, lessons, and the action ids.
- `validate_plan()` gates the reply: object shape, `tasks` list, non-empty
  titles, known actions, category/tier repair, `lesson_ids` type.
- Any LLM problem — none configured, outage, no JSON, schema violation with
  nothing usable — degrades to `deterministic_candidates()`: gap tasks first
  (they share `situation.infra_gaps` with the reflex layer), then live alerts.
  The ranked-advice half of the fallback is **not** wired
  (`reflect()` passes an empty lesson list to the ranker), so the fallback knows
  about the map and the alerts, not about what the lessons used to say. The caller
  never branches on "did the model work".

## Applying, dispatching, and learning (monitor's half)
```python
apply_plan(board, result, day=, days_passed=, known_actions=, gaps=) -> (board, stats)
dispatch_plan(board, client=, registry=, budget=, audit_path=) -> list[dict]
close_board_outcomes(board, run_id=, day=) -> list[dict]     # the board's back half
```
`apply_plan` runs auto-resolution **before** merging, so a task the current turn
just fixed is not re-proposed by that turn.

The board is saved **after** `dispatch_plan`, never before: `dispatch_plan`
mutates the board it is handed (`task.executed`, `retry_count`, `status`), and a
mutation that never reaches the file would leave the next poll reloading the
pre-dispatch board — crediting nobody and resetting the retry cap every turn.
`dispatch_plan` also obeys the reflex pause (`_reflex_paused`), not just the
kill-switch/dry-run pair, and a recipe's own `policy` decides dry or live. A
dispatch that fails records the real reason on the audit row.

## The board teaches lessons

`close_board_outcomes()` runs at the same call site that saves the board, so the
loop stays one writer per artifact. Each finished task is judged **once**:

| Situation | Verdict | Lesson effect |
|---|---|---|
| resolved **and** the sidecar executed its action | `helped` | `times_helped` +1, confidence +0.1 |
| resolved but nothing ran (the human or the game fixed it) | `expired` | none — not evidence |
| expired after `RETRY_CAP` with no executed action | `expired` | none — refusal/dry-run exhaustion is not evidence |
| expired after `RETRY_CAP` and an action executed | `failed` | `times_failed` +1, confidence −0.15, `needs_review` after 3 |
| expired by age | `expired` | none |

The verdict is written to `advice.jsonl` as a `trigger: "planner"` record, so the
debrief bundle keeps the lineage, and the counters move through
`outcomes.apply_verdict()` — the same helper the existing day-roll
`close_outcomes()` uses, so a lesson's confidence means the same thing whichever
layer earned it. `Task.executed` and `Task.outcome_logged` carry the state; both
default conservatively, so a board written before they existed cannot claim a win.

`dispatch_plan()` walks `rank(board)` and for each task with a known action:
| Gate | Record |
|---|---|
| policy `forbid` | `skipped_reason: policy_forbidden` |
| human-action window | `human_window` |
| kill switch (`REFLEX_KILL=1`) | `kill_switch` |
| dry-run (`REFLEX_DRY_RUN=1`) or policy `dry-run` | dry-run intent, nothing sent |
| otherwise | live dispatch; `executed` only when the transport did not error and did not return a dry-run intent |

Tools go through `registry.dispatch(..., actor="planner")`; recipe ids go
through `recipes.run_recipe_id(...)`, whose own `policy` decides dry or live.
Every row — dispatched, deferred, or refused — is appended to the run's
`actions.jsonl` with `actor= "planner"` and `task_id`, and every live attempt
counts toward the task's retry cap. `DISPATCH_BUDGET` caps a turn.

## Config
| Env | Default | Meaning |
|---|---|---|
| `TASK_BOARD` | `0` | Master switch (opt-in, like `REFLEX_KILL`) |
| `PLANNER_EVERY_POLLS` | `6` | Cadence of reflect turns |
| `TASK_MAX_OPEN` | `24` | Open-task ceiling |
| `TASK_MAX_PROPOSALS` | `6` | Proposals per turn |
| `TASK_RETRY_CAP` | `3` | Attempts before a task expires |
| `PLANNER_DISPATCH_BUDGET` | `8` | Dispatches per turn |
| `LLM_MODEL_REFLEXION` | `qwen3-rimworld` | Model for the `reflexion` task |

With `TASK_BOARD` on, the in-game plan say replaces the raw `SAY_THOUGHTS`
line — one say channel, not two, and it fires on a day-roll **or** a change of top
task (`monitor._apply_planner` compares `state.last_plan_say_day` and
`state.last_plan_top`) rather than every poll.

## Tests
`tests/test_tasks.py` covers the merge rules, auto-resolution, retry
cap, expiry, ranking, proposal validation, reflect's LLM/fallback paths, and
every dispatch gate (including the reflex-pause gate). `tests/test_task_outcomes.py` (18 tests) covers the back
half: verdict rules, the honesty rule (a gap nobody acted on teaches nothing),
idempotency, and that `close_outcomes` cannot re-judge a decided record.
`tests/test_monitor_planner.py` covers the wiring: reflect runs off the loop, the
loop applies and writes, a finished task reaches the advice log and the lesson
once, the plan say is throttled, a failed apply never kills the loop, and
observe-only never dispatches.
