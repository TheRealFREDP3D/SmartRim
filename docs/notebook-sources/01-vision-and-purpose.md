# SmartRim — Vision and Purpose

## The one-paragraph version

SmartRim is an autonomous sidecar for RimWorld. It watches a colony through the
SmartRim mod's JSON-RPC API on `localhost:8788`, classifies what it sees, learns from what
happened, and — once an operator has opted in — acts on the colony's behalf. The
project exists to answer one question honestly: **can a locally-run language
model, wrapped in strict engineering, run a complex emergent simulation better
than the heuristics a human would hand-write?** Everything else in the codebase
is in service of making that answer measurable and safe to test.

## Why RimWorld

RimWorld is a stress test for long-horizon agency. It combines:

- **Deep coupled systems** — colonist mood depends on bedroom quality, food
  variety, and whether someone's spouse just died; a raid cascades into
  injuries, fires, and mental breaks.
- **Unpredictable narrative events** — the storyteller invents solar flares,
  blights, toxic fallout and drop-pod raids on its own schedule.
- **No win state** — the colony simply keeps going, so "doing well" is a
  judgement, not a scoreboard.
- **Cheap, repeatable experiments** — a 10-day run is a fixed, comparable unit
  of evaluation with a definite end.

That combination makes it an unusually honest benchmark: an agent cannot brute
force it, cannot memorise a script, and cannot hide behind a single metric.

## What the project is actually testing

Three claims, in order of ambition:

1. **Observation beats reaction.** A system that polls state, ranks what matters
   and says the right thing at the right moment is already useful — and is a
   prerequisite for anything more.
2. **Learning beats authoring.** Lessons extracted from a *finished run* and
   validated against outcomes generalize better than hand-written rules, because
   the rules never have to anticipate the situation.
3. **Autonomy beats advice** — but only when the safety model is stronger than
   the autonomy. The project deliberately runs behind a kill switch, a dry-run
   default and a human-action window, because an agent that can ruin a run is
   not an agent you can evaluate.

The third claim is why the architecture looks the way it does. Autonomy is the
*last* thing the design makes easy, not the first.

## Design principles (the ones the code actually follows)

- **The game capability surface is data, not code.** The SmartRim mod exposes a
  version-dependent capability catalog. SmartRim reads that catalog and overlays a policy file
  instead of maintaining a hand-written allow-list that rots the moment the mod
  updates. Reads are classified by naming convention, writes default to dry-run,
  and a short `forbid` list covers session-level operations.
- **Composition is declarative.** A capability ("build a bed for every
  unassigned colonist") is a YAML recipe with guards and steps, interpreted by a
  small fixed-grammar engine. No `eval`, no generated Python, ever: the LLM
  chooses *which* capability to run and *what arguments* to give it, and the
  engine decides whether that is allowed.
- **One writer per artifact.** The board, the advice log and the audit log each
  have exactly one code path that writes them. The planner computes off the poll
  loop and the loop applies the result; that split is a rule, not a convenience.
- **Safety is a gate, not a setting.** Kill switch, dry-run default, human-action
  window and an append-only audit log apply to every layer: reflex, planner, CLI
  and the tool-maker loop. Nothing bypasses them because it is "just a proposal".
- **Degrade, never block.** No LLM? The planner falls back to the deterministic
  gap ranker. No server? The registry uses its cached catalog. A failed
  background task logs and continues. The monitor's job is to keep polling.
- **Boring on purpose.** Atomic file writes, disposable `runtime/`, committed
  `memory/`, no database beyond a derived SQLite index. Deleting `runtime/`
  must always be safe, and is tested.

## What "good" looks like

A SmartRim run is **good** when:

- the colony survived 11 days with no avoidable deaths;
- every piece of advice it gave is traceable to a snapshot and a set of lessons
  (`advice.jsonl` → snapshot → `lessons.jsonl`);
- every action it took is traceable to a policy decision and a precondition
  (`actions.jsonl`);
- the debrief produced at least one lesson that changed the next run's ranking;
- and the whole thing ran without a human touching it, or refusing to.

## Who this is for

- **The operator** running monitor/dashboard/CLI against a live colony, who
  wants the sidecar to be useful, legible and stoppable.
- **The evaluator** running comparable 10-day arms (`adv` vs `obs`, reflex on vs
  off) and diffing debriefs.
- **The contributor** adding a capability, who should be able to do it by
  writing one YAML file — or by having the planner propose one and reviewing it.

## The roadmap's direction of travel

Advisor → reflex actor → declarative capabilities → planner task board →
on-the-fly capability proposals. Each step moves work out of Python and into
data, and each step keeps the previous layer's safety gates. The end state is an
agent whose *skills* are reviewable artifacts rather than source code, and whose
*behaviour* is reproducible from the run directory it left behind.
