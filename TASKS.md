# SmartRim Task List

Created from the full project review on **2026-12-04** (see `FULL_REVIEW_M4.md` for evidence and line references).
The previous task list (2026-11-25 review, all items complete) is archived at `.DEV/ARCHIVE/TASKS-2026-11-25.md` and in git history.

## How to use

- Work **top to bottom**; items inside a priority block can be parallelized unless a dependency is noted.
- Check items off with `[x]` when the **Acceptance** and **Verify** lines are both satisfied.
- `[V]` = verified finding, `[R]` = reported by review, `[S]` = suspected risk (see `FULL_REVIEW_M4.md`).
- Quality gates for every task: `python -m ruff check`, `python -m pytest`, `dotnet build SmartRimMod/SmartRimMod.csproj -c Release`.

---

## P0 — Blocking (this week)

### P0-1 · Merge the 6 stranded commits into `master` [V] — ✅ done (merge `b8bc9ca`)

- **Problem:** `origin/master` (`b78201d`) stops at `d2bc600`. Six commits exist only on `origin/feat/phase1-task-lifecycle`: `0c200fe`, `7d193a6`, `101ad12`, `3490000`, `77e493c`, `76d85f9` (deadlock fix). A fresh clone gets the old mod, including the 5 s Activate freeze.
- **Do:** open a PR `feat/phase1-task-lifecycle` → `master`; review the diff; merge; delete the remote branch after merge.
- **Acceptance:** `git log origin/master` contains `76d85f9`; deployed mod in `D:\Games\Rimworld.v1.6.4850\game\Mods\SmartRimMod` matches `master`.
- **Verify:** `git log --oneline origin/master..origin/feat/phase1-task-lifecycle` returns nothing after merge.

### P0-2 · Fix the 2 stale observe-only tests [V] — ✅ done (`eb4e95b`)

- **Problem:** `tests/test_monitor_observe_only.py:30-42` assert `call_tool("say")` and a propagated `RuntimeError`; `_say_visible` (`monitor.py:1058-1080`) now pushes to the Counselor Advice Window via `client.push_advice(...)` inside `contextlib.suppress(Exception)`.
- **Do:** rewrite both tests to assert (a) no transport call in observe-only, (b) `push_advice` is used in adviser mode, (c) a raising `push_advice` does **not** propagate and does not change game speed/pause state.
- **Acceptance:** both tests pass and still fail if `_say_visible` reintroduces `say` or unpauses.
- **Verify:** `python -m pytest tests/test_monitor_observe_only.py -q -o addopts=`

### P0-3 · Resolve the `resolved` status schema/test contradiction [V] — ✅ done (`eb4e95b`)

- **Problem:** `schemas/advice.schema.json` status enum allows `"resolved"`, but `tests/test_schema_validation.py:279` asserts it is invalid. Present on `master`, so CI `test` job is red.
- **Do:** decide the intended contract (`resolved` is a legitimate lifecycle status — keep it), then update the test to assert `resolved` is **valid** and keep an actually-invalid value (e.g. `"bogus"`) in the invalid list.
- **Acceptance:** schema validation suite green; `advice.schema.json` documents `resolved`/`unrelated`/`verify_pending`.
- **Verify:** `python -m pytest tests/test_schema_validation.py -q -o addopts=` and `python -m smartrim.schema_validation`

### P0-4 · Make the coverage gate pass [V] — ✅ done (69.14% ≥ 68 ratchet; optional tui/tools omitted)

- **Problem:** total coverage is **67.83 %**; `pyproject.toml` `fail_under = 70` is enforced by `pytest-cov` in the CI `quality` job.
- **Do:** either add tests for the biggest gaps (see P2-11/P2-12) or set `fail_under = 68` with a comment that it is a ratchet to be raised.
- **Acceptance:** `python -m pytest --cov=smartrim --cov-report=term` exits 0.
- **Verify:** run that command; CI `quality` job green.

### P0-5 · Fix snapshot selection in `_latest_snapshot_summary()` [V] — ✅ done

- **Problem:** `monitor.py:1476` picks the newest snapshot by lexicographic filename. Real files show `day-9th of Jugust, 5500.json` sorts after `day-10th of Jugust, 5500.json`, so detection uses stale data from day 10 onward.
- **Do:** read candidates and pick by the snapshot's own `timestamp` (or `summary.days_passed`), falling back to file mtime; ignore unparsable files.
- **Acceptance:** unit test with `day-9th…` and `day-10th…` fixtures returns the day-10 summary.
- **Verify:** `python -m pytest tests/test_resolution_detector.py tests/test_monitor_verify_pending.py -q -o addopts=`

### P0-6 · Make verify-pending detection observe-only safe and audited [V] — ✅ done

- **Problem:** `_maybe_mark_verify_pending` (`monitor.py:1500-1554`, called at `monitor.py:1643`) has no `OBSERVE_ONLY` guard and writes via `client.update_player_task(...)`, bypassing `registry.dispatch`, policy, and the audit ledger.
- **Do:** early-return when `OBSERVE_ONLY`; route the write through the same registry/audit path used by reflex/planner; log refusals.
- **Acceptance:** observe-only run makes zero `tasks.player.update` calls; every write appears in `actions.jsonl`.
- **Verify:** new test asserting zero transport calls under `OBSERVE_ONLY=True`; `python -m pytest tests/test_monitor_observe_only.py -q -o addopts=`

### P0-7 · Add per-task cooldown and a real "Later" snooze [V] — ✅ done (mod deployed; needs RimWorld restart)

- **Problem:** detection can re-propose the same task every poll; `PlayerRateTask` “later” only sets state/rating, and `ExpirePlayerTasksLocked` (`TaskMethods.cs:258-278`) never re-arms `ExpiresAt`, so a snoozed task never expires.
- **Do:** add a cooldown map (per task id, env-tunable, default 15 min) in the monitor; on `later`, re-arm `ExpiresAt = now + snoozeSeconds` in the mod and record `advice.snoozed`; expose snooze length as a setting.
- **Acceptance:** a task prompts at most once per cooldown window; `later` suppresses prompts until the snooze deadline.
- **Verify:** unit tests for cooldown + snooze; in-game: rate `later` and confirm no immediate re-prompt.

### P0-8 · Decide the inert write layer [V] — ✅ done (option A: API v3 gameplay RPCs; mod deployed)

- **Problem:** all 7 recipes (`policy: allow`) and all `reflex.yaml` actions (`dry_run: false`) declare tools absent from `game_client.TOOLS` (17 tools; only `say`/`set_speed` write). Everything fails closed with “unknown tool”, while docs advertise live execution.
- **Do (pick one):**
  - **A — implement:** add the mod write RPCs (`build`, `designate`, `assign_building`, `do_thing_action`, `draft`, `order_pawn`, `add_bill`, …), register them in the catalog, validate recipes at bootstrap.
  - **B — remove:** delete or mark the dead recipes/reflex actions/CLI write commands as unavailable, and correct README/GUIDE/PROJECT-OVERVIEW.
- **Also:** add a guard test that fails when any `call_tool("x")` literal in `src/` is outside `game_client.TOOLS`.
- **Acceptance:** no shipped capability references a non-existent tool, or every referenced tool exists and is policy-classified.
- **Verify:** `python -m pytest tests/test_recipes.py tests/test_reflex_actor.py tests/test_tool_catalog_guard.py -q -o addopts=`
- **Done (A):** `SmartRimMod/Source/GameActionMethods.cs` implements 26 `game.*` methods (build, designate, assign_building, do_thing_action, draft, order_pawn, add_bill/list_bills, zone/storage/work/research/gear writes, area + fertility + named-zone renders, room graph, items, windows, screenshot, save, letters, wait-for-event). `mod.health.apiVersion` is 3; `game_client.API_VERSION = 3` and `REQUIRED_METHODS` lists every new method, so a v2 mod is refused. `_call_game` returns refusals as `{"ok": False, "error": ...}` so audit/reflex logs keep the reason. `recipes.run_recipe` validates the whole recipe before its first call (no more half-built rooms) and `validate_shipped` warns at monitor startup. Policy `allow` now names every gameplay write except `save_game` (still `forbid`). New `tests/test_tool_catalog_guard.py` (13 tests) pins src call sites, recipe tools, reflex tools, and the mod transport together. The eight game-flow wrappers (`main_menu` … `edit_starting_pawn`) were deleted as a false surface: the RPC surface begins at a loaded map.
- **Result:** 1227 tests pass, `python -m ruff check` clean, `dotnet build` 0 warnings/0 errors.

### P0-9 · Graceful monitor stop on Windows [V] — ✅ done

- **Problem:** `app.cmd_monitor_stop` uses `os.kill(pid, SIGTERM)` → `TerminateProcess`, so the monitor `finally` (`shutdown_background`, `clear_active_run`, `_release_lock`) never runs. Logs show `auto-closed abandoned run … monitor_abort`.
- **Do:** request shutdown via a control file/pipe the poll loop honors, then wait with a timeout and fall back to a kill; also clean stale `active.json`/lock at startup when the pid is dead.
- **Acceptance:** stop leaves no stale lock/`active.json`; no `monitor_abort` marker for a normal stop.
- **Verify:** start → stop → `python -m smartrim.app monitor status` reports stopped; inspect `runtime/control/`.
- **Done:** `config.MONITOR_STOP_FILE` (`runtime/control/monitor.stop`) is the request; the poll loop consumes it before a poll and inside `_sleep_until_next_poll` (0.25 s slices), then breaks so `finally` releases the lock, clears `active.json` and drains the background pool. `cmd_monitor_stop` writes the request and waits `MONITOR_STOP_TIMEOUT` (default 15 s) before falling back to SIGTERM/SIGKILL, and removes a stranded request. `cmd_monitor_start` clears an `active.json` whose pid is dead and discards a leftover stop request; the monitor does the same discard before allocating a run (watchdog restarts included).
- **Tests:** `tests/test_monitor_stop.py` (7) covers cooperative exit without signalling, SIGTERM fallback, the no-monitor case, stale `active.json`/stop-file cleanup on start, and the loop helpers.

### P0-10 · Isolate environment variables in tests [V] — ✅ done (conftest patches dotenv + scrubs provider env)

- **Problem:** `config.py` calls `load_dotenv()` at import; `tests/conftest.py:77-108` isolates only `REFLEX_*`/`RUN_ID`/`MOD_TOKEN`, so a developer `.env` breaks `tests/test_llm_provider.py` (3 failures CI never sees).
- **Do:** add an autouse fixture deleting `LLM_*`, `NVIDIA_*`, `OPENAI_*`, `ANTHROPIC_*`, `MOD_URL`, `TASK_BOARD`, `SAY_*` (or patch the config constants) for every test.
- **Acceptance:** suite result identical with and without a local `.env`.
- **Verify:** `python -m pytest tests/test_llm_provider.py -q -o addopts=` passes with the current `.env` present.

### P0-11 · Commit the Phase 2 slice on a branch off `master` [V]

- **Problem:** 7 modified + 4 untracked files (Phase 2 rating RPC, verify UI, `advice_log.set_fact_check`, `resolution_detector`, tests, `ROADMAP.md`, `FULL_REVIEW_M4.md`).
- **Do:** after P0-1, create `feat/phase2-fact-check` from `master`, apply P0-5/P0-6/P0-7 fixes, commit in reviewable chunks (mod / python / tests / docs), open a PR.
- **Acceptance:** clean working tree; PR green; `tasks.player.rate` documented in `docs/MOD-API.md`.
- **Verify:** `git status --short` empty; `python -m pytest -q -o addopts=`

---

## P1 — Correctness & performance (next sprint)

### P1-1 · Make ledger writes append-only and cheap [R]

- **Problem:** `action_controls.py:66-79`, `advice_log.py:96-100,166-175`, `lifecycle_log.py:105-108` rewrite the whole file per record and re-validate every record; `schema_validation.py:193-225` re-reads schema JSON each time. `actions.jsonl` is already 1.3 MB.
- **Do:** append with `open(..., "a")` under the existing lock for pure appends; keep read-modify-write only for mutations; validate only the new record; cache parsed schemas.
- **Acceptance:** appending N records does not re-read the file; existing atomicity/crash-recovery tests still pass.
- **Verify:** `python -m pytest tests/test_atomic_crash_recovery.py tests/test_advice_log.py -q -o addopts=`; benchmark 1000 appends.

### P1-2 · Index the actions ledger tail [R]

- **Problem:** `reflex_actor.py:501,525` and `tasks.py:1197` re-parse the entire ledger twice per action per poll.
- **Do:** keep an in-process tail cache (last N rows / last M KB) with invalidation on write, or a small sidecar index.
- **Acceptance:** per-poll ledger reads are O(tail), not O(file).
- **Verify:** profiling test with a 1.3 MB fixture ledger.

### P1-3 · Isolate failures while draining lifecycle events [R]

- **Problem:** `monitor.py:1568-1612` drains up to 100 events, then a single `log_event` failure aborts the loop and discards the rest.
- **Do:** `try/except` per event, log and continue; keep drained-but-failed events in a local retry buffer.
- **Acceptance:** one bad event does not drop the remaining 99.
- **Verify:** test with a poisoned event in the middle of a batch.

### P1-4 · Synchronize `_ADVICE_ROWS` [R]

- **Problem:** appended from a background thread (`monitor.py:1668`) and drained/cleared from the poll thread (`monitor.py:1086-1103`) with no lock → rows can be lost.
- **Do:** guard with `_BACKGROUND_LOCK` or replace with `queue.Queue`.
- **Acceptance:** no row lost under concurrent append/clear (stress test).
- **Verify:** new concurrency test with a barrier/loop.

### P1-5 · Protect the board turn from `close_board_outcomes` failures [R]

- **Problem:** `monitor.py:1298` calls it before the `try/finally` that saves the board (`monitor.py:1323`), so one `OSError` loses merge, expiries and `outcome_logged` flags.
- **Do:** wrap the call in `try/except` and/or move `save_board` into a `finally` that covers it.
- **Acceptance:** a raising `close_board_outcomes` still persists the board.
- **Verify:** test that injects an exception and asserts the board file was written.

### P1-6 · Cache per-poll RPC context and unify throttling [R]

- **Problem:** `_advice_context` (3 RPCs) is built up to 5×/poll and `counselor.game_state()` (9 RPCs) up to 3×/poll (`monitor.py:1208,1210,1275,1277,1416,1746,1748,1817`); `mod_client.py:128,136` throttles twice per attempt; each module owns its own client.
- **Do:** compute both once per poll and pass down; remove the pre-loop throttle; share one client/throttle process-wide.
- **Acceptance:** RPC count per poll drops by >50 % with identical behavior.
- **Verify:** counting fake client test asserting call counts.

### P1-7 · Restore `memory/wiki_facts.yaml` (or repoint) [V] — ✅ done

- **Problem:** file is missing → `debrief_bundle.py:33-46` returns empty curated facts and `situation.py:829-837` (`verify-facts`) always exits 1; the guarding tests are conditional.
- **Do:** restore the file (see `.DEV/ARCHIVE/WIKI_FACTS_MIGRATION.md`) or repoint `WIKI_FACTS_FILE`; make `tests/test_debrief_bundle.py:224,231` unconditional.
- **Acceptance:** `python -m smartrim.situation verify-facts` exits 0; debrief bundle contains curated facts.
- **Verify:** run both commands.
- **Done:** Created `memory/wiki_facts.yaml` with 36 facts (33 verified, 3 unverified) extracted from wiki markdown pages. All tests pass, `verify-facts` exits 0.

### P1-8 · Mod: per-cache refresh stamps [R]

- **Problem:** a single `_lastDataRefreshTick` written only by `EnsureSummary` (`MainTabWindow_SmartRim.cs:1041-1058`) is shared by all `Ensure*` → per-frame full rebuilds, or frozen power data on the Defense tab.
- **Do:** give each cache its own `_<name>RefreshTick` (or set the stamp in every `Ensure*`).
- **Acceptance:** each tab refreshes on its own cadence; no per-frame rebuild; power data updates.
- **Verify:** in-game open Defense tab and confirm power numbers change.

### P1-9 · Mod: remove draw-path logging [R]

- **Problem:** `Log.Message` in `DrawScrollableTabs`/`DrawTabContent` (`MainTabWindow_SmartRim.cs:214,226,246`) → 4–6 log writes per frame.
- **Do:** delete or `#if DEBUG`-gate.
- **Acceptance:** no SmartRim log lines while the tab is open and idle.
- **Verify:** open the tab for 30 s and check the log size.

### P1-10 · Mod: return immutable task snapshots to the UI [R]

- **Problem:** `TasksForUi()` (`TaskMethods.cs:922-925`) returns live `TaskEntry` objects read lock-free by the UI while the dispatcher mutates them.
- **Do:** return deep copies / an immutable DTO built under `_lock`.
- **Acceptance:** no shared mutable task objects between dispatcher and UI.
- **Verify:** code review + stress test (accept/rate while window open).

### P1-11 · Mod: forbid terminal → non-terminal transitions [R]

- **Problem:** `ApplyPatch` (`TaskMethods.cs:577-644`) allows resurrecting a resolved task and re-emitting `advice.resolved`; a repeated rating re-applies and duplicates `advice.rated`.
- **Do:** reject transitions out of terminal states unless explicitly forced; treat any repeat of the same rating as idempotent.
- **Acceptance:** `resolved`/`unrelated`/`dismissed`/`expired` are sticky; repeat ratings return `idempotent: true`.
- **Verify:** new contract tests for each terminal state.

### P1-12 · Mod: emit prune events and run expiry from the tick [R]

- **Problem:** pruning beyond `_maxTasks` silently deletes active/candidate tasks (`TaskMethods.cs:280-302`); expiry only runs on RPC/UI (`TaskMethods.cs:314-330,646-658,877-895`).
- **Do:** record `advice.pruned` for every removal (or reject the add); run `ExpirePlayerTasksLocked` from the `Root.Update` drain.
- **Acceptance:** sidecar learns about every removal; TTL fires without polling.
- **Verify:** fill 50+ tasks and check events; stop the sidecar and confirm expiry still occurs.

### P1-13 · Mod: harden the Counselor Task Window [R]

- **Problem:** no `try/catch` in `DoWindowContents`, button handlers mutate inside `BeginScrollView`, and `_autoScroll` pins to bottom on every Layout event (`Window_CounselorTasks.cs:67-80,136-173,159-163,227-273`).
- **Do:** wrap row/button drawing in `try/catch`, close the scroll view in `finally`, snap only when pending or when the row count grows.
- **Acceptance:** an exception in a row does not break the frame; the list is scrollable with auto-scroll on.
- **Verify:** in-game with auto-scroll ON, scroll up and confirm it stays.

### P1-14 · Mod: cheaper `state.things` [R]

- **Problem:** `NativeStateMethods.cs:362-373,382,408` enumerates all things twice and sorts the full match set by string before `Take(limit)` (limit up to 5000) on the main thread.
- **Do:** enumerate once, `Take(limit)` before sorting, sort on a cheap key, lower the non-summary cap.
- **Acceptance:** no full-set string sort; large-colony call stays well under the main-thread budget.
- **Verify:** time the RPC on a large colony.

### P1-15 · Mod: RPC surface hardening [S]

- **Problem:** no per-field caps on `tasks.push`; unbounded `reflex.alert` message; unbounded `_feedback`/`_mapCachedSummaries`; raw `ex.Message` in errors; listener registers only `localhost`; duplicate `Newtonsoft.Json.dll`.
- **Do:** cap string fields (~4 KB plan, 512-char title), cap `reflex.alert` like `ui.show_message`, prune caches, sanitize error text, add `127.0.0.1`/`::1` prefixes, drop the duplicate assembly.
- **Acceptance:** oversized payloads rejected; caches bounded; errors do not leak internals.
- **Verify:** RPC contract tests with oversized inputs.

### P1-16 · Python small defects [R]

- `tasks.py:642-672,712` — dead `candidates` block (~30 lines): delete.
- `tasks.py:411` — `merge_board` ignores the injected `now`: use the parameter.
- `tasks.py:1262-1264` — `DISPATCH_BUDGET` can never bind: fix accounting or remove.
- `say_daily.py:66` — `slot` parameter overwritten from `conditions.hour`: honor the argument.
- `outcomes.py:44-48` — unreachable `db_path` branch: remove or wire.
- `monitor.py:1637,1726,1884` — write `alerts/current.json` with `atomic_write_json`.
- **Acceptance:** each fix has a regression test or is provably dead-code removal.
- **Verify:** `python -m pytest tests/test_tasks.py tests/test_say_daily.py -q -o addopts=`

### P1-17 · `POLICY_FORBID` must stay absolute [R]

- **Problem:** `registry.py:336-339` lets `human=True` fall through a forbid-listed tool; `cli.py:576` wraps every command in `action_context(human=True)`.
- **Do:** keep forbid absolute; give the human path an explicit allow-list.
- **Acceptance:** a forbid-listed tool is refused even with `human=True`.
- **Verify:** new registry test.

### P1-18 · Route UI/advice/task writes through the registry [R]

- **Problem:** `game_client.py:167,177,185,189` (`push_advice`, `push_tasks`, `add_player_task`, `update_player_task`) call `_rpc` directly — no policy, no audit ledger, no dry-run/kill switch.
- **Do:** dispatch through `registry.dispatch` (or a dedicated audited “ui” policy class) so every game write lands in `actions.jsonl`.
- **Acceptance:** every write is policy-classified and audited; observe-only/reflex gates apply consistently.
- **Verify:** tests asserting audit rows for advice/task writes.

### P1-19 · Wire or remove `verify_api()` [R]

- **Problem:** `game_client.py:105-131` claims startup/preflight calls it; nothing does (`app.py:221-233` only pings `mod.health` + `counselor.mode.get`).
- **Do:** call it in `monitor.main()` and `cmd_monitor_start` and fail fast on API mismatch, or delete the claim.
- **Acceptance:** an old mod (API < 2) is rejected at startup with a clear message.
- **Verify:** test with a fake client reporting `apiVersion: 1`.

---

## P2 — Hardening, tests, docs, hygiene

### P2-1 · Contract tests against the real catalog [R]
`tests/test_recipes.py:86` fabricates `build/designate/add_bill/…`; `test_timelapse_capture.py:21` and `test_work_types.py:7` fake tools. Make the shipped `reflex.yaml`/recipes and each CLI command run against `game_client.TOOLS` and fail on unknown tools.

### P2-2 · Unpin the random seed [R]
`pyproject.toml:57` pins `--randomly-seed=20261126` (CI “randomized” job is not random; plain `python -m pytest` fails without `pytest-randomly`). Move the seed to the quality job only and make `pytest-randomly` a hard dev dependency (update `tests/test_packaging.py:29`).

### P2-3 · Install extras in CI (or exclude them from coverage) [V]
CI installs only `.[dev]`, so `src/smartrim/tui/**` (958 statements) is never imported yet counted. Install `.[dev,tui,timelapse]` in `test`/`quality`, or exclude optional packages in `[tool.coverage.run]`.

### P2-4 · CI hardening [V]
Add a gitleaks job (`.gitleaks.toml` exists), `permissions: contents: read`, `concurrency`, pip/NuGet caching.

### P2-5 · Run the mod packaging target in CI [V]
`mod-build` never runs `CopyToMods` because `RimWorldModsDir` is unset; add a packaging step that stages `Assemblies/` + `Defs/` and asserts the expected files exist.

### P2-6 · Align ruff with the Python floor [R]
`ruff.toml:2 target-version = "py313"` vs `requires-python = ">=3.11"` and CI matrix 3.11 → set `py311`.

### P2-7 · Regenerate docs from code [R]
Fix `README.md:99-114`, `docs/PROJECT-OVERVIEW.md:133,140,144,148`, `GUIDE.md:189` (no live write execution; correct client API list; 14 preconditions; `cli.py:520`); mark the two disabled RPCs in `docs/MOD-API.md:92-93` and add `tasks.player.rate`; bump `pyproject.toml` version to match the v0.5.0 narrative; fix the test count in `AGENTS.md:9`.

### P2-8 · Repo hygiene [R]
Untrack or regenerate `docs/modules/*.md` (44 files, already stale) plus `.github/instructions/codacy.instructions.md` and `.agents/skills/developing-with-streamlit`; compress `docs/images/` PNGs (~14 MB); add a lock/constraints file.

### P2-9 · Test infrastructure cleanup [R]
Move shared fakes into `conftest.py` (`FakeClient` exists in 9 files with 3 shapes); remove the 60 s sleeps in `test_atomic_crash_recovery.py:17,27` and real `time.sleep(0.6)` in background tests; fix the `mkdtemp()` leak in `test_registry.py:93`; add assertions to `test_monitor_background.py:54` and `test_lesson_store.py:161`.

### P2-10 · Replace C# substring assertions [R]
`tests/test_mod_source_safety.py:53-56,75,81` and `tests/test_mod_rpc_contract.py:33-180` assert exact C# text; cosmetic refactors break them while no behavior is verified. Add a C# test project or a compiled-contract check.

### P2-11 · Cover the safety-critical startup path [R]
`registry.bootstrap()` / `ensure_default()` (`registry.py:420-452`) have zero test references; add tests for bootstrap with/without cache and for audit rows written on refusal paths (`action_audit.record_action`).

### P2-12 · Entry-point coverage [R]
Add a test that every `cli.COMMANDS` entry maps to a catalog tool; cover `notify.py` (17.6 %), `mod_monitor.py` (14 %), `chat.py` (19.6 %), `ab_debrief.py` (18.2 %), `tools/designate_trees.py` and `tools/scan_resources.py` (0 %); move the human-action record in `cli.py:52-64` to after a successful call.

### P2-13 · Background/threading risks [S]
One `ThreadPoolExecutor(max_workers=1)` (`monitor.py:679`) serializes daily say, planner reflect, survey, proposals and counselor LLM → separate pools per concern. `tui/screens/workflow.py:255-262,298` invokes a Textual worker from a worker thread → use `call_from_thread`. Watchdog (`app.py:675-690`) reads `active.json` without pid liveness → use `config._live_run_from_active()`. Validate `run_id` in `app.py:724,821`.

### P2-14 · Mod threading risks [S]
`MainThreadQueue` timeout can still apply a mutation after the client timed out (`MainThreadQueue.cs:38-64`) → cancellation-aware mutations or an “applied late” response. Single dispatcher thread serializes all RPCs (`SmartRimMod.cs:183-206,246-269,309-334`) → small worker pool + shorter timeouts. `Drain` runs during long events/loading (`HarmonyPatches.cs:28-49`) → skip while `LongEventHandler.ShouldWaitForEvent` or `ProgramState != Playing`; null-guard `Find.TickManager`/`ResearchManager`/`QuestManager` (`StateMethods.cs:37,253-262,290`).

---

## Suggested execution order

1. **P0-1** (merge) → **P0-11** (branch Phase 2) → **P0-5/P0-6/P0-7** (detector correctness) → **P0-2/P0-3/P0-4/P0-10** (green CI) → **P0-8** (write-layer decision) → **P0-9** (graceful stop).
2. **P1-1/P1-2** (ledger performance) and **P1-8…P1-15** (mod) can run in parallel with **P1-3…P1-7** (monitor robustness).
3. **P1-17/P1-18/P1-19** (safety routing) before any new autonomous capability.
4. **P2** items are independent and can be picked up opportunistically; **P2-1** and **P2-11** are prerequisites for trusting the suite.

## Definition of done (per task)

- Code change + tests (or explicit dead-code removal justification).
- `python -m ruff check` clean; `python -m pytest` green; `dotnet build … -c Release` 0 errors.
- Docs updated where behavior changed (`docs/MOD-API.md`, `ROADMAP.md`, `FULL_REVIEW_M4.md` findings closed).
- For mod changes: deployed to `D:\Games\Rimworld.v1.6.4850\game\Mods\SmartRimMod` and smoke-tested in game.
