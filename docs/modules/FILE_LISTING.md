# Module documentation index

One page per module in `src/smartrim/`. The "Lines" column is the length of the
page, not the module — a rough size only; `wc -l` on the source is the authority.

| File | Lines | Module |
|------|-------|--------|
| `__init__.py.md` | 6 | Package marker |
| `ab_debrief.py.md` | 25 | A/B debrief runner |
| `advice_log.py.md` | 75 | Append-only advice log |
| `blueprints.py.md` | 108 | Remembered layouts + outcomes |
| `capability_store.py.md` | 74 | Capability proposals + promote/reject |
| `chat.py.md` | 22 | Interactive colony chat |
| `cli.py.md` | 107 | Human command interface |
| `config.py.md` | 68 | Environment configuration |
| `counselor.py.md` | 102 | High-level SmartRim mod capability wrappers |
| `dashboard.py.md` | 129 | Streamlit dashboard |
| `data.py.md` | 73 | Dashboard/TUI loaders (framework-free) |
| `debrief.py.md` | 36 | Debrief generation + run archiving |
| `debrief_bundle.py.md` | 44 | AI-ready debrief bundle v3 |
| `debrief_llm.py.md` | 58 | LLM debrief analysis + validation |
| `eval_models.py.md` | 50 | Model A/B evaluation |
| `evaluate.py.md` | 38 | Phase 2 evaluation harness |
| `event_cause.py.md` | 49 | Auto-tagging advice with event causes |
| `game_client.py.md` | 56 | SmartRim tool-style adapter + fail-closed catalog |
| `lesson_store.py.md` | 74 | Lesson persistence (JSONL + SQLite FTS5) |
| `llm.py.md` | 58 | LLM integration (ollama/openai/anthropic/nvidia) |
| `logging_config.py.md` | 13 | Logging setup |
| `mod_client.py.md` | 62 | SmartRim mod JSON-RPC client |
| `monitor.py.md` | 93 | Colony monitoring loop (god module) |
| `notify.py.md` | 44 | Desktop urgent-alert notifier |
| `outcomes.py.md` | 51 | Outcome tracking + lesson confidence |
| `pipeline.py.md` | 59 | debrief -> bundle -> LLM -> promote |
| `promote.py.md` | 57 | Candidate lesson promotion |
| `protocol.py.md` | 49 | Evaluation-protocol fingerprint |
| `quests.py.md` | 50 | Quest context |
| `recipes.py.md` | 134 | Declarative capabilities (interpreter) |
| `reflex_actor.py.md` | 118 | Layer 2 reflex actor |
| `reflex_preconditions.py.md` | 55 | Precondition predicates |
| `registry.py.md` | 85 | SmartRim capability registry + policy |
| `replay.py.md` | 39 | Replay harness |
| `runmarker.py.md` | 68 | Run-end markers (`end.json`) |
| `say_daily.py.md` | 42 | Daily in-game status message |
| `situation.py.md` | 66 | Classifier + lesson retrieval |
| `survey.py.md` | 100 | Colony surveys (ASCII + spatial findings) |
| `tasks.py.md` | 123 | Planner task board + reflect/apply/dispatch |
| `timelapse.py.md` | 60 | Screenshot capture + GIF build |
| `wiki.py.md` | 40 | Wiki fetch/convert |

`tui/` (9 screens) and `tools/` (`scan_resources`, `designate_trees`) are
multi-file packages and have no single page; see `docs/PROJECT-OVERVIEW.md`.
