# dashboard.py — Streamlit Monitoring Dashboard

Web UI for monitoring, advice browsing, lessons, run history, debriefs, and the
capability surface.

## Tabs
| Tab | Function | Data Source |
|-----|----------|-------------|
| Command Center | `command_center_body()` | Live MCP + `runtime/<run>/` |
| Live Monitor | `live_monitor_tab()` | MCP `get_status`, `get_alerts`, `runtime/<run>/alerts/current.json` |
| Capability Surface | `capabilities_tab()` | `tools/list` + policy overlay, recipe store, `capabilities/pending/`, `tasks.json` |
| Survey | `survey_tab()` | `runtime/<run>/surveys/day-*.json` (+ `.txt` ASCII) |
| Advice Browser | `advice_browser_tab()` | `runtime/<run>/advice.jsonl` |
| Lesson Explorer | `lesson_explorer_tab()` | `memory/lessons.jsonl` |
| Run History | `run_history_tab()` | `runtime/*/end.json` |
| Debrief Viewer | `debrief_viewer_tab()` | `runtime/<run>/debriefs/*.md` |
| Timelapse | `timelapse_tab()` | `runtime/<run>/timelapse/` |

## Data Loading (cached)
| Function | Cache TTL | Source |
|----------|-----------|--------|
| `load_current_alerts()` | 10s | `runtime/<run>/alerts/current.json` |
| `load_all_advice()` | 60s | `runtime/<run>/advice.jsonl` |
| `load_lessons()` | 60s | `memory/lessons.jsonl` |
| `load_runs_metadata()` | 60s | `runtime/*/end.json` |
| `load_run_snapshots(run_id)` | 60s | `runtime/<run>/snapshots/{run_id}/day-*.json` |
| `load_debriefs()` | 60s | `runtime/<run>/debriefs/*.md` |
| `load_reflex_actions()` | 10s | `runtime/<run>/actions.jsonl` |
| `load_capability_registry()` | — | live `tools/list` → `runtime/control/catalog.json` |
| `load_capability_recipes()` | — | `memory/capabilities/recipes/*.yaml` |
| `load_capability_proposals()` | — | `memory/capabilities/pending/*.yaml` |
| `load_reflex_whitelist()` | — | `memory/capabilities/reflex.yaml` |
| `load_task_board()` | — | `runtime/<run>/tasks.json` |
| `load_latest_survey()` / `load_surveys()` / `load_survey_text()` | — | `runtime/<run>/surveys/day-*.json` / `.txt` |
| `get_live_game_state()` | — | MCP `get_status` |

## Live Monitor Tab
- Current game status (colonists, day, season, temp)
- Active alerts table (color-coded: urgent=red, warning=orange, info=blue)
- Resource gauges (food days, medicine, wealth)
- Colonist roster with health/mood bars

## Advice Browser
- Filter by run, trigger, severity
- Show linked lessons
- Outcome status badges

## Lesson Explorer
- Search/filter by tag, phase, threat
- Show confidence, application counts
- Edit not supported (edit JSONL directly)

## Run History
- Table of completed runs
- Metrics: days, colonists, stop reason, arm
- Click to view snapshots

## Debrief Viewer
- Render markdown debriefs
- Side-by-side LLM analysis if available

## Capability Surface
Renders what the sidecar can do as data — the same information
`python -m smartrim.cli capability` exposes, without leaving the dashboard:
- **Counts** — tools visible, may-write-live (`allow`), dry-run-only, forbidden.
- **Tool catalog** — filterable table (policy multi-select + name search) from
  `load_capability_registry()`, which prefers the live `tools/list` and falls
  back to `runtime/control/catalog.json`; with neither it reports *not
  available* rather than failing.
- **Declarative capabilities** — every recipe with its policy badge and tools.
- **Reflex whitelist** — every action with the registry's verdict per declared
  tool; an action whose tool is `forbid`ed shows as **⛔ gated**.
- **Pending capability proposals** — rationale, evidence, proposer and
  validation errors, plus a two-step (checkbox → button) promote/reject that
  calls the same `capability_store` functions the CLI calls. Promotion lands
  `policy: dry-run`, never `allow`.
- **Task board** — status counts and the ranked open tasks from `tasks.json`.

The four loaders live in `data.py` (UI-framework-free), so the TUI can reuse
them and `tests/test_dashboard_capabilities.py` can exercise them without
Streamlit.

## Launch
```bash
pip install -e ".[dashboard]"
streamlit run src/smartrim/dashboard.py
# or
.\start-dashboard.ps1
```

## Notes
- 532 lines with inline CSS
- **Bug**: `snapshots.sort(key=lambda x: x.get('day', ''))` — string sort breaks day_10 < day_9
- Consider extracting data layer, using Streamlit fragments for auto-refresh