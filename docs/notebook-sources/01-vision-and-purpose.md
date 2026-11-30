# SmartRim — Vision and Purpose

## The one-paragraph version

SmartRim is an autonomous sidecar for RimWorld. It watches a colony through the SmartRim in-game mod's JSON-RPC API on `localhost:8788`, classifies what it sees, learns from verified experience, and — once an operator has opted in — acts on the colony's behalf. The project exists to answer one question honestly: **can a locally-run language model, wrapped in strict engineering, learn to run a complex emergent simulation better than hand-written heuristics?** Everything else in the codebase is in service of making that answer measurable, safe, and explainable.

## Why RimWorld

RimWorld is a stress test for long-horizon agency. It combines:

- **Deep coupled systems** — colonist mood depends on bedroom quality, food variety, injuries, relationships, and events; a raid cascades into injuries, fires, and mental breaks.
- **Unpredictable narrative events** — storytellers invent solar flares, blights, toxic fallout, and drop-pod raids on their own schedule.
- **No win state** — the colony simply keeps going, so "doing well" is a judgement, not a scoreboard.
- **Cheap, repeatable experiments** — runs are comparable units of evaluation with definite end markers.

That combination makes it an unusually honest benchmark: an agent cannot brute force it, cannot memorize a script, and cannot hide behind a single metric.

## What the project is actually testing

1. **Observation beats reaction.** A system that polls state, ranks what matters, and surfaces the right thing at the right moment is already useful.
2. **Verified learning beats authoring.** Lessons extracted from finished runs, grounded in evidence and human fact-checks, generalize better than hand-written rules.
3. **Autonomy beats advice — but only when the safety model is stronger than the autonomy.** The project runs behind kill switches, dry-run defaults, human-action windows, and audit logs because an agent that can ruin a run is not an agent you can evaluate.

The v0.5.0 milestone focuses on claim #2: build a trustworthy learning/memory loop before expanding autonomous control.

## v0.5.0 milestone: Learning & Memory First

The new milestone starts from a clean memory foundation (lessons reset on 2026-11-27, pre-reset archive preserved) and builds a verified evidence loop:

- **Play captures facts.** Advice candidates, player accept/reject/timeout, active task engagement, resolution detection, player ratings, and snapshot diffs are recorded.
- **Debrief writes lessons.** Lessons are synthesized from run evidence during debrief/bundle analysis.
- **Promotion activates memory.** Candidates remain reviewable until promoted into `memory/lessons.jsonl`.

In-game, the counselor communicates through a clear signal model: **yellow candidate** (needs attention), **red active** (player engaged, tracked), **verify pending** (problem likely solved, ask for rating), then archived with human attribution.

## Design principles

- **The game capability surface is data, not code.** The mod catalog is discovered; policy is overlaid; unknown/unsupported writes fail closed.
- **Composition is declarative.** Capabilities are YAML recipes with guards and steps, interpreted by a fixed grammar. No `eval`, no generated Python.
- **One writer per artifact.** Board, advice log, audit log, and run markers have clear write ownership.
- **Safety is a gate, not a setting.** Kill switch, dry-run, human-action window, policy, and audit apply to reflex, planner, CLI, and tool-maker flows.
- **Degrade, never block.** No LLM? Deterministic fallback. No mod? Fail closed/read-only where possible. Background work must not delay the poll/reflex.
- **Boring on purpose.** Atomic writes, disposable `runtime/`, committed `memory/`, derived indexes. Deleting `runtime/` must always be safe.
- **Never confidently learn from unexplained outcomes.** Weak evidence stays provisional; strong evidence is cited and reviewable.

## What "good" looks like

A SmartRim run is good when:

- the colony survives with no avoidable deaths;
- advice is traceable to snapshots, triggers, and evidence;
- actions are traceable to policy decisions, preconditions, and audit rows;
- player fact-checks (when used) are captured as attribution evidence;
- debrief produces evidence-backed lesson candidates;
- promoted lessons improve future retrieval/decisions without bypassing safety.

## Who this is for

- **The operator** running monitor/dashboard/CLI/mod UI, who wants the sidecar useful, legible, and stoppable.
- **The evaluator** running comparable runs and diffing outcomes/debriefs.
- **The contributor** extending capabilities through data, schemas, and tested modules.

## The roadmap's direction of travel

Advisor → reflex actor → declarative capabilities → planner task board → on-the-fly capability proposals → **verified memory loop** → safer autonomous play. Each step keeps the previous layer's safety gates and moves more behavior into reviewable artifacts and evidence.