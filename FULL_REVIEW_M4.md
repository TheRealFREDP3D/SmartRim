# SmartRim — Full Project Review (M4)

- **Date:** 2026-12-04
- **Scope:** Python sidecar (`src/smartrim/`), RimWorld C# mod (`SmartRimMod/`), tests, CI, docs, repo hygiene
- **Working tree:** `feat/phase1-task-lifecycle` @ `76d85f9` + 7 modified files + 4 untracked files (Phase 2 slice, `ROADMAP.md`)
- **Method:** full test + coverage run, direct code/file verification of top claims, plus three parallel deep reviews (Python, C#, tests/CI/docs)

**Verification legend**

- **[V]** verified directly by the reviewer (command output / file read)
- **[R]** reported by deep review, not independently re-verified
- **[S]** suspected / risk — plausible, not reproduced

> Line numbers reflect the working tree at review time. `TaskMethods.cs`, `Window_CounselorTasks.cs`, `monitor.py` and `advice_log.py` have uncommitted edits, so numbers may drift.

---

## 1. Health snapshot

| Check | Result | Status |
|---|---|---|
| `python -m pytest -q -o addopts=` | **6 failed, 1189 passed** (111 s) | [V] |
| `python -m pytest --cov=smartrim` | **67.83 %** vs `fail_under = 70` → `quality` CI job fails | [V] |
| `master` suite | **1 deterministic failure** (`test_invalid_advice_records[path3-resolved]`) | [V] |
| `python -m ruff check` (touched files) | clean | [V] |
| `dotnet build SmartRimMod -c Release` | 0 errors, 26 pre-existing warnings | [V] |
| `master` vs deployed mod | 6 commits behind (incl. main-thread deadlock fix) | [V] |
| `memory/wiki_facts.yaml` | **missing** | [V] |
| Live tool catalog | 17 tools; only `say` / `set_speed` can write | [V] |

### Test failures observed (working tree)

| Test | Cause | Status |
|---|---|---|
| `test_llm_provider.py` ×3 | developer `.env` leaks `LLM_MODEL_*` into tests; `conftest.py` isolates only `REFLEX_*`/`RUN_ID`/`MOD_TOKEN` | [V] |
| `test_monitor_observe_only.py` ×2 | stale: `_say_visible` now uses `push_advice` (Counselor window) inside `contextlib.suppress(Exception)` instead of `call_tool("say")` | [V] |
| `test_schema_validation.py::test_invalid_advice_records[path3-resolved]` | `schemas/advice.schema.json` allows `status: "resolved"`, test asserts it is invalid — present on `master` too | [V] |

---

## 2. Critical findings

### C1 — The entire autonomous-write layer is inert [V]

- `memory/capabilities/recipes/*.yaml` — 7 recipes, all `policy: allow` — declare tools `assign_building, build, do_thing_action` (and others).
- `memory/capabilities/reflex.yaml` — actions with `dry_run: false` — declare `draft, order_pawn, designate, assign_building`.
- `src/smartrim/game_client.py:55-84` publishes 17 tools; none of the above exist. `game_client.py:348` returns “unsupported SmartRim tool”; `registry.py:325-326` refuses with “unknown tool”.
- `recipes.load_recipes` (`recipes.py:1016-1039`) never validates against the catalog (only `capability_store.py:147,336` does), so the mismatch is silent until run time.
- Consequence: with `REFLEX_KILL=0 REFLEX_DRY_RUN=0` every action still fails closed; `timelapse`, `work_types` and ~20 CLI write commands can never succeed. Docs advertise live execution.

**Decision required:** implement the mod write RPCs, or delete/mark the dead surface and correct the docs.

### C2 — CI is red [V]

- `master`: deterministic schema-test failure (above).
- Branch: +2 stale observe-only tests.
- `quality` job: coverage 67.83 % < enforced 70 % (`pytest-cov` enforces `fail_under`).
- `pyproject.toml:57` pins `addopts = "--randomly-seed=20261126"`, so the “randomized” CI job is not randomized, and plain `python -m pytest` errors out when `pytest-randomly` is absent.

### C3 — Game writes bypass the safety choke point [R]

- `game_client.py:167,177,185,189` (`push_advice`, `push_tasks`, `add_player_task`, `update_player_task`) call `self._rpc(...)` directly: no registry policy, no `actions.jsonl` audit, no dry-run/kill switch.
- Hot paths: `monitor.py:1073` (`_say_visible`), `monitor.py:911` (`_create_advice_candidate`).
- `registry.py:336-339`: with `human=True` a `POLICY_FORBID` tool falls through to execution, contradicting `memory/capability_policy.yaml`. `cli.py:576` wraps **every** CLI command in `action_context(human=True)`.

### C4 — `monitor stop` hard-kills on Windows [V]

`app.cmd_monitor_stop` uses `os.kill(pid, SIGTERM)`; on Windows that is `TerminateProcess`, so the monitor’s `finally` (`shutdown_background`, `clear_active_run`, `_release_lock`, `monitor.py:2019-2022`) never runs. Evidence in logs: `auto-closed abandoned run run-075-adv (stop_reason=monitor_abort, inconclusive)` and run-ID churn (`run-073` → `run-077`) across restarts.

### C5 — Phase 2 slice defects (uncommitted work) [V]

- `monitor.py:1476` `_latest_snapshot_summary()` selects the newest snapshot by **lexicographic filename**. Real files: `day-9th of Jugust, 5500.json` sorts after `day-10th of Jugust, 5500.json` → stale summaries from day 10 onward.
- `monitor.py:1500-1554` `_maybe_mark_verify_pending()` has **no `OBSERVE_ONLY` guard** and writes via `client.update_player_task(...)`, bypassing registry/audit. Called unconditionally at `monitor.py:1643`. Dormant only because `RESOLUTION_DETECTOR` defaults to `0`.
- No per-task cooldown and no real “Later” snooze timer (`PlayerRateTask` sets state/rating only; `TaskMethods.cs:258-278` never re-arms `ExpiresAt`, so a snoozed task never expires).

---

## 3. High findings — Python sidecar

| # | Finding | Location | Status |
|---|---|---|---|
| P1 | Recipe store never validated against live catalog; read sources (`_bed_pairs`) raise on first step | `recipes.py:1016-1039`, `recipes.py:472`, `capability_store.py:147,336` | [R] |
| P2 | Ledger writes are O(n²): whole-file rewrite + re-validate every record + re-read schema JSON per write. `runtime/run-069-adv/actions.jsonl` = **1,303,404 bytes** | `action_controls.py:66-79`, `advice_log.py:96-100,166-175`, `lifecycle_log.py:105-108`, `schema_validation.py:193-225` | [R] |
| P3 | Full-ledger rescans twice per whitelisted action per poll | `reflex_actor.py:501,525`, `tasks.py:1197` | [R] |
| P4 | Drained mod lifecycle events lost on first exception (no per-event isolation) | `monitor.py:1568-1612`, `lifecycle_log.py:47,105` | [R] |
| P5 | `_ADVICE_ROWS` appended from background thread, cleared from poll thread, no lock → dropped rows | `monitor.py:1086-1103`, `monitor.py:1668` | [R] |
| P6 | `close_board_outcomes` raise discards the whole board turn (called before the `try/finally` that saves) | `tasks.py:1503,1515-1517,1545`, `monitor.py:1298,1323` | [R] |
| P7 | RPC amplification: `_advice_context` (3 RPCs) up to 5×/poll, `counselor.game_state()` (9 RPCs) up to 3×/poll; ~10 s of throttle inside a 30 s poll | `monitor.py:1208,1210,1275,1277,1416,1746,1748,1817` | [R] |
| P8 | `mod_client` throttles twice per attempt; each module owns its own client/throttle; `counselor.game_state()` ignores the monitor’s client | `mod_client.py:128,136`, `counselor.py:17`, `say_daily.py:30`, `recipes.py:1516` | [R] |
| P9 | `verify_api()` is dead code and its contract comment is false (preflight only pings `mod.health` + `counselor.mode.get`) | `game_client.py:105-131`, `app.py:221-233` | [R] |
| P10 | `memory/wiki_facts.yaml` missing → debrief curated facts always empty, `situation verify-facts` always exits 1; guarding tests are conditional/vacuous | `config.py:181`, `debrief_bundle.py:33-46`, `situation.py:829-837`, `tests/test_debrief_bundle.py:224,231` | [V] |
| P11 | Smaller defects: dead candidate block; `merge_board` ignores injected `now`; `DISPATCH_BUDGET` can never bind; `say_daily` overwrites its `slot` arg; unreachable `db_path` branch; `alerts/current.json` written non-atomically | `tasks.py:642-672,712`, `tasks.py:411`, `tasks.py:1262-1264`, `say_daily.py:66`, `outcomes.py:44-48`, `monitor.py:1637,1726,1884` | [R] |

### Risks (not reproduced)

- **Single-worker background pool** serializes daily say, planner reflect, survey, capability proposals and counselor LLM — one slow provider stalls the rest (`monitor.py:679`). [S]
- **Textual worker invoked from a worker thread** (`tui/screens/workflow.py:255-262,298`) — may need `call_from_thread`. [S]
- **Watchdog can resume an abandoned run** because `active.json` is read without pid-liveness check after a hard kill (`app.py:675-690`, `monitor.py:1979`). [S]
- **Unvalidated `run_id`** in `app.cmd_session_archive` / `_run_artifacts` (`app.py:724,821`) unlike every other run-id entry point. [S]

---

## 4. High findings — C# mod

| # | Finding | Location | Status |
|---|---|---|---|
| M1 | One shared `_lastDataRefreshTick` for all `Ensure*` caches: per-frame full rebuilds, or permanently frozen power data on the Defense tab | `MainTabWindow_SmartRim.cs:1041-1058` vs `1103-1119,1178-1192,1284-1300,1323-1337,1375-1391`; caller `707-712` | [R] |
| M2 | Unconditional `Log.Message` in the draw path (4–6 writes/frame) | `MainTabWindow_SmartRim.cs:214,226,246` | [R] |
| M3 | `TasksForUi()` returns **live** `TaskEntry` objects read lock-free by the UI while the dispatcher mutates them → data race | `TaskMethods.cs:922-925`, `Window_CounselorTasks.cs:120-134,175-225`, `MainTabWindow_SmartRim.cs:843-975` | [R] |
| M4 | Terminal → non-terminal transitions allowed; resolved tasks can be resurrected; repeated rating re-emits `advice.rated` | `TaskMethods.cs:577-644,789-822` | [R] |
| M5 | Pruning beyond `_maxTasks` deletes active/candidate tasks with **no** lifecycle event | `TaskMethods.cs:280-302` | [R] |
| M6 | TTL expiry is poll/UI-driven only — no tick-driven expiry, so `advice.expired` may never fire | `TaskMethods.cs:314-330,646-658,877-895` | [R] |
| M7 | `Window_CounselorTasks` auto-scroll pins to bottom on every Layout event (list unscrollable until toggled); no `try/catch` around button handlers inside `BeginScrollView`, and `MainThreadQueue.Run` rethrows on the main thread → unbalanced IMGUI stack | `Window_CounselorTasks.cs:67-80,136-173,159-163,227-273`, `MainThreadQueue.cs:46-50` | [R] |
| M8 | `state.things` enumerates all things twice and sorts the full match set by string before `Take(limit)` (limit up to 5000) on the main thread | `NativeStateMethods.cs:362-373,382,408` | [R] |
| M9 | Dead/ineffective logic: no-op terminal branch, unreachable `"rejected"` event, `_idempotencyKeys` cleared wholesale (retry duplicates), `TryReserve` unused, human-action counter reset by `MouseMove`/`MouseDrag` | `TaskMethods.cs:512,569-572,723-733,992-997`, `FullAutoMethods.cs:32-45`, `HarmonyPatches.cs:19-20` | [R] |

### Mod risks

- **`MainThreadQueue` timeout can still apply a mutation** after the client got `TimeoutException` → double-apply on retry (`MainThreadQueue.cs:38-64`). [S]
- **Single dispatcher thread** serializes all RPCs (10 s main-thread wait, 5 s body read, 5 s write) → head-of-line blocking and 503s (`SmartRimMod.cs:183-206,246-269,309-334`). [S]
- **`Drain` runs during long events / after `ClearAllPlayData`**, and several handlers dereference `Find.TickManager`/`ResearchManager`/`QuestManager` unguarded (`HarmonyPatches.cs:28-49`, `StateMethods.cs:37,253-262,290`). [S]
- **RPC surface hardening:** no per-field caps on `tasks.push` (`plan`/`title`/`evidence`), unbounded `reflex.alert` message, unbounded `_feedback` / `_mapCachedSummaries`, raw `ex.Message` in errors, listener registers only `localhost` prefix, duplicate `Newtonsoft.Json.dll` in `Assemblies` (`TaskMethods.cs:75-134`, `MainTabWindow_SmartRim.cs:858`, `ReflexMethods.cs:16-48`, `CounselorMethods.cs:20,77-84,191-193`, `SmartRimSettings.cs:15,44,87-92`, `SmartRimMod.cs:35,371-387`, `SmartRimMod.csproj:110`). [S]

---

## 5. High findings — tests, CI, docs, hygiene

| # | Finding | Status |
|---|---|---|
| T1 | “Contract” tests validate against **invented** catalogs (`tests/test_recipes.py:86` fabricates `build/designate/add_bill/assign_building/do_thing_action/list_bills`), so ~200 tests pass over dead features; `test_timelapse_capture.py:21`, `test_work_types.py:7` fake tools; `test_reflex_actor.py:214-230` enshrines the inert state | [R] |
| T2 | `conftest.py:77-108` isolates only `REFLEX_*`/`RUN_ID`/`MOD_TOKEN`; `LLM_*`/`NVIDIA_*`/`OPENAI_*`/`ANTHROPIC_*`/`MOD_URL` leak from `.env` → 3 local-only failures | [V] |
| T3 | CI installs only `.[dev]` → TUI never imported yet counted in coverage (`tests/test_tui.py:17` `importorskip`, `tests/test_imports.py:19-20`) | [V] |
| T4 | CI hardening gaps: no gitleaks job (only a bypassable pre-commit hook), no `permissions:`, no `concurrency:`, no pip/NuGet caching; `mod-build` never runs the `CopyToMods` packaging target (`RimWorldModsDir` unset) | [V] |
| T5 | `ruff.toml:2 target-version = "py313"` vs `requires-python = ">=3.11"` and CI matrix 3.11 — `UP` rules can suggest 3.12+-only syntax | [R] |
| T6 | Safety-critical startup untested: `registry.bootstrap()` / `ensure_default()` (`registry.py:420-452`) have zero test references; `action_audit.record_action` only indirectly covered | [R] |
| T7 | Thin entry-point coverage: `cli.py` 27.7 %, `notify.py` 17.6 %, `mod_monitor.py` 14 %, `chat.py` 19.6 %, `ab_debrief.py` 18.2 %, `tools/designate_trees.py` + `tools/scan_resources.py` 0 %; `cli.py:52-64` records a human action *before* the call | [R] |
| T8 | Brittle/duplicated test infra: exact C# substring assertions (`tests/test_mod_source_safety.py:53-56,75,81`, `tests/test_mod_rpc_contract.py:33-180`), `FakeClient` redefined in 9 files, `test_atomic_crash_recovery.py:17,27` sleeps 60 s, real `time.sleep(0.6)` in background tests, `test_registry.py:93` leaks `mkdtemp()`, two tests assert nothing | [R] |
| T9 | Docs claim live write execution (`README.md:99-114`, `docs/PROJECT-OVERVIEW.md:133`, `GUIDE.md:189`); `PROJECT-OVERVIEW.md:144` lists ~30 nonexistent `SmartRimClient` methods and omits 15 real modules; `:148` cites `cli.py:441` (actual `:520`); `:140` says 13 preconditions (actual 14) | [R] |
| T10 | `docs/MOD-API.md:92-93` documents two permanently disabled RPCs as functional (`FullAutoMethods.cs:24-30,65-69`) and omits `tasks.player.rate` | [R] |
| T11 | Repo hygiene: 45 tracked-but-gitignored files (`docs/modules/*.md` ×44 + `.github/instructions/codacy.instructions.md` + `.agents/skills/developing-with-streamlit`), ~14 MB of PNGs in `docs/images/`, `pyproject.toml:7 version = "0.2.0"` vs v0.5.0 narrative, lower-bound-only deps with no lock file, `AGENTS.md:9` claims ~710 tests (actual 1195) | [R] |

**Verified as *not* problems:** `.env` is gitignored and all 50 `.env.example` keys are read by `src/`; `memory/capability_policy.yaml` allow/forbid lists are consistent with the catalog; registry dispatch/policy, reflex dry-run/kill-switch/pause/human-window, task-board lifecycle, `advice_log` atomicity and schema writers are genuinely covered (`test_registry.py`, `test_reflex_actor.py` 62 tests, `test_tasks.py` 89, `test_atomic_crash_recovery.py`, `test_schema_validation.py` 72).

---

## 6. What is genuinely solid

- **Safety core works and is tested:** registry policy/dispatch, reflex dry-run + kill switch + pause + human-action deferral, task-board lifecycle, `advice_log` atomicity, schema validation, crash recovery.
- **Phase 0/1 architecture is coherent:** stable `advice_id` end-to-end, planner/player task split, lifecycle event buffer + drain, TTL/expiry, contract tests.
- **Mod compiles cleanly** and the `MainThreadQueue` inline fix removed a real UI freeze (5 s hang on Activate).
- **Policy/config hygiene:** `.env` ignored, capability policy consistent with the live catalog, runtime state fully disposable under `runtime/`.

---

## 7. Recommended action plan

### P0 — this week

1. Merge the 6 stranded commits to `master` (deadlock fix, Alerts→Activate, UI spacing, short advice).
2. Make CI green: fix/retire the 3 stale tests, resolve the `resolved`-status schema/test contradiction, and either raise coverage or set `fail_under` to the real number (~68).
3. Fix the Phase 2 slice: select snapshots by `timestamp`/`days_passed`, add `OBSERVE_ONLY` guard, route writes through registry/audit, add per-task cooldown + snooze re-arm.
4. Decide the inert write layer: implement mod write RPCs **or** delete the dead recipes/reflex/CLI write surface and fix docs. Add one test that fails when any `call_tool("x")` literal in `src/` is outside `game_client.TOOLS`.
5. Fix Windows shutdown: graceful stop (or clean stale `active.json`/lock on start).

### P1 — next sprint

6. Ledger performance: append-only writes, validate only new records, cache loaded schemas, index the actions-ledger tail.
7. Per-event error isolation in the lifecycle drain; lock `_ADVICE_ROWS`; guard `close_board_outcomes`.
8. Per-poll RPC caching (compute `_advice_context`/`game_state` once per poll); one shared throttled client.
9. Restore `memory/wiki_facts.yaml` (or repoint `WIKI_FACTS_FILE`) and make its tests unconditional.
10. Mod: per-cache refresh stamps, remove draw-path logging, return immutable task snapshots, forbid terminal→non-terminal transitions, emit prune events, tick-driven expiry, `try/finally` around scroll views.

### P2 — hardening

11. Contract tests against the **real** catalog; `conftest` env isolation; unpin the random seed (or make `pytest-randomly` a hard dev dep); install `.[dev,tui,timelapse]` in CI.
12. CI: gitleaks job, `permissions: contents: read`, `concurrency`, pip/NuGet caching, run the mod packaging target.
13. Docs regeneration from code; `ruff target-version = "py311"`; untrack/regenerate `docs/modules`; compress images; add a lock/constraints file; replace C# substring assertions with a compiled-contract check or a C# test project.

---

## 8. How to reproduce

```powershell
python -m pytest -q -o addopts=                       # 6 failed, 1189 passed
python -m pytest --cov=smartrim --cov-report=term -q -o addopts=   # 67.83% < 70%
python -m ruff check
dotnet build SmartRimMod/SmartRimMod.csproj -c Release -p:RimWorldModsDir="D:\Games\Rimworld.v1.6.4850\game\Mods"
git log --oneline origin/master..origin/feat/phase1-task-lifecycle   # 6 stranded commits
```

## 9. Working-tree inventory at review time

```
 M SmartRimMod/Source/TaskMethods.cs
 M SmartRimMod/Source/Window_CounselorTasks.cs
 M schemas/advice.schema.json
 M src/smartrim/advice_log.py
 M src/smartrim/game_client.py
 M src/smartrim/mod_client.py
 M src/smartrim/monitor.py
?? ROADMAP.md
?? src/smartrim/resolution_detector.py
?? tests/test_advice_log_fact_check.py
?? tests/test_resolution_detector.py
```
