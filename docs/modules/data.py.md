# data.py — Shared Frontend Loaders

Shared data loaders and helpers for the SmartRim frontends. Intentionally free of
any UI framework (no Streamlit, no Textual): both the dashboard and the TUI import
from here and apply their own caching/refresh strategy, so a new view needs no new
plumbing and `tests/test_dashboard_capabilities.py` can exercise the loaders
without a UI at all.

## Pure helpers

| Function | Description |
|----------|-------------|
| `mood_color(mood)` | Green/yellow/orange/red hex for a mood value |
| `reflex_enabled()` | `REFLEX_KILL != 1` |
| `reflex_dry_run()` | `REFLEX_DRY_RUN != 0` |
| `game_colonists(game_state)` | Colonist records from a normalized game-state payload |
| `game_alerts(game_state)` | `(activeAlerts, recentMessages)` from a normalized game-state payload |

## Loaders

| Function | Source |
|----------|--------|
| `load_current_alerts()` | `runtime/<run>/alerts/current.json` |
| `load_dismissed_alerts()` | `runtime/<run>/alerts/dismissed.jsonl` |
| `dismiss_alert(alert_message, alert_type)` | append to the dismissed list |
| `load_all_advice()` | every run's `advice.jsonl` |
| `load_lessons()` | `memory/lessons.jsonl` |
| `record_edit(kind, ident, fields, actor="dashboard", note="")` | appends to `runtime/control/memory-edits.jsonl` |
| `load_edits(limit=50)` | the memory edit trail |
| `load_runs_metadata()` | `runtime/*/end.json` |
| `load_run_snapshots(run_id)` | `runtime/<run>/snapshots/day-*.json` |
| `load_debriefs()` | every run's `debriefs/*.md` |
| `load_reflex_actions(limit=8)` | `runtime/<run>/actions.jsonl`, newest first |

### Numeric day sort
`load_run_snapshots()` sorts with `_snapshot_day_key(snapshot)`, which pulls the
leading integer out of the in-game date string (`"10th of Septober, 5500"` → `10`)
instead of sorting alphabetically. A plain string sort put `day-10.json` before
`day-9.json` and scrambled the dashboard's charts; the key is `(day, text)` so
same-day snapshots are still ordered deterministically.

## Capability surface

| Function | Source |
|----------|--------|
| `load_capability_registry()` | live SmartRim mod catalog, falling back to `runtime/control/catalog.json` (policy-aware), degrading to `{"available": False}` |
| `_policy_counts(reg)` | `{read, allow, dry-run, forbid}` counts over the registry |
| `load_capability_recipes()` | `memory/capabilities/recipes/*.yaml` via `recipes.load_recipes()` |
| `load_capability_proposals()` | `memory/capabilities/pending/*.yaml` via `capability_store.list_proposals()` |
| `load_task_board()` | `runtime/<run>/tasks.json` |
| `load_reflex_whitelist()` | `memory/capabilities/reflex.yaml`, each action annotated with the registry's per-tool policy verdict |
| `get_live_game_state()` | SmartRim mod `state.summary` |

`load_reflex_whitelist()` loads the raw YAML with `yaml_safe_load()` rather than
through `reflex_actor`, so the whitelist survives a malformed action row and the
dashboard can show one gated action instead of failing the whole tab. It accepts
both the `reflex_actions:` wrapper and a bare list, and reports `blocked: True`
when any declared tool is `forbid`ed.

## Live fetch

| Function | Description |
|----------|-------------|
| `get_live_game_state()` | one SmartRim mod `state.summary` call, or `None` |
| `fetch_colonists()` / `fetch_resources()` | one SmartRim mod call each, or the error dict |

## Usage
```python
from smartrim import data
snapshots = data.load_run_snapshots("run-006-adv")
registry = data.load_capability_registry()
```

## Callers
- `dashboard.py` (every view except the Command Center fragment) and
  `tui/screens/*` (live monitor, workflow, timelapse, advice, lessons, runs)
- `tests/test_dashboard_capabilities.py` (registry loader, recipes,
  whitelist policy verdicts, snapshot ordering, task-board rows)

## Gotchas
- `ModClient` import is optional: without `requests`, `ModClient is None` and the
  loaders degrade rather than raising at import time.
- Loaders never create directories — reading state must not leave an empty
  `runtime/<run>/timelapse` behind.
- JSON reads retry briefly and skip permanently malformed files; JSONL readers
  keep valid object records around malformed/trailing lines and invalid bytes.
- Dismissals and memory-edit records use the shared locked `action_ledger`
  append API rather than unlocked file appends.

## Notes
- Module-level docstring is the contract: no UI framework imports here, ever
