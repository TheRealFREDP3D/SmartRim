# reflex_actor.py — Layer 2 Reflex Actor

**Whitelisted, guarded, audited in-game actions. Defaults to dry-run.**

## Safety Order (per action)
1. `REFLEX_KILL` env (master kill switch)
2. `REFLEX_PAUSE` (one in-game day pause via CLI)
3. `REFLEX_LOCK` (PID file prevents concurrent execution)
4. Human action window (60s after `cli.py` human action)
5. Capability policy (`memory/capability_policy.yaml`, via the registry):
   a forbidden tool skips the action (`policy_forbidden`); a tool that is only
   `dry-run` in policy demotes the action
6. Preconditions (from YAML)
7. Dry-run (global `REFLEX_DRY_RUN` **or** per-action YAML)
8. Say intent (in-game message)
9. Execute MCP write
10. Audit record → `runtime/<run>/actions.jsonl`

## Configuration
- `memory/capabilities/reflex.yaml` — whitelist (see below)
- `memory/capability_policy.yaml` — allow/forbid overlay for game tools
- Env vars: `REFLEX_KILL=1` (disable), `REFLEX_DRY_RUN=1` (default), `REFLEX_PAUSE=1`

## ReflexAction
```python
id: str                    # "draft-and-focus-fire"
action_type: str           # "draft_and_focus_fire"
label_contains: list[str]  # alert keywords to match
category: str | None       # alert category to match
dry_run: bool              # per-action gate; OR'd with REFLEX_DRY_RUN
kill_switch_env: str       # "REFLEX_KILL"
preconditions: list[str]   # names from reflex_preconditions.PRECONDITIONS
tools: list[str]           # game tools the action may use (policy-checked)
```

## YAML Whitelist (`memory/capabilities/reflex.yaml`)
| Action ID | Type | Trigger | Tools | Dry-run |
|-----------|------|---------|-------|---------|
| `draft-and-focus-fire` | `draft_and_focus_fire` | raid/enemy/attack | draft, order_pawn | false |
| `designate-firefighting` | `designate_firefighting` | fire | designate | true |
| `assign-beds-to-unassigned` | `assign_beds` | idle_colonist | assign_building | true |
| `ensure-beds` | `ensure_beds` | no_beds | build | false |
| `ensure-walls` | `ensure_walls` | no_walls | build | false |
| `ensure-stockpile` | `ensure_stockpile` | no_stockpile | designate | false |
| `ensure-power` | `ensure_power` | no_power | — | true |
| `rescue-downed` | `rescue_downed` | downed/incapacitated | order_pawn | true |
| `prioritize-treatment` | `prioritize_treatment` | wounded/bleeding | set_work_priority | true |
| `ensure-food-supply` | `ensure_food_supply` | food stock low/starving | designate, set_growing_zone, add_bill | false |
| `set-research-project` | `set_research_project` | need/no research project | set_research | false |

The `no_beds` / `no_walls` / `no_stockpile` / `no_power` alerts are synthesized
by `_synth_infra_alerts()` from game state — the game never fires them.

## ReflexActor Class

### Guards
| Method | Check |
|--------|-------|
| `_paused(current_day)` | Read `runtime/control/reflex_pause.json`, clear on day roll |
| `_acquire_lock()` | PID lock `runtime/control/reflex.lock` |
| `_human_recent()` | Check `runtime/control/last_human_action.json` < 60s |
| `_policy_decision(action)` | Registry policy for `action.tools`; `(None, None)` if no registry |
| `_dry_run(action)` | `REFLEX_DRY_RUN` env **or** `action.dry_run` |
| `_preconditions_pass(action, game_state)` | All precondition functions return True |
| `_already_acted(alert_id, action_type)` | Check `runtime/<run>/actions.jsonl` for an executed duplicate |
| `_in_cooldown(alert_id, action_type)` | `REFLEX_COOLDOWN_SECONDS` (default 600) between attempts |

### Execution
| Action Type | Executor |
|-------------|----------|
| `draft_and_focus_fire` | `_exec_draft()` |
| `designate_firefighting` | `_exec_firefighting()` |
| `assign_beds` | `_exec_assign_beds()` (manual; bed IDs not on the alert) |
| `rescue_downed` | `_exec_rescue_downed()` |
| `prioritize_treatment` | `_exec_prioritize_treatment()` |
| `ensure_food_supply` | `_exec_ensure_food_supply()` |
| `set_research_project` | `counselor.ensure_research_project()` |
| `ensure_beds` | `_exec_ensure_beds()` (recipe `ensure-beds`) |
| `ensure_walls` | `_exec_ensure_walls()` (recipe `ensure-walls`) |
| `ensure_stockpile` | `_exec_ensure_stockpile()` (recipe `ensure-stockpile`) |
| `ensure_food_supply` | `_exec_ensure_food_supply()` (farm zone + recipe `ensure-cooking-bill`) |
| `ensure_power` | `_exec_ensure_power()` (says a reminder; needs research + layout) |

### Recipes
The infrastructure executors do not build anything themselves: they resolve a
recipe id through `self.recipe_runner` (default
`lambda rid: recipes.run_recipe_id(rid, actor="reflex")`, injectable in tests) and
turn the run result into `(ok, detail)` via `_run_recipe_detail()`. A recipe that
is dry-run by policy reports `recipe <id> is dry-run by policy` and is treated as
a skipped action, not an execution.

### Entry Point
```python
def evaluate(alerts, situation, game_state, current_day=None) -> list[dict]:
    # For each action in whitelist:
    #   1. Match alerts (+ synthesized infrastructure gaps)
    #   2. Run all guards, including the capability policy
    #   3. Check preconditions
    #   4. Say intent
    #   5. Dry-run or execute
    #   6. Write audit record
```

## Audit Record (`runtime/<run>/actions.jsonl`)
```json
{
  "timestamp": "...",
  "run_id": "...",
  "alert_id": "category|message",
  "action": "draft_and_focus_fire",
  "action_id": "draft-and-focus-fire",
  "precondition_result": true,
  "dry_run": true,
  "executed": false,
  "outcome_check_at": null,
  "outcome_status": null,
  "say": "SmartRim: drafting John, Jane to focus fire (Raid incoming)"
}
```
`skipped_reason` records guard outcomes: `kill_switch`, `paused`, `lock_held`,
`human_window`, `policy_forbidden`, `duplicate`, `cooldown`, `preconditions`,
`paused_before_execute`.

## Outcome Closing
```python
close_action_outcomes(snapshot_summary, run_id)
# Reuses outcomes._close_advice() on executed actions
```

## Notes
- EXECUTE_ACTIONS lists every action type `_execute()` can dispatch.
- Uses `counselor` module for MCP writes.
