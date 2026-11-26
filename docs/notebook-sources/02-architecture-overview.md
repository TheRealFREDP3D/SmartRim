# SmartRim — Architecture Overview

## The shape of the system

```
                    ┌──────────────────────────────────────────────┐
                    │       RimWorld + SmartRim in-game mod         │
                    │       JSON-RPC 2.0 on localhost:8788          │
                    └───────────────────┬──────────────────────────┘
                                        │  authenticated HTTP POST
                    ┌───────────────────▼──────────────────────────┐
                    │       SmartRim mod JSON-RPC endpoint          │
                    │         loopback listener on :8788            │
                    └───────────────────┬──────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │              ModClient / mod_client.py           │
              │          retries read calls + throttles          │
              └─────────────────────────┬─────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │          SmartRimClient / game_client.py          │
              │     explicit tool catalog + fail-closed writes    │
              └─────────────────────────┬─────────────────────────┘
                                         │
              ┌─────────────────────────▼─────────────────────────┐
              │        smartrim.registry.CapabilityRegistry       │
              │   supported catalog + memory/capability_policy    │
              │   READ / ALLOW / DRY-RUN / FORBID per tool name    │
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
              │  poll → alerts → reflex → snapshot → advice → say  │
              └───────┬───────────────────────────┬───────────────┘
                      │                           │
        ┌─────────────▼──────────┐   ┌─────────────▼──────────────┐
        │  runtime/<run>/         │   │  memory/                   │
        │  snapshots, advice,     │   │  lessons.jsonl, wiki/,      │
        │  actions, tasks, end    │   │  capabilities/ (committed)  │
        └─────────────────────────┘   └────────────────────────────┘
```

## Layer by layer

### 1. The game boundary (SmartRim mod + `mod_client` + `game_client`)

The SmartRim mod runs inside RimWorld and exposes colony state plus guarded UI and
control methods. SmartRim never touches the game process, save file, or memory:
it can only send authenticated JSON-RPC requests to the mod on `localhost:8788`.
The mod applies its own mode, authorization, and full-auto gates to destructive
operations. Two independent safety layers, one of which the Python sidecar does
not own.

`ModClient` is a transport: JSON-RPC 2.0 over HTTP, with retries limited to
declared read methods and a throttle between calls so the sidecar cannot flood
the game. `SmartRimClient` adapts those RPCs to the runtime's tool-style API,
publishes the exact supported catalog, and rejects unknown tools or unsupported
writes without trying another game transport.

### 2. The capability registry (`registry.py`)

The registry is the single place that knows what capabilities exist and what may
be done with them. It is built from `SmartRimClient`'s explicit supported-tool
catalog at monitor startup and cached to `runtime/control/catalog.json` so tests,
the dashboard, and offline processes work without a live mod.

Policy resolution is ordered and explicit — `forbid` outranks the read
convention, so a read-prefixed name cannot sneak past a forbid-listed tool:

| Order | Verdict | Meaning |
|---|---|---|
| 1 | `forbid` | In `memory/capability_policy.yaml`'s forbid list — refused (session-level ops such as `save_game`, `load_game`) |
| 2 | `read` | Name matches the read convention (`get_`, `list_`, `read_`, `inspect_`, `search_`, `find_`) and is present in the supported catalog — always allowed |
| 3 | `allow` | In the allow list — writes may execute live |
| 4 | `dry-run` | Everything else — the call becomes an *intent* and nothing is sent |

Catalog size and policy counts are discovered from the explicit client catalog
rather than guessed from naming alone. New mod RPCs become available to the
runtime only when the adapter publishes them; until then they fail closed.

`registry.dispatch()` is the choke point every caller goes through: unknown tool
→ error, forbidden → error, dry-run → intent dict, allowed → the client.

### 3. Declarative capabilities (`recipes.py`)

A capability is a YAML file with guards and steps (see the recipes document).
The interpreter has a fixed grammar — literals, arithmetic, comparisons, regex
match, indexing, field access, and calls to read-only *sources* — plus `call`
steps for writes. There is no code generation anywhere in the path.

### 4. The planner task board (`tasks.py`)

The planner keeps durable work between polls on `runtime/<run>/tasks.json`
(documented separately). It is the only component with a memory of *plans*
rather than *observations*.

### 5. The reflex actor (`reflex_actor.py`)

The fast path: a whitelist of 11 actions in `memory/capabilities/reflex.yaml`,
each declaring its own tools, guards and dry-run flag. Reflex runs before any
LLM work in the poll loop so a raid is answered in the poll that detected it.

### 6. The monitor loop (`monitor.py`)

One `poll_once()` per `POLL_INTERVAL` (default 30s): read conditions and status,
daily say at configured hours, day-roll snapshot, reflex checks, urgent-alert
handling, then the slow LLM-backed advice work — which runs in a single-worker
background pool so a slow provider can never delay the reflex.

## Persistence model

| Where | What | Fate |
|---|---|---|
| `memory/lessons.jsonl` | Durable lessons with confidence and outcome counters | committed, git-reviewed |
| `memory/wiki/*.md` | 204 cleaned wiki pages for grounding | committed |
| `memory/capabilities/` | `reflex.yaml`, `capability_policy.yaml`, `recipes/`, `pending/`, `rejected/` | committed — this is the agent's skill set |
| `runtime/control/` | pid, logs, locks, `active.json`, catalog cache | disposable |
| `runtime/<run_id>/` | snapshots, alerts, advice, actions, tasks, quests, timelapse, debriefs, `end.json` | disposable, one directory per run |

`RUN_ID` is allocated by the monitor at startup as `run-NNN-adv` or `run-NNN-obs`
and published in `runtime/control/active.json`; other processes resolve the
active run from that file. The `current-run` sentinel never names a directory —
`config.run_file()` returns `None` rather than write to it.

## Scale and health

- 40 modules under `src/smartrim/` (src layout), plus the `tui/` (14 files) and
  `tools/` (3 files) subpackages; 45 test modules; the pytest suite passes with no
  external services required.
- 41 files in `docs/modules/`, one page per module, indexed by `FILE_LISTING.md`.
- Ruff-clean at line-length 100, target py313.
- The monitor is intentionally the one large module (1396 lines); everything it
  calls is separately testable, and `poll_once()` grows by hooks, not by
  features.
