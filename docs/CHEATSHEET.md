# SmartRim Full Game Session Workflow Cheatsheet

## 1. Setup & Installation (One-time)
```bash
# Install dependencies (Windows)
.\install.ps1

# Install dependencies (Linux/macOS)
./install.sh

# Manual install
python -m venv .venv
# Windows
.\.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate
pip install -e ".[dev]"

# Copy environment config
cp .env.example .env  # Linux/macOS
copy .env.example .env  # Windows

# Optional: Install dashboard deps
pip install -e ".[dashboard]"
```

## 2. Start Ollama & Models (Local LLM)
```bash
# Start Ollama server
smartrim ollama start

# Verify models available
ollama list

# Models used by SmartRim
# gemma4-e2b-rimworld (debrief, daily)
# qwen3-rimworld (chat, reflexion)
# llama3.2:1b-instruct-q4_K_M (daily fallback)
```

## 3. Start RimWorld + SmartRim Mod
1. Launch RimWorld with the SmartRim mod enabled
2. Start a new colony game (or load an existing one)
3. The SmartRim mod JSON-RPC API runs on `http://localhost:8788/`; set `MOD_URL` in `.env` only if you need a different loopback address
4. Keep the generated bearer token in `~/.smartrim/mod-token.txt` available to both the mod and Python (or set `SMARTRIM_MOD_TOKEN` / `SMARTRIM_MOD_TOKEN_FILE`)

## 4. Run the SmartRim Monitor (During Game Session)
```bash
# Start monitor with adviser ON (default) - Windows
smartrim monitor start

# Start monitor with adviser ON - Linux/macOS
smartrim monitor start

# Start monitor in OBSERVE-ONLY mode (no pauses/advice) - Windows
smartrim monitor start --observe-only

# Start monitor in OBSERVE-ONLY mode - Linux/macOS
smartrim monitor start --observe-only
```

### Monitor Controls (CLI)
```bash
# Check reflex status (kill switch, dry-run, pause, lock, human-action deferral)
python -m smartrim.cli reflex status

# Pause reflex actions for 1 in-game day
python -m smartrim.cli reflex pause

# Resume reflex actions early
python -m smartrim.cli reflex resume
```

### Manual Daily Advice
```bash
# Trigger daily advice manually
python -m smartrim.say_daily

# Trigger specific slot
python -m smartrim.say_daily --slot morning
python -m smartrim.say_daily --slot evening
```

## 5. Dashboard (Optional Monitoring)
```bash
# Start dashboard - Windows
smartrim dashboard

# Start dashboard - Linux/macOS
smartrim dashboard

# Direct launch (opens on the Command Center view)
streamlit run src/smartrim/dashboard.py
```

## 6. Post-Game Analysis (After Session Ends)
```bash
# Generate debrief bundle for a run (positional run id)
python -m smartrim.debrief_bundle <run-id>

# Or generate bundle for the active run
python -m smartrim.debrief_bundle

# Run local LLM analysis on the bundle
python -m smartrim.debrief_llm --run <run-id>
python -m smartrim.debrief_llm --run <run-id> --model gemma4-e2b-rimworld

# Or analyze a specific bundle file (positional)
python -m smartrim.debrief_llm runtime/<run>/debriefs/<run>.bundle.md
```

### Candidate Lessons & Promotion
```bash
# Promote candidate lessons from a debrief (interactive)
python -m smartrim.situation promote runtime/<run>/candidates/<run>-<timestamp>.jsonl

# Validate lessons after promotion
python -m smartrim.situation validate

# Rebuild SQLite index
python -m smartrim.situation reindex

# View lesson lineage for a run
python -m smartrim.situation lineage <run-id>
```

## 7. Maintenance & Utilities
```bash
# Run tests
python -m pytest
python -m pytest -q

# Linting & formatting
python -m ruff check
python -m ruff check --fix
python -m ruff format --check
python -m ruff format

# Wiki cache updates
python -m smartrim.wiki fetch
python -m smartrim.wiki convert

# Replay harness (for testing)
python -m smartrim.replay --help
```

## 8. Key Environment Variables (.env)
| Variable | Default | Purpose |
|----------|---------|---------|
| MOD_URL | http://localhost:8788/ | SmartRim mod JSON-RPC endpoint |
| MOD_DELAY | 0.15 | Throttle between SmartRim mod calls |
| SMARTRIM_DATA_DIR | checkout root | Writable `memory/` + `schemas/` root; required for wheel installs |
| POLL_INTERVAL | 30 | Monitor poll interval (seconds) |
| REFLEX_KILL | 1 | 0 to permit the action gate to proceed, 1 to refuse autonomous writes |
| REFLEX_DRY_RUN | 1 | 0 to allow actual SmartRim mod writes |
| REFLEX_PAUSE | 1 | 0 to ignore the `reflex pause` switch |
| SAY_DAILY_HOURS | 6,18 | Hours for in-game status messages |
| SAY_DAILY_USE_LLM | 0 | 1 to use LLM for daily advice |
| LLM_PROVIDER | ollama | ollama/openai/anthropic/nvidia |
| LLM_MODEL_DEBRIEF | gemma4-e2b-rimworld | Model for debrief analysis |
| LLM_MODEL_REFLEXION | qwen3-rimworld | Model for planner turns |
| TASK_BOARD | 0 | 1 enables the Phase 4 planner board |
| COUNSELOR_MODE | off | off / counselor advice / gated direct_control |
| RUN_DAYS | 11 | Run length for evaluation protocol |

See `.env.example` for the full list.

## 9. Full Workflow Summary
1. **Setup**: Install deps, configure .env, start Ollama
2. **Game Start**: Launch RimWorld + SmartRim mod, start a new colony
3. **Monitor**: Run start-monitor.ps1 (adviser on), let it observe and advise
4. **Play**: Play normally — the adviser pauses urgent alerts when reflex is not handling them; observe-only mode never pauses or advises
5. **End Session**: Let run complete (11 days) or end manually
6. **Debrief**: Generate bundle -> Run local LLM debrief -> Review response
7. **Promote**: Promote candidate lessons -> Validate -> Lessons persist for future runs
