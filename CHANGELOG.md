# Changelog

All notable changes to SmartRim will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **SmartRim is now the only game transport.** The Python runtime uses
  `SmartRimClient` over the authenticated in-game mod API on `localhost:8788`;
  the retired external transport, proxy server, configuration, launcher flags,
  tests, and source archive have been removed. Unsupported tools and writes fail
  closed instead of falling back to another transport.
- **The mod exposes native colony RPCs** for alerts, map metadata, resources,
  zones, filtered things, architect designs, and power grids. Pawn reads now
  include stable ids, coordinates, drafting state, and top skills; research reads
  include available projects and progress. `time.set_speed` accepts only
  validated pause/unpause actions.
- **Monitor launchers preflight the real mod API** with authenticated
  `mod.health` and `counselor.mode.get` calls. Use `-ModUrl` / `--mod-url` or
  `MOD_URL` to override the default endpoint.

### Fixed

- **Native state queries treated optional parameters as required.** Omitted
  `state.things` summary/radius options and `state.alerts` limits could return
  `ok:false` with a null error. They now use documented defaults, and research
  reads return `No map loaded` instead of a null-reference error at the main menu.
- **Placement recipes had no anchor on an empty map.** `center()` chained
  colonist cells -> zone centres -> beds, and all three are absent on a day-0
  colony; the colonist readout also carried no coordinates. It returned `None`
  and `ensure-beds`, `ensure-walls` and `ensure-stockpile` all failed with
  "cannot locate the colony centre", exhausted the retry cap and expired.
  Found live during the 2026-11-08 autonomy run, where it was the single wall
  stopping the colony. `center()` now also reads pawn cells from the game client
  and, as a last resort, the map centre from the map-size readout - a placeholder
  site rather than no site.

- **`has_no_power` read the wrong payload key.** It looked for `power.grids` /
  `powerGrids`, but the power-network readout answers with `nets`, so a powered colony
  reported no power: run-016 fired `ensure_power` 27 times and run-017 10 times
  on live grids. `situation.power_has_nets` owns the shape question now, and both
  the reflex precondition and the planner's `no_power` gap read it.
- **`has_no_beds` / `has_no_walls` were permanently false.** `game_state()` asked
  the building readout for category `bed`/`wall`, which are not in the capability's enum, and
  the server silently ignores an out-of-enum filter — so the count came back as
  the whole map. One `category="building"` read is now split locally by label,
  and the recipe sources refuse an out-of-enum category instead of querying the
  whole map for it.
- **Planner dispatch bookkeeping never reached the board.** `_apply_planner`
  saved the board *before* `dispatch_plan` mutated it, so `task.executed` and
  `retry_count` were discarded every poll: `task_verdict` reported every executed
  task as *"resolved without a sidecar action"* and the retry cap reset each
  turn. The save now happens after dispatch (in a `finally`).
- **Recipe writes bypassed the policy gate.** `_Context.write`/`transport` called
  the client directly, so a `policy: allow` recipe could execute a `forbid`-listed
  tool; `validate_recipe` policy-checked only the optional `tools:` declaration,
  never the tool a step calls. Both now go through `registry.dispatch`, and a
  registry-held write is recorded as an intent rather than counted as executed.
- **`capability promote` validated against `None`.** It built its registry from
  `get_default()`, which is unset outside `main()`, so promotion applied no
  catalog or policy check at all. It now uses the same policy-aware registry as
  `capability list`/`validate`, which also fixes the offline cache path that
  reported every write as `dry-run` and nothing as `forbid`.
- **The planner ignored `reflex pause`.** `dispatch_plan` resolved only the kill
  switch and dry-run flag; an operator who paused sidecar actions still received
  planner writes. `_reflex_paused` mirrors the actor's pause semantics.
- **`food_low` counted raw ingredients as meals** while `normalize_snapshot` in
  the same module refused to. `_ready_to_eat_food` is the one definition.
- **A failed planner dispatch was audited as `skipped_reason: policy_dry_run`.**
  The row now carries what actually happened.
- **The planner's sentinel fallback crashed the advice log.**
  `_planner_run_id()` fell back to the `current-run` sentinel, which reached
  `open(None, "a")`. It returns `None` when no run is known, and
  `advice_log.log_advice` refuses to write instead of raising.
- **Refusal decisions were not audited.** `kill_switch`, `paused`, `lock_held`,
  `human_window`, `duplicate` and `cooldown` lived only in the value `evaluate()`
  returns, which the monitor discards; they now reach `actions.jsonl` once per
  transition, as the safety model documents.
- **Unknown reflex preconditions failed open.** A typo in `reflex.yaml` silently
  removed the guard (`all([]) is True`); it now blocks the action and logs.
  `has_unassigned_colonist` also no longer raises on a non-dict alert, which
  used to abort every remaining action for that poll.
- **A malformed recipe file could kill the monitor.** `RecipeError` escaped
  `load_recipes` into `poll_once`; a bad file is now skipped with an error log,
  and a non-mapping `needs:` raises `RecipeError` instead of `ValueError`.
- **Stale runs suppressed this run's reflexes.** `_in_cooldown` ignored `run_id`.
- **Manual end markers lost the biome.** `runmarker.close_run` read `meta.json`
  but wrote only `arm`/`observe_only`; `biome`/`map_name`/`biome_source` now
  round-trip, as `schemas/end.schema.json` documents.
- **`policy_for` let the read convention beat `forbid`**, the opposite of what
  `capability_policy.yaml` promises; `load_policy` survives a malformed file and
  reads a scalar `allow:` as one tool instead of three letters.
- **The shared game client mutated its JSON-RPC counter from two threads.** The
  monitor shares one client with its background worker; id assignment and
  throttling are now one critical section.
- **Promotion silently dropped a recipe's `needs:` gate.**
- **Snapshot sorting was a string sort** (day-10 before day-9) in the dashboard
  loaders; it sorts by day number now.
- **The run's final snapshot had an unremarkable name**: `final_day` was computed
  and discarded. It names the file now (`end-day-<days_passed>.json`).

### Docs

- `docs/CHEATSHEET.md` repaired: 9 code blocks closed with a single backtick, three
  NUL bytes and one BEL byte had eaten the defaults in the env table, and
  `debrief_bundle --run` / `sidecar/replay.py` were broken commands.
- `docs/RUN-PROTOCOL.md`: broken `python cli.py reflex`, `sidecar/*` paths, and two
  referenced files that never existed.
- README: stale `docs/local_llm/RUN-PROTOCOL.md` path, literal `\r\n` in prose,
  out-of-order step numbering (8→12→9…), "8 views"/"7 views" (10 and 8), an
  incorrect "all reflex actions ship `dry_run: true`", and an incomplete module
  roster.

### Changed

- Pre-commit's ruff hook now runs `python -m ruff check` (it still named the
  `sidecar/` directory that no longer exists).

### Changed

- **Runtime state moved to `runtime/`.** Per-run artifacts (snapshots, timelapse,
  debriefs, candidates, alerts, advice, actions, quests, run markers) now live in
  `runtime/<run-id>/`; process files (pid, logs, locks, active-run pointer) live in
  `runtime/control/`. `memory/` keeps only durable knowledge (lessons, wiki, docs).
- `RUN_ID` is allocated by the monitor at startup and published to
  `runtime/control/active.json`; `config.resolve_run_id()` replaces the
  `current-run` placeholder as the cross-process run lookup.
- `current-run` is now an explicit `UNSET_RUN_ID` sentinel and can never name a
  directory.
- Start/stop/watchdog scripts and the TUI/dashboard read the new control paths;
  the watchdog resumes the run recorded in `active.json` after a crash.
- `tests/conftest.py` isolates `runtime/` per test, so the suite cannot write into
  the repo (this leak previously produced phantom `current-run` snapshots).

### Added

- NVIDIA NIM provider (`LLM_PROVIDER=nvidia`, `NVIDIA_BASE_URL`, `NVIDIA_API_KEY`, `NVIDIA_MODEL`):
  OpenAI-compatible client, env provider overrides the task registry, and the model comes
  from `NVIDIA_MODEL` rather than a local Ollama tag
- Desktop notifier for urgent alerts (`python -m smartrim.notify` + start/stop scripts): pop-up + beep when a *new* urgent signature appears
- Dashboard resource icons (`src/smartrim/assets/icons/`)
- Stale-advice sweeper `advice_log.expire_stale()` — open records older than 3 days auto-expire before each debrief (wired into `outcomes.close_outcomes`, plus CLI `python -m smartrim.advice_log expire [days]`)
- `tests/test_advice_maintenance.py` — sweeper semantics, boundary ages, idempotency, atomic-write pin (test suite grows 186 → 194)
- `docs/local_llm/RUN-PROTOCOL.md` tracked in the repo (moved out of gitignored `.DEV/`)
- MIT License
- Gitleaks configuration with allowlist for wiki raw HTML
- Gitleaks pre-commit hook for secret scanning
- Cross-platform shell scripts (install.sh, start-monitor.sh, stop-monitor.sh, start-dashboard.sh)
- CLI entry point (main() function) to smartrim.cli for module invocation
- Streamlit dashboard optional dependency
- Structured logging configuration
- Type hints to key runtime modules (monitor, game client, config)
- Custom exception classes for the game client and monitor operations
- CHANGELOG.md for tracking project changes
- CONTRIBUTING.md for contribution guidelines

### Changed

- **`advice_log.py` is the single owner of `memory/advice/advice.jsonl`**: `outcomes.py` delegates its reads/writes — all advice rewrites now use one atomic tmp+`os.replace` implementation
- Cheat sheet rewritten and verified against the code (every command, flag, and env default checked; fixed broken code fences, `debrief_bundle` positional run id, stale `sidecar/replay.py` path)
- Project docs accuracy pass: README (module roster, `RUN-PROTOCOL.md` path, per-run snapshot layout), PROJECT-OVERVIEW (sidecar section rewrite, drifted line counts), stale `python sidecar/...` usage examples in module docstrings fixed to `python -m smartrim...`
- Dashboard rewrite: opens on a second-monitor **Command Center** view (alert banner, vitals, colonist cards, resources with icons, current advice, reflex log, quick actions, auto-refresh)
- Monitor: `contextlib.suppress` used for best-effort say pause/unpause cleanup
- Pre-commit ruff hook fixed: `sidecar tests` → `src tests`
- Lint baseline green: collapsed placeholder-only f-strings in `debrief_llm.py` (braces preserved for `.format()`), unused `resolved_model` binding dropped, import sorting, ruff `allowed-confusables` for `×`/`≈` math notation
- Updated README with cross-platform setup instructions (Windows PowerShell and Linux/macOS bash)
- Removed "Windows/PowerShell-based" limitation from README
- Fixed Python version requirement to 3.11+ (matching pyproject.toml)
- Replaced star imports with explicit imports in monitor.py and dashboard.py
- Removed unused variables (cid, situation_risks, date) to fix lint warnings
- Migrated pytest configuration from pytest.ini to pyproject.toml
- Removed deprecated requirements-dev.txt (using pyproject.toml extras)
- Updated .gitignore to fix reflex actor runtime file ignore rules
- Added python-dotenv and version bounds to dependencies

### Fixed

- `RUN_DAYS` tests no longer break when `.env` overrides it for long runs (env-forced reload + mock instead of hardcoded default)
- Non-atomic rewrite of the tracked `memory/advice/advice.jsonl` in `outcomes.py` (crash mid-write could truncate the ledger)
- Pre-commit ruff hook referenced a nonexistent `sidecar/` directory
- High-priority lint issues (F405 star-import warnings, F841 unused variables)
- Fixed .gitignore Streamlit skills paths (backslash to forward slash)
- Fixed .gitignore + prefix artifacts from diff merge

## [0.1.0] - 2026-10-26

### Added

- Initial SmartRim implementation
- Client integration for the in-game colony API
- Colony monitoring with reflex alerts
- LLM integration for debrief analysis and daily advice
- Wiki caching system for RimWorld mechanics
- Streamlit dashboard for colony visualization
- Persistent snapshots, alerts, and debriefs
- Reflex actor (Layer 2) with whitelisted guarded actions
- Test suite with 186 tests
