# SmartRim — Project Feature Map

> A file-by-file inventory of the SmartRim codebase: what each module does, what it exposes, and how it fits the overall autonomous RimWorld sidecar.

**Last reviewed:** 2026-11-07.  
**Source root:** `src/smartrim/` (installed editable; `PYTHONPATH=src`).  
**Tests:** the pytest suite (see `python -m pytest`).  
**Lint:** `python -m ruff check` (target `py313`, line-length 100).

---

## 1. What SmartRim is

SmartRim is a **safety-gated autonomous sidecar** for RimWorld. It does not modify the game process directly; it talks to the **SmartRim in-game mod** through its authenticated JSON-RPC 2.0 API on `localhost:8788`, observes colony state, classifies the situation, retrieves matching **lessons**, and either advises the player through the mod UI or performs explicitly armed, guarded actions. Autonomous writes are fail-closed by default. It keeps a persistent lesson store, tracks outcomes, and produces end-of-run debriefs.

High-level loop:

```
RimWorld + SmartRim mod (localhost:8788)  <--ModClient / JSON-RPC-->  monitor.py  -->  situation.py
                                          |-->  registry.py (tool surface + policy gate)
                                          |-->  reflex_actor.py (guarded actions)
                                          |-->  tasks.py (planner board, opt-in)
                                          |-->  recipes.py / capability_store.py (declarative capabilities)
                                          |-->  say_daily.py (daily status/advice)
                                          |-->  advice_log.py / outcomes.py (tracking)
                                          |-->  dashboard.py / tui/ (UIs, via data.py)
                                          \-->  debrief*.py (end-of-run analysis)
```

---

## 1.1 Terminology (v0.5.0)

- **Advice**: counselor/planner/reflex recommendation or message; tracked by stable `adviceId`/`advice_id` end-to-end (Python advice log, mod push/history/UI, debrief evidence).
- **Candidate**: yellow, TTL-limited proposed advice/task awaiting player triage. Not yet active work.
- **Active task**: red, player-accepted tracked work; counts as player action engaged and must be reported to Active Tasklist + metadata.
- **Verify pending**: system detected likely resolution; awaiting player fact-check.
- **Fact-check**: player rating (`Yes/No/Not sure/Later`) confirming attribution; stored as evidence, not a live lesson mutation.
- **Planner task**: planner-generated task board item. `tasks.push` currently replaces planner snapshot; player-safe storage is Phase 1.

## 2. Top-level layout

| Path | Role |
|---|---|
| `src/smartrim/` | Main Python package (src layout): 41 top-level modules plus the `tui/` (14 files) and `tools/` (3 files) subpackages. |
| `schemas/` | JSON schemas for lessons, advice, snapshots, run-end markers. |
| `tests/` | The pytest suite. |
| `memory/` | Durable knowledge (tracked: `lessons.jsonl`, `wiki_facts.yaml`, `phases.md`, `wiki/*.md`, `capabilities/`, `blueprints/`; derived/gitignored: `lessons.sqlite`, `wiki_facts.sqlite`, `wiki/raw/`). |
| `runtime/` | Disposable runtime state (gitignored): `control/` (pid, logs, locks, `active.json`) and one `runtime/<run-id>/` per run (snapshots, alerts, advice, actions, debriefs, candidates, timelapse, quests, `tasks.json`, `end.json`). |
| `docs/local_llm/ollama/` | Modelfiles for tuned Ollama models (`gemma4-e2b-rimworld`, `qwen3-rimworld`). |
| 
| `install.*`, `start-dashboard.*`, `start-tui.*`, `start-notify.*`, `start-monitor.*`, `stop-monitor.*`, `start-ollama.*`, `stop-ollama.*`, `watchdog-monitor.ps1` | Venv installer and launchers. |
| `scripts/` | `bench_ollama.py`, `bench_retry.py`, `report_bench.py` — the local-LLM benchmark helpers. |
| `pyproject.toml`, `ruff.toml` | Packaging, pytest config, lint config. |
| `AGENTS.md`, `README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `PLAN.md`, `WORKFLOW.md`, `docs/MOD-API.md` | Docs. |

---

## 3. Core runtime modules (`src/smartrim/`)

### 3.1 `__init__.py`
- **Role:** Package marker. One-line docstring only.

### 3.2 `config.py` (341 lines)
- **Capabilities:** Exposes `MOD_URL` (`http://localhost:8788/`), `MOD_DELAY`, `MOD_TOKEN_FILE`, `SMARTRIM_MOD_TOKEN`, `POLL_INTERVAL`, `BASE_DIR`, run-path helpers (`run_dir`, `run_subdir`, `run_file`, `snapshots_dir`, `advice_file`, `quests_file`, `timelapse_dir`, …), `HUMAN_ACTION_FILE` (`runtime/control/last_human_action.json`), `CATALOG_CACHE_FILE` (`runtime/control/catalog.json`), the capability-store paths (`RECIPES_DIR`, `CAPABILITY_PENDING_DIR`, `CAPABILITY_REJECTED_DIR`, `CAPABILITY_POLICY_FILE`), health/mood thresholds (`HEALTH_THRESHOLD`, `MOOD_*_THRESHOLD`), `URGENT_KEYWORDS`, `SAY_DAILY_*`, `RUN_DAYS`, `REFLEX_*` flags, LLM model names.
- **Notes:** Imported by nearly every module; keep side-effect-free.

### 3.3 `mod_client.py` and `game_client.py`
- **Role:** `ModClient` is the authenticated JSON-RPC 2.0 transport for the SmartRim in-game mod on `localhost:8788`; `SmartRimClient` is the tool-style adapter used by the runtime.
- **Capabilities:** `ModClient(url=None, delay=0.1, max_retries=3, token=None)` provides `ping()`, `call(method, params)`, colony-state readers, counselor mode/advice helpers, UI methods, reflex helpers, and bounded full-auto plan execution. It throttles calls, assigns request ids under a lock, retries only declared read methods, and raises `ModError` for transport/parse failures. `SmartRimClient` publishes an explicit supported-tool catalog, composes native state RPCs for existing consumers, routes writes through the registry, and fails closed on unsupported operations.
- **Used by:** the monitor, registry, recipes, planner, dashboard, CLI, and Python integrations. See `docs/MOD-API.md`, `docs/modules/mod_client.py.md`, and `docs/modules/game_client.py.md`.

### 3.4 `registry.py` (281 lines)
- **Role:** The explicit supported-tool registry: the runtime's game capability surface as data.
- **Capabilities:** `CapabilityRegistry` over the SmartRim mod capability catalog plus the `memory/capability_policy.yaml` overlay; `policy_for()` returns `read`/`allow`/`dry-run`/`forbid` (checking `forbid` **before** the read convention); `dispatch()` is the single choke point; `bootstrap()` sets the process default; `load_cache()` falls back to the derived `runtime/control/catalog.json`.
- **Notes:** catalog size and policy counts are discovered at runtime; SmartRim mod updates and local policy changes must not make documentation stale.

### 3.5 `recipes.py` (1244 lines)
- **Role:** Declarative capability interpreter: composed game actions as YAML data.
- **Capabilities:** expression parser/evaluator, read-only `SOURCES` (`things`, `things_summary`, `bills`, `zones`, `colonists`, `center`, `unassigned_colonists`, `free_cells`, `survey`), step kinds (`set`/`if`/`call`/`for_each`/`fail`), `validate_recipe()`, the `build` adapter over `counselor.build`, and `run_recipe` / `run_recipe_id`.
- **Notes:** Five shipped recipes in `memory/capabilities/recipes/` (`ensure-beds`, `ensure-walls`, `ensure-stockpile`, `ensure-cooking-bill`, `survey-map`), all `policy: allow`.

### 3.6 `tasks.py` (923 lines)
- **Role:** The Phase 4 planner: a durable, deduped, auto-resolving task board plus the planner turn that fills it.
- **Capabilities:** `Task` dataclass, `evidence_key`, `merge_board`, `close_cleared`, `mark_attempted`, `expire_stale`, `rank`/`top_task`, `collect_gaps`, `reflect()`, `validate_plan()`, `apply_plan()`, `dispatch_plan()`, `close_board_outcomes()`, `action_vocabulary()`.
- **Notes:** Board at `runtime/<run>/tasks.json`; off by default (`TASK_BOARD=0`).

### 3.7 `capability_store.py` (376 lines)
- **Role:** The Phase 5 tool-maker loop: capability proposals, one human gate, recipes out.
- **Capabilities:** `list_proposals`, `find_proposal`, `validate`, `promote`, `reject`, `propose`, `build_proposal_prompt`.
- **Notes:** Proposals live in `memory/capabilities/pending/` (read through `config.CAPABILITY_PENDING_DIR`) and are inert until promoted as `policy: dry-run`.

### 3.8 `monitor.py` (1396 lines) — the heart of the sidecar
- **Role:** Colony monitoring loop + reflex alerts + daily say + snapshots.
- **Capabilities:**
  - `main()` polling loop with lock file (`_acquire_lock`/`_release_lock`), PID tracking, stale-PID detection.
  - `poll_once(client, state)` → `PollResult`: fetches status/conditions/colonists/alerts, builds situation, retrieves lessons, detects urgent alerts, writes snapshots.
  - `run_reflex_checks(...)` returns a list of alert dicts (it writes nothing; `poll_once` writes `alerts/current.json`).
  - `_say_daily_message(...)` builds and displays daily status+advice via `say_daily.build_message` + `say` (now `_say_visible` to render while paused).
  - `_log_scheduled` / `_log_urgent` write advice to `advice_log`.
  - Snapshot writing: `write_snapshot`, `write_reflex_snapshot`, `normalize_snapshot`, `snapshot_dir_for`.
  - `adviser_acts(observe_only)` returns `not observe_only`; `configure_observe_only` parses `--observe-only` / `--advise`.
  - `_say_visible()` briefly unpauses to render `say` messages, then restores pause state.
  - Auto-pause on urgent alerts through the SmartRim mod time controls, only when reflex is disabled.
  - Run-end marker writing (`write_run_end`) when `RUN_DAYS` reached.
  - Phase 4 halves: `_planner_inputs` / `_submit_planner` (compute off the loop) and `_apply_planner` (apply + save on the next poll).
- **Key types:** `PollResult`, `ensure_dirs`, `configure_observe_only`.

### 3.9 `situation.py` (944 lines)
- **Role:** Situation classifier + lesson retrieval + infrastructure-gap detection (pure Python, no game-client or LLM dependency — fully testable).
- **Capabilities:**
  - `classify_phase(...)`, `build_threats(...)`, `build_resources(...)`, `build_situation(...)` → situation dict.
  - `rank_actions(...)`, `retrieve(...)` FTS-backed lesson matching.
  - `load_lessons(...)`, `validate_lesson(...)`, `validate_all(...)` (CLI `validate`).
  - `power_has_nets(...)`, `INFRA_GAPS`, `infra_gaps(...)` — the gap detectors shared by the reflex layer and the task board.
  - `render_markdown(...)`, `load_run_lineage(...)`, `main()` CLI (`validate`, `reindex`, `retrieve`, `render`, `facts`, `promote`, `lineage`, `verify-facts`).
- **Enums:** `_PHASES_ENUM`, `_THREATS_ENUM`, `_RESOURCES_ENUM`, `_DIFFICULTY_ENUM`, `_STORYTELLER_ENUM` — must stay in sync with `schemas/lesson.schema.json`.

### 3.10 `lesson_store.py` (718 lines)
- **Role:** Lesson persistence abstraction.
- **Capabilities:**
  - Dataclass `Lesson` with normalization of mutable defaults.
  - Protocol `LessonStore` + `JsonlLessonStore` (human-editable source of truth) + `SqliteLessonStore` (FTS5 index).
  - `get_store(use_sqlite=True)`, `sync_sqlite(...)` (rebuild index).
  - `update_lesson(...)` — the single writer path for a UI edit of `memory/lessons.jsonl`, validated and trailed in `runtime/control/memory-edits.jsonl`.
  - `_ci_contains`, `_normalize_list` helpers.
- **Storage:** `memory/lessons.jsonl` (tracked) → `memory/lessons.sqlite` (derived, gitignored).

### 3.11 `reflex_actor.py` (987 lines)
- **Role:** Layer 2 reflex actor — whitelisted, guarded, audited in-game actions.
- **Capabilities:**
  - `ReflexAction` dataclass, `load_reflex_actions(...)` from YAML.
  - `ReflexActor` evaluates preconditions, executes guarded SmartRim mod writes (draft, order, designate, build, etc.), logs outcomes.
  - `close_action_outcomes()` persists audit trail.
  - Respects `REFLEX_KILL` / `REFLEX_DRY_RUN` / the operator pause.
- **Config:** `memory/capabilities/reflex.yaml` (whitelist).

### 3.12 `reflex_preconditions.py` (182 lines)
- **Role:** Predicate helpers for reflex actions.
- **Capabilities:** 13 predicates in `PRECONDITIONS`: `has_raid_alert`, `has_fire_alert`, `has_unassigned_colonist`, `has_shooter_above_5`, `none_drafted`, `has_wounded_colonist`, `has_downed_colonist`, `has_food_alert`, `has_research_idle_alert`, `has_no_beds`, `has_no_walls`, `has_no_stockpile`, `has_no_power`, plus `_alerts`, `_colonists`, `_alert_text`.

### 3.13 `counselor.py` (725 lines)
- **Role:** Reusable capability library for game interaction through the SmartRim mod API (high-level wrappers).
- **Capabilities:** Dozens of helpers: `ping`, `status`, `conditions`, `colonists`, `alerts`, `resources`, `research`, `zones`, `wildlife`, `pawns`, `main_menu`, `game_setup_status`, `select_scenario`, `select_storyteller`, `create_world`, `select_starting_site`, `start_game`, `edit_starting_pawn`, `pause`/`resume`, `wait`, `save`, `build`, `inspect`, `area`, `set_priority`, `draft`, `undraft`, `order`, `do_action`, `assign`, `set_research`, `designate`, `growing_zone`, `stockpile`, `say`, `read_letter`, `screenshot`, `things`, `get_map`, `power`, `world`, `unforbid_all`, `survey`, `find_rich_soil`, `chop_trees`, `raid_status`, `equip`, `find_corpses`, `scan_area`, `_safe`, `game_state`, `daily_summary`, `ensure_research_project`, `start_food_zone`.

### 3.14 `cli.py` (510 lines)
- **Role:** CLI entry point for reflex control, human actions and the capability/blueprint/survey surfaces.
- **Capabilities:** `run_ping`, `check_connection`, `_record_human_action`, `_build`, `_order`, `_designate`, `run_reflex`, `run_capability`, `run_survey`, `run_blueprint`, `main()`. The `COMMANDS` dict at `cli.py:441` is the whole command surface.
- **Invocation:** `python -m smartrim.cli ...`

### 3.15 `survey.py` (689 lines)
- **Role:** Colony surveys: one bounded, versioned observation of the colony's space, written as an ASCII artifact.
- **Capabilities:** `build_survey`, `save_survey`, `load_surveys`, `latest_survey`, `survey_is_fresh`, `spatial_gaps`, `survey_summary`, `ascii_text_from`.
- **Notes:** Persists to `runtime/<run>/surveys/day-<N>.json` with a `.txt` ASCII companion; `spatial_gaps()` turns a survey into board findings with stable evidence keys.

### 3.16 `blueprints.py` (498 lines)
- **Role:** Remembered layouts, promoted from surveys, judged by outcome.
- **Capabilities:** `load_blueprints`, `get_blueprint`, `promote`, `judge`, `retire`, `rebuild_index`, `summary`, `apply_blueprint_verdict`.
- **Notes:** Blueprints are evidence: the map, legend, bounds and provenance stay read-only even from the dashboard.

### 3.17 `data.py` (512 lines)
- **Role:** UI-framework-free loaders shared by the dashboard and the TUI.
- **Capabilities:** `load_current_alerts`, `load_all_advice`, `load_lessons`, `load_runs_metadata`, `load_run_snapshots` (numeric day sort), `load_debriefs`, `load_reflex_actions`, `load_capability_registry`, `load_capability_recipes`, `load_capability_proposals`, `load_reflex_whitelist`, `load_task_board`, `record_edit`/`load_edits`, survey loaders, `get_live_game_state`.
- **Used by:** every dashboard tab and every TUI screen.

### 3.18 `logging_config.py` (33 lines)
- **Role:** Logging setup.
- **Capabilities:** `setup_logging()`, `get_logger(name)`.

---

## 4. AI / LLM layer

### 4.1 `llm.py` (280 lines)
- **Role:** Optional LLM integration (Ollama/OpenAI/Anthropic/NVIDIA) with graceful degradation.
- **Capabilities:** `LlmClient`, `OllamaClient`, `OpenAIClient`, `AnthropicClient`; `get_client()`, `resolve_model()`, `resolve_task_params()`, `generate()`, `ModelForTask`. `_ollama_generate()` low-level helper. Optional imports wrapped in try/except.
- **Notes:** `MODEL_REGISTRY` carries num_ctx and temperature per task: daily_advice 4096/0.4, debrief 16384/0.3, chat 8192/0.5, reflexion 8192/0.3.

### 4.2 `say_daily.py` (238 lines)
- **Role:** Daily in-game status + advice message builder.
- **Capabilities:** `build_message(slot, use_llm, conditions, status, alerts, research, resources, colonists_param)` → (message, meta); `build_llm_advice(...)`; `say_message(text)`; `main()` CLI (`--slot`, `--hour`).
- **Used by:** `monitor._say_daily_message`.

### 4.3 `chat.py` (77 lines)
- **Role:** Interactive colony chat via local LLM.
- **Capabilities:** `get_context()`, `chat_loop()`, `main()`.

---

## 5. Debrief & evaluation

### 5.1 `debrief.py` (227 lines)
- **Role:** Debrief generation from snapshots/advice.
- **Capabilities:** `_day_key()`, `generate_debrief(snapshots_dir, debriefs_dir, run_name=None)`, `archive_runtime_artifacts(run_name)`.
- **CLI:** `python -m smartrim.debrief [run-id]` (positional) and `add-lessons [run-id]` (archives only).

### 5.2 `debrief_bundle.py` (837 lines)
- **Role:** AI-ready debrief bundle (template-only, no API calls).
- **Capabilities:** `_load_wiki_facts`, `_facts_for_pages` (page-scoped, capped at `MAX_CURATED_FACTS`, index first and the YAML list as fallback), `_parse_day`, `_make_sort_key`, `_colonists`, `_is_valid`, `_day_label`, `_timeline`, `_advice_section`, `_food_units`, `_quest_records`, `_incident_lines`, `_event_digest`, `_load_run_marker`, `_derive_outcome`, `build_bundle(snapshots_dir, debriefs_dir, run_id, advice_records=None, meta=None)`.
- **Fact index:** `wiki_store.py` turns `memory/wiki_facts.yaml` into `memory/wiki_facts.sqlite` (structured page lookup + FTS5); the monitor surfaces one or two facts for the situation's pages in its in-game say.

### 5.3 `debrief_llm.py` (523 lines)
- **Role:** LLM-backed debrief analysis (replaces manual paste).
- **Capabilities:** `SchemaValidationError`, `TriggerCandidate`, `LessonCandidate`; `_extract_first_json_fence`, `_validate_lesson_candidates`, `_system_with_fence_instruction`, `_schema_retry_prompt`, `_generate_once`, `analyze_debrief`, `find_bundle`, `write_analysis`, `_write_candidate_lessons`, `_normalize_trigger`, `main()`.

### 5.4 `pipeline.py` (200 lines)
- **Role:** The one-command post-run pipeline: debrief → bundle → LLM → promote → render.
- **Capabilities:** `run_pipeline(run_id, *, use_llm, auto_promote, render, dry_run, model, provider, render_path, lessons_file)`, `main()`.
- **Notes:** Promoted candidates land as `needs_review`, never `active`.

### 5.5 `promote.py` (220 lines)
- **Role:** Shared candidate → lesson promotion rules.
- **Capabilities:** `load_candidates`, `similarity`, `find_duplicate`, `auto_promote_rules`, `next_lesson_number`, `load_existing_lessons`, `append_lessons_to_store`, `annotate_candidates_file`, `promote_rule_based`.

### 5.6 `evaluate.py` (626 lines)
- **Role:** Evaluation harness (summarize/compare/lessons over runs).
- **Capabilities:** `summarize_run`, `arm_summary`, `format_table`, `render_report`, `cmd_summarize`, `cmd_compare`, `cmd_lessons`, `main()`.
- **Notes:** Descriptive only — medians and ranges, no significance test.

### 5.7 `eval_models.py` (465 lines)
- **Role:** Evaluate multiple models on the same debrief bundle (A/B), score with the ten-criterion rubric.
- **Capabilities:** `_repo_root`, `_load_rubric_labels`, `ScoreRow`, `_safe_load_json`, `_extract_fenced_json`, `_detect_sections`, `_count_bullets`, `score_debrief_answer`, `_safe_model_suffix`, `eval_one(run_id, bundle_text, provider, model, *, reuse_existing, rubric_labels, system)`, `main()`.
- **CLI:** `--run <id> --models <provider:model ...> [--temperature] [--no-reuse]`.

### 5.8 `ab_debrief.py` (49 lines)
- **Role:** A/B harness: run the same debrief bundle against two models.
- **Capabilities:** `main()`.
- **CLI:** `--run <id> --models <A B> [--temperature]`.

### 5.9 `outcomes.py` (263 lines)
- **Role:** Outcome tracking — close open advice records at each daily snapshot and update lesson confidence.
- **Capabilities:** `_read_advice`, `_write_advice`, `_read_lessons`, `_write_lessons`, `_close_advice`, `close_outcomes(...)`, `apply_verdict(...)`, `_apply_verdict_counters(...)`.

### 5.10 `advice_log.py` (299 lines)
- **Role:** Append-only JSONL of every piece of advice, with outcome tracking.
- **Capabilities:** `_ensure_dir`, `new_advice_id`, `log_advice`, `read_advice`, `update_outcome`, `set_event_cause`, `set_cause_matching`, `find_open_duplicate`, `expire_stale`, `save_atomic_at`.

### 5.11 `event_cause.py` (174 lines)
- **Role:** Auto-tag urgent advice with a cause slug derived from the game's own alerts.
- **Capabilities:** `derive_event_cause(alerts=None, *, text=None, categories=None)`, `backfill(run_id=None, *, all_runs=False, dry_run=False)`, `main()`.

---

## 6. Data, wiki, and persistence

### 6.1 `wiki.py` (372 lines)
- **Role:** Fetch RimWorld wiki pages and convert to clean markdown.
- **Capabilities:** `_load_manifest`, `_save_manifest`, `fetch_pages`, `_strip_html`, `convert_pages`, `main()` (fetch/convert subcommands).

### 6.2 `quests.py` (187 lines)
- **Role:** Quest context for snapshots and debrief bundle (bundle v3).
- **Capabilities:** `clean_text`, `load_registry`, `save_registry`, `list_quests`, `_detail`, `update`, `summary_lines`, `quests_from_snapshots`.
- **Storage:** `runtime/<run>/quests.json` (`config.quests_file`).

### 6.3 `replay.py` (237 lines)
- **Role:** Replay harness for Layer 2 reflex actions (records game-client calls instead of writing).
- **Capabilities:** `MockCounselor`, `_snapshot_sort_key`, `_load_snapshots`, `_game_state_from_snapshot`, `_drafted_names`, `_has_drafted_status`, `run_replay`, `main()`.
- **Entry point:** `python -m smartrim.replay`.

### 6.4 `timelapse.py` (299 lines)
- **Role:** In-game screenshots at configured hours, compiled into an animated GIF.
- **Capabilities:** `capture(run_id=None, label=None)`, `list_captures(run_id=None)`, `build_gif(run_id=None, output=None, duration=800)`, `should_capture_now()`, `main()`.
- **Storage:** `runtime/<run>/timelapse/index.json` plus the captured PNGs.

### 6.5 `runmarker.py` (343 lines)
- **Role:** Run-end markers: the single owner of `runtime/<run-id>/end.json`.
- **Capabilities:** `is_inconclusive`, `validate_marker`, `derive_end_state`, `has_run_data`, `find_unfinished_runs`, `close_run`, `close_abandoned_runs`, `main()`.
- **CLI:** `list` / `close` / `status` / `sweep`.

### 6.6 `protocol.py` (65 lines)
- **Role:** What a comparable run is, and how to enforce it.
- **Capabilities:** `PROTOCOL`, `ENFORCED_KEYS`, `normalize`, `protocol_fingerprint`, `stamp`, `protocol_matches`.

### 6.7 `notify.py` (151 lines)
- **Role:** Desktop notifier for urgent alerts (always-on-top popup + beep).
- **Capabilities:** `check_once()`, `main(argv=None)` (`--once`, `--interval N`).

---

## 7. UI

### 7.1 `dashboard.py` (1377 lines)
- **Role:** Streamlit dashboard for monitoring, advice browser, lessons, run history, debriefs.
- **Capabilities:** `load_current_alerts`, `load_all_advice`, `load_lessons`, `load_runs_metadata`, `load_run_snapshots`, `load_debriefs`, `get_live_game_state`, and ten tabs: `command_center_body`, `live_monitor_tab`, `capabilities_tab`, `survey_tab`, `blueprints_tab`, `timelapse_tab`, `advice_browser_tab`, `lesson_explorer_tab`, `run_history_tab`, `debrief_viewer_tab`, `main()`.

### 7.2 `data.py` — see 3.17. The dashboard and the TUI both load through it.

### 7.3 `tui/` (14 files) — Textual terminal UI
- **Role:** Eight screens (`tui/app.py` + `tui/screens/*`): live monitor, command center, advice, lessons, runs, debriefs, timelapse, workflow.
- **Entry point:** `python -m smartrim.tui` (also `smartrim` / `smartrim tui`).
- **Notes:** Reuses `data.py` loaders, so no view needs its own plumbing.

### 7.4 `tools/` (3 files) — standalone helper commands
- `designate_trees.py` — designate trees for harvesting over an area.
- `scan_resources.py` — scan an area cell by cell for items.
- `Notes:** Run directly; not part of the sidecar's poll loop.

---

## 8. Schemas (`schemas/`)

| File | Role |
|---|---|
| `lesson.schema.json` | Schema for lessons (`memory/lessons.jsonl`). Must stay in sync with situation enums. |
| `advice.schema.json` | Schema for advice records. |
| `snapshot.schema.json` | Schema for daily snapshots. |
| `end.schema.json` | Schema for run-end markers (`runtime/<run>/end.json`). |

---

## 10. Tests (`tests/`)

The pytest suite (see `python -m pytest`), `pythonpath = ["src"]`. `tests/conftest.py`
gives every test a private runtime root and points the path-caching modules at it,
so the suite never writes into the repository's `memory/` or `runtime/`. No external
services are required; the live SmartRim mod is optional and used only for smoke checks.

| Test file | Covers |
|---|---|
| `test_situation.py` | Situation classifier + lesson retrieval. |
| `test_lesson_store.py` | Jsonl/SQLite lesson store. |
| `test_phase1.py` | Phase 1 monitor/reflex. |
| `test_no_colony.py` | Monitor behavior without colony. |
| `test_reflex_actor.py` | Reflex actor + preconditions. |
| `test_replay.py` | Replay harness. |
| `test_cli.py` | CLI commands. |
| `test_outcomes.py` | Outcome tracking. |
| `test_advice_dedupe.py` | Advice deduplication. |
| `test_bundle_v3.py` | Debrief bundle v3. |
| `test_debrief_llm.py` | LLM debrief analysis. |
| `test_debrief_bundle.py` | Debrief bundle. |
| `test_evaluate.py` | Evaluation harness. |
| `test_eval_models.py` | Model evaluation. |
| `test_run_protocol.py` | Run protocol. |
| `test_candidate_lessons.py` | Candidate lesson generation. |
| `test_wiki.py` | Wiki fetch/convert. |
| `test_registry.py` | Catalog fixtures, policy resolution, no stale names. |
| `test_recipes.py` | Recipe engine, sources, validation, shipped recipes. |
| `test_tasks.py` / `test_task_outcomes.py` / `test_monitor_planner.py` | The planner board, its verdicts, and the poll-loop wiring. |
| `test_survey.py` / `test_blueprints.py` | Survey artifacts and remembered layouts. |
| `test_capability_store.py` | Proposals, promote/reject, CLI. |
| `test_dashboard_capabilities.py` / `test_dashboard_ascii.py` | Dashboard loaders and the monospace ASCII stack. |
| `test_memory_edit.py` | Editing lessons and blueprints from a UI, plus the edit trail. |
| `test_advice_maintenance.py` | Advice outcome maintenance and expiry. |
| `test_pipeline.py` | The post-run pipeline. |

Fixtures live in `tests/fixtures/` (e.g., `snapshot_day13.json`).

---

## 11. Scripts & launchers

| File | Role |
|---|---|
| `install.ps1` / `install.sh` | Create venv + install deps (`pip install -e ".[dev]"`). |
| `smartrim monitor start` | Launch the monitor (adviser on; `--observe-only`, `--force`, `--mod-url`). |
| `smartrim monitor stop` | Stop the monitor. |
| `smartrim dashboard` | Launch the Streamlit dashboard. |
| `start-tui.ps1` / `start-tui.sh` | Launch the Textual TUI. |
| `smartrim notify` | Launch the desktop notifier. |
| `smartrim ollama start|stop|status` | Ollama lifecycle helpers. |
| `watchdog-monitor.ps1` | Monitor watchdog. |
| `scripts/bench_ollama.py`, `bench_retry.py`, `report_bench.py` | Local-LLM benchmark helpers. |

---

## 12. Configuration & metadata

| File | Role |
|---|---|
| `pyproject.toml` | Project metadata, optional extras (`dev`, `cloud`, `dashboard`, `tui`), pytest config (`pythonpath = ["src"]`), Python floor `>=3.11`. |
| `ruff.toml` | Lint config: target `py313`, line-length 100, rules E,F,I,UP,B,SIM,C4,ISC,PIE,RUF. |
| `.env.example` | Environment configuration template (copy to `.env`, gitignored). |
| `.gitignore` | Ignores runtime data, venv, caches. |
| `AGENTS.md` | Agent/human working guide (this is the canonical reference). |
| `README.md` | User-facing getting started. |
| `CONTRIBUTING.md` | Contribution workflow. |
| `CHANGELOG.md` | Change log. |
| `PLAN.md` | The capability-registry plan and per-phase status. |
| `WORKFLOW.md` | The lesson workflow (create, review, save, retire). |
| `docs/MOD-API.md` | SmartRim mod JSON-RPC API reference. |

---

## 13. Data flow summary

1. **Monitor** polls the SmartRim mod JSON-RPC API (`state.summary`, `state.pawns`, `state.quests`, `state.research`, …) every `POLL_INTERVAL` through `ModClient`.
2. **Situation classifier** (`situation.py`) turns raw state into a situation dict (phase, threats, resources, difficulty, storyteller, biome) plus the infrastructure gaps.
3. **Lesson retrieval** (`lesson_store.py`, via `situation.retrieve`) FTS-searches `memory/lessons.jsonl` (via the SQLite index) for matching lessons.
4. **Reflex actor** (`reflex_actor.py`) executes whitelisted guarded actions (dry-run by default).
5. **Daily say** (`say_daily.py`) composes a status+advice message and displays it through the SmartRim mod UI (`ui.show_message` or counselor advice).
6. **Advice log / outcomes** record what was advised and close outcomes at snapshots; lesson confidence updated.
7. **Planner** (`tasks.py`, off by default) keeps a durable board of the gaps the sidecar and the alerts agree on, and dispatches its top actions through the same gate.
8. **Dashboard / TUI** (`dashboard.py`, `tui/`, both through `data.py`) visualise alerts, advice, lessons, runs, debriefs, surveys, blueprints and the capability surface.
9. **Debrief** (end of run) builds a bundle from snapshots/advice and optionally runs LLM analysis, emitting candidate lessons.

---

## 14. Key design principles (from CONTRIBUTING.md)

- Deterministic monitoring; LLM only for advisory analysis.
- Graceful degradation when the LLM or SmartRim mod is unavailable.
- Game writes only through the registry gate with dry-run defaults.
- `src` layout; explicit imports; dataclasses for data.
- Ruff-clean, pytest-green, lessons validated (`python -m smartrim.situation validate`).

---

*Generated from a full repository review, last refreshed 2026-11-07.*
