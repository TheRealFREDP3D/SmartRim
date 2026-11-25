# SmartRim — Architecture Overview

## The shape of the system

```
                    ┌──────────────────────────────────────────────┐
                    │                 RimWorld                      │
                    │   (the game process, paused or running)       │
                    └───────────────────┬──────────────────────────┘
                                        │  MCP tools, called in-game
                    ┌───────────────────▼──────────────────────────┐
                    │        RimMolt MCP server (localhost:8787)   │
                    │   JSON-RPC 2.0 over HTTP, tools/list + call   │
                    └───────────────────┬──────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │              smartrim.mcp_client.McpClient        │
              │        retries read-only calls, throttles them    │
              └─────────────────────────┬─────────────────────────┘
                                        │
              ┌─────────────────────────▼─────────────────────────┐
              │        smartrim.registry.CapabilityRegistry       │
              │   introspected catalog + memory/capability_policy  │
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

### 1. The game boundary (RimMolt + `mcp_client`)

RimMolt is a RimWorld mod that exposes the game as MCP tools. SmartRim never
touches the game process, the save file, or memory: it can only ask RimMolt to do
things, and RimMolt applies its own confirm/review/refusal gates to anything
destructive. Two independent safety layers, one of which SmartRim does not own.

`McpClient` is a dumb transport: JSON-RPC 2.0 over HTTP, with retries classified
by the registry and a throttle between calls so the sidecar cannot flood the
game. Everything interesting happens above it.

### 2. The capability registry (`registry.py`)

The registry is the single place that knows what tools exist and what may be done
with them. It is built by introspecting `tools/list` once at monitor startup and
cached to `runtime/control/catalog.json` so tests, the dashboard and offline
processes work without a server.

Policy resolution is ordered and explicit — `forbid` outranks the read
convention, so a read-prefixed name cannot sneak past a forbid-listed tool:

| Order | Verdict | Meaning |
|---|---|---|
| 1 | `forbid` | In `memory/capability_policy.yaml`'s forbid list — refused (session-level ops such as `save_game`, `load_game`) |
| 2 | `read` | Name matches the read convention (`get_`, `list_`, `read_`, `inspect_`, `search_`, `find_`, plus `help`, `learning_helper`, `entity_codex`, `room_graph`, `screenshot`) — always allowed |
| 3 | `allow` | In the allow list — writes may execute live |
| 4 | `dry-run` | Everything else — the call becomes an *intent* and nothing is sent |

On the live 1.6 catalog that resolves to **114 tools: 48 read, 12 allow,
49 dry-run, 5 forbid**. Reads are classified by convention rather than by hand so
that new server tools are reachable (or safely inert) immediately. The catalog's
own `category` field is `null` for every tool in the cache
(`runtime/control/catalog.json`), so no per-category count is verifiable.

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
