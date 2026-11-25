# outcomes.py — Outcome Tracking & Lesson Confidence Updates

Closes open advice records at each daily snapshot and updates lesson confidence.
Also the single place those confidence counters move — including verdicts judged
elsewhere (see `tasks.close_board_outcomes`).

## Functions
```python
close_outcomes(snapshot_summary, run_id=None) -> bool     # did anything change
apply_verdict(linked_lessons, verdict, run_id=None) -> bool
_apply_verdict_counters(record, verdict, run_id=None)     # the one place counters move
```

## Logic (`close_outcomes`, idempotent)
1. Load every advice record (via `advice_log`, the single owner of that file).
2. For each record still `open`/`applied`, call `_close_advice()` — a heuristic
   on the *risk wording* in the situation: food days, medicine + injuries, min
   mood, and "does any live alert still mention this risk".
3. Write the verdict (`helped` / `failed` / `expired`) and its note.
4. For `helped`/`failed` only, move the linked lessons' counters.
5. Then — and only then — age out records that could not be decided, reusing
   `advice_log.expiry_thresholds` / `expiry_matches` so "stale" means the same
   thing here, for advice, and for planner tasks.

## Verdict → lesson effect
| Verdict | Counters | Confidence | Notes |
|---|---|---|---|
| `helped` | `times_helped` +1, `times_applied` +1 | `+0.1`, clamped to 1.0 | `source_runs` gains the run |
| `failed` | `times_failed` +1, `times_applied` +1 | `−0.15`, clamped to 0.0 | `status: needs_review` after 3 failures and no more helps |
| `expired` | none | none | recorded on the advice record only |

The arithmetic is deliberately simple and monotone — not a Wilson interval: a
lesson's confidence is a running estimate of whether following it helped, and
`times_helped`/`times_failed` are the auditable part. `times_applied` therefore
counts *judged* advice, not retrieval frequency.

`_apply_verdict_counters` is record-shaped rather than lesson-shaped, so the same
helper serves every layer: `close_outcomes()` (advice verdicts),
`tasks.close_board_outcomes()` (board verdicts) and
`blueprints.apply_blueprint_verdict()` (layout outcome).

## `apply_verdict` — the shared entry point
The planner board judges its own tasks (a gap that cleared *after the sidecar
acted* is a win; one that cleared because the human fixed it is not). Those
verdicts come through `apply_verdict()` so the arithmetic, the clamps and the
`needs_review` rule stay in one place. Only `helped`/`failed` move counters;
inconclusive verdicts are recorded on the advice or task record and never touch
a lesson.

## File Operations
Everything writes through the single owner of its file: `advice_log.save_atomic`
(tmp write + `os.replace`) for advice, and `lesson_store` for lessons (with a
plain-file fallback).

## Notes
- Called by `monitor.poll_once()` on day roll, and by
  `reflex_actor.close_action_outcomes()` for reflex actions.
- Idempotent: a decided record is never re-judged, so a verdict written by the
  planner survives later `close_outcomes` passes untouched.
- `LESSONS_FILE` is a module constant so tests can point it at a private file.
