# dashboard.py — Streamlit Monitoring Dashboard

Web UI for monitoring, advice browsing, lessons, run history, debriefs, and the
capability surface.

## Tabs
| Tab | Function | Data Source |
|-----|----------|-------------|
| Command Center | `command_center_body()` | Live SmartRim mod state + `runtime/<run>/` |
| Live Monitor | `live_monitor_tab()` | SmartRim mod `state.summary`, alerts, `runtime/<run>/alerts/current.json` |
| Capability Surface | `capabilities_tab()` | SmartRim mod capability catalog + policy overlay, recipe store, `capabilities/pending/`, `tasks.json` |
| Survey | `survey_tab()` | `runtime/<run>/surveys/day-*.json` (+ `.txt` ASCII) |
| Blueprints | `blueprints_tab()` | `memory/blueprints/` |
| Timelapse | `timelapse_tab()` | `runtime/<run>/timelapse/` |
| Advice Browser | `advice_browser_tab()` | `runtime/<run>/advice.jsonl` |
| Lesson Explorer | `lesson_explorer_tab()` | `memory/lessons.jsonl` |
| Run History | `run_history_tab()` | `runtime/*/end.json` |
| Debrief Viewer | `debrief_viewer_tab()` | `runtime/<run>/debriefs/*.md` |

## Data Loading (cached)
| Function | Cache TTL | Source |
|----------|-----------|--------|
| `load_current_alerts()` | 10s | `runtime/<run>/alerts/current.json` |
| `load_all_advice()` | 60s | `runtime/<run>/advice.jsonl` |
| `load_lessons()` | 60s | `memory/lessons.jsonl` |
| `load_runs_metadata()` | 60s | `runtime/*/end.json` |
| `load_run_snapshots(run_id)` | 60s | `runtime/<run>/snapshots/day-*.json` (numeric day sort) |
| `load_debriefs()` | 60s | `runtime/<run>/debriefs/*.md` |
| `load_reflex_actions()` | 10s | `runtime/<run>/actions.jsonl` |
| `load_capability_registry()` | — | live SmartRim mod catalog → `runtime/control/catalog.json` |
| `load_capability_recipes()` | — | `memory/capabilities/recipes/*.yaml` |
| `load_capability_proposals()` | — | `memory/capabilities/pending/*.yaml` |
| `load_reflex_whitelist()` | — | `memory/capabilities/reflex.yaml` |
| `load_task_board()` | — | `runtime/<run>/tasks.json` |
| `record_edit(kind, id, fields, actor, note)` | — | appends to `runtime/control/memory-edits.jsonl` |
| `load_edits(limit=50)` | — | the memory edit trail |
| `load_latest_survey()` / `load_surveys()` / `load_survey_text()` | — | `runtime/<run>/surveys/day-*.json` / `.txt` |
| `get_live_game_state()` | — | SmartRim mod `state.summary` |

The loaders live in `data.py` (UI-framework-free), so the TUI reuses them and
`tests/test_dashboard_capabilities.py` exercises them without Streamlit.
`load_run_snapshots()` sorts with `data._snapshot_day_key()`, which reads the
leading integer out of the in-game date string (`"10th of Septober, 5500"` →
`10`) rather than sorting alphabetically, so day-10 no longer lands before day-9.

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
- **Edit any lesson** through `lesson_store.update_lesson` — the store that owns
  the file, so the write is validated and leaves a trail

## Blueprints
- Counts, a section filter, and each layout's own ASCII map with its legend
- Two-step helped/failed judging, and **edit** title / description / tags /
  notes / kind / outcome / section
- The map, legend, bounds and provenance are evidence and stay read-only: a UI
  must not rewrite what the agent actually saw

## ASCII rendering
Every grid (Survey tab, Blueprints tab, and the CLI's `--ascii` companions)
renders through `ascii_block()`:

- a **pinned monospace stack** — `Consolas` first (ships with Windows), then
  Cascadia/Courier/DejaVu/Liberation/Menlo, then the generic `monospace`. The
  generic is last on purpose: if the pinned faces are missing, the browser picks
  a proportional default and the grid silently becomes unreadable.
- `white-space: pre`, `letter-spacing: 0`, `line-height: 1.15` — so characters
  stay square and rows stay aligned.
- HTML-escaped, and `overflow-x: auto` — a wide layer scrolls instead of
  wrapping.
- `st.code()` is deliberately *not* used for grids: its font stack is what made
  them render wrong. `tests/test_dashboard_ascii.py` pins this so it cannot
  silently regress.

## Auto-refresh
The Command Center tab is a `@st.fragment(run_every=...)` — its refresh interval is
selectable (`0/5/10/30`s, `0` disables it), so only that tab re-renders and the rest
of the page keeps its state. Older suggestions to "consider Streamlit fragments" are
implemented.

## Editing committed memory
Both edits go through the store that *owns* the file (`lesson_store`,
`blueprints`), never through the dashboard:

- the merged record is **validated before anything is written** — the lesson
  schema, or the blueprint's section/kind/outcome enums — so a bad edit leaves
  the file untouched;
- only operator-owned fields are offered. A lesson's id, outcome counters and
  source-run lineage, and a blueprint's ASCII/legend/bounds/provenance, are
  refused (`not editable: ...`);
- every successful edit is appended to `runtime/control/memory-edits.jsonl` with
  the actor, the changed fields and an optional note, because these files are
  git-reviewed and the learning loop reads them.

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
  `load_capability_registry()`, which prefers the live SmartRim mod catalog and
  falls back to `runtime/control/catalog.json`; with neither it reports *not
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

## Write access and rendering safety
- Dynamic values interpolated into raw HTML are escaped through
  `dashboard_security.escape_html()`; static CSS/templates remain trusted HTML.
- Mutations are guarded at their executable boundaries by
  `dashboard_security.authorize_mutation()`. Writes require a loopback Streamlit
  bind and `SMARTRIM_DASHBOARD_TOKEN`, supplied as a Bearer header or the
  password-masked sidebar session field.
- `SMARTRIM_DASHBOARD_ALLOW_REMOTE=1` is required for authenticated non-loopback
  writes. Missing/ambiguous configuration fails closed while read-only views
  remain available.
- `data.py` readers retry transient JSON failures and skip malformed JSONL lines,
  so concurrent partial writes do not abort the whole UI.

## Launch
```bash
pip install -e ".[dashboard]"
streamlit run src/smartrim/dashboard.py --server.address=127.0.0.1
# or
.\start-dashboard.ps1
```

## Notes
- Ten tabs; the tab order in `main()` is Command Center, Live Monitor, Capability
- Ten tabs; the tab order in `main()` is Command Center, Live Monitor, Capability
  Surface, Survey, Blueprints, Timelapse, Advice Browser, Lesson Explorer, Run
  History, Debrief Viewer