# SmartRim — Architecture Overview

## The shape of the system

```
                    ┌──────────────────────────────────────────────┐
                    │       RimWorld + SmartRim in-game mod         │
                    │   JSON-RPC 2.0 on localhost:8788              │
                    │   MainTab + Advice Window + Tasks tab         │
                    └───────────────────┬──────────────────────────┘
                                        │  authenticated HTTP POST
                    ┌───────────────────▼──────────────────────────┐
                    │          SmartRim mod RPC surface             │
                    │  state/time/counselor/ui/reflex/tasks/...     │
                    └───────────────────┬──────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │              ModClient / mod_client.py             │
              │         retries read calls + throttles             │
              └─────────────────────────┬─────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │          SmartRimClient / game_client.py          │
              │   explicit tool catalog + fail-closed writes      │
              │   direct RPC helpers (advice/tasks) where needed  │
              └─────────────────────────┬─────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │        smartrim.registry.CapabilityRegistry        │
              │  supported catalog + memory/capability_policy      │
              │  READ / ALLOW / DRY-RUN / FORBID per tool name     │
              └───────┬──────────────┬──────────────┬─────────────┘
                      │              │              │
        ┌─────────────▼──┐  ┌────────▼───────┐  ┌──▼──────────────┐
        │  recipes.py    │  │  tasks.py      │  │ reflex_actor.py │
        │  declarative   │  │  task board +  │  │ whitelist +     │
        │  capabilities  │  │  planner turn  │  │ preconditions   │
        └─────────────┘  └────────────────┘  └─────────────────┘
                      │              │              │
              ┌───────▼──────────────▼──────────────▼─────────────┐
              │              monitor.poll_once() loop              │
              │ poll -> alerts -> reflex -> snapshot -> advice ->  │
              │ planner apply -> mod UI push (advice/tasks)        │
              └───────┬───────────────────────────┬───────────────┘
                      │                           │
        ┌─────────────▼──────────┐   ┌─────────────▼──────────────┐
        │  runtime/<run>/         │   │  memory/                   │
        │  snapshots, advice,     │   │  lessons.jsonl (reset),    │
        │  actions, tasks, end    │   │  wiki/, capabilities/      │
        └─────────────────────────┘   └────────────────────────────┘
```

## Layer by layer

### 1. The game boundary (SmartRim mod + `mod_client` + `game_client`)

The SmartRim mod runs inside RimWorld and exposes colony state and guarded UI/control methods over authenticated JSON-RPC 2.0 on `localhost:8788`. SmartRim never touches the game process, save file, or memory directly.

- `ModClient` is the transport: retries read methods, throttles calls, and makes write attempts once.
- `SmartRimClient` adapts RPCs to the tool-style runtime API and publishes the explicit supported catalog. Unknown tools/unsupported writes fail closed.
- Direct RPC helpers may be added for mod UI integration (e.g. advice push, tasks push) while preserving safety boundaries.

The mod also owns in-game UI surfaces: MainTab (Counselor modes, tabs, Advice Log button), independent Advice Window (continuous feed), and Tasks tab. These are player-facing communication surfaces, not autonomous control bypasses.

### 2. The capability registry (`registry.py`)

The registry is the single choke point for tool capability decisions. It combines the supported catalog with `memory/capability_policy.yaml`.

Policy resolution is ordered and explicit:

| Order | Verdict | Meaning |
|---|---|---|
| 1 | `forbid` | Never callable from sidecar |
| 2 | `read` | Read-only convention and present in supported catalog — allowed |
| 3 | `allow` | Explicitly allowed write — may execute live through gate |
| 4 | `dry-run` | Default for other supported writes — intent recorded, no game write |

Catalog size/counts come from the explicit adapter catalog, not naming guesses. New mod RPCs become available only when published by the adapter.

### 3. Declarative capabilities (`recipes.py`)

Capabilities are YAML recipes with guards and steps. The interpreter uses a fixed grammar (no eval, no generated Python). Recipes validate against the live catalog; policy can only make runs drier.

### 4. The planner task board (`tasks.py`)

The planner keeps durable, deduped, auto-resolving work in `runtime/<run>/tasks.json`. Reflect is pure compute off the poll loop; the loop applies results and remains the single writer. Dispatch uses the same gates as reflex and records `actor=planner`.

v0.5.0 direction: planner and player share a unified task model. Player-accepted tasks must not be overwritten by planner pushes.

### 5. The reflex actor (`reflex_actor.py`)

Fast path for urgent situations. Whitelist actions are data (`memory/capabilities/reflex.yaml`), each declaring tools. Registry policy can skip/demote actions. Reflex runs before slow LLM work.

### 6. The monitor loop (`monitor.py`)

One `poll_once()` per interval: read state, daily say, day roll/snapshot, reflex checks, planner apply, urgent alerts, reflex evaluation, planner submit, background work. Slow LLM work runs in background so reflex/snapshot are not delayed.

The monitor now also pushes best-effort UI updates to the mod: advice history (`counselor.advice.push`) and planner task board (`tasks.push`) where available.

## Persistence model

| Where | What | Fate |
|---|---|---|
| `memory/lessons.jsonl` | Durable lessons (reset empty for v0.5.0) | committed, git-reviewed |
| `memory/wiki/*.md` | Cleaned wiki pages for grounding | committed |
| `memory/capabilities/` | reflex/policy/recipes/pending/rejected | committed |
| `memory/archive/pre-v0.5.0-2026-11-27/` | Archived pre-reset memory/docs | committed/mixed archive |
| `runtime/control/` | pid, logs, locks, active.json, catalog cache | disposable |
| `runtime/<run_id>/` | snapshots, alerts, advice, actions, tasks, quests, timelapse, debriefs, end | disposable |

`RUN_ID` is allocated by the monitor at startup (`run-NNN-adv`/`run-NNN-obs`) and published in `runtime/control/active.json`. The `current-run` sentinel never names a directory.

## v0.5.0 architectural additions (planned)

- **Unified lifecycle item**: advice candidate -> active task -> verify pending -> rated/resolved/unrelated.
- **Player-safe task storage**: planner pushes cannot erase player-accepted items.
- **Stable `advice_id` end-to-end**: Python advice_log/mod/UI/rating/debrief all reference the same ID.
- **Snapshot-diff early warning**: delta detector emits candidates before hard alerts.
- **Evidence-first learning**: play captures facts; debrief synthesizes lessons; promotion activates memory.

## Scale and health (2026-11-27 snapshot)

- ~68 Python files under `src/smartrim/` (incl. `tui/`, `tools/`), ~75 test modules, ~43 module docs, 204 wiki pages.
- Ruff clean; pytest suite designed to run without external services.
- `monitor.py` remains the largest module; behavior grows by hooks/calls to testable modules.