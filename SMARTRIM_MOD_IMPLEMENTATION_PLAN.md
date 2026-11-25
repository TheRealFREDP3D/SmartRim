# SmartRim RimWorld Mod — Implementation Plan

**Project:** In-game RimWorld extension (mod) for SmartRim that surfaces LLM-digested summaries, colonist information, suggested task lists, and mode switching (Counselor / Full-Auto / Off).

**Date:** 2026-11-23  
**Status:** Design phase — ready for implementation

---

## 1. Architecture Overview

### 1.1 High-Level Design

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        RIMWORLD GAME (Unity)                            │
│  ┌─────────────────────────────────────────────────────────────────┐   │
│  │                    SMARTRIM MOD (C# / Harmony)                   │   │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐              │   │
│  │  │  Http API   │  │   UI Panel  │  │  Counselor  │              │   │
│  │  │  (port      │  │  (MainTab,  │  │   Pawn      │              │   │
│  │  │  8787/8788) │  │   Dialog)   │  │   (Thing)   │              │   │
│  │  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘              │   │
│  │         │                │                │                      │   │
│  │  ┌──────▼────────────────▼────────────────▼──────┐              │   │
│  │  │           GameCtl / EventHooks                │              │   │
│  │  │  (time control, incident hooks, save/load)    │              │   │
│  │  └───────────────────────────────────────────────┘              │   │
│  └─────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
                              │
                    HTTP / JSON-RPC / SSE
                              ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                    SMARTRIM PYTHON SIDECAR                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐   │
│  │  Monitor    │  │  Counselor  │  │   LLM       │  │  Memory     │   │
│  │  (polling,  │  │  LLM        │  │  (Ollama/   │  │  (lessons,  │   │
│  │   reflex)   │  │  (advice +  │  │   OpenAI/   │  │   journal)  │   │
│  │             │  │   actions)  │  │   Anthropic)│  │             │   │
│  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘   │
└─────────────────────────────────────────────────────────────────────────┘
```

### 1.2 Component Responsibilities

| Component | Language | Responsibility |
|-----------|----------|----------------|
| **SmartRimMod** (C#) | C# | HTTP API server, in-game UI (MainTab + Counselor Pawn), event hooks, time control, state serialization |
| **Python Sidecar** | Python | Polling loop, reflex checks, LLM integration (counselor_llm), lesson store, advice log |
| **MCP Bridge** | HTTP/JSON | Transport between mod and sidecar (reuses existing `mcp_client.py` + new `simple_mcp_server.py`) |
| **Dashboard** | Python/Streamlit | Optional external UI for operator (existing `dashboard.py`) |

---

## 2. Mod Integration (C# — RimWorld Side)

### 2.1 Project Structure

```
SmartRimMod/
├── SmartRimMod.csproj
├── Source/
│   ├── SmartRimMod.cs              # Mod entry point (Verse.Mod)
│   ├── Http/
│   │   ├── HttpServer.cs           # Kestrel/SimpleHttpServer on :8788
│   │   ├── RpcRegistry.cs          # JSON-RPC method registration
│   │   └── Methods/
│   │       ├── StateMethods.cs     # state.summary, state.pawns, state.stocks, etc.
│   │       ├── UiMethods.cs        # ui.gizmos, ui.press, ui.order, ui.draft, etc.
│   │       ├── CounselorMethods.cs # counselor.advice, counselor.mode, counselor.tasklist
│   │       └── TimeMethods.cs      # time.pause, time.speed, time.advance
│   ├── Ui/
│   │   ├── MainTabWindow_SmartRim.cs    # Main tab panel (colonist list, advice, task list)
│   │   ├── Dialog_CounselorAdvice.cs    # Detailed advice dialog
│   │   ├── CounselorPawn.cs             # Special pawn that shows counselor status
│   │   └── InspectPaneExtension.cs      # Adds SmartRim info to inspect pane
│   ├── Hooks/
│   │   ├── GameEventHooks.cs       # Incident, letter, mental break, downed hooks
│   │   └── SaveLoadHooks.cs        # Persist mode, counselor state across saves
│   ├── Components/
│   │   ├── SmartRimMapComponent.cs    # Per-map state (mode, last advice, task list)
│   │   └── SmartRimWorldComponent.cs  # Global state (LLM connection status)
│   ├── Defs/
│   │   ├── ThingDefs/
│   │   │   └── PawnKindDef_SmartRimCounselor.xml
│   │   ├── WorkTypeDefs/
│   │   │   └── (none — uses existing)
│   │   └── MainButtonDefs/
│   │       └── MainButtonDef_SmartRim.xml
│   └── Util/
│       ├── JsonUtil.cs             # JToken helpers
│       └── RenderUtil.cs           # Pawn/Thing/Room rendering to JSON
├── Properties/
│   └── AssemblyInfo.cs
└── About/
    ├── About.xml
    └── Preview.png
```

### 2.2 HTTP API Surface

**Port:** `8788` (distinct from RimMolt's 8787 — allows running alongside)

| Method | Description | Params |
|--------|-------------|--------|
| `state.summary` | Full colony overview (reuses rimagent Snapshot.ColonySummary) | `{}` |
| `state.pawns` | Colonist briefs with mood, health, job, skills | `{filter: "colonists\|all"}` |
| `state.pawn` | Full pawn detail (skills, traits, health, needs, gear, work, relations) | `{pawn: "id|name"}` |
| `state.stocks` | Resource counts (stored + loose) | `{category?, min?}` |
| `state.alerts` | Active alert bar entries with explanations | `{}` |
| `state.letters` | Letters on screen with choices | `{include_archived?}` |
| `state.threats` | Hostile pawns with positions, weapons, distance to home | `{}` |
| `state.research` | Current project, available, finished, benches | `{}` |
| `state.rooms` | Indoor rooms by role with stats | `{}` |
| `state.bills` | Bills on a work table | `{thing: "id"}` |
| `state.designations` | Map designations grouped by def | `{def?}` |
| `state.storage` | Stockpiles/shelves with priority & filters | `{}` |
| `state.areas` | Allowed areas (Home, animal pens, custom) | `{}` |
| `state.policies` | Available apparel/food/drug/reading policies | `{}` |
| `counselor.advice` | Get current LLM advice for colony | `{mode: "counselor\|direct_control"}` |
| `counselor.mode` | Get/set counselor mode | `{mode?: "off\|counselor\|direct_control"}` |
| `counselor.tasklist` | Get suggested task list (from LLM + reflex) | `{}` |
| `counselor.summary` | LLM-digested natural-language summary | `{}` |
| `ui.gizmos` | Buttons shown for selected thing/pawn | `{thing: "id"}` |
| `ui.press` | Press a gizmo by label or index | `{thing, label|i, target?}` |
| `ui.orders_at` | Right-click orders for pawn at cell/thing | `{pawn, at: [x,z]\|thingId}` |
| `ui.order` | Execute a right-click order | `{pawn, at, label|i}` |
| `ui.draft` | Draft/undraft pawn | `{pawn, drafted: bool}` |
| `ui.goto` | Move pawn to cell (drafts first) | `{pawn, cell: [x,z], draft?}` |
| `ui.attack` | Drafted attack order | `{pawn, target, melee?}` |
| `ui.job` | Give pawn specific job | `{pawn, job: "JobDef", target?, ...}` |
| `ui.cancel_job` | Interrupt pawn's current job | `{pawn}` |
| `ui.set_work` | Set work priorities (takes pawn out of steward) | `{pawn, priorities: {WorkType: 0-4}}` |
| `ui.set_schedule` | Set 24-char schedule string | `{pawn, hours}` |
| `ui.set_policies` | Set apparel/food/drug/reading/area/medical/hostility | `{pawn, ...}` |
| `ui.set_research` | Set current research project | `{def}` |
| `ui.add_bill` | Add bill to work table | `{thing, recipe, mode?, count?, ...}` |
| `ui.storage` | Edit stockpile/shelf settings | `{zone?, thing?, priority?, allow?, disallow?}` |
| `time.pause` | Pause the game | `{}` |
| `time.unpause` | Unpause at last speed | `{}` |
| `time.set_speed` | Set speed: pause/normal/fast/fastest | `{speed}` |
| `time.advance` | Advance N hours, pause after | `{hours, pause: "always\|never\|major"}` |
| `health.tend` | Tend a pawn's wounds | `{doctor, patient}` |
| `health.rescue` | Rescue downed pawn | `{rescuer, patient}` |

### 2.3 In-Game UI

#### 2.3.1 MainTabWindow_SmartRim (Main Button: "SmartRim")
- **Colonist Panel:** Table with Name, Mood, Health, Job, Top Skills, Traits, Weapon, Needs
- **Advice Panel:** Current LLM advice (counselor mode) or executing actions (direct_control)
- **Task List Panel:** Prioritized task list with checkboxes (human can mark done)
- **Mode Selector:** Radio buttons — Off / Counselor / Full-Auto (persisted per save)
- **LLM Status:** Connection indicator (green/yellow/red) + model name
- **Reflex Alerts:** Real-time urgent alerts (downed, mood break, raid, fire, predator)
- **Actions:** Buttons for "Pause on Threat", "Request Advice Now", "Save Colony"

#### 2.3.2 Counselor Pawn (Thing)
- Spawns as a special "Counselor" pawn kind (non-colonist, non-hostile)
- Shows floating icon above head indicating mode: ⚪ Off / 💡 Counselor / 🤖 Auto
- Clicking opens `Dialog_CounselorAdvice` with full detail
- Can be assigned to a "Counselor Desk" building for roleplay

#### 2.3.3 Inspect Pane Extension
- Adds SmartRim section to any pawn/thing inspect pane
- Shows: "SmartRim Advice" for that pawn, "Suggested Job", "Work Priority Recommendation"

### 2.4 Event Hooks (Critical for Reflex Layer)

```csharp
// GameEventHooks.cs — Harmony patches
[HarmonyPatch(typeof(IncidentWorker), "TryExecuteWorker")]
static void Postfix(IncidentParms parms, bool __result) {
    if (__result) Ledger.LogIncident(parms.def.defName, parms);
}

[HarmonyPatch(typeof(Pawn_HealthTracker), "MakeDowned")]
static void Postfix(Pawn pawn, DamageInfo? dinfo, Hediff hediff) {
    if (pawn.IsColonistPlayerControlled) Hooks.RaiseColonistDowned(pawn, hediff);
}

[HarmonyPatch(typeof(MentalStateHandler), "TryStartMentalState")]
static bool Prefix(MentalStateDef stateDef, bool __result) {
    if (__result && stateDef.IsAggro || stateDef.IsExtreme) Hooks.RaiseMentalBreak(pawn, stateDef);
    return true;
}

[HarmonyPatch(typeof(Storyteller), "CheckForStateChange")]
static void Postfix() { Hooks.CheckRaidWindow(); }

// Save/Load
[HarmonyPatch(typeof(Game), "ExposeData")]
static void Postfix(Game __instance) {
    Scribe_Values.Look(ref SmartRimMod.Settings.counselorMode, "counselorMode", CounselorMode.Counselor);
    Scribe_Values.Look(ref SmartRimMod.Settings.autoPauseOnThreat, "autoPauseOnThreat", true);
}
```

### 2.5 Map/World Components

```csharp
// SmartRimMapComponent.cs — per-map state
public class SmartRimMapComponent : MapComponent {
    public CounselorMode Mode = CounselorMode.Counselor;
    public bool AutoPauseOnThreat = true;
    public List<AdviceEntry> AdviceHistory = new();
    public List<TaskEntry> TaskList = new();
    public DateTime LastAdviceRequest = DateTime.MinValue;
    public string LastLLMSummary = "";
    
    public override void ExposeData() { ... }
    public override void MapComponentTick() {
        // Check reflex conditions every 250 ticks (~4 sec)
        if (Find.TickManager.TicksGame % 250 == 0) CheckReflexConditions();
    }
}

// SmartRimWorldComponent.cs — global state
public class SmartRimWorldComponent : WorldComponent {
    public bool LLMConnected = false;
    public string LLMModel = "";
    public DateTime LastLLMHeartbeat = DateTime.MinValue;
}
```

---

## 3. Python Sidecar Enhancements

### 3.1 Existing Modules (Reuse)

| Module | Purpose | Status |
|--------|---------|--------|
| `mcp_client.py` | JSON-RPC client with retry/throttle | ✅ Ready |
| `counselor_llm.py` | LLM counselor (counselor + direct_control modes) | ✅ Ready |
| `situation.py` | Situation classifier + lesson retrieval | ✅ Ready |
| `lesson_store.py` | SQLite + JSONL lesson stores | ✅ Ready |
| `monitor.py` | Polling loop, reflex checks, advice logging | ✅ Ready |
| `reflex_actor.py` | Guarded reflex actions (whitelist) | ✅ Ready |
| `advice_log.py` | Persistent advice log with outcomes | ✅ Ready |
| `debrief_llm.py` | LLM debrief analysis | ✅ Ready |

### 3.2 New/Modified Modules

#### 3.2.1 `mod_client.py` — SmartRim Mod HTTP Client
```python
"""HTTP client for SmartRim Mod API (port 8788)."""
class ModClient:
    def __init__(self, base_url: str = "http://localhost:8788"):
        self.base_url = base_url
        self.session = requests.Session()
    
    def call(self, method: str, params: dict | None = None) -> dict:
        # JSON-RPC 2.0 over HTTP POST
        ...
    
    # Convenience methods
    def state_summary(self) -> dict: ...
    def state_pawns(self, filter="colonists") -> dict: ...
    def state_pawn(self, pawn_id: str) -> dict: ...
    def counselor_mode(self, mode: str | None = None) -> dict: ...
    def counselor_advice(self, mode: str) -> dict: ...
    def counselor_tasklist(self) -> dict: ...
    def counselor_summary(self) -> dict: ...
    def time_pause(self) -> dict: ...
    def time_set_speed(self, speed: str) -> dict: ...
    def ui_press(self, thing: str, label: str, target=None) -> dict: ...
    # ... all other UI methods
```

#### 3.2.2 `mod_monitor.py` — Mod-Aware Monitor
- Extends `monitor.py` to use `ModClient` instead of `McpClient`
- Adds mode synchronization: reads `counselor.mode` from mod on startup, writes on change
- Adds task list synchronization: pushes LLM-generated task list to mod via `counselor.tasklist`
- Adds reflex alert push: sends urgent alerts to mod for in-game display

#### 3.2.3 `in_game_ui.py` — UI State Manager
```python
"""Manages in-game UI state via the mod."""
class InGameUI:
    def __init__(self, mod_client: ModClient):
        self.client = mod_client
    
    def push_advice(self, advice: CounselorResponse) -> None:
        """Send counselor advice to mod for display in MainTab."""
        ...
    
    def push_task_list(self, tasks: list[TaskEntry]) -> None:
        """Send prioritized task list to mod."""
        ...
    
    def push_reflex_alert(self, alert: dict) -> None:
        """Send urgent reflex alert to mod."""
        ...
    
    def push_summary(self, summary: str) -> None:
        """Send LLM-digested natural language summary."""
        ...
    
    def sync_mode(self, mode: str) -> None:
        """Sync counselor mode with mod (persists in save)."""
        ...
```

#### 3.2.4 `task_list.py` — Structured Task List
```python
"""Task list generation from LLM advice + reflex + situation."""
@dataclass
class TaskEntry:
    id: str
    title: str
    description: str
    priority: Literal["critical", "high", "medium", "low"]
    category: str  # "survival", "defense", "infrastructure", "production", "social"
    source: Literal["llm", "reflex", "lesson", "manual"]
    pawn_suggestion: str | None = None
    estimated_time: str | None = None  # "immediate", "soon", "this_day", "this_quadrum"
    completed: bool = False
    lesson_ids: list[str] = field(default_factory=list)

def generate_task_list(
    game_state: dict,
    situation: dict,
    counselor_response: CounselorResponse,
    reflex_alerts: list[dict],
    lessons: list[dict]
) -> list[TaskEntry]:
    ...
```

---

## 4. Data Flow

### 4.1 Polling Loop (Sidecar → Mod → Sidecar)

```
┌─────────────┐     HTTP GET /rpc      ┌─────────────┐
│  Sidecar    │ ─────────────────────► │    Mod      │
│  (Python)   │ ◄───────────────────── │  (C#)       │
└─────────────┘    state.summary       └─────────────┘
       │
       ▼
┌─────────────┐
│  Classify   │
│  Situation  │
└─────────────┘
       │
       ▼
┌─────────────┐     Background          ┌─────────────┐
│  Reflex     │ ─────────────────────►  │   LLM       │
│  Checks     │   (counselor_llm)       │  (Ollama)   │
└─────────────┘ ◄─────────────────────  └─────────────┘
       │                                      │
       ▼                                      ▼
┌─────────────┐                      ┌─────────────┐
│  Advice Log │                      │  Counselor  │
│  (JSONL)    │                      │  Response   │
└─────────────┘                      └─────────────┘
       │                                      │
       └──────────────┬───────────────────────┘
                      ▼
            ┌─────────────────┐
            │  InGameUI.push  │
            │  (to Mod)       │
            └─────────────────┘
```

### 4.2 Mode Switching Flow

```
User clicks "Full-Auto" in MainTab
         │
         ▼
┌─────────────────────┐
│  Mod: counselor.mode│
│  {mode: "direct_control"}  │
└─────────────────────┘
         │
         ▼ (persists in save via Scribe)
┌─────────────────────┐
│  Sidecar: reads     │
│  counselor.mode on  │
│  next poll          │
└─────────────────────┘
         │
         ▼
┌─────────────────────┐
│  Sidecar switches   │
│  COUNSELOR_MODE     │
│  env var + logic    │
└─────────────────────┘
```

### 4.3 Task List Flow

```
LLM Response (counselor_llm)
         │
         ▼
┌─────────────────────┐
│  task_list.py:      │
│  generate_task_list()│
└─────────────────────┘
         │
         ▼
┌─────────────────────┐
│  InGameUI.push_task │
│  _list()            │
└─────────────────────┘
         │
         ▼
┌─────────────────────┐
│  Mod: counselor.    │
│  tasklist           │
│  {tasks: [...]}     │
└─────────────────────┘
         │
         ▼ (UI updates MainTab Task List panel)
```

---

## 5. Mode Behavior Specification

### 5.1 Mode: OFF
| Aspect | Behavior |
|--------|----------|
| **LLM Calls** | None |
| **Reflex Checks** | Disabled |
| **Advice Display** | None |
| **Task List** | Empty |
| **Auto-Pause** | Never |
| **In-Game UI** | Shows "SmartRim: Off" status only |
| **Use Case** | Pure vanilla play, performance testing |

### 5.2 Mode: COUNSELOR (Advisory Only)
| Aspect | Behavior |
|--------|----------|
| **LLM Calls** | Every N polls (config `COUNSELOR_EVERY_POLLS`, default 10) + on urgent alert |
| **Reflex Checks** | Enabled (logs alerts, pushes to UI, auto-pauses if configured) |
| **Advice Display** | MainTab panel + Counselor Pawn dialog + Inspect pane |
| **Task List** | Generated from LLM recommendations + reflex alerts |
| **Auto-Pause** | On urgent alert if `AUTO_PAUSE_ON_THREAT=true` (default) |
| **Actions** | None executed — human clicks |
| **LLM Prompt** | `COUNSELOR_SYSTEM_PROMPT` (advisory, returns recommendations only) |
| **Use Case** | Player wants guidance but retains full control |

### 5.3 Mode: FULL_AUTO (Direct Control)
| Aspect | Behavior |
|--------|----------|
| **LLM Calls** | Every N polls + on urgent alert + on day roll |
| **Reflex Checks** | Enabled + can execute whitelisted reflex actions |
| **Advice Display** | MainTab panel shows "Executing: [action]" |
| **Task List** | LLM actions + reflex actions (auto-marked completing) |
| **Auto-Pause** | Only on critical failure or human request |
| **Actions** | LLM returns `tool` + `arguments` → executed via `ModClient` |
| **LLM Prompt** | `DIRECT_CONTROL_SYSTEM_PROMPT` (returns executable tool calls) |
| **Safety Gates** | |
| | • `REFLEX_KILL=0` required (env) |
| | • `REFLEX_DRY_RUN=0` required (env) |
| | • Whitelist in `reflex_actor.py` + `capability_policy.yaml` |
| | • Human action (ui.order, ui.draft, ui.build) defers auto for 60s |
| | • Max 30 tool calls per think step |
| | • `time.set_speed` pauses game after each action batch |
| **Use Case** | Hands-off colony, experimentation, long runs |

### 5.4 Mode Persistence
- Stored in save game via `SmartRimMapComponent.ExposeData()`
- Syncs on load: sidecar reads `counselor.mode` from mod on first poll
- UI radio buttons bind to mod state (source of truth)

---

## 6. Safety Constraints

### 6.1 Kill Switches (Environment Variables)

| Variable | Default | Description |
|----------|---------|-------------|
| `REFLEX_KILL` | `1` | `1` = all reflex/LLM actions disabled; `0` = enable |
| `REFLEX_DRY_RUN` | `1` | `1` = log intent only; `0` = execute MCP calls |
| `COUNSELOR_MODE` | `off` | `off` \| `counselor` \| `direct_control` |
| `AUTO_PAUSE_ON_THREAT` | `true` | Auto-pause on urgent reflex alert |
| `MAX_TOOL_CALLS_PER_STEP` | `30` | Hard limit per LLM think step |
| `HUMAN_ACTION_DEFER_SECONDS` | `60` | Defer auto actions after human input |

### 6.2 Action Whitelist (Capability Policy)

```yaml
# memory/capability_policy.yaml
allow:
  - ui.goto
  - ui.draft
  - ui.attack
  - ui.job
  - ui.set_work
  - ui.set_schedule
  - ui.set_policies
  - ui.set_research
  - ui.add_bill
  - ui.storage
  - ui.press
  - ui.order
  - time.set_speed
  - time.advance
  - health.tend
  - health.rescue
forbid:
  - ui.build
  - ui.designate
  - main_menu
  - select_scenario
  - select_storyteller
  - create_world
  - select_starting_site
  - start_game
  - edit_starting_pawn
  - save_game
```

### 6.3 Reflex Actor Guards (Existing)
- Every action has `alert_match` (which alerts trigger it)
- Every action has `preconditions` (game state must satisfy)
- Actions are idempotent where possible
- Dry-run by default logs `{dry_run: true, tool, arguments, policy}`

### 6.4 Human-in-the-Loop
- Any `ui.order`, `ui.draft`, `ui.build`, `ui.designate`, `ui.press` by human records timestamp in `last_human_action.json`
- Reflex/LLM actions deferred for `HUMAN_ACTION_DEFER_SECONDS` after human action
- MainTab shows "Human control active — auto deferred" banner

---

## 7. Testing Strategy

### 7.1 Unit Tests (C# — mod/Tests)
```csharp
// StateMethodsTests.cs
[Fact] void Summary_ReturnsColonyOverview() { ... }
[Fact] void Pawns_FiltersCorrectly() { ... }
[Fact] void Threats_IncludesHostilesWithDistance() { ... }

// SnapshotTests.cs
[Fact] void ColonySummary_IncludesAllFields() { ... }
[Fact] void PawnBrief_IncludesMoodHealthJob() { ... }

// HookTests.cs
[Fact] void ColonistDowned_RaisesHook() { ... }
[Fact] void MentalBreak_RaisesHook() { ... }
```

### 7.2 Unit Tests (Python — tests/)
```python
# test_mod_client.py
def test_mod_client_state_summary(mod_client_mock): ...
def test_mod_client_counselor_mode_sync(mod_client_mock): ...

# test_task_list.py
def test_generate_task_list_from_counselor(): ...
def test_generate_task_list_from_reflex(): ...

# test_in_game_ui.py
def test_push_advice_formats_correctly(): ...
def test_push_task_list_formats_correctly(): ...
```

### 7.3 Integration Tests (Requires RimWorld + Mod)
```python
# test_integration.py (marked @pytest.mark.integration)
def test_mod_server_starts():
    """Verify mod HTTP server responds on :8788/health"""

def test_counselor_mode_sync():
    """Switch mode in UI → sidecar picks up on next poll"""

def test_task_list_display():
    """Sidecar pushes task list → MainTab shows it"""

def test_reflex_alert_display():
    """Downed colonist → reflex alert → MainTab shows urgent"""

def test_counselor_advice_flow():
    """LLM advice → sidecar → mod → MainTab advice panel"""

def test_direct_control_execution():
    """COUNSELOR_MODE=direct_control → LLM action → executed in game"""
```

### 7.4 Test Fixtures
- `tests/fixtures/mod_state_summary.json` — mocked `state.summary` response
- `tests/fixtures/mod_pawns.json` — mocked `state.pawns` response
- `tests/fixtures/llm_counselor_response.json` — mocked LLM response
- `tests/fixtures/llm_direct_control_response.json` — mocked direct_control response

### 7.5 CI Pipeline
```yaml
# .github/workflows/ci.yml additions
- name: Build SmartRim Mod
  run: |
    cd .DEV/rimagent/mod && dotnet build -c Release
    cd ../mod-steward && dotnet build -c Release

- name: Run Mod Tests
  run: |
    cd .DEV/rimagent/mod/Tests && dotnet test
    cd ../../mod-steward/Tests && dotnet test

- name: Run Python Tests
  run: python -m pytest tests/ -x -q --tb=short
```

---

## 8. Implementation Phases

### Phase 1: Mod Foundation (Week 1-2)
- [ ] Create `SmartRimMod` C# project (target .NET 8, RimWorld 1.6)
- [ ] Implement `HttpServer` (Kestrel on :8788) + JSON-RPC registry
- [ ] Port `state.summary`, `state.pawns`, `state.pawn`, `state.alerts` from rimagent
- [ ] Add `counselor.mode` (get/set) with save/load persistence
- [ ] Build MainTab window with mode selector + status display
- [ ] Verify: mod loads, server responds, mode persists across save/load

### Phase 2: State API Completeness (Week 2-3)
- [ ] Implement remaining `state.*` methods (stocks, threats, research, rooms, bills, designations, storage, areas, policies, letters, factions, quests)
- [ ] Implement `ui.*` methods (gizmos, press, orders_at, order, draft, goto, attack, job, cancel_job, set_work, set_schedule, set_policies, set_research, add_bill, bill, storage)
- [ ] Implement `time.*` methods (pause, unpause, set_speed, advance)
- [ ] Add `counselor.advice`, `counselor.tasklist`, `counselor.summary`
- [ ] Verify: all methods return expected JSON, error handling works

### Phase 3: In-Game UI (Week 3-4)
- [ ] MainTab: Colonist table (sortable, filterable)
- [ ] MainTab: Advice panel (markdown rendering)
- [ ] MainTab: Task list panel (checkboxes, priority colors)
- [ ] MainTab: Reflex alerts banner (urgent styling)
- [ ] Counselor Pawn: ThingDef + spawn logic + click → Dialog
- [ ] Inspect Pane Extension: SmartRim section
- [ ] LLM Connection status indicator

### Phase 4: Sidecar Integration (Week 4-5)
- [ ] Create `mod_client.py` (HTTP client for mod API)
- [ ] Create `mod_monitor.py` (extends monitor.py for mod)
- [ ] Create `in_game_ui.py` (pushes advice/tasks/summary to mod)
- [ ] Create `task_list.py` (generates structured tasks)
- [ ] Wire into `counselor_llm.py` for both modes
- [ ] Add mode sync: sidecar reads/writes `counselor.mode`

### Phase 5: Reflex + LLM Loop (Week 5-6)
- [ ] Mod: Event hooks for downed, mental break, incident, raid window
- [ ] Mod: Push reflex alerts to sidecar via HTTP (or sidecar polls `state.alerts`)
- [ ] Sidecar: Reflex checks use mod state (predator near worker, food low, medicine low)
- [ ] Sidecar: LLM counselor runs at cadence, pushes advice + task list
- [ ] Sidecar: Direct control mode executes actions via `ModClient`

### Phase 6: Safety + Polish (Week 6-7)
- [ ] Implement capability policy (allow/forbid) in sidecar registry
- [ ] Add kill switch env var checks at startup
- [ ] Human action deferral (60s after human input)
- [ ] Auto-pause on threat (configurable)
- [ ] Dashboard tab for SmartRim (Live view of mode, advice, tasks)
- [ ] Documentation: README, mod settings guide, troubleshooting

### Phase 7: Testing + Release (Week 7-8)
- [ ] Unit tests (C# + Python)
- [ ] Integration tests (marked, run manually)
- [ ] Playtest: 3 colonies in each mode (Off, Counselor, Full-Auto)
- [ ] Measure: survival days, deaths, LLM token cost, action success rate
- [ ] Package mod for Steam Workshop (About.xml, Preview.png, versioning)

---

## 9. Reusable Patterns from rimagent

| Pattern | Source | Adaptation for SmartRim |
|---------|--------|-------------------------|
| **HTTP JSON-RPC Server** | `mod/Source/Server/*.cs` | Use Kestrel instead of custom; port 8788 |
| **Snapshot.ColonySummary** | `mod/Source/State/Snapshot.cs` | Direct port — comprehensive colony state |
| **PawnBrief / PawnHandle** | `Snapshot.cs` + `Engine/Render.cs` | Reuse for `state.pawns` and `state.pawn` |
| **Lookup (Thing/Pawn/Def by string)** | `Engine/Lookup.cs` | Essential for `ui.*` methods |
| **Coerce (JToken → Verse types)** | `Engine/Coerce.cs` | Handles `[x,z]`, thingId, defName uniformly |
| **Hooks (Manual Touch, Summary Contributors)** | `Server/Hooks.cs` | For human deferral + steward integration |
| **MainThreadQueue** | `Server/MainThreadQueue.cs` | All Verse work on main thread via queue |
| **Steward (Scorer + Stock + Orders)** | `mod-steward/Source/Steward/` | Optional: integrate if user has RimBridgeSteward |
| **Building Camera (ASCII Map)** | `Map/Ascii.cs` | Nice-to-have for `map.detail` tool |
| **Set-of-Mark Screenshot** | `Map/Annotate.cs` | Nice-to-have for `look` tool |
| **Config (YAML + local override)** | `config.yaml` + `config.local.yaml` | Already done in SmartRim `.env` |

---

## 10. Configuration Reference

### 10.1 Environment Variables (`.env`)
```bash
# Mod Connection
MOD_URL=http://localhost:8788
MCP_URL=http://localhost:8787          # RimMolt (fallback/legacy)

# Counselor Mode
COUNSELOR_MODE=counselor               # off | counselor | direct_control
COUNSELOR_EVERY_POLLS=10               # LLM cadence
AUTO_PAUSE_ON_THREAT=true

# Safety
REFLEX_KILL=1                          # 1=disable all actions
REFLEX_DRY_RUN=1                       # 1=dry-run only
MAX_TOOL_CALLS_PER_STEP=30
HUMAN_ACTION_DEFER_SECONDS=60

# LLM
LLM_PROVIDER=ollama
LLM_MODEL_DAILY=llama3.2:1b-instruct-q4_K_M
LLM_MODEL_DEBRIEF=gemma4-e2b-rimworld
OLLAMA_BASE_URL=http://localhost:11434

# Monitor
POLL_INTERVAL=30
RUN_DAYS=11
```

### 10.2 Mod Settings (In-Game, Saved Per Colony)
```xml
<!-- Exposed via Mod Settings menu -->
<SmartRimSettings>
  <counselorMode>Counselor</counselorMode>     <!-- Off | Counselor | FullAuto -->
  <autoPauseOnThreat>True</autoPauseOnThreat>
  <showCounselorPawn>True</showCounselorPawn>
  <llmModelDisplay>gemma4-e2b-rimworld</llmModelDisplay>
  <adviceVerbosity>Normal</adviceVerbosity>    <!-- Minimal | Normal | Verbose -->
</SmartRimSettings>
```

---

## 11. Risks & Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| RimWorld API changes (1.6 → 1.7) | Medium | High | Abstract Verse calls behind `Engine` namespace; test on unstable branch |
| Mod conflicts (Harmony patches) | Medium | Medium | Use unique prefix `SmartRim.`; test with popular mods (Vanilla Expanded, RimMolt) |
| LLM hallucination → bad actions | High | High | Strict whitelist, dry-run default, human deferral, max 30 calls/step |
| Performance (UI + HTTP + polling) | Low | Medium | Cache state.summary (5s); async HTTP; UI virtualization for colonist table |
| Save corruption from mod data | Low | Critical | Use `Scribe_Values`/`Scribe_Collections`; test save/load extensively |
| LLM cost (tokens) | Medium | Medium | Daily summary only; cache situation; compress context; use small model for counselor |

---

## 12. Success Metrics

| Metric | Target |
|--------|--------|
| Mod loads without errors | 100% |
| All `state.*` methods return valid JSON | 100% |
| Mode switch (UI ↔ sidecar) latency | < 2 polls (60s) |
| Task list update latency | < 5s after LLM response |
| Reflex alert display latency | < 10s after event |
| Colony survival (Counselor mode) | > 50% reach day 20 |
| Colony survival (Full-Auto mode) | > 30% reach day 20 |
| LLM token cost per colony day | < 50k tokens |
| Human action deferral works | 100% (no auto action within 60s of human input) |

---

## 13. Appendix: File Map

### New C# Files (SmartRimMod/Source/)
```
SmartRimMod.cs
Http/HttpServer.cs
Http/RpcRegistry.cs
Http/Methods/StateMethods.cs
Http/Methods/UiMethods.cs
Http/Methods/CounselorMethods.cs
Http/Methods/TimeMethods.cs
Http/Methods/HealthMethods.cs
Ui/MainTabWindow_SmartRim.cs
Ui/Dialog_CounselorAdvice.cs
Ui/CounselorPawn.cs
Ui/InspectPaneExtension.cs
Hooks/GameEventHooks.cs
Hooks/SaveLoadHooks.cs
Components/SmartRimMapComponent.cs
Components/SmartRimWorldComponent.cs
Util/JsonUtil.cs
Util/RenderUtil.cs
Defs/ThingDefs/PawnKindDef_SmartRimCounselor.xml
Defs/MainButtonDefs/MainButtonDef_SmartRim.xml
```

### New Python Files (src/smartrim/)
```
mod_client.py
mod_monitor.py
in_game_ui.py
task_list.py
```

### Modified Python Files
```
monitor.py           # Add mod-aware polling, mode sync
counselor_llm.py     # Ensure both modes work with ModClient
config.py            # Add MOD_URL, AUTO_PAUSE_ON_THREAT
cli.py               # Add mod-* commands for testing
```

### Test Files
```
tests/test_mod_client.py
tests/test_task_list.py
tests/test_in_game_ui.py
tests/test_integration.py (marked @pytest.mark.integration)
.DEV/rimagent/mod/Tests/StateMethodsTests.cs
.DEV/rimagent/mod/Tests/SnapshotTests.cs
.DEV/rimagent/mod/Tests/HookTests.cs
```

---

## 14. Next Steps

1. **Approve this plan** — confirm scope, timeline, priorities
2. **Create C# project** — `dotnet new classlib -n SmartRimMod -f net8.0` in `.DEV/smartrim-mod/`
3. **Add RimWorld references** — `RimWorld.Data`, `Verse`, `Harmony`, `Newtonsoft.Json`, `Microsoft.AspNetCore.Server.Kestrel`
4. **Implement Phase 1** — HTTP server + state.summary + counselor.mode + MainTab
5. **Iterate** — weekly check-ins, adjust based on playtesting

---

*This plan draws heavily from the rimagent architecture (Zorrobyte, MIT) and the SmartRim sidecar design. All C# patterns are adapted from `rimagent/mod/Source/`; all Python patterns from `src/smartrim/`. The mod is designed to run alongside RimMolt (port 8788 vs 8787) and integrate with the existing SmartRim Python sidecar.*