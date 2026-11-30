# SmartRim — Module Map and Project Layout

## Package layout (2026-11-27 snapshot)

Single package, src layout, ~68 Python files under `src/smartrim/` including `tui/` and `tools/` subpackages. Entry points are modules (`python -m smartrim.<name>`).

```
src/smartrim/
  config.py                 env configuration, run-path helpers
  mod_client.py             SmartRim mod JSON-RPC client (localhost:8788)
  game_client.py            tool-style adapter + fail-closed catalog + RPC helpers
  registry.py               supported-tool catalog + policy overlay + dispatch gate
  recipes.py                declarative capability interpreter
  tasks.py                  planner board + reflect/apply/dispatch
  capability_store.py       capability proposals + promote/reject
  reflex_actor.py           whitelist-driven fast actions
  reflex_preconditions.py   reflex guard predicates
  situation.py              classification, ranking, lesson retrieval, gaps
  monitor.py                poll loop and hooks
  counselor.py              mod capability wrappers + build feasibility
  advice_log.py             append-only advice records + expiry
  outcomes.py               outcome matching, lesson confidence, verdicts
  lesson_store.py           lessons.jsonl + derived SQLite FTS5
  debrief.py                debrief markdown generation + archiving
  debrief_bundle.py         AI-ready bundle assembly
  debrief_llm.py            LLM debrief analysis + schema validation
  evaluate.py / eval_models.py / ab_debrief.py
  pipeline.py               one-command post-run pipeline
  promote.py                candidate -> lesson promotion rules
  llm.py                    Ollama/OpenAI/Anthropic/NVIDIA clients
  say_daily.py              daily in-game status + advice
  chat.py                   interactive chat
  cli.py                    CLI (capability/reflex/etc.)
  dashboard.py              Streamlit dashboard
  data.py                   UI loaders shared by dashboard/TUI
  survey.py                 colony surveys + ASCII artifact
  blueprints.py             remembered layouts
  wiki.py                   offline wiki cache
  quests.py / replay.py / timelapse.py / notify.py
  event_cause.py            urgent advice cause tagging
  logging_config.py         logging setup
  runmarker.py              run allocation/end markers/abandoned sweep
  protocol.py               evaluation protocol fingerprint
  in_game_ui.py             mod UI bridge (advice/tasks/alerts)
  mod_monitor.py            simple mod-aware monitor (secondary path)
  task_list.py              simple task list helper for mod_monitor
  tui/                      Textual terminal UI
  tools/                    helper commands
```

## SmartRim mod (C#)

```
SmartRimMod/Source/
  SmartRimMod.cs            HTTP JSON-RPC server, dispatch, RpcRegistry
  SmartRimModClass.cs       mod settings/bootstrap
  SmartRimSettings.cs       mod settings (server, transparency, etc.)
  CounselorMethods.cs       counselor mode/advice push/get/history/feedback
  TaskMethods.cs            tasks push/get/clear for mod Tasks tab
  Window_CounselorAdvice.cs independent continuous advice window
  MainTabWindow_SmartRim.cs main tab UI (overview/tabs/tasks/advice log)
  UiMethods.cs              ui.show_message/select_pawn/highlight_thing
  StateMethods.cs, TimeMethods.cs, HealthMethods.cs, ReflexMethods.cs,
  FullAutoMethods.cs, NativeStateMethods.cs, MainThreadQueue.cs, ...
```

## Memory & capability store

```
memory/
  lessons.jsonl             durable lessons (v0.5.0 reset: currently empty)
  lessons.sqlite            derived index (gitignored)
  README.md                 memory model notes
  phases.md                 current phase pointer
  capability_policy.yaml
  capabilities/
    reflex.yaml
    recipes/*.yaml
    pending/
    rejected/
  wiki/                     cleaned wiki markdown
  blueprints/
  archive/pre-v0.5.0-2026-11-27/  archived pre-reset memory/docs
```

## Key docs

- `ROADMAP_TO_v0.5.0.md` — current milestone roadmap (learning/memory first).
- `docs/MOD-API.md` — mod JSON-RPC API, including advice history and tasks RPCs.
- `docs/PROJECT-OVERVIEW.md` — high-level overview.
- `docs/modules/*.md` — module docs (43 files as of 2026-11-27).
- `docs/notebook-sources/*.md` — NotebookLM/visual-doc source set (this folder).
- `GUIDE.md` — user workflow guide.

## Tests

~75 test modules under `tests/`; pytest suite designed for no external services. `conftest.py` isolates runtime paths.

## Quality gates

```shell
python -m ruff check
python -m pytest
python -m smartrim.situation validate
```

## Notes

- `monitor.py` remains the largest module; split is recognized but deferred.
- `mod_monitor.py` is a simpler secondary monitor path; keep scope clear to avoid drift from main monitor.
- v0.5.0 will add lifecycle schemas, player-safe task storage, stable `advice_id` end-to-end, and fact-check evidence capture.