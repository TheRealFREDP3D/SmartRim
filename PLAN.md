# PLAN: Capability registry — data-driven game tools for SmartRim

Supersedes the task-board plan (v1). The task board and LLM reflexion are not
dropped — they become **Phase 4**, the planner layer on top of the registry.
Chosen direction: **recipes + direct dispatch** — declarative recipes for the
fast reflex path, and the planner may call registry tools directly at runtime,
gated by dry-run + kill switch.

## Goal

The sidecar interacts with the game through a hand-rotted subset of primitives
and a per-capability code pyramid. Meanwhile the game server exposes a large,
self-describing, safety-gated tool surface that the code never looks at. Make
the game tool surface **data**: one introspected capability registry with a
policy overlay, declarative recipes for composed actions, and an LLM planner
that both consumes the registry and proposes new capabilities on the fly —
while the codebase gets *smaller*, not bigger.

## Verified starting facts (2026-11-06, RimMolt live, HEAD 333d080 + WIP tree)

- RimMolt answers `tools/list` with **114 tools across 20 categories**, each
  with a JSON schema and an LLM-facing description. A built-in `help` tool
  returns the categorized catalog with one-line summaries.
- `src/smartrim` references **45** tool names; **~69 are never touched** —
  whole categories: policies (11), health (`add_surgery`), trade (3),
  prisoners, anomaly (4), royalty (4), world/caravans (7), bills (partial).
- RimMolt already enforces agent-facing safety server-side: two-phase
  `confirm` for destructive ops (abandon colony, load over unsaved progress),
  review gates in setup flows, overwrite refusals, paced on-screen dialogs.
- `mcp_client.READ_ONLY_TOOLS` is a hardcoded 10-name set; one entry
  (`get_map_info`) **does not exist** in the server catalog and ~30 genuinely
  read-only tools are missing from it. Hand lists rot; the server's list is
  authoritative and self-updating.
- Adding one capability today touches up to six places: a counselor wrapper
  (`counselor.py`, 911 lines), a `reflex_actions.yaml` entry (11 entries), a
  precondition function (`reflex_preconditions.py`, already rotting: 2 F811
  duplicate defs in the WIP), monitor/reflex_actor wiring, tests — plus a
  tasks-synth entry had PLAN v1 landed.
- `monitor.py` is a 1043-line god module; every feature bolts onto `poll_once`.

## Architecture

```
                ┌─────────────────────────────────────────────┐
                │  CAPABILITY REGISTRY  (src/smartrim/        │
                │  registry.py — data, introspected)          │
                │  tools/list (114) × memory/capability_      │
                │  policy.yaml  (read | forbid | dry | allow) │
                └──────┬────────────────────┬─────────────────┘
                       │                    │
          ┌────────────▼─────────┐  ┌───────▼──────────────────┐
          │ RECIPES (data)       │  │ EXECUTOR (reflex_actor)  │
          │ memory/capabilities/ │  │ same gates as today:     │
          │ *.yaml step lists +  │  │ kill switch, dry-run,    │
          │ guard expressions    │  │ human window, audit      │
          └────────────▲─────────┘  └──────────▲───────────────┘
                       │ propose               │ run
          ┌────────────┴───────────────────────┴──────────────┐
          │ PLANNER (tasks.py — PLAN v1, retargeted)          │
          │ task board + LLM reflexion; may ALSO dispatch     │
          │ registry tools directly (reads free; writes       │
          │ through the same policy gate, else dry-run)       │
          └────────────┬──────────────────────────────────────┘
                       │ pending proposals
          memory/capabilities/pending/ → validate → dry-run →
          human promote via `python -m smartrim.cli capability …`
```

One source of truth for "what can be done and whether it is allowed". Engines
stay small and fixed; growth happens in data files the player can read, diff,
and veto.

## Phases

### Phase 0 — prerequisite: land the WIP
Commit the in-flight beds/walls/stockpile reflex + `SAY_THOUGHTS` work and fix
its two F811s (duplicate `has_unassigned_colonist` / `has_food_alert` in
`reflex_preconditions.py`). Phases 2–3 rewrite the same files; building on an
uncommitted tree invites conflicts.

### Phase 1 — registry + policy (no behavior change)
- New `src/smartrim/registry.py`:
  - `load_catalog(client)` → `tools/list`, merged with
    `memory/capability_policy.yaml`, cached to `runtime/control/catalog.json`
    (derived, gitignored) so dashboard/tests work offline.
  - Tool record: `name, summary, description, schema, category, policy`.
  - `dispatch(name, args, actor)` — the single choke point every caller
    migrates to. `mcp_client` stays a dumb transport.
- Policy defaults: **read tools allowed; unlisted write tools default
  dry-run; explicit forbid list** for session-level ops (`save_game`,
  `load_game`, `return_to_title`, `main_menu`).
- Delete `READ_ONLY_TOOLS`; retry classification comes from the registry.
- LLM context pattern (used by later phases): `help`-style one-line summaries
  in context (~2k tokens), lazy-load one schema when a tool is selected.
- Tests: catalog from a fixture, policy resolution, no stale names.

### Phase 2 — reflex parity on the registry
- `reflex_actor` resolves capabilities from the registry; `alert_match` and
  precondition names stay data; `dry_run` / `kill_switch_env` fold into the
  policy overlay. The 11 current `reflex_actions.yaml` entries migrate.
- Parity gate: the same 11 actions fire on the same alert fixtures as before
  (reuse `test_reflex_actor.py` cases as the acceptance set).

### Phase 3 — recipes; counselor shrinks to primitives  ✅ done
- New `src/smartrim/recipes.py`: a small interpreter for step lists (see
  format below), validated against MCP schemas at load time; every recipe is
  **born dry-run**.
- Ported `ensure_beds`, `ensure_walls`, `ensure_stockpile`, `ensure_cooking_bill`
  as the first recipes into `memory/capabilities/recipes/` (they ship
  `policy: allow` because they were already live).
- `counselor.py` keeps only thin primitive wrappers for the tools monitor
  calls directly; `ensure_*`, `build_wall` and their private helpers are
  deleted (911 → 705 lines). `build()` stays as the construction-feasibility
  primitive with an injectable `call=` transport. Preconditions stay in
  `reflex_preconditions.py`; recipe guards cover composition.
- Acceptance: recipe dry-runs reproduce the counselor path's audit rows
  (`tests/test_reflex_actor.py` pins the `(ok, detail)` contract).
- Live dry-run against RimMolt (114 tools) found and fixed two real bugs the
  port exposed: `list_things` silently ignores an out-of-enum `category`
  (`category="bed"` matched the whole map), and `list_colonists` carries no
  `x`/`z`, so the old colony-centre helper always returned `None`. Recipes now
  count via `things_summary` (per-def groups), `center()` falls back to zone
  centres then beds, and validation rejects out-of-enum literal arguments.

### Phase 4 — planner: the task board, retargeted onto the registry  ✅ done
PLAN v1 scope, kept honest by the review of v1:
- New `src/smartrim/tasks.py`: `Task` dataclass (id, title, category, tier,
  status, day, evidence, action, rationale, lesson_ids, timestamps,
  retry_count), `load_board`/`save_board` → `runtime/<run>/tasks.json`
  (atomic, via `config.run_file`, never the sentinel run id).
  `task.action` references a **registry capability or recipe id** — no
  parallel action vocabulary.
- Board merge semantics (v1's biggest gap — must be specified, not implied):
  stable dedupe key (category + evidence hash); **auto-resolve when evidence
  clears** (beds exist → the no-beds task closes); retry cap; expiry mirroring
  `advice_log.expire_stale`. Gap detection is shared with the reflex layer's
  synth alerts (`situation.infra_gaps`: one function, two consumers).
- `reflect(summary, alerts, lessons, board, gaps, action_vocabulary)` runs off
  the poll loop via `submit_background` (note: the pool is `max_workers=1` —
  serialized with daily-say work). The background job **only computes**; the
  main loop applies results next poll — no second writer to `tasks.json`.
  (This required `submit_background` to resolve to its worker's return value;
  it previously discarded it.)
- LLM output is schema-validated (`validate_plan`) before touching board or
  `say`; an unknown action is dropped from the proposal (the task stays, the
  fabricated tool does not), and a payload with nothing usable falls back to
  the deterministic ranker (`deterministic_candidates`). Context: open +
  recently-resolved tasks only (capped) to fit the 8192 ctx.
- Direct dispatch (the chosen trust model): the loop applies a finished turn by
  dispatching the top tasks' actions — registry tools through
  `registry.dispatch`, recipe ids through `recipes.run_recipe_id` — executed
  only when policy allows it **and** the kill switch is off **and** there is no
  human window, else recorded as a dry-run intent in `actions.jsonl` with
  `actor=planner`. Budget: ≤8 dispatches per turn (`DISPATCH_BUDGET`).
- `plan_text` said in-game at most once per day-roll or top-task change — and
  it **subsumes `SAY_THOUGHTS`** (one per-poll say channel, not two).
- llm.py: `MODEL_REGISTRY["reflexion"]` + `_TASK_MODEL_ENV` +
  `LLM_MODEL_REFLEXION` env, following the existing pattern.
- `TASK_BOARD=1` flag, default 0 (opt-in rollout, like `REFLEX_KILL`), with
  `PLANNER_EVERY_POLLS` cadence (default 6).
- Reflexion's back half: completed/failed tasks feed `lesson_store` via the
  existing day-roll outcome close, so the board teaches lessons. (Retained as
  future work: the auto-resolve + audit rows are in place; the lesson write-back
  is not.)

### Phase 5 — tool-maker loop (on-the-fly capabilities)  ✅ done (proposals + CLI)
- The planner proposes new recipes to `memory/capabilities/pending/*.yaml` via
  `capability_store.propose()`. Proposals are parsed with
  `recipes.parse_recipe` and schema-validated with `recipes.validate_recipe`
  against the **live** catalog, then **dry-run only** until a human promotes
  them: `python -m smartrim.cli capability list|validate|promote|reject`
  (mirrors `promote.py` for lessons and the `reflex pause|resume` CLI).
  `promote` writes `policy: dry-run` unless `--allow` is passed — promotion
  makes a capability runnable, not live — and `reject` keeps the file with its
  reason so the next proposer does not repeat it.
- Knowledge sources for proposals: the LLM reads RimMolt's own catalog
  (`tools/list` summaries, plus `list_recipes`/`list_architect`/`get_info_card`
  in the game) and no defNames are hardcoded in the proposing path. (Direct
  RimSage lookups from the loop remain future work.)
- RimMolt responses embed change deltas (`_delta`: added/removed buildings) —
  confirm semantics and use as an outcome-check signal for recipes. (Still open:
  the auto-resolve in `tasks.close_cleared` is the current outcome signal.)
- Dashboard renders the registry (capability states, pending proposals) instead
  of bespoke views. (Still open — the CLI is the review surface for now.)

## Recipe format (illustrative; expression vocabulary is small and fixed)

```yaml
id: ensure-cooking-bill
description: Add a simple-meal bill to the first stove/campfire lacking one
policy: dry-run                     # promoted to allow explicitly
guards:
  - count(things, category=building, def~"Stove|Campfire") > 0
steps:
  - set: stove = first(things, category=building, def~"Stove|Campfire")
  - set: bills = call(list_bills, id=stove.id)
  - if: none(bills, recipe~"meal")
    call: add_bill
    args: { id: "${stove.id}", recipe: CookMealSimple, count: 10 }
    verify: count(bills, recipe~"meal") > 0
```

Expressions are data (count/any/none/first + comparisons), not Python; complex
checks register a named callable in the guard table (the Phase 3 escape
hatch). Recipes are diffable, testable, and auditable — which is why the
planner composes recipes instead of generating Python.

## Safety model (unchanged in strength, inherited from two layers)

- Sidecar: kill switch, dry-run default, human-action window, audit log,
  policy overlay, promotion gate for anything new.
- Game server: RimMolt's own confirm/review/refusal gates on destructive ops.
- The LLM never generates executing code. Writes it initiates go through the
  same `registry.dispatch` gate as reflex actions.

## Files

| Phase | New | Changed |
|---|---|---|
| 1 | `registry.py`, `memory/capability_policy.yaml`, `tests/test_registry.py` | `mcp_client.py` (delete `READ_ONLY_TOOLS`), `config.py` (paths) |
| 2 | - | `reflex_actor.py`, `memory/capabilities/reflex.yaml` (migrates) |
| 3 | `recipes.py`, `memory/capabilities/recipes/*.yaml`, `tests/test_recipes.py` | `counselor.py` (shrink 911 → 705), `reflex_actor.py` (recipe executors) |
| 4 | `tasks.py`, `tests/test_tasks.py`, `tests/test_monitor_planner.py` | `monitor.py` (planner hook + say throttle; no other growth), `llm.py`, `config.py` |
| 5 | `capability_store.py`, `memory/capabilities/pending/`, `tests/test_capability_store.py` | `cli.py` (capability subcommand), `recipes.py` (`parse_recipe`), `monitor.py` (proposal hook) |

## Complexity accounting

| Today | After |
|---|---|
| `counselor.py` 911 lines, grows ~40/capability | primitives + the feasibility check (705 after Phase 3); capabilities are data |
| `reflex_preconditions.py` 197 lines + copy-paste rot | guard table + expressions |
| `READ_ONLY_TOOLS` hardcoded, already stale | deleted (introspected) |
| `reflex_actions.yaml` + planner vocabulary (v1) | one capability store |
| 6 touchpoints per capability | 1 data file (or 0 — planner proposes) |
| `monitor.py` 1043 lines, every feature bolts on | one planner hook |

Essential complexity stays: the learning loop (advice → outcomes → lessons),
run protocol, kill switch, dry-run defaults.

## Verification

- Gate for every phase: `python -m ruff check` clean; `python -m pytest -q`
  green. (Phase 3 re-pinned the 4 pre-existing `TestEnsureCookingBill`
  failures onto the cooking-bill recipe; the suite is fully green.)
- Phase 1: catalog cached; behavior identical; stale names gone.
- Phase 2: reflex parity on alert fixtures.
- Phase 3: recipe dry-run detail/audit rows match the counselor path; live
  dry-run smoke against RimMolt produces intents and no writes.
- Phase 4: board survives restart; no duplicate tasks; auto-resolve works;
  say throttled; planner falls back cleanly with `LLM_PROVIDER` unset.
  Verified live against RimMolt: a reflect turn saw only the one real gap
  (`no_power`), produced one task, and its dispatch row was a dry-run intent
  with no writes.
- Phase 5: propose → validate → dry-run → promote round trip; a promoted
  recipe still does nothing live until its policy is flipped to allow.
