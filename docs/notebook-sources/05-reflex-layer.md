# SmartRim — The Reflex Layer

## Why it exists

The reflex layer is the fast path. Advice requires a language model and can take
minutes with a slow provider; a raid does not wait. Reflex acts on the poll that
*detected* the problem, using pre-validated actions and their own
preconditions — no LLM in the loop at all.

## The whitelist is data

`memory/capabilities/reflex.yaml` declares every action the sidecar may take
without asking:

```yaml
- id: draft-and-focus-fire
  action: draft_and_focus_fire
  alert_match: [raid_incoming, danger_high]
  tools: [draft, order_pawn]
  dry_run: false
  say: "SmartRim: drafting colonists to focus fire"

- id: ensure-beds
  action: ensure_beds
  alert_match: [no_beds]
  tools: [build, order_pawn, inspect_thing, do_thing_action]
  recipe: ensure-beds
```

Each entry declares **its own tools**, which the registry checks before the
action runs: a `forbid`ed tool makes the action *skip*, and a `dry-run` tool
*demotes* a live action to a dry run. That is the whole reason the whitelist
moved out of Python — policy now has a place to act per action, not per module.

## The 15 shipped actions

| Id | What it does |
|---|---|
| `draft-and-focus-fire` | Draft colonists and focus fire on the incoming raid |
| `designate-firefighting` | Designate the fire area so colonists fight it |
| `assign-beds-to-unassigned` | Assign an unowned bed to each unassigned colonist |
| `ensure-beds` | Build beds for unassigned colonists (recipe) |
| `ensure-beds-when-short` | Build the actual bed deficit reported by the game |
| `ensure-walls` | Build a choke line when the colony has no walls (recipe) |
| `ensure-stockpile` | Create an indoor stockpile when none exists (recipe) |
| `idle-ensure-food-supply` | Start farming/cooking early on the idle-colonist signal |
| `ensure-work-types` | Restore skill-appropriate baseline work priorities |
| `ensure-power` | Place a fueled generator through the power recipe |
| `equip-unarmed-combatant` | Equip a real weapon already owned by the colony |
| `rescue-downed` | Rescue a downed colonist |
| `prioritize-treatment` | Prioritise medical treatment |
| `ensure-food-supply` | Farm, cook, and store food safely (recipes) |
| `set-research-project` | Pick the next research project |

All 15 entries set `dry_run: false`; the global `REFLEX_KILL=1` and
`REFLEX_DRY_RUN=1` defaults are what keep a fresh installation inert.

## Gating, in order

1. **Alerts or synthesized gaps** — infrastructure gaps the game never warns
   about come from `situation.infra_gaps()`, shared with the planner board.
2. **Kill switch and operator pause** — `REFLEX_KILL=1` (default) disables
   autonomous writes; the one-in-game-day pause is checked next.
3. **OS-backed exclusion lock** — only one reflex actor may evaluate at a time.
4. **Human-action window** — a recorded human action defers reflex for 60s.
5. **Policy** — the registry verdict for each declared tool.
6. **Preconditions** — `reflex_preconditions.py` predicate table.
7. **Dry-run** — `REFLEX_DRY_RUN=1` (default) records intents instead of calling.
8. **Then act, say, and audit** — every outcome lands in
   `runtime/<run>/actions.jsonl` with the precondition result, dry-run flag and
   `skipped_reason`.

## Recipes as executors

The infrastructure actions no longer build anything themselves. Each resolves a
recipe through an injectable `recipe_runner` and turns the run result into
`(ok, detail)`. A recipe that is dry-run *by policy* reports "recipe is dry-run
by policy" and is treated as **skipped**, not as a failed execution — so demoting
a capability never looks like breaking it.

## The audit row

```json
{
  "timestamp": "...",
  "run_id": "run-015-adv",
  "alert_id": "no_beds|No beds on map",
  "action": "ensure_beds",
  "action_id": "ensure-beds",
  "precondition_result": true,
  "dry_run": false,
  "executed": true,
  "outcome_check_at": null,
  "outcome_status": null,
  "say": "SmartRim: building beds for unassigned colonists"
}
```

Every row carries the reason it did not run when it did not run
(`policy_forbidden`, `kill_switch`, `dry_run`, `human_window`, `recipe paused`).
That is what makes the layer auditable rather than merely safe.
