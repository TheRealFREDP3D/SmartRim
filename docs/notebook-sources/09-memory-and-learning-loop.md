# SmartRim — Memory and the Learning Loop

## The premise

Hand-written rules cannot anticipate an emergent simulation. Lessons extracted from finished runs — with evidence still on disk — can generalize better, because they are grounded in what actually happened. But learning is only useful when attribution is trustworthy.

The v0.5.0 milestone makes that loop explicit: **play captures facts, debrief writes lessons, promotion activates memory**.

## Memory reset (2026-11-27)

Pre-v0.5.0 memory was archived to `memory/archive/pre-v0.5.0-2026-11-27/`. The active lesson store was reset intentionally:

- `memory/lessons.jsonl` — **empty** (clean foundation)
- Archived: 84 lessons (53 active, 27 needs_review, 4 retired) plus legacy memory docs/artifacts
- Kept: `memory/wiki/`, `memory/capabilities/`, `memory/capability_policy.yaml`, `memory/blueprints/`

The reset avoids carrying noisy/legacy lessons into the new evidence-backed learning model.

## Where knowledge lives

| Store | Contents | Fate |
|---|---|---|
| `memory/lessons.jsonl` | Durable lessons with trigger, recommendation, rationale, evidence/provenance, confidence, status | committed, git-reviewed |
| `memory/lessons.sqlite` | Derived FTS5 index | derived, deletable |
| `memory/wiki/*.md` | Cleaned RimWorld wiki pages for grounding | committed |
| `memory/capabilities/` | Reflex config, policy overlay, recipes, pending/rejected proposals | committed |
| `runtime/<run>/` | Snapshots, alerts, advice, actions, tasks, debriefs, candidates — evidence | disposable |
| `runtime/archive/` | Archived runs | disposable/local archive |

## The v0.5.0 learning loop (target)

### During play — capture facts
1. **Observe.** Poll state, write snapshots, classify situation, compute snapshot diffs.
2. **Propose.** Counselor emits a yellow candidate (YELLOW ALERT, TTL). Candidate includes `advice_id`, trigger, evidence, linked lessons, severity.
3. **Player triage.** Player accepts -> red active task (player action engaged, reported to Active Tasklist + metadata), or rejects/ignores -> dismissed/expired.
4. **Track.** Active task remains visible in game UI and machine-readable metadata. Planner/player share a unified task model.
5. **Detect resolution.** Counselor detects likely improvement from snapshot delta/rules; marks task `verify_pending`.
6. **Human fact-check.** Player rates: Yes / No / Not sure / Later. Rating is stored as evidence linked to `advice_id/task_id/run`.
7. **No live lesson mutation.** Play records evidence; it does not directly promote lessons.

### At debrief — synthesize lessons
1. **Bundle.** Build debrief bundle with snapshots, alerts, advice lifecycle, player decisions, ratings, diffs, actions, outcomes, end marker.
2. **Analyze.** LLM/debrief pipeline synthesizes candidate lessons with evidence citations.
3. **Validate.** Schema/quality checks; candidates land as `needs_review`.
4. **Promote.** Human review promotes valid candidates to `memory/lessons.jsonl`.
5. **Retrieve.** Future runs retrieve lessons by trigger/context and rank by verified evidence/confidence.

## Evidence model (what makes learning trustworthy)

| Signal | Meaning | Learning value |
|---|---|---|
| Advice generated | Counselor noticed something | Weak context only |
| Player accepted (red active) | Player judged it worth tracking | Intent signal |
| Action verified / state changed | Something actually happened | Execution signal |
| Player rated Yes | Helpful and related | Strong positive attribution evidence |
| Player rated Partly | Somewhat helpful | Weak positive evidence |
| Player rated No / Unrelated | Not helpful or not causal | Counter-evidence / no positive credit |
| Player rated Not sure / Later | Unknown | Neutral, no confidence penalty |

The key rule: **never confidently learn from an outcome the system cannot explain**.

## Current implementation status

### Implemented now
- Advice log with `advice_id`, status, outcome fields, linked lessons (`advice_log.py`).
- Heuristic outcome closure (`outcomes.py`) and debrief/pipeline/candidate promotion flow.
- Mod advice history window and tasks RPC/UI baseline (2026-11-27).
- Memory reset completed; `lessons.jsonl` empty and validated.

### Planned next (v0.5.0)
- Stable `advice_id` end-to-end through mod push/history/UI/rating.
- Unified yellow candidate / red active task lifecycle in mod UI.
- Player-safe task storage (planner push must not overwrite player-accepted tasks).
- Resolution detection + Yes/No/Not sure rating prompt.
- Snapshot-diff early warning.
- Debrief bundle extended with human fact-check evidence; lesson synthesis at debrief.

## Why this is central

The goal is not an agent that emits plausible advice. It is an agent whose memory improves from verified experience: every lesson should trace back to evidence, every rating should be auditable, and every promotion should be reviewable.