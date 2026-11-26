# SmartRim Review Task List

Created from the full project review on 2026-11-25. Work top to bottom; items under each heading can be parallelized where noted.

## 1. Disarm reflexes and restore the mod build

- [x] Set local `REFLEX_KILL=1` and `REFLEX_DRY_RUN=1`; verify no monitor or reflex lock is active.
- [x] Fix the C# dispatch-logging compile error without losing the diagnostic.
- [x] Build the mod with RimWorld references. Verified with `dotnet build SmartRimMod\SmartRimMod.csproj --no-restore -p:RimWorldDir="D:\Games\Rimworld.v1.6.4850\game"`: 0 errors, 43 existing nullable warnings.

## 2. Eliminate live-game escape paths

- [x] Make replay inject an in-memory recipe runner/transport and remove the `PYTEST_CURRENT_TEST` production branch.
- [x] Route counselor direct control through the registry and all kill/dry-run/pause/human/observe-only gates.
- [x] Stop observe-only say paths from unpausing the game; never restore stale pause state.
- [x] Preserve `observe_only` and arm mode when the watchdog restarts a monitor.
- [x] Add regression tests asserting zero transport calls for replay, direct control, and observe-only mode.

## 3. Centralize action execution and auditing

- [x] Use one dispatcher for reflex, planner, counselor, CLI, and recipe writes.
- [x] Normalize game-transport results so `ok:false`, `success:false`, exceptions, and transport failures all fail closed.
- [x] Record tool names, arguments, results, correlation IDs, partial success, and direct-control actions in the audit ledger.
- [x] Validate tool arguments and ranges before dispatch.

## 4. Fix action safety primitives

- [x] Replace PID-file check-then-write locks with atomic OS-backed locking for monitors and reflexes.
- [x] Remove the `monitor`/`reflex_actor` circular import and test the normal production import order.
- [x] Ensure refusals do not start cooldowns; only actual eligible attempts should.
- [x] Stop retrying non-idempotent mod RPCs; add idempotency/correlation handling where retries are required.
- [x] Scope alert deduplication to an incident/resolution boundary instead of permanent alert IDs.
- [x] Recheck human activity immediately before every write and make human-action writes atomic.

## 5. Stabilize the RimWorld mod

- [x] Marshal every RimWorld API/settings access through one main-thread queue; remove background `LongEventHandler` mutation.
- [x] Remove synchronous self-HTTP from the in-game UI.
- [x] Replace live `Pawn` JSON round-trips with stable IDs and revalidate in one main-thread job.
- [x] Implement generation-based server start/stop/restart, queue cancellation, thread joins, and post-reload restart.
- [x] Add authentication, Origin/Content-Type checks, body/field/queue limits, timeouts, and an outer dispatcher catch.
- [x] Honor the HTTP-server enable setting.
- [x] Implement `counselor.execute_plan` through an allowlisted gated dispatcher, or disable the endpoint until ready.
- [x] Make full-auto limit reservation atomic, enforce remaining capacity, reset daily, and wire real human-input tracking.
- [x] Fix `CopyToMods` Defs deployment and JSON advice parsing.
- [x] Remove or dev-gate per-job/per-request production logging.

> Live verified 2026-11-26: authenticated health/time/summary RPCs succeed; unauthenticated and wrong-token requests return 401; wrong Content-Type returns 415; bad Origin returns 403; oversized bodies return 413; full-auto plan execution and HTTP human-input reset are fail-closed. Real GUI input correctly activates the human deferral window.

## 6. Repair persistence, planning, and evaluation integrity

- [x] Preserve unknown lesson provenance fields during edits.
- [x] Make lesson/advice/task writes atomic and serialized; make SQLite reindex transactional.
- [x] Make promotion fallback idempotent so partially written batches are not duplicated.
- [x] Make outcome application exactly-once across crashes and write failures.
- [x] Fix planner action mappings, including research-to-research rather than research-to-beds.
- [x] Do not classify unexecuted retry exhaustion as lesson failure.
- [x] Validate and persist real `L-XXXX` lesson lineage.
- [x] Include coordinates in build-task dedupe and accept `(0,0)` as valid.
- [x] Anchor run-ID parsing, reject path traversal, and add containment checks to every run-path entry point.
- [x] Include archived runs in evaluation or rewrite archived marker paths.
- [x] Read the requested run's advice ledger when generating debriefs.
- [x] Use final `end-day-*` snapshots and meal-aware food units in debrief bundles.
- [x] Correct arm labels, pause counts, and event metrics.
- [x] Prevent pipeline dry-run writes/LLM calls and stop sweeps from closing the live run.
- [x] Bound background-future retention and reject stale planner dispatches.

> Validated 2026-11-25: 914 tests passed, 1 skipped; changed-file Ruff, compilation,
> lesson validation, and diff checks passed. Global Ruff's six remaining findings
> are the pre-existing violations tracked by task #7.

## 7. Repair CI, packaging, schemas, UI, and launchers

- [x] Fix all Ruff violations and keep CI green.
- [x] Declare core runtime dependencies and package required data, or explicitly restrict distribution to editable installs.
- [x] Add clean core-install, extras-install, wheel-install, and C# build jobs.
- [x] Mark shell scripts executable in Git.
- [x] Reconcile and enforce JSON Schemas against tracked data and every writer.
- [x] Escape dashboard HTML and bind write-capable UIs to loopback with authentication.
- [x] Make dashboard loaders tolerate concurrent partial writes.
- [x] Restore player pause/window state during timelapse and sanitize capture labels.
- [x] Fix startup-lock cleanup, process scoping, cwd handling, and developer-specific launcher paths.
- [x] Remove the legacy HTTP transport, CLI wrapper, self-proxy default, and preserve argument forwarding.
- [x] Fix TUI workflow portability/process inspection.
- [x] Reconcile README, `.env.example`, module docs, action counts, and safety descriptions; remove legacy local transport config.

> Validated 2026-11-26: 1152 tests passed, 3 skipped; global Ruff, compilation,
> lesson/schema validation, and diff checks passed. A clean Python 3.13 wheel
> build/install passed with `SMARTRIM_DATA_DIR`, and the portable C# build against
> published RimWorld reference assemblies completed with zero errors.

## 8. Harden the test suite

- [x] Remove tautological assertions and mocks that bypass the real safety gate.
- [x] Restore shared module globals and registry state after every test.
- [x] Add multiprocess lock/race, crash-recovery, schema, launcher, dashboard escaping, and mod lifecycle tests.
- [x] Run tests in randomized order and add coverage/quality thresholds.

> Validated 2026-11-26: 1191 tests passed, 3 skipped in reproducible randomized
> order; line coverage is 70.11% (70% CI floor). Global Ruff, compilation,
> lesson/schema validation, and diff checks passed.

## 9. Make SmartRim the only game transport

- [x] Route the Python runtime through `SmartRimClient` over authenticated
  `ModClient` JSON-RPC calls to `localhost:8788`; remove the retired transport,
  proxy server, dependencies, configuration, and CLI command.
- [x] Add native mod RPCs for alerts, map/resources/zones/things/architect/power,
  richer pawns/research, and validated pause/unpause.
- [x] Make unsupported tools and writes fail closed with no fallback transport.
- [x] Migrate launchers to `-ModUrl` / `--mod-url` and authenticated
  `mod.health` / `counselor.mode.get` preflight checks.
- [x] Remove legacy terms and transport-bearing docs/images/source archive from
  the current tree; document the exact 33-method mod surface and adapter catalog.
- [x] Add adapter, thread-safety, launcher-auth, and mod-RPC contract tests.
- [ ] After RimWorld is reopened, live-verify the native RPCs and start the
  adviser-on monitor with reflexes still disarmed.
