# SmartRim Full Workflow — New User Guide

## Prerequisites Check

You already have:
- ✅ Python 3.11+ (venv exists at `.venv/`)
- ✅ Dependencies installed (`.venv/` exists)
- ✅ SmartRimMod built (in `SmartRimMod/`)
- ✅ `.env` configured

---

## Step 1: Install the SmartRim Mod in RimWorld

The mod is in `SmartRimMod/` — you need to deploy it to RimWorld's Mods folder.

**Windows (default Steam install):**
```powershell
# The mod expects to be at:
# %USERPROFILE%\AppData\LocalLow\Ludeon Studios\RimWorld by Ludeon Studios\Mods\SmartRimMod
```

**Option A — Symlink (recommended, survives game updates):**
```powershell
# Run as Administrator
New-Item -ItemType SymbolicLink -Path "$env:USERPROFILE\AppData\LocalLow\Ludeon Studios\RimWorld by Ludeon Studios\Mods\SmartRimMod" -Target "C:\Users\fred\Desktop\SmartRim\SmartRimMod"
```

**Option B — Copy:**
```powershell
Copy-Item -Recurse -Force "C:\Users\fred\Desktop\SmartRim\SmartRimMod" "$env:USERPROFILE\AppData\LocalLow\Ludeon Studios\RimWorld by Ludeon Studios\Mods\"
```

---

## Step 2: Enable the Mod in RimWorld

1. Launch **RimWorld**
2. Go to **Mods** → search "SmartRim" → enable it
3. **Restart RimWorld** when prompted
4. Load or create a **colony** (the mod only activates when a colony is loaded)

---

## Step 3: Verify Mod is Running (port 8788)

Once a colony is loaded, the mod exposes a JSON-RPC endpoint at `http://localhost:8788/`.

Test it:
```powershell
cd C:\Users\fred\Desktop\SmartRim
.\.venv\Scripts\python.exe -c "
from smartrim.mod_client import ModClient
client = ModClient(url='http://localhost:8788/', delay=0, max_retries=1)
print(client.call('mod.health'))
print(client.call('counselor.mode.get'))
"
```

**Expected output:**
```
{'ok': True, 'version': '0.2.0', ...}
{'ok': True, 'mode': 'off', ...}
```

If you get connection errors → mod not enabled or colony not loaded.

---

## Step 4: First Monitor Run (Observe-Only Mode)

Start the monitor **without** adviser/reflex actions — just snapshots and surveys:

```powershell
cd C:\Users\fred\Desktop\SmartRim
smartrim monitor start --observe-only
```

**What this does:**
- Creates a run directory: `runtime/run-001-obs/`
- Polls colony state every 30s (`POLL_INTERVAL=30`)
- Writes snapshots to `runtime/run-001-obs/snapshots/`
- **No** advice, **no** reflex actions, **no** pauses

**Output you'll see:**
```
Checking SmartRim mod connectivity... [OK]
Starting reflex monitor (adviser OFF: observe only, no pause, no advice)...
Monitor started (PID 12345). Runtime: runtime\run-001-obs
Log: runtime\control\monitor.log
Stop with: smartrim monitor stop
```

---

## Step 5: Verify Snapshots Are Being Written

In another terminal:
```powershell
cd C:\Users\fred\Desktop\SmartRim
ls runtime\run-001-obs\snapshots\
```

You should see JSON files like `snapshot-0001.json`, `snapshot-0002.json`, etc.

Peek at one:
```powershell
cat runtime\run-001-obs\snapshots\snapshot-0001.json | .\.venv\Scripts\python.exe -m json.tool
```

---

## Step 6: Stop the Observe-Only Monitor

```powershell
cd C:\Users\fred\Desktop\SmartRim
smartrim monitor stop
```

---

## Step 7: Run with Adviser ON (Advice Mode)

Now start the monitor **with** advice (but still no reflex actions — those are gated by `REFLEX_KILL=1`):

```powershell
cd C:\Users\fred\Desktop\SmartRim
smartrim monitor start
```

**Output:**
```
Starting reflex monitor (adviser ON)...
Monitor started (PID 12346). Runtime: runtime\run-002-adv
```

This creates `runtime/run-002-adv/` and will:
- Classify situations every poll
- Retrieve lessons from `memory/lessons.jsonl`
- Write advice records to `runtime/run-002-adv/advice.jsonl`
- Push advice to the SmartRim in-game UI when the mod is connected
- Write reflex/planner audits to `runtime/run-002-adv/actions.jsonl` when actions are evaluated/executed
- Log debriefs to `runtime/run-002-adv/debriefs/` when a debrief is generated

---

## Step 8: Inspect Advice

When advice is generated:
1. The monitor writes an advice record to `runtime/run-002-adv/advice.jsonl`
2. If the SmartRim mod UI is available, the advice is also pushed to the in-game counselor/advice surfaces
3. Outcome tracking is recorded back into the advice log as the run progresses

Check advice log:
```powershell
Get-Content runtime\run-002-adv\advice.jsonl | Select-Object -Last 1
```

For a readable view, open the dashboard (`smartrim dashboard`) or inspect the JSONL directly.

---

## Step 9: Enable Reflex Actions (Layer 2 — Optional)

**⚠️ Only after you're comfortable with advice mode!**

Reflex actions are whitelist-driven and gated by kill switches, dry-run, human-action deferral, preconditions, and capability policy. The shipped reflex whitelist contains 15 actions, but **live game writes are still limited by the current SmartRim mod supported catalog/policy** (currently only `say` and `set_speed` are allow-listed live writes; unsupported tools fail closed or remain dry-run).

| Variable | Default | Purpose |
|----------|---------|---------|
| `REFLEX_KILL` | `1` (ON) | Master kill switch — set `0` to opt in |
| `REFLEX_DRY_RUN` | `1` (ON) | Log would-be actions without game writes |
| `REFLEX_PAUSE` | `1` (ON) | Honor `cli reflex pause` (1 in-game day) |

**To observe reflex intent (dry-run first):**
```powershell
$env:REFLEX_KILL = "0"
$env:REFLEX_DRY_RUN = "1"
smartrim monitor start
```

Watch the log:
```powershell
Get-Content runtime\control\monitor.log -Wait -Tail 50
```

You'll see lines like:
```
[REFLEX DRY-RUN] Would execute: order_pawn(pawn=Bob, job=Doctor)
```

**To allow live execution for supported, policy-allowed writes:**
```powershell
$env:REFLEX_DRY_RUN = "0"
# REFLEX_KILL=0 already set
smartrim monitor start
```

Only actions whose tools are supported by the current mod catalog and allowed by `memory/capability_policy.yaml` can execute live; everything else is blocked or dry-run.

---

## Step 10: Useful CLI Commands

| Command | Purpose |
|---------|---------|
| `smartrim monitor status` | Check monitor/run status |
| `smartrim session status` | Show run state and next action |
| `python -m smartrim.cli reflex status` | Check reflex state |
| `python -m smartrim.cli reflex pause` | Pause reflex for 1 in-game day |
| `python -m smartrim.cli reflex resume` | Resume reflex early |
| `python -m smartrim.say_daily` | Generate daily advice manually |
| `python -m smartrim.situation validate` | Validate lessons |
| `smartrim dashboard` | Launch Streamlit dashboard |

---

## Step 11: Dashboard (Optional)

```powershell
cd C:\Users\fred\Desktop\SmartRim
pip install -e ".[dashboard]"
smartrim dashboard
```

Opens at `http://localhost:8501` by default. The dashboard includes Command Center, Live Monitor, Capability Surface, Survey, Blueprints, Timelapse, Advice Browser, Lesson Explorer, Run History, and Debrief Viewer.

---

## 📁 Key Directories to Know

```
memory/              # Persistent, committed
  lessons.jsonl      # Learned lessons (append-only)
  phases.md          # Evaluation phases
  capabilities/      # Reflex/recipes/proposals
  capability_policy.yaml
  wiki/              # Cached wiki pages

runtime/             # Gitignored, per-run
  control/           # PID, logs, locks, active.json
  run-NNN-obs/       # Observe-only runs
  run-NNN-adv/       # Adviser runs
    snapshots/       # Colony state per poll
    advice.jsonl     # Advice records + outcomes
    actions.jsonl    # Reflex/planner action audit
    tasks.json       # Planner task board (when enabled)
    alerts/          # Alert artifacts
    debriefs/        # LLM debriefs/bundles
    end.json         # Run summary
```

---

## 🛑 Stopping Everything

```powershell
smartrim monitor stop
```

---

## ✅ Quick Checklist for First Successful Run

- [ ] Mod symlinked/copied to RimWorld Mods folder
- [ ] Mod enabled in RimWorld Mods menu
- [ ] RimWorld restarted
- [ ] Colony loaded (mod only activates with a colony)
- [ ] `mod.health` returns `ok: true`
- [ ] `smartrim monitor start --observe-only` starts without errors
- [ ] Snapshots appear in `runtime/run-NNN-obs/snapshots/`
- [ ] `smartrim monitor start` (adviser ON) writes advice to `advice.jsonl`
- [ ] Advice is visible in the dashboard and/or in-game counselor UI