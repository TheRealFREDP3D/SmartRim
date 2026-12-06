# SmartRim Roadmap — Status & Plan

*Last updated: 2026-12-04*
*Detailed phase source of truth: `.DEV/ROADMAP_TO_v0.5.0.md` (local/gitignored)*

## 1. Status snapshot

| Item | State |
|---|---|
| Current branch | `feat/phase2-fact-check` @ PR #12 |
| `origin/master` | `b8bc9ca` (7 extra commits merged in P0-1) |
| PR #11 | **Merged** |
| Phase 1 | Complete and merged |
| Phase 2 | Resolution detector + fact-check implemented (opt-in via `RESOLUTION_DETECTOR=1`) |
| P0 block | P0-1…P0-11 **all done** |
| Tests | 1234 passed (`python -m pytest -q -o addopts=`) |
| Mod build | 0 errors, 0 warnings; **API v3** with 26 `game.*` RPCs |
| Deployed mod | `D:\Games\Rimworld.v1.6.4850\game\Mods\SmartRimMod` (v3 DLL deployed; RimWorld restart needed) |

### Write layer (P0-8)

The mod's RPC surface is now API v3: 26 `game.*` methods cover build/designate,
building assignment, gizmo actions, drafting, pawn orders, bills, zones, storage,
work priorities, research, gear, area renders (terrain/fertility/zones), room
graph, ground items, windows, screenshots, saves, letters, and wait-for-event.
The Python catalog declares every one, `REQUIRED_METHODS` refuses a v2 mod, and
`recipes.run_recipe` validates a recipe against the catalog *before* its first
call so a missing method can never leave a half-built room. The registry policy
still decides execution: `save_game` is `forbid`, and every other gameplay write
is `allow`, gated by `REFLEX_DRY_RUN`/`REFLEX_KILL` and by actor (recipes only
run from a reflex action or an explicit operator command).

## 2. Evaluation

### Solid
- **Phase 0**: lifecycle schema, stable `advice_id`, terminology/docs, `tasks.push` overwrite audit.
- **Phase 1**: planner/player task split, TTL/expiry, lifecycle events, Counselor Task Window, accept/reject/dismiss, candidate generation, contract tests.
- **Phase 2**: resolution detector (snapshot-diff, cooldown 900 s, observe-only safe, audited), real "Later" snooze re-armed in the mod, rating → `advice.rated` projection.
- **Write layer (P0-8)**: mod API v3, full tool catalog, pre-flight recipe validation, catalog/recipe/reflex guard tests.

### Risks / incomplete
1. **No debrief hook** — ratings aren't in `debrief_bundle` yet.
2. **No metrics** — acceptance/verified-helpful/unrelated rates not reported.
3. **`memory/wiki_facts.yaml` missing** — debrief facts empty, `verify-facts` exits 1.
4. **Codacy gate** on PR #12 still failing (external; not yet diagnosed).
5. **Phase 1.5 and Phase 2 text below is historical** — both are complete; see the status snapshot and P0 block.

## 3. Roadmap

### Phase 1.5 — Stabilize — ✅ done (P0-1)
- ~~Open a PR from `feat/phase1-task-lifecycle` → `master` with the 6 stranded commits; merge.~~ (merged `b8bc9ca`)
- ~~Create `feat/phase2-fact-check` **from updated master**.~~ (PR #12)
- ~~Fix detector: use `food_days` … add unit tests.~~ (P0-5/P0-6)
- ~~Update `.DEV/ROADMAP_TO_v0.5.0.md` + `docs/MOD-API.md`.~~ (API v3 documented)

### Phase 2 — Resolution detection & human fact-check (2–4 days)
- **Detector v2**: snapshot-diff based (`food_days`, threats, mood, power), confidence score, min active age (e.g. 1 in-game hour), per-task cooldown, dedupe, max prompts/hour.
- **Prompt UX**: show evidence ("food 1.1d → 3.2d over 2 snapshots"); real snooze for **Later** (10 min real / 1 in-game day).
- **Persistence**: emit `advice.rated` with evidence; map `yes/no/not_sure/later` → `positive/negative/neutral/deferred`; no live lesson mutation.
- **Tests**: detector cases, cooldown, rating transitions, drain projection, schema validation.
- **Metrics**: acceptance rate, verified-helpful rate, unrelated rate, time-to-triage.

**Acceptance:** verify prompt appears only once per task; ratings land in `advice.jsonl` + lifecycle log; no prompt spam.

### Phase 3 — Snapshot-diff early warning (1–2 days)
- Structured delta events with severity/confidence; configurable thresholds/cooldowns.
- Feed diff candidates into the counselor stream (extend existing `_candidate_from_snapshot_diff`).

**Acceptance:** catches gradual food/power/mood decline before hard alerts; candidates include evidence and dedupe.

### Phase 4 hook — Debrief evidence (1–2 days)
- `debrief_bundle`: "Advice Lifecycle" + "Human Fact Checks" sections (candidates, accept/reject/expire, verify detections, ratings, diffs).
- Lesson synthesis rules: `yes`=supporting, `no`=counter-evidence, `not_sure`=ignore, `later`=deferred; provenance (runs, advice_ids, ratings).

**Acceptance:** candidates cite evidence IDs; promotion remains human-gated.

### Phase 5 — Memory quality & retrieval (later)
- Verified-evidence ranking, duplicate/contradiction handling, decay/retirement, effectiveness reporting.

### Phase 6 — Autonomous play milestone (later)
- Control MVP + action verification loop + autonomy levels, gated by verified memory.

## 4. Immediate next actions
1. **Restart RimWorld** so the deployed v3 DLL loads, then smoke-test one read (`room_graph`) and one dry-run write.
2. **Restart the monitor** so it loads the cooperative-stop code, then verify `monitor stop` → `monitor status` shows stopped with no stale `runtime/control/` files.
3. **Diagnose Codacy** on PR #12 (external gate only).
4. ~~P1-7 — restore `memory/wiki_facts.yaml`~~ — ✅ done (36 facts, 33 verified, `verify-facts` passes)

## 5. Quality gates
- `python -m ruff check` (CI)
- `python -m pytest -q -o addopts=` (1218 tests)
- `dotnet build SmartRimMod/SmartRimMod.csproj -c Release` (0 errors, 0 warnings)
- In-game smoke: Activate alert, candidate TTL, Accept → red, Reject/Dismiss, verify prompt, no UI freeze
