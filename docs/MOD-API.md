# SmartRim Mod API

The SmartRim in-game mod exposes colony state and guarded UI/control methods through
a local JSON-RPC 2.0 endpoint:

- **URL:** `http://localhost:8788/`
- **Transport:** HTTP POST with a JSON request body
- **Authentication:** `Authorization: Bearer <token>`
- **Token file:** `~/.smartrim/mod-token.txt` by default

The mod creates or reuses the token file when it starts. Python reads the same
file through `config.MOD_TOKEN_FILE`; `SMARTRIM_MOD_TOKEN` can supply the token
directly, and `SMARTRIM_MOD_TOKEN_FILE` can override the file location.

## Request and response

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "state.summary",
  "params": {}
}
```

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "ok": true,
  "result": {
    "tick": 12345,
    "date": "1st of Aprimay, 5500",
    "colonists": {"total": 3, "downed": 0, "dead": 0, "avgMood": 0.72},
    "resources": {"food": 24, "medicine": 8, "silver": 120},
    "threats": 0,
    "biome": "TemperateForest",
    "tile": 12345,
    "storyteller": "CassandraClassic",
    "difficulty": "unknown"
  }
}
```

Failures use `ok: false` and an `error` string. HTTP-level failures use a non-2xx
status and the same error envelope. Methods that require a loaded map return
`No map loaded` when no colony is active.

## Python clients

`src/smartrim/mod_client.py` provides the authenticated transport:

```python
from smartrim.mod_client import ModClient

client = ModClient("http://localhost:8788/")
healthy, error = client.ping()
summary = client.get_summary()
pawns = client.get_pawns()
client.show_message("SmartRim: food is low.")
```

`src/smartrim/game_client.py` provides `SmartRimClient`, the tool-style adapter
used by the monitor, capability registry, recipes, dashboard, and CLI. Its
catalog is explicit and versioned in code. Unknown tools and unsupported writes
fail closed; there is no fallback game transport.

Set `MOD_URL=http://localhost:8788/` in `.env` to use the loopback hostname
explicitly. `ModClient.call(method, params)` is the generic JSON-RPC entry point.
It throttles requests, assigns request ids under a lock, and retries only methods
listed in `READ_METHODS`; write methods are attempted once.

## Registered methods

| Group | Methods | Purpose |
|---|---|---|
| Health | `mod.health`, `mod.version`, `mod.heartbeat` | Version, map/server state, and main-thread liveness |
| State | `state.summary`, `state.pawns` | Colony summary and colonist details |
| State | `state.bills`, `state.stockpiles` | Production bills and stockpile contents |
| State | `state.quests`, `state.research`, `state.factions` | Quests, research progress, and faction relations |
| Native state | `state.alerts`, `state.map`, `state.resources` | Active alerts/history, map metadata, and resource counts |
| Native state | `state.zones`, `state.things` | Zones and filtered map things |
| Native state | `state.architect`, `state.power` | Architect designators and power-grid status |
| Time | `time.now`, `time.set_speed` | Read game time; pause or unpause |
| Gameplay | `game.build`, `game.designate` | Place build blueprints and apply game designators |
| Gameplay | `game.assign_building`, `game.do_thing_action`, `game.draft`, `game.order_pawn` | Building assignment, gizmo actions, drafting, and right-click orders |
| Gameplay | `game.add_bill`, `game.list_bills` | Add and read production bills |
| Gameplay | `game.rename_zone`, `game.set_stockpile_filter`, `game.set_stockpile_priority`, `game.set_growing_zone` | Zone naming, storage filters/priority, and crop choice |
| Gameplay | `game.set_work_priority`, `game.set_research`, `game.manage_gear` | Work tab, research project, and equip/wear orders |
| Reads | `game.inspect_thing`, `game.get_area`, `game.list_unmanaged_items`, `game.room_graph`, `game.get_resource_readout` | Thing details, ASCII/summary renders, ground items, room graph, resource readout |
| Session | `game.list_windows`, `game.window_action`, `game.screenshot`, `game.save_game`, `game.read_letter`, `game.wait_for_event` | UI windows, screenshots, saves, letters, and running game time; `save_game` is `forbid` in the default policy |
| Counselor | `counselor.mode.get`, `counselor.mode.set` | Read or set `off`, `counselor`, or `full_auto` |
| Counselor | `counselor.advice.push`, `counselor.advice.get`, `counselor.advice.history` | Push advice with a stable `adviceId`, read latest, or read recent advice history for the continuous Advice Window |
| Counselor | `counselor.feedback`, `counselor.feedback.get` | Record or read `helpful`/`harmful`/`neutral` feedback (legacy) or v0.5.0 fact-check ratings where supported |
| Tasks | `tasks.push`, `tasks.push_planner`, `tasks.get`, `tasks.clear` | Push/read/clear planner tasks. Planner pushes replace the planner stream only; player/counselor tasks persist in the unified merged view. |
| Tasks | `tasks.player.add`, `tasks.player.update`, `tasks.player.list`, `tasks.player.accept`, `tasks.player.reject`, `tasks.player.dismiss`, `tasks.events.drain` | Player/counselor task lifecycle: create/list/update, accept/reject/dismiss, and drain lifecycle events for Python ingestion. |
| UI | `ui.show_message`, `ui.select_pawn`, `ui.highlight_thing` | Display messages and direct in-game attention |
| Reflex | `reflex.alert`, `reflex.status` | Push a reflex alert or read reflex status |
| Full-auto | `counselor.execute_plan`, `counselor.soft_limits` | Execute a bounded plan or inspect soft limits |
| Full-auto | `counselor.reset_human_input` | Reset the mod's human-input deferral tracker |

Treat an unknown method or missing result field as unavailable and degrade
gracefully.

## State contracts

All state queries run on RimWorld's main thread and return scalar/DTO data.

### `state.summary`

No parameters. Result keys:

- `tick`, `date`
- `colonists`: `{ total, downed, dead, avgMood }`
- `resources`: `{ food, medicine, silver }`
- `threats`, `biome`, `tile`, `storyteller`, `difficulty`

The summary is cached briefly in-game. Use `state.resources` and `state.pawns`
when full resource or colonist detail is required.

### `state.pawns`

No parameters. Returns `{ "pawns": [...] }`. Each pawn includes:

- Identity: `id`, `ThingID`, `name`, `age`
- Needs: `health`, `mood`, `rest`, `hunger` as fractions from `0` to `1`
- State: `drafted`, `downed`, `dead`, `carrying`, `job`
- Position: `x`, `z`
- Skills: `skills` keyed by skill def name with `{ level, passion }`, plus
  `topSkills` as display strings

`SmartRimClient.list_colonists` converts `health` and `mood` to percentages for
the sidecar's existing consumers.

### `state.bills`, `state.stockpiles`, `state.quests`, `state.factions`

- `state.bills` returns `{ "bills": [{ "recipe": "...", "suspended": false }] }`.
- `state.stockpiles` returns `{ "stockpiles": [{ "label": "...", "cells": 25, "items": { "Steel": 50 } }] }`.
- `state.quests` returns ongoing quests as `{ "quests": [{ "name": "..." }] }`.
- `state.factions` returns `{ "factions": [{ "name": "...", "defName": "...", "relation": "...", "goodwill": 0, "hostile": false }] }`.

### `state.research`

No parameters. Returns:

```json
{
  "current": null,
  "currentDefName": null,
  "progressPercent": 0,
  "available": [],
  "projects": []
}
```

Each project contains `defName`, `label`, `cost`, `baseCost`, `progress`,
`progressPercent`, `canStartNow`, `prerequisitesCompleted`, `finished`, and
`techLevel`. `available` is the subset whose `canStartNow` is true.

### `state.alerts`

Optional `limit`: integer from 1 to 100, default 20. The limit applies to recent
letters and recent messages. Returns:

```json
{
  "loaded": true,
  "tick": 12345,
  "activeAlerts": [],
  "activeLetters": [],
  "recentLetters": [],
  "recentMessages": []
}
```

Alert rows contain `type`, `label`, `priority`, and `explanation`. Letter rows
contain `id`, `defName`, `label`, `text`, and `tick`; message rows contain `id`,
`defName`, `text`, and `tick`.

### `state.map`

No parameters. Returns `loaded`, `name`, `biome`, `biomeLabel`, `sizeX`, `sizeZ`,
`size: [sizeX, sizeZ]`, `tile`, `mapIndex`, and `isPocketMap`.

### `state.resources`

No parameters. Returns `loaded`, `wealthTotal`, and `resources`. Each resource
row contains `defName`, `label`, and `count`. Every resource tracked by the map's
`ResourceCounter` is included, including zero counts.

### `state.zones`

No parameters. Returns `{ "loaded": true, "zones": [...] }`. Common zone fields
are `id`, `kind`, `type`, `label`, `x`, `z`, `cells`, `cellCount`, and `hidden`.
`kind` is `stockpile`, `growing`, or `other`.

Stockpile rows add `priority`, `fullPercent`, and an `items` object keyed by thing
def name. Growing rows add `plant`, `plantDefToGrow`, `allowSow`, and `allowCut`.

### `state.things`

Parameters:

- `category`: a lower-case `ThingCategory` name, or `all`, `blueprint`, `frame`,
  or `construction`
- `defName` / `def_name` / `def`: case-insensitive thing def filter
- `label`: case-insensitive label substring
- `faction`: `player`, `nonplayer`, `hostile`, or a faction def name
- `limit`: integer from 1 to 5000, default 100
- `nearX`, `nearZ`: optional integer coordinates, supplied together
- `radius`: optional non-negative integer distance filter used with near coordinates
- `summary`: boolean, default false

Normal results return `things`, `count`, `returned`, `limit`, and `truncated`.
Thing rows contain `id`, `def`, `defName`, `thingDefName`, `label`, `category`,
`x`, `z`, `mapIndex`, `stackCount`, `faction`, `hostile`, `drafted`, `downed`, and
`dead`.

With `summary: true`, `things` is replaced by `groups`. Group rows contain `def`,
`defName`, `label`, `category`, and the total `count`; the response also includes
`groupCount`. Summaries aggregate the complete filtered set before limiting the
returned group rows.

### `state.architect`

Optional `category`: an architect `DesignationCategoryDef.defName`, matched
case-insensitively. Returns `loaded`, the selected `category` or null,
`categories`, and `designators`.

Category rows contain `defName`, `label`, `order`, and `visible`. Designator rows
contain `type`, `label`, `description`, `category`, `buildDef`, `buildDefLabel`,
`disabled`, and `order`. `buildDef` is null for non-placement designators.
Dropdowns are flattened into their visible child designators.

### `state.power`

No parameters. Returns aggregate `current`, `requested`, `consumed`, `produced`,
and `storedEnergy`, plus the same grids in `grids` and `nets`.

Each grid contains `id`, `x`, `z`, `hasPowerSource`, `activePowerSource`,
`current`, `requested`, `consumed`, `produced`, `storedEnergy`,
`transmitterCount`, `connectorCount`, `batteryCount`, `consumerCount`,
`poweredConsumers`, and `unpoweredConsumers`.

## Gameplay contracts

These methods were added in API v3. `mod.health`'s `apiVersion` is `3` and its
`capabilities` list contains every method; a v2 mod cannot answer them, so
`SmartRimClient.verify_api` refuses to run against one.

### `game.get_area`

Accepts `minX`, `minZ`, `maxX`, `maxZ` (a rectangle; the whole map when omitted),
`render` (`summary` or `ascii`), `layer` (`terrain`, `fertility`, or `zones`),
`scale`, and `summary`.

ASCII renders return `grid` (north-first row strings), `ascii` (the same joined
by newlines), `bounds`, `orientation`, and `legend` (`char -> meaning`). The
`zones` layer letters each zone and names it in the legend, so a caller can
recover a named zone's cells. The `fertility` layer uses `.`, `+` (rich soil),
`=` (fertile), `-` (poor soil), `0` (rock), `~` (water), and `?` (fog). Summary
renders add `terrainSummary` (`defName -> cells`) and `thingGroups`
(`[{def, label, count}]`).

### `game.room_graph`

No parameters. Returns `nodes` (also mirrored as `rooms`) with `id`, `role`,
`outdoors`, `doorCount`, `cellCount`, `openRoofCount`, `touchesMapEdge`,
`temperature`, and `reachableFromOutside`, plus `problems` (e.g. a room with no
door). Outdoors is `Room.UsesOutdoorTemperature`, not "has no roof".

### `game.build`

`def` (a `ThingDef`), either `x`/`z` or `minX`/`minZ`/`maxX`/`maxZ`, optional
`fill` (`filled` default, `outline` for the perimeter), `stuff`, and `rot`
(defaults to the def's placing rotation). Returns `placed`
(`[{id, x, z}]`), `failed` (`[{x, z, reason}]`), the counts, and `footprint`.
A run with nothing placed is an error envelope naming the first reason.

### `game.designate`

`designator` (the `Designator` type name, e.g. `Designator_ZoneAdd_Growing`),
plus the same cell/rectangle arguments as `build`. Returns the number of cells
the designator accepted.

### `game.assign_building`

`id` (or `building`) identifies the building; `action` is `list`, `assign`, or
`unassign` (assign by default when `pawn` is supplied). `list` returns
`assigned` and `candidates` (each candidate carries `hasOtherAssignment`, from
`Pawn.ownership.OwnedBed`). Assign/unassign report `{id, pawn}`.

### `game.add_bill` / `game.list_bills`

`game.add_bill` takes `id` (work table), `recipe`, `repeatMode`
(`forever`, `repeatCount`, `targetCount`), and `count`/`targetCount`. It returns
the bill's unique id, recipe defName, table id, and repeat mode.
`game.list_bills` lists every work table's bills (`id`, `recipe`, `label`,
`suspended`, `workTableId`), optionally filtered by table `id`.

### `game.wait_for_event`

Runs game time until a new letter arrives or `maxGameHours` (0–24) elapses, then
applies `pause` (`always` default, `major`, or `never`). Returns `tick`,
`elapsedTicks`, `elapsedHours`, `event`, and `paused`. It resumes a paused game
first, so it is not a way to "wait" without advancing time.

## Time control

### `time.now`

No parameters. Returns `tick`, `tickAbs`, `date`, `hour`, `day`, `year`,
`quadrum`, and `season`.

### `time.set_speed`

Request:

```json
{"action": "pause"}
```

or:

```json
{"action": "unpause"}
```

Success response:

```json
{"ok": true, "result": {"paused": true}}
```

Only these two actions are accepted. Unpause restores the player's previous
speed through `TickManager.TogglePaused()`; arbitrary time speeds are not
exposed.

## Tasks and advice history

## Terminology (v0.5.0)

- **Advice**: a counselor/planner/reflex message or recommendation. A pushed advice item has a stable `adviceId`.
- **Candidate**: a proposed advice/task awaiting player triage (yellow, TTL). Phase 0 defines the lifecycle schema; UI/state transitions land in Phase 1+.
- **Active task**: player-accepted tracked work (red). Counts as player action engaged and must be reported to the active tasklist/metadata.
- **Fact-check**: player verification prompt after likely resolution (`Yes / No / Not sure / Later`), recorded as evidence for debrief; not a live lesson mutation.
- **Planner task**: task generated/pushed by the planner board. `tasks.push` / `tasks.push_planner` replaces only the planner snapshot.
- **Player/counselor task**: player-accepted or counselor-lifecycle task stored separately from planner tasks.

### `tasks.push` / `tasks.push_planner`

Params: `tasks` (array, required), `plan` (string, optional). Each task may include
`id`, `title`/`label`, `category`, `tier`/`priority`, `status`, `evidence`,
`action`, `rationale`, `done`, `source`, and lifecycle fields (`adviceId`, `state`,
`ttlSeconds`, `expiresAt`, `acceptedAt`, `resolvedAt`, `rating`, `reportedToTasklist`).

**Phase 1 behavior:** replaces only the **planner** task storage. Player/counselor tasks are preserved.

### `tasks.get`

No params. Returns merged view: `{ "tasks": [...], "count": N, "plannerCount": N, "playerCount": N, "plan": "...", "lastUpdateTick": N }`.

### `tasks.clear`

Params: `scope` (optional: `all`|`planner`|`player`, default `all`). Clears the requested task scope.

### `tasks.player.add`

Params: `task` object (or task fields at top level). Creates a player/counselor task. Returns `{ "added": true, "task": {...} }`.

### `tasks.player.update`

Params: `id` (or `taskId`) and `patch` (or task fields). Updates a player/counselor task. State transitions can set `acceptedAt`/`resolvedAt`. Returns `{ "updated": true, "task": {...} }`.

### `tasks.player.list`

Params: `state` (optional). Returns `{ "tasks": [...], "count": N }` for player/counselor tasks only.

### `tasks.player.accept`

Params: `id` (or `taskId`). Transitions a player/counselor task to `active`, sets `reportedToTasklist=true`, and records a lifecycle event. Returns `{ "updated": true, "task": {...} }`.

### `tasks.player.reject` / `tasks.player.dismiss`

Params: `id` (or `taskId`). Transitions a player/counselor task to `dismissed` and records a lifecycle event.

### `tasks.events.drain`

Params: `max` (int, optional, default 100). Drains and returns buffered task lifecycle events for Python ingestion: `{ "events": [...], "count": N, "remaining": N }`.

### `counselor.advice.history`

Params: `limit` (int, default 50, max 100). Returns
`{ "entries": [{ "adviceId", "message", "source", "tick", "timestamp" }], "total": N }`.

### `counselor.advice.push`

Params: `message` (string, required), `source` (string, optional), `tick` (int, optional), `adviceId` (string, optional; `advice_id` also accepted). Returns `{ "pushed": true, "adviceId": "..." }`. If `adviceId` is omitted, the mod generates one.

### `counselor.advice.get`

No params. Returns `{ "adviceId", "message", "source", "tick" }`.

## Tool-style adapter

`SmartRimClient` currently publishes these tool names:

- Reads: `get_status`, `get_conditions`, `list_colonists`, `get_alerts`,
  `get_resources`, `get_research`, `get_map`, `list_zones`, `list_things`,
  `get_pawn`, `get_quest`, `list_architect`, `list_power_grids`, `get_world`,
  `list_wildlife`
- Guarded writes: `say`, `set_speed`

The adapter composes RPCs where needed: for example, `get_status` combines
`state.summary` with `time.now`, and `get_world` combines `state.map` with
`state.factions`. Writes still pass through the capability registry's policy,
validation, precondition, and audit gates. Unsupported operations are rejected
rather than forwarded anywhere else.

## Safety boundaries

- The endpoint is loopback-only and requires the shared bearer token.
- Game-thread work is queued onto RimWorld's main thread.
- `time.set_speed` exposes only pause/unpause and verifies the resulting state.
- Full-auto plan execution remains subject to the mod's mode and soft-limit gates.
- Python-side reflex, planner, and CLI writes remain subject to SmartRim's kill
  switch, dry-run default, capability policy, preconditions, and audit log.
- Unsupported tools or writes fail closed; SmartRim is the only game transport.
