# SmartRim — Roadmap and Current Status

## Current milestone: v0.5.0 — Learning & Memory First

*Status date: 2026-11-29*  
*Canonical roadmap: `.DEV/ROADMAP_TO_v0.5.0.md` (local dev planning doc); milestone notes in `memory/phases.md`*

SmartRim is starting a new milestone focused on **verified learning and memory** before broader autonomous play. The previous capability-registry/planner/reflex foundation (Phases 1-5 of the earlier plan) remains in place, but the next priority is closing the attribution loop: capture facts during play, synthesize lessons at debrief, activate memory only through promotion.

## Direction

Advisor → reflex → declarative capabilities → planner → self-proposing capabilities → **verified memory loop** → safer autonomous play.

The v0.5.0 direction adds a human-fact-check learning loop:

1. Counselor detects a situation (including snapshot-diff early warnings).
2. Advice appears as a **yellow candidate** (YELLOW ALERT, TTL countdown).
3. Player accepts or ignores/rejects it. Accepted items become **red active** tasks (RED ALERT, player action engaged, reported to Active Tasklist + metadata).
4. Counselor detects likely resolution and asks for rating: **Yes / No / Not sure / Later**.
5. Play captures evidence; **debrief writes lessons**; human review/promotion activates memory.

## What is built (foundation)

### Capability / runtime foundation (complete)
- **Registry + policy**: `registry.py` loads the supported SmartRim mod catalog, applies `memory/capability_policy.yaml`, and enforces READ/ALLOW/DRY-RUN/FORBID through `dispatch()`.
- **Recipes**: `recipes.py` interprets declarative YAML capabilities with guards/steps over the registry.
- **Reflex layer**: whitelist-driven fast actions in `memory/capabilities/reflex.yaml`, gated by kill switch, dry-run, human-action window, preconditions, and policy.
- **Planner task board**: `tasks.py` keeps a durable deduped board; reflect is compute, loop applies; dispatch uses the same gates.
- **Tool-maker loop**: `capability_store.py` proposes inert dry-run recipes in `pending/`; human promotes/rejects.

### Mod UI / communication (new baseline, 2026-11-27)
- **Independent Advice Window**: `Window_CounselorAdvice` — draggable, resizable, semi-transparent, continuous advice feed with history.
- **Tasks tab**: mod Tasks tab displays pushed task board (title/category/tier/status/action/evidence/plan).
- **Mod RPCs**: `counselor.advice.push/get/history`, `tasks.push/get/clear`.
- **Python wiring**: monitor pushes advice to counselor history and pushes planner task board to mod (best-effort).

### Memory reset (2026-11-27)
- Pre-v0.5.0 memory archived to `memory/archive/pre-v0.5.0-2026-11-27/` (84 lessons: 53 active, 27 needs_review, 4 retired, plus legacy docs/artifacts).
- `memory/lessons.jsonl` is intentionally empty; clean foundation for verified-evidence learning.
- Reference knowledge kept: `memory/wiki/`, `memory/capabilities/`, `memory/capability_policy.yaml`, `memory/blueprints/`.

## v0.5.0 roadmap (learning/memory first)

### Phase 0 — Baseline & instrumentation (P0)
- [x] Canonical advice/task lifecycle event schema (`schemas/` + validation).
- [x] Stable `advice_id` end-to-end (Python advice_log -> mod push/history/UI -> rating/fact-check).
- [x] Unify terminology and document overwrite risk for `tasks.push`.
- [x] Audit `tasks.push` replace-all behavior and document Phase 1 player-safe storage split.

### Phase 1 — Unified task stream in mod UI (P0)
- [ ] Split task storage: planner tasks vs player/counselor active tasks; merged UI view.
- [ ] Candidate state + TTL. Yellow candidates appear bottom-up, countdown, auto-expire.
- [ ] Accept candidate -> red active task; counts as player action engaged; reported to Active Tasklist + metadata.
- [ ] Narrow semi-transparent Counselor Task window; Tasks tab remains unified view.

### Phase 2 — Resolution detection & human fact-check (P0)
- [ ] Detect likely resolution from snapshot deltas/rules.
- [ ] Prompt player: Yes / No / Not sure / Later, with evidence.
- [ ] Persist rating as durable event linked to `advice_id`/`task_id`/run.
- [ ] No direct live lesson mutation; ratings are evidence for debrief.

### Phase 3 — Snapshot-diff early warning (P1)
- [ ] Snapshot diff engine for food/medicine/mood/power/downed/threat trends.
- [ ] Emit yellow candidates before hard alerts where confidence is sufficient.
- [ ] Include diff timeline in debrief bundle.

### Phase 4 — Debrief acquires lessons from evidence (P1)
- [ ] Extend debrief bundle with advice lifecycle, player decisions, ratings, diffs.
- [ ] Debrief LLM synthesizes evidence-backed lesson candidates.
- [ ] Human-gated promotion remains required for activation.

### Phase 5 — Memory quality & retrieval (P1/P2)
- [ ] Provenance/evidence fields on lessons (backward compatible).
- [ ] Retrieval ranks verified evidence higher.
- [ ] Duplicate/contradiction detection, decay/retirement policy.

### Phase 6 — Autonomous play milestone (P2, after trustworthy memory)
- [ ] Survival-critical control MVP write surface.
- [ ] Action verification loop (before/after state).
- [ ] Autonomy levels: Observe -> Advise -> Suggest+Confirm -> Limited Auto -> Broader Auto.
- [ ] Survival score/evaluation harness.

## Progress notes (update after each completed point)

| Date | Item | Status | Notes |
|---|---|---|---|
| 2026-11-27 | Memory reset archived | done | 84 lessons archived to `memory/archive/pre-v0.5.0-2026-11-27/`; `lessons.jsonl` empty; validation passes. |
| 2026-11-27 | v0.5.0 roadmap created | done | `ROADMAP_TO_v0.5.0.md` created; learning/memory-first. |
| 2026-11-27 | Mod advice window + tasks RPC baseline | done | `Window_CounselorAdvice`, `TaskMethods`, `counselor.advice.history`, `tasks.push/get/clear`, Python push wiring; build passes, game DLL copy may require game closed. |
| 2026-11-27 | Notebook-sources update started | in progress | Updating docs/notebook-sources for new milestone and syncing NotebookLM. |
| 2026-11-28 | Phase 0.1 lifecycle schema | done | Added `schemas/advice_lifecycle.schema.json` + validation helpers; schema tests pass. |
| 2026-11-28 | Phase 0.2 stable advice_id end-to-end | done | `adviceId` flows through mod push/get/history and Python monitor/advice logging paths. |
| 2026-11-28 | Phase 0.3 terminology/docs | done | Unified v0.5.0 terminology in MOD-API/PROJECT-OVERVIEW and documented adviceId fields. |
| 2026-11-28 | Phase 0.4 tasks.push overwrite audit | done | Confirmed replace-all planner snapshot behavior; documented risk and Phase 1 split requirement. |
| 2026-11-29 | Docs refreshed for current progress | done | README/GUIDE/WORKFLOW and roadmap/status notebook source updated to reflect v0.5.0 Phase 0 progress. |

## Honest summary

SmartRim can observe, advise, act through gated capabilities, and explain itself. v0.5.0 Phase 0 instrumentation is now in place; the next milestone work is the in-game unified task stream and human fact-check loop so lessons are learned from verified evidence before broader autonomous play.