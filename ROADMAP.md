# SmartRim Roadmap — Status & Plan

*Last updated: 2026-12-04*
*Detailed phase source of truth: `.DEV/ROADMAP_TO_v0.5.0.md` (local/gitignored)*

## 1. Status snapshot

| Item | State |
|---|---|
| Current branch | `feat/phase1-task-lifecycle` @ `76d85f9` |
| `origin/master` | `b78201d` (PR #11 merged) |
| PR #11 | **Merged**, but only up to `d2bc600` |
| Phase 1 | Complete and merged |
| Phase 2 | First slice implemented, **uncommitted** |
| Tests | 1192 collected; targeted Phase 1/2 run = 20 passed |
| Mod build | 0 errors (pre-existing warnings only) |
| Deployed mod | `D:\Games\Rimworld.v1.6.4850\game\Mods\SmartRimMod` (ahead of master) |

### Stranded commits (on branch, not in master)

These six commits exist on `origin/feat/phase1-task-lifecycle` but are **not in `master`**:

- `0c200fe` — overview layout + stop intrusive advice messages
- `7d193a6` — prevent tab-title/metric-label clipping
- `101ad12` — shorten daily advice to 2–3 lines
- `3490000` — Alerts tab → Activate into task list
- `77e493c` — line spacing across all tabs
- `76d85f9` — **main-thread deadlock fix** (Activate froze the game)

> Consequence: a fresh clone of `master` gets the old mod behavior, including the Activate freeze.

## 2. Evaluation

### Solid
- **Phase 0**: lifecycle schema, stable `advice_id`, terminology/docs, `tasks.push` overwrite audit.
- **Phase 1**: planner/player task split, TTL/expiry, lifecycle events, Counselor Task Window, accept/reject/dismiss, candidate generation, contract tests.
- **Post-merge UX fixes**: correct, but stranded on the branch.
- **Phase 2 start**: `tasks.player.rate` RPC, rating/note persistence, verify-pending UI (Yes/No/Not sure/Later), `advice_log.set_fact_check`, rating projection in the monitor drain.

### Risks / incomplete
1. **Master ≠ deployed mod** — top debt; merge the stranded commits.
2. **Resolution detector bug** — reads `summary.get("foodDays")` but the real key is `food_days`; `call_tool("get_summary")` does not exist. Food tasks can be marked `verify_pending` even when food is still low.
3. **No anti-spam** — no cooldown, min-active-age, max prompts/hour, or real "Later" snooze timer.
4. **No evidence UX** — verify prompt doesn't show before/after numbers.
5. **No debrief hook** — ratings aren't in `debrief_bundle` yet.
6. **No metrics** — acceptance/verified-helpful/unrelated rates not reported.
7. **Docs/roadmap not updated** for Phase 2.

## 3. Roadmap

### Phase 1.5 — Stabilize (0.5–1 day) — do first
- Open a PR from `feat/phase1-task-lifecycle` → `master` with the 6 stranded commits; merge.
- Create `feat/phase2-fact-check` **from updated master**.
- Fix detector: use `food_days` (compute from resources/colonists or last snapshot), call `update_player_task` directly, add unit tests.
- Update `.DEV/ROADMAP_TO_v0.5.0.md` progress log + `docs/MOD-API.md` (`tasks.player.rate`, ratings, `verify_pending`).

**Acceptance:** master builds; 1192 tests pass; deployed mod matches master; Activate is instant.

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
1. **Merge the stranded 6 commits to master** (Phase 1.5) — biggest correctness gap.
2. **Commit the Phase 2 slice on a new branch**, with the detector key/tool fix and tests.
3. **Add cooldown + real "Later" snooze** before expanding detector logic.

## 5. Quality gates
- `python -m ruff check` (CI)
- `python -m pytest` (1192 tests)
- `dotnet build SmartRimMod/SmartRimMod.csproj -c Release` (0 errors)
- In-game smoke: Activate alert, candidate TTL, Accept → red, Reject/Dismiss, verify prompt, no UI freeze
