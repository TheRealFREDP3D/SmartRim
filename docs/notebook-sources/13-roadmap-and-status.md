# SmartRim — Roadmap and Current Status

## The direction

Advisor → reflex → declarative capabilities → planner → self-proposing
capabilities. Each step moves work **out of Python and into data**, and each
step keeps the previous layer's safety gates intact. The end state is an agent
whose skills are reviewable artifacts rather than source code, and whose
behaviour is reproducible from the run directory it left behind.

## What is built (all five phases complete)

### Phase 1 — Capability registry and policy  ✅
`registry.py` introspects `tools/list` (114 tools) and overlays
`memory/capability_policy.yaml`: reads by naming convention (48), writes
dry-run unless explicitly allowed (12), forbidden session ops (5). `bootstrap()`
sets the process default; `dispatch()` is the single choke point. The handwritten
`READ_ONLY_TOOLS` constant is gone.

### Phase 2 — Reflex parity on the registry  ✅
The reflex whitelist moved into `memory/capabilities/reflex.yaml`; each action
declares its own tools. The registry now gates actions: a forbidden tool skips
the action, a dry-run tool demotes a live action to a dry run.

### Phase 3 — Recipes; the counselor shrank to primitives  ✅
`recipes.py` interprets guards + steps over the registry's catalog. Four
infrastructure helpers became recipes (`ensure-beds`, `ensure-walls`,
`ensure-stockpile`, `ensure-cooking-bill`); `counselor.py` went from 911 to 543
lines and keeps only primitives plus the construction-feasibility check.

**Live dry-run found two real bugs the port exposed**, both now encoded as
validation rules: `list_things` silently ignores an out-of-enum `category`
(`category="bed"` matched the whole map), and `list_colonists` carries no
`x`/`z`, so the old colony-centre helper always returned `None`.

### Phase 4 — The planner task board  ✅
`tasks.py` adds the durable, deduped, auto-resolving board with specified merge
semantics. `reflect()` is pure compute off the poll loop; the loop applies the
result on the next poll (one writer). Dispatch uses the same
kill-switch/dry-run/human-window gates as reflex, audited with
`actor= planner`. The plan say subsumes `SAY_THOUGHTS` rather than adding a
second channel. Wiring this exposed that `submit_background()` was discarding
its worker's return value - fixed, and covered by a test.

**The board's back half** (follow-up): `tasks.close_board_outcomes()` judges a
finished task at the same call site that saves the board - helped only when the
sidecar actually executed the action, failed when the task exhausted its retry
cap, inconclusive when someone else fixed it - and writes the verdict into
`advice.jsonl` as a `trigger: planner` record. The lesson counters move through
`outcomes.apply_verdict()`, the same helper the day-roll advice close uses, so
confidence is layer-agnostic. `Task.executed` / `Task.outcome_logged` make it
idempotent across restarts, and both default conservatively.

### Phase 5 — The tool-maker loop  ✅
`capability_store.py` + `python -m smartrim.cli capability list|validate|promote|reject`.
A gap with no capability becomes a *proposal* in `memory/capabilities/pending/`:
parsed by the recipe parser, validated against the live catalog, forced
`policy: dry-run`, and inert until a human promotes it. `promote` lands it as
dry-run unless `--allow` is passed; `reject` keeps it with a reason so the same
idea is not proposed twice.

## Current test surface

**597 tests, ruff clean.** The gate for every phase was: `python -m ruff check`
clean and `python -m pytest -q` green, and it held.

## What is next

| Next | Why |
|---|---|
| Blueprint memory | Promote good survey layouts into `memory/blueprints/` with outcome counters (helped/failed), and let the tool-maker propose recipes that reference them |
| `_delta` outcome signal | RimMolt documents `_delta` on `wait_for_event` (newBuildings/removedBuildings/pawnDamage): a direct outcome check for a recipe's `verify:` step, replacing the indirect auto-resolve |
| RimSage lookups from the loop | Proposals currently read the tool catalog; defName/mechanics lookups against the RimSage index would make proposals more accurate |
| Monitor split | `monitor.py` at ~1160 lines is the one recognised structural debt |
| Dead code | The unused `SIDECAR` test constant and the stale `sidecar_*` doc pages |
| TUI capability + survey view | `data.py` exposes the same loaders the dashboard uses, so the terminal UI can render both surfaces without new plumbing |

## The honest summary

SmartRim can observe a colony, rank what matters, act inside a strict gate,
remember what worked, explain itself after the fact, and now propose new skills
for a human to approve. What it cannot do is skip the human — that is not a
missing feature, it is the design.
