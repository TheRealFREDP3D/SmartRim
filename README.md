# SmartRim

SmartRim is a safety-gated RimWorld sidecar. It observes colony state through the
SmartRim in-game mod's JSON-RPC API on `localhost:8788`, keeps a persistent lesson
store, and advises (or pauses) on threats. Reflex, planner, and counselor writes
are disabled or dry-run unless an operator explicitly arms them. Unsupported
operations fail closed; the current adapter publishes only `say` and `set_speed`
as guarded writes.

---

```mermaid
flowchart LR
    RW[RimWorld + SmartRim mod<br/>JSON-RPC on localhost:8788]
    MC[ModClient]
    MON[Monitor + situation classifier]
    REG[Capability registry + policy gate]
    ACT[Reflex / planner / counselor]
    MEM[(Lessons + runtime artifacts)]
    RW <-->|authenticated HTTP POST| MC
    MC --> MON --> REG --> ACT
    MON --> MEM
```

---

The **SmartRim mod** runs inside RimWorld and exposes colony state plus guarded UI
and control methods over a loopback JSON-RPC 2.0 endpoint at
`http://localhost:8788/`. Python connects with `ModClient`; no external game bridge
is required. See [docs/MOD-API.md](docs/MOD-API.md) for authentication, request
examples, and available methods.

## Inspirations

SmartRim draws on RimWorld mod and automation patterns such as main-thread queues,
HTTP listeners, and colony-management agents. Reference implementations in `/.DEV`
are for development only and are not part of the repository.

---

## Getting started

Editable installation is the recommended development and full-feature setup.
A wheel contains the Python package and dashboard icons, but deliberately does
not install mutable lesson/wiki/capability data into `site-packages`. To use a
wheel, set `SMARTRIM_DATA_DIR` to a writable directory containing `memory/` and
`schemas/` (for example, a checkout or a copied data directory).

1. Install Python 3.11+.
2. Run the installer (creates a venv automatically if none exists):
   - **Windows**: `.\install.ps1`
   - **Linux/macOS**: `./install.sh`
3. Copy `.env.example` to `.env` and adjust values.
4. Start RimWorld with the SmartRim mod enabled; its JSON-RPC API listens on `localhost:8788`.
5. Run tests: `python -m pytest`
6. Validate lessons: `python -m smartrim.situation validate`
7. Start the reflex monitor:
   - `smartrim monitor start` (adviser on) or `smartrim monitor start --observe-only`
   - Stop/status: `smartrim monitor stop` / `smartrim monitor status`
   - The monitor displays a daily status + advice message in-game at configured hours (default: 6am and 6pm).
   - Configure hours via `SAY_DAILY_HOURS` env var (e.g., `SAY_DAILY_HOURS=6,12,18` for 3 messages/day).
   - Manual trigger: `python -m smartrim.say_daily` or `python -m smartrim.say_daily --slot evening`.
8. (Optional) Start the Streamlit dashboard (now opens on the **Command Center** view):
   - First install dashboard dependencies: `pip install -e ".[dashboard]"`
   - `smartrim dashboard` (or `streamlit run src/smartrim/dashboard.py --server.address=127.0.0.1`)
   - Read-only rendering works without credentials. Mutations require a loopback bind and
     `SMARTRIM_DASHBOARD_TOKEN` (enter it in the sidebar's password field or send a Bearer
     header). Remote writes additionally require `SMARTRIM_DASHBOARD_ALLOW_REMOTE=1`.
   - 10 views: Command Center, Live Monitor, **Capability Surface**, **Survey**, **Blueprints**,
     Timelapse, Advice Browser, Lesson Explorer, Run History, Debrief Viewer.
   - The **Capability Surface** tab is the registry as a review surface: the explicit
     supported-tool catalog with its policy verdict, the shipped recipes, the reflex whitelist with
     each action's per-tool gate, the pending capability proposals (promote/reject with a
     confirm step), and the planner's task board.
   - The **Survey** tab shows what the agent believes the base looks like: the ASCII layers
     it captured (coarse overview + a fine rectangle), the legend, and the rooms / defense /
     freezer / resources / power / task sections - plus the spatial findings those sections
     produced. A colony survey can also be taken by hand with
     `python -m smartrim.cli survey --ascii` (add `--save` to persist the artifact).

9. (Optional) Start the terminal UI (TUI):
   - First install TUI dependencies: `pip install -e ".[tui]"` (or `pip install textual`)
   - `smartrim` or `smartrim tui` (also `python -m smartrim.tui`)
   - Keyboard-driven, 8 views (Command Center, Live Monitor, Advice, Lessons, Runs, Debriefs,
     Timelapse, Workflow), auto-refreshes every 10s (configurable via `TUI_REFRESH`).
   - The Command Center auto-refreshes (configurable in the sidebar) and is designed to
     sit on a second monitor next to the game: alert banner, vitals, colonist cards,
     resources, current advice, reflex log, and quick actions.
10. (Optional) Timelapse of the colony:
   - Captures a screenshot twice a day (default 6am & 6pm, configurable via
     `TIMELAPSE_HOURS`) when the monitor is running (`TIMELAPSE_ENABLED=1`).
   - Manual capture: `python -m smartrim.timelapse capture`
   - Build an animated GIF: `python -m smartrim.timelapse build`
   - View in the dashboard's **Timelapse** tab (capture now / build GIF / browse frames).
11. (Optional) Start the desktop notifier for pop-up alerts even when you are not focused on the terminal
    or looking at the second screen:
   - `smartrim notify`
   - Or one-shot: `python -m smartrim.notify --once`
12. Layer 2 reflex actor (opt-in): the shipped whitelist has 15 actions, including
    combat/fire response, beds, walls, stockpiles, power, food, work priorities,
    gear, rescue, treatment, and research. Defaults are fail-closed:
    `REFLEX_KILL=1` disables autonomous writes and `REFLEX_DRY_RUN=1` records
    intents only. Live execution requires both `REFLEX_KILL=0` and
    `REFLEX_DRY_RUN=0`, an allowed registry policy, passing preconditions, no
    recent human action, and no operator pause. Use
    `python -m smartrim.cli reflex pause|resume|status` to manage the one-in-game-day pause.
    **Gotcha:** python-dotenv never overrides variables already set in the shell - a stale
   `$env:REFLEX_KILL=1` from an earlier session silently beats `.env` (this happened; the
   monitor now logs `Reflex resolved from env: ...` at startup - check it).
   - `python -m smartrim.cli reflex status` - show kill/dry-run/pause/lock/human-action state
   - `python -m smartrim.cli reflex pause` - suspend reflex actions for one in-game day (cleared on day roll)
   - `python -m smartrim.cli reflex resume` - clear the pause early
   - Human actions (`order_pawn`, `build`, `designate` via CLI) are recorded to
     `runtime/control/last_human_action.json` and defer reflexes for 60 seconds.
   - Reflex actions are audited to `runtime/<run>/actions.jsonl` (gitignored) and never touch
     `advice_log` or `auto_pauses`.
13. (Optional) Phase 4 planner task board: set `TASK_BOARD=1` in `.env`. The monitor keeps a
    deduped, auto-resolving board at `runtime/<run>/tasks.json`, reflects on it every
    `PLANNER_EVERY_POLLS` polls (default 6) using `LLM_MODEL_REFLEXION`, and says the resulting
    plan in-game once per day-roll or top-task change (it replaces `SAY_THOUGHTS`, not adds to
    it). A turn's writes go through the same `registry.dispatch` gate as the reflex layer:
    `REFLEX_KILL=0` and `REFLEX_DRY_RUN=0`, capped at `PLANNER_DISPATCH_BUDGET` per turn, and
    never when the human acted in the last 60s. With no LLM available the planner falls back to
    the deterministic gap ranker, so the board works offline. See `docs/modules/tasks.py.md`.
14. (Optional) Phase 5 tool-maker loop: when a gap has no capability, the planner *proposes* a
    recipe into `memory/capabilities/pending/` — schema-validated against the live catalog and
    inert until a human promotes it with
    `python -m smartrim.cli capability list|validate|promote|reject`. See
    `docs/modules/capability_store.py.md`.

## Layout

- `src/smartrim/` - Python package: monitor, situation, lesson_store, outcomes, evaluate,
  debrief (+ `debrief_bundle`, `debrief_llm`, `ab_debrief`), pipeline, llm, wiki, reflex_actor,
  reflex_preconditions, registry, recipes, capability_store, tasks, survey, blueprints, counselor,
  cli, data, dashboard, config, mod_client, game_client, say_daily, quests, replay, advice_log,
  action_ledger, event_cause, eval_models, chat, notify, promote, protocol, runmarker, timelapse,
  logging_config, and the `tui/` + `tools/` subpackages. Module pages: `docs/modules/`.
- `schemas/` - JSON schemas for lessons, advice, snapshots, and run-end markers
- `docs/local_llm/ollama/` - Modelfiles for the tuned Ollama models (`gemma4-e2b-rimworld`, `qwen3-rimworld`)
- `memory/` - durable knowledge base (lessons.jsonl, wiki cache, phases, rubrics, and the
  `capabilities/` store); runtime state lives in `runtime/`
- `tests/` - pytest suite
- `*.ps1` / `*.sh` - Cross-platform installer and launcher scripts
- `scratchpad/` - optional one-off scripts (gitignored; create if needed)

## Wiki cache

The cleaned markdown in `memory/wiki/*.md` is what the LLM reads and is tracked
in git. Raw HTML scrapes live in `memory/wiki/raw/` (gitignored) and exist only
to re-scrape or re-convert:

```bash
python -m smartrim.wiki fetch     # download raw HTML into memory/wiki/raw/
python -m smartrim.wiki convert   # regenerate memory/wiki/*.md from the raw cache
```

## Runtime data

Everything disposable lives under `runtime/` and is gitignored:

```
runtime/
  control/                  # stable, no run id needed
    active.json             # {"run_id","pid","arm","started_at"} written at monitor start
    monitor.pid  monitor.log  monitor.err.log  monitor.startup.lock  monitor.lock
    reflex.lock  reflex_pause.json  last_human_action.json
    monitor.watchdog.log  monitor.watchdog.stop
  run-010-adv/              # one directory per run
    end.json  meta.json
    snapshots/  timelapse/  debriefs/  candidates/  alerts/
    advice.jsonl  actions.jsonl  quests.json  tasks.json
```

`RUN_ID` is allocated by the monitor at startup (`run-NNN-adv` / `run-NNN-obs`)
and published in `runtime/control/active.json`. Every other process (TUI,
dashboard, CLI) resolves the active run from that file instead of guessing.

`memory/` keeps only durable knowledge: `lessons.jsonl`, `lessons.sqlite`
(derived), `wiki/`, `wiki_facts.yaml`, `wiki_facts.sqlite` (derived), `phases.md`,
rubrics, and the `capabilities/` store -
`reflex.yaml` (the reflex whitelist, each action declaring the tools it uses),
`recipes/*.yaml` (composed actions as data, dry-run unless promoted),
`pending/`/`rejected/` (capability proposals a human has not judged yet), and
`blueprints/` (colony layouts promoted from surveys, with outcomes) — plus
`memory/capability_policy.yaml` (allow/forbid overlay for the explicit
supported-tool catalog).
See `docs/modules/registry.py.md`, `docs/modules/recipes.py.md`,
`docs/modules/capability_store.py.md` and `docs/modules/blueprints.py.md`.

Deleting `runtime/` is always safe; it rebuilds on the next monitor start.
Archive a completed run with `python -m smartrim.debrief add-lessons <run-id>`,
which moves `runtime/<run-id>/` into `runtime/archive/`.

## Roadmap

Quick status as of **v0.5.0 (Learning & Memory First)**. Canonical planning lives in
`.DEV/ROADMAP_TO_v0.5.0.md` (local/dev artifact) and the milestone notes in
`docs/notebook-sources/13-roadmap-and-status.md`; `memory/phases.md` tracks the active focus.

| Area | Status | Notes |
| --- | --- | --- |
| Mod transport + observation | ✅ Done | SmartRim mod JSON-RPC on `localhost:8788`; `ModClient`/`SmartRimClient` adapter, fail-closed writes. |
| Monitor + situation + lessons | ✅ Done | Polling, snapshots, classification, lesson retrieval, advice logging, outcomes. |
| Capability registry + policy | ✅ Done | Explicit supported catalog, READ/ALLOW/DRY-RUN/FORBID gate, audit trail. |
| Reflex whitelist | ✅ Done (gated) | 15 whitelist actions in `memory/capabilities/reflex.yaml`; live writes remain fail-closed by default and limited by the supported mod catalog. |
| Planner task board | ✅ Done (opt-in) | Durable deduped board, reflect/apply split, same registry gate as reflex (`TASK_BOARD=1`). |
| Tool-maker proposals | ✅ Done (opt-in) | Inert dry-run proposals in `memory/capabilities/pending/`; human promote/reject required. |
| Dashboard + TUI + CLI | ✅ Done | Streamlit dashboard, Textual TUI, unified `smartrim` CLI, session/process helpers. |
| v0.5.0 Phase 0 — instrumentation | 🟡 In progress | Lifecycle schema, stable `advice_id` end-to-end, terminology/docs, tasks.push overwrite audit completed per roadmap log. |
| v0.5.0 Phase 1 — unified task stream | ⏳ Planned | Player-safe planner/counselor task split, yellow candidate/red active UI, TTL/accept flow. |
| v0.5.0 Phase 2 — fact-check loop | ⏳ Planned | Resolution detection, Yes/No/Not sure/Later rating, durable attribution evidence. |
| v0.5.0 Phase 3 — snapshot-diff early warning | ⏳ Planned | Delta engine, trend rules, diff-driven candidates, debrief diff timeline. |
| v0.5.0 Phase 4 — debrief learns from evidence | ⏳ Planned | Lifecycle/fact-check/diff evidence in bundle; evidence-backed lesson synthesis; human-gated promotion. |
| v0.5.0 Phase 5 — memory quality | ⏳ Planned | Provenance fields, verified-evidence retrieval ranking, duplicate/contradiction/decay policy. |
| v0.5.0 Phase 6 — autonomous play milestone | ⏳ Planned | After trustworthy memory: verified action loop, autonomy levels, survival evaluation. |

## Tests

```shell
python -m ruff check
python -m pytest
python -m pytest --cov=smartrim --cov-report=term-missing  # enforces the 70% floor
python -m smartrim.situation validate
python -m smartrim.schema_validation
```

Tests run in a reproducible randomized order (`--randomly-seed=20261126`).
CI also checks clean core/extras installs, wheel installation, and a portable C#
build against published RimWorld reference assemblies. See
`memory/phases.md` and [docs/RUN-PROTOCOL.md](docs/RUN-PROTOCOL.md) for the evaluation protocol.

## License

MIT License - see [LICENSE](LICENSE) for details.
