# SmartRim — Module Map and Project Layout

## Package layout

Single package, src layout, 38 modules under `src/smartrim/`, entry points are
modules (`python -m smartrim.<name>`) rather than console scripts.

```
src/smartrim/
  config.py                 env configuration, run-path helpers (single source of truth)
  mcp_client.py             JSON-RPC 2.0 transport with retries + throttle
  registry.py               introspected catalog + policy overlay + dispatch gate
  recipes.py                declarative capability interpreter
  tasks.py                  planner board + reflect/apply/dispatch
  capability_store.py       capability proposals + promote/reject
  reflex_actor.py           whitelist-driven fast actions
  reflex_preconditions.py   predicate table for reflex guards
  situation.py              classification, ranking, lesson retrieval, gap detection
  monitor.py                the poll loop and all of its hooks
  counselor.py              thin MCP primitive wrappers + build feasibility
  advice_log.py             append-only advice records + expiry sweep
  outcomes.py               outcome matching, lesson confidence, action close-out  lesson_store.py           lessons.jsonl + derived SQLite FTS5
  debrief.py                debrief persistence
  debrief_bundle.py         AI-ready bundle assembly (v3)
  debrief_llm.py            LLM debrief analysis + schema validation
  evaluate.py / eval_models.py / ab_debrief.py   the evaluation harness
  llm.py                    Ollama/OpenAI/Anthropic/NVIDIA clients + task registry
  say_daily.py              daily in-game status + advice message
  chat.py                   interactive chat surface
  cli.py                    human command interface (incl. capability + reflex)
  dashboard.py              Streamlit monitoring dashboard (incl. Capability Surface)
  data.py                   UI-framework-free loaders shared by dashboard + TUI
  survey.py                 colony surveys: ASCII artifact + spatial findings
  blueprints.py             remembered layouts, promoted from surveys
  wiki.py                   offline wiki cache fetch/convert
  quests.py / replay.py / timelapse_run.py / notify.py
  logging_config.py         logging setup
  runmarker.py              run allocation, end markers, abandoned-run sweep
```

## The capability store (committed, this is the agent's skill set)

```
memory/capabilities/
  reflex.yaml               11 reflex actions, each declaring its own tools
  capability_policy.yaml    allow/forbid overlay for the 114 game tools
  recipes/                  the declarative capabilities
    ensure-beds.yaml  ensure-walls.yaml  ensure-stockpile.yaml  ensure-cooking-bill.yaml
  pending/                  proposals awaiting a human (inert)
  rejected/                 rejected proposals, with reasons
```

## Documentation

- `docs/modules/*.md` — 31 pages, one per significant module, indexed by
  `FILE_LISTING.md`.
- `docs/local_llm/RUN-PROTOCOL.md` — the evaluation protocol.
- `docs/notebook-sources/13-roadmap-and-status.md` — the capability-registry
  plan's outcome: per-phase status and what is next. (The working
  `PLAN.md` lived at the repo root while the phases were in flight and has been
  archived to `.DEV/`, which is untracked and local-only.)
- `README.md` — install, launchers, layout, and the numbered "what this does"
  walkthrough.

## Tests

36 test modules, 664 tests, no external services required (the live server is
optional and used only for smoke checks):

- `test_registry.py` — catalog fixtures, policy resolution, no stale names
- `test_recipes.py` — engine, sources, validation, shipped recipes
- `test_tasks.py` - board merge semantics, planner turn, dispatch gates
- `test_task_outcomes.py` - the board teaching lessons (verdict rules, honesty rule, idempotency)
- `test_dashboard_capabilities.py` - the capability-surface loaders + review actions
- `test_capability_store.py` - proposals, promote/reject, CLI
- `test_survey.py` - the survey artifact, spatial findings, the needs gate
- `test_blueprints.py` - promotion, judging, retrieval, the task->blueprint loop
- `test_memory_edit.py` - editing lessons and blueprints from a UI, plus the edit trail
- `test_monitor_planner.py` — the planner wiring in the poll loop
- `test_reflex_actor.py`, `test_counselor_*.py`, `test_pipeline.py`,
  `test_bundle_v3.py`, `test_advice_maintenance.py`, … — the existing surface

`tests/conftest.py` gives every test a private runtime root (control/ + one run
dir) and points the path-caching modules at it, so the suite never writes into
the repository's `memory/` or `runtime/`.

## Quality gates

```shell
python -m ruff check            # CI: line-length 100, target py313
python -m pytest -q             # 510 tests, ~30s, no external services
python -m smartrim.situation validate   # lessons.jsonl schema check
```

## Known shape, honestly

- `monitor.py` is the largest module (1098 lines). The split into
  `monitor_loop/snapshotter/alert_analyzer/daily_say/reflex_coordinator` is
  recognised and deferred: every feature it calls is separately testable, and
  `poll_once()` grows by hooks rather than by features.
- `sidecar_reflex.py`/`sidecar_replay.py` module pages in `docs/modules/` are
  historical names from before the package moved under `src/smartrim/`.
- `tests/` still carries an unused `SIDECAR` constant pointing at a path that no
  longer exists — dead weight, flagged for removal.
