# SmartRim Mod Implementation Plan

## Overview
Replace the RimMold MCP server with a simpler read-only MCP server and add LLM counselor integration (counselor mode for recommendations, direct_control mode for executing actions). Build a RimWorld mod (SmartRimMod) that surfaces in-game information, LLM-digested summaries, task lists, and mode switching (Off/Counselor/Full-Auto).

---

## Phase 0: Project Setup ✅ COMPLETE

- [x] **0.1** Create `SmartRimMod/` directory in project root (tracked in repo)
- [x] **0.2** Scaffold C# class library: `dotnet new classlib -n SmartRimMod -f net472`
- [x] **0.3** Add RimWorld 1.6 assembly references (Assembly-CSharp, UnityEngine, Verse, Harmony)
- [x] **0.4** Configure `.csproj` for RimWorld mod (output to `Assemblies/`, copy Defs)
- [x] **0.5** Create `About/About.xml` with mod metadata
- [x] **0.6** Create `README.md` with inspirations section (reference implementations in `/.DEV`)

**Deliverable**: `SmartRimMod/` project structure with build configuration.

---

## Phase 1: Core Vertical Slice (1.6 / net472) 🔄 IN PROGRESS

**Goal**: Prove the architecture end-to-end — mod loads, server responds, mode persists, sidecar syncs.

### 1.1 HTTP Server (HttpListener on :8788) ✅
- Thin request queue draining on main thread (MainThreadQueue pattern)
- JSON-RPC dispatcher with `{ok:bool, result?, error?}` envelope

### 1.2 RPC Registry ✅
- Method group registration: `state`, `counselor`, `time`, `ui`

### 1.3 Map/World Components with Scribe Persistence ✅
- `SmartRimMapComponent`: per-map state, `CounselorMode`, cached summary
- `SmartRimWorldComponent`: global settings, `ServerEnabled`

### 1.4 `counselor.mode` GET/SET with Persistence ✅
- Modes: `off` | `counselor` | `full_auto`
- Saved via Scribe in Map/World components

### 1.5 `state.summary` Endpoint ✅
- Colony snapshot: pawns, resources, threats, mood, power, time
- Cached 500 ticks (~10s)
- Reuses Snapshot patterns: `Lookup`, `Coerce`, `ColonySummary`

### 1.6 `state.pawns` Endpoint ✅
- Colonist list with health, mood, needs, skills, current job

### 1.7 Additional State Methods ✅
- `state.bills`, `state.stockpiles`, `state.quests`, `state.research`, `state.factions`

### 1.8 Time & UI Methods ✅
- `time.now`, `time.speed`
- `ui.show_message`, `ui.select_pawn`, `ui.highlight_thing`, `ui.open_tab`

### 1.9 Harmony Patches ✅
- Inject Map/World components on `FinalizeInit`
- Stop server on `PlayDataLoader.ClearAllPlayData`

### 1.10 MainTabWindow_SmartRim ✅
- Mode selector (radio: Off / Counselor / Full-Auto)
- Connection status indicator (green/yellow/red, auto-retry)
- Colonist summary (count, avg mood, downed, sick)
- Advice area with "Open Dialog" button

### 1.11 Dialog_CounselorAdvice ✅
- Advice history with filter tabs (All / Counselor / Full-Auto / Reflex)
- Scrollable entries with timestamps, source badges, execute buttons

### 1.12 InspectPaneExtension_SmartRim ✅
- Right-click colonist → "SmartRim: Advise" button
- Requests pawn-specific advice via `counselor.advice.for_pawn`

### 1.13 Defs ✅
- `MainTabDefs/MainTabDefs.xml` — registers MainTab
- `InspectPaneExtensionDefs/InspectPaneExtensionDefs.xml` — registers inspect extension

### 1.14 Integration Verification ⏳ PENDING
- [ ] Build: `dotnet build SmartRimMod/SmartRimMod.csproj -c Release` (requires `RimWorldDir`)
- [ ] Install to RimWorld Mods folder (via `CopyToMods` target with `RimWorldModsDir`)
- [ ] Enable mod, start game
- [ ] Verify:
  - [ ] Mod loads without errors (check `Player.log`)
  - [ ] Server responds on `:8788` to `state.summary` and `counselor.mode.get`
  - [ ] Mode persists across save/load
  - [ ] Python sidecar connects, reads/writes mode

**Milestone M1**: Vertical slice green → proceed to Phase 2.

---

## Phase 2: Expanded State Surface & UI Polish

**Prerequisites**: Phase 1.14 verified

- [ ] **2.1** Polish MainTab: resource gauges, threat alerts panel, research progress
- [ ] **2.2** Add heartbeat/SSE endpoint for real-time connection status
- [ ] **2.3** Add `mod.health` endpoint (version, RW version, connected, last_summary, mode)
- [ ] **2.4** Fix InspectPaneExtension: Harmony patch to inject into `IInspectPane` (Def-based not in 1.6 Core)
- [ ] **2.5** Add structured logging prefixes for cross-log correlation

---

## Phase 3: Reflex Hooks & Event Integration

**Prerequisites**: Phase 2 complete

- [ ] **3.1** Implement `GameEventHooks` for: pawn downed, raid arrival, fire, mental break, quest timeout
- [ ] **3.2** Create `reflex.alert` endpoint (push or long-poll) for urgent events
- [ ] **3.3** Add capability policy enforcement in mod (reject actions not in allow-list)
- [ ] **3.4** Wire human-action deferral (60s after player order) in event hooks
- [ ] **3.5** Add correlation IDs to all attempted vs executed actions

---

## Phase 4: Python Sidecar Integration (Mod-Aware)

**Prerequisites**: Phase 1.14 verified, Phase 3 complete

- [ ] **4.1** Create `src/smartrim/mod_client.py` — async HTTP client for mod API (retries, timeouts)
- [ ] **4.2** Create `src/smartrim/mod_monitor.py` — mod-aware polling loop (replaces MCP dependency)
- [ ] **4.3** Create `src/smartrim/in_game_ui.py` — pushes advice/tasks to mod via `ui.*` methods
- [ ] **4.4** Create `src/smartrim/task_list.py` — structured task generation (LLM + reflex + lessons merged)
- [ ] **4.5** Update `src/smartrim/monitor.py` to use `mod_client` when mod detected
- [ ] **4.6** Update `src/smartrim/counselor_llm.py` to include lesson context in prompts
- [ ] **4.7** Add `counselor.mode` sync: sidecar polls mode, respects it for every action

**Milestone M2**: Advisory loop green — sidecar pushes advice to mod, MainTab displays it.

---

## Phase 5: Learning Pipeline (Advice → Debrief → Lessons)

**Prerequisites**: Phase 4 complete

- [ ] **5.1** Define advice entry schema with full debrief context (situation snapshot hash, mode, reflex triggers, human overrides, outcome)
- [ ] **5.2** Enhance `advice_log` (JSONL) with correlation IDs and outcome tracking
- [ ] **5.3** Implement `debrief_llm` — post-run LLM analysis producing structured lessons
- [ ] **5.4** Create `lesson_store` (SQLite) with embedding-based retrieval
- [ ] **5.5** Wire lesson retrieval into `counselor_llm.py` (context injection for next run)
- [ ] **5.6** Add player feedback UI: mark advice helpful/harmful/neutral → lesson quality signal

**Milestone M3**: Learning loop green — lessons from debrief improve next-run advice.

---

## Phase 6: Full-Auto Execution & Safety Hardening

**Prerequisites**: Phase 5 complete, kill switches verified

- [ ] **6.1** Implement `counselor.execute_plan` endpoint (batched, max 30 calls, pause between)
- [ ] **6.2** Add soft limits: daily action budget, actions since human input
- [ ] **6.3** Enforce capability policy on every tool call (defense in depth)
- [ ] **6.4** Add structured logging with correlation IDs across C# and Python
- [ ] **6.5** Implement "explain this advice" button → short LLM debrief of last recommendation

**Milestone M4**: Full-Auto safe — autonomous actions logged, bounded, explainable.

---

## Phase 7: Dashboard, Observability & Polish

**Prerequisites**: Phase 6 complete

- [ ] **7.1** Add Streamlit dashboard tab: live mode, latest advice, task list, lesson hit-rate
- [ ] **7.2** Export task list / advice history as JSONL for offline analysis
- [ ] **7.3** Golden-path integration scripts (fixed seed/save) for CI verification
- [ ] **7.4** Documentation: mod installation, configuration, mode guide, lesson system

**Milestone M5**: Ship-ready — dashboard, docs, golden-path tests green.

---

## Phase 8: 1.7 / net10.0 Compatibility (Optional Future)

**Prerequisites**: Phase 7 complete, RimWorld 1.7 stable

- [ ] **8.1** Create conditional compilation / separate `net10.0` target
- [ ] **8.2** Swap `HttpListener` for modern server (Kestrel/Watson)
- [ ] **8.3** Update RimWorld assembly references for 1.7
- [ ] **8.4** Verify all phases work on 1.7

---

## Key Architectural Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| **Target framework** | .NET Framework 4.7.2 (RW 1.6) | RW 1.6 still on 4.7.2; Kestrel/net8.0 won't load |
| **HTTP server** | `HttpListener` + main-thread queue | Framework-compatible, simple, proven pattern |
| **RimBridge reuse** | Full reimplementation shaped around SmartRim's core loop | Steal patterns (MainThreadQueue, Lookup/Coerce, Snapshot, RPC registry), not feature parity |
| **Counselor Pawn** | **Removed** — MainTab + Dialog + InspectPane only | Cleaner, no ThingDef/spawn conflicts, lower surface |
| **Mode source of truth** | Mod (saved via Scribe) + sidecar polls/syncs | Robust, survives save/load |
| **Port** | 8788 (mod) vs 8787 (RimMolt) | Coexistence |
| **Safety defaults** | `REFLEX_KILL=1`, `REFLEX_DRY_RUN=1`, whitelist, 60s human deferral | Defense in depth |

---

## Safety Gates (Never Disable in Code)

- `REFLEX_KILL=1` — Kill switch for all reflex actions
- `REFLEX_DRY_RUN=1` — Default dry-run mode
- Capability policy whitelist (`capability_policy.yaml`) — Single source of truth
- Human action deferral (60s) — Pause reflex after player input
- Mode gating — Full-Auto only when explicitly set

---

## File Structure

```
SmartRimMod/                          # Tracked in repo
├── SmartRimMod.csproj                # net472, RimWorld refs, Newtonsoft.Json
├── About/About.xml                   # Mod metadata
├── Source/
│   ├── SmartRimMod.cs                # Entry, HttpListener, RPC registry
│   ├── HarmonyPatches.cs             # Component injection, server cleanup
│   ├── SmartRimMapComponent.cs       # Per-map state + mode persistence
│   ├── SmartRimWorldComponent.cs     # Global settings
│   ├── StateMethods.cs               # state.* endpoints
│   ├── CounselorMethods.cs           # counselor.mode.get/set
│   ├── TimeMethods.cs                # time.* endpoints
│   ├── UiMethods.cs                  # ui.* endpoints
│   ├── MainTabWindow_SmartRim.cs     # MainTab UI
│   ├── Dialog_CounselorAdvice.cs     # Advice history dialog
│   └── InspectPaneExtension_SmartRim.cs # Inspect pane button
├── Defs/
│   ├── MainTabDefs/MainTabDefs.xml
│   └── InspectPaneExtensionDefs/InspectPaneExtensionDefs.xml
└── UI/Icons/SmartRim.png             # Placeholder icon

.DEV/                                 # NOT tracked — reference only
├── RimSage/                          # MCP server for RimWorld source search
├── rimagent/                         # Reference patterns (MainThreadQueue, etc.)
└── ...                               # Other reference mods

src/smartrim/                         # Python sidecar (existing)
├── mod_client.py         (Phase 4)
├── mod_monitor.py        (Phase 4)
├── in_game_ui.py         (Phase 4)
├── task_list.py          (Phase 4)
├── counselor_llm.py      (existing)
├── monitor.py            (existing)
└── ...
```

---

## Environment Variables Required

| Variable | Purpose | Example |
|----------|---------|---------|
| `RimWorldDir` | Path to RimWorld install (parent of `RimWorldWin64_Data`) | `C:\Games\RimWorld` |
| `RimWorldModsDir` | Path to RimWorld Mods folder | `C:\Games\RimWorld\Mods` |

---

## Next Action

Set environment variables and build:

```powershell
$env:RimWorldDir = "C:\Path\To\RimWorld"
$env:RimWorldModsDir = "C:\Path\To\RimWorld\Mods"
dotnet build SmartRimMod/SmartRimMod.csproj -c Release
```

Then enable mod in RimWorld and verify Phase 1.14 checklist.