# advice_log.py — Append-Only Advice Log with Outcome Tracking

JSONL file: `runtime/<run>/advice.jsonl` (resolved through `config.advice_file()`;
`runtime/` is gitignored, so the ledger is disposable evidence, not a tracked file).

This module is the **single owner** of that file: every read and every rewrite
(`update_outcome`, `set_event_cause`, `set_cause_matching`, `outcomes.close_outcomes`,
`advice_log.expire_stale`, `event_cause.backfill`) goes through `read_advice` /
`_read_all` / `save_atomic_at` here, so there is exactly one atomic-write
implementation to keep correct.

## Record Schema

```json
{
  "advice_id": "adv-<YYYYmmdd-HHMMSS>-<6 hex>",
  "run_id": "run-005",
  "timestamp": "2026-10-30T12:00:00",
  "snapshot_day": "day_10",
  "trigger": "scheduled" | "reflex" | "planner",
  "reflex_name": "draft-and-focus-fire",
  "severity": "info" | "warning" | "urgent",
  "status": "open" | "helped" | "failed" | "expired" | "applied" | "dismissed",
  "outcome_note": null,
  "situation": "Description...",
  "risks": [{"label": "...", "severity": "urgent"}],
  "actions": [{"rank": 1, "action": "...", "rationale": "..."}],
  "watch_next": [{"label": "...", "check": "..."}],
  "linked_lessons": ["lesson-id-1", "lesson-id-2"],
  "auto_paused": false,
  "llm_model": "qwen3-rimworld",
  "context_tokens": 1234,
  "event_cause": "hostile_raid",
  "event_cause_source": "auto:alerts" | "human",
  "days_passed": 10
}
```

`log_advice()` returns the new `advice_id`, or `None` when no run is resolvable
(fresh checkout, no `active.json`, no run dirs) — the caller must be able to tell
"not recorded" from "recorded".

## Functions

| Function | Purpose |
| ---------- | --------- |
| `log_advice(run_id, snapshot_day, trigger, severity, situation, actions, risks=None, watch_next=None, linked_lessons=None, reflex_name=None, auto_paused=False, llm_model=None, context_tokens=None, event_cause=None, days_passed=None)` | Append one record |
| `read_advice(run_id=None, status=None)` | Read records, optionally filtered |
| `save_atomic(records)` / `save_atomic_at(path, records)` | Atomic rewrite (tmp + `os.replace`) |
| `update_outcome(advice_id, status, outcome_note=None)` | Close advice; returns True if found |
| `set_event_cause(advice_id, cause)` | Record what actually caused an event; sets `event_cause_source: "human"` |
| `set_cause_matching(run_id, needle, cause)` | Set the cause on every record of a run whose `situation` contains the needle; returns the count |
| `find_open_duplicate(run_id, situation)` | Dedup: `advice_id` of an open record with the same situation |
| `expire_stale(max_age_days=None, now=None, current_days_passed=None)` | Age out undecidable records; returns the count |
| `expiry_thresholds(max_age_days=None)` / `expiry_matches(rec, *, now, wall_days, game_days, current_days_passed)` | The one definition of "stale", shared with `tasks.expire_stale` |

## Outcome Values

- `helped` — advice resolved the issue
- `failed` — advice didn't help
- `expired` — the risk cleared, or the record aged out, before a verdict was possible
- `applied` / `dismissed` — other non-open states `close_outcomes` skips

Only `helped`/`failed` move lesson counters; an `expired` record teaches nothing and
never touches a lesson.

## Expiry

Aging prefers in-game days when both the record's own `days_passed` and the current
`days_passed` are known (`ADVICE_EXPIRE_IN_GAME_DAYS`, default 3); otherwise it falls
back to wall-clock aging (`ADVICE_EXPIRE_DAYS`, default 7). Records with neither are
left alone. Judging happens **before** expiry, so a decidable record is closed with a
verdict rather than swept.

## File Operations

Atomic rewrites use `.tmp` + `os.replace` (via `save_atomic` / `save_atomic_at`).

- `_mutate()` at `advice_log.py:127` is the shared read-modify-write path
- `update_outcome()` at `advice_log.py:143`
- `set_event_cause()` at `advice_log.py:157`
- `set_cause_matching()` at `advice_log.py:172`
- `expire_stale()` at `advice_log.py:228`

## Notes

- 299 lines
- Used by monitor (`_log_scheduled`, `_log_urgent`, `close_board_outcomes`) and `outcomes`
- Deduplication prevents spam on monitor restart
- `event_cause` is auto-tagged at log time from the game's own alerts
  (`smartrim.event_cause`); a human may override it later, and auto-tags are never
  overwritten by re-tagging
