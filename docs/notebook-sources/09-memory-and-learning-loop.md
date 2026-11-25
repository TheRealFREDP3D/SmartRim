# SmartRim — Memory and the Learning Loop

## The premise

Hand-written rules cannot anticipate an emergent simulation. Lessons extracted
from a *finished run* — with the evidence still on disk — generalize better,
because they were never written to fit a situation the author imagined.

That is the whole learning loop, and it is the project's central claim.

## Where knowledge lives

| Store | Contents | Fate |
|---|---|---|
| `memory/lessons.jsonl` | 79 lessons, each with a trigger (phase, threats, resources, difficulty, storyteller, biome), a recommendation, a rationale, source runs, confidence, and times applied/helped/failed | committed, diffable |
| `memory/lessons.sqlite` | Derived FTS5 index over the JSONL | derived, deletable |
| `memory/wiki/*.md` | 204 cleaned RimWorld wiki pages for grounding | committed |
| `memory/phases.md` | The evaluation protocol and phase notes | committed |
| `memory/capabilities/` | The skill set as data | committed |

Nothing learned lives in `runtime/`: that is evidence, and evidence is
disposable.

## The loop, step by step

1. **Observe.** Each poll writes a snapshot and classifies a situation
   (`situation.build_situation()` → phase, difficulty, storyteller, biome,
   food days, medicine, colonist count, threats, resources).
2. **Advise.** `situation.rank_actions()` ranks alerts by severity, builds a
   mini-situation per threat, retrieves matching lessons, and emits ranked
   actions with `lesson_id` links. Every advice record goes to
   `advice.jsonl` with the run id, trigger, severity, situation and actions.
3. **Act.** The reflex layer (and, optionally, the planner) executes what the
   advice ranked — or refuses, and records why.
4. **Debrief.** At run end, `debrief_bundle.py` assembles a compact AI-ready
   bundle: the run's snapshots, advice, actions, alerts and the end marker.
5. **Learn.** `debrief_llm.py` asks a local model to extract root-cause lessons
   from that bundle; each candidate is schema-validated, then merged into
   `lessons.jsonl` with its source run recorded. `pipeline.run_pipeline()` is the
   one command that runs steps 4 and 5 end to end; `promote.promote_rule_based()`
   only ever lands a candidate as `needs_review`, never `active`.
6. **Update confidence.** `outcomes.close_outcomes()` matches advice records to
   what actually happened next (on the day roll) and adjusts each lesson's
   helped/failed counters, which feed retrieval ranking.
   `tasks.close_board_outcomes()` judges finished planner tasks at the same call
   site — *helped* only when the sidecar actually ran the action, *failed* when
   the task exhausted its attempts — and routes them through
   `outcomes.apply_verdict()`, the same helper, so a lesson's confidence means
   the same thing whichever layer earned it. A gap that cleared because the
   human fixed it is recorded but teaches nothing.
7. **Sweep.** `advice_log.expire_stale()` ages out records that can no longer be
   judged (in-game days preferred, then wall-clock) so stale advice stops
   polluting the next bundle. The planner's task expiry uses the *same*
   thresholds, by calling the same function.

## Lesson shape

```json
{
  "id": "L-0019",
  "title": "Medical treatment without medical bed",
  "trigger": {
    "phases": ["early_survival", "stabilization"],
    "threats": ["medical_untreated", "colonist_injured"],
    "resources": [], "difficulty": [], "storyteller": [], "biome": []
  },
  "recommendation": "Set a bed to medical early. Keep doctor assigned and medicine stocked.",
  "rationale": "Session 4 Day 6: 'Medical treatment needed' despite 30 medicine.",
  "source": ["session-4.md", "session-5.md"],
  "confidence": 0.3,
  "times_applied": 6, "times_helped": 0, "times_failed": 0,
  "status": "active", "tags": ["medical", "early_game"],
  "source_runs": ["session-4", "session-5", "current-run"],
  "last_updated": "2026-10-31"
}
```

Retrieval is trigger-based first, with semantic search as an optional boost. A
lesson that has never helped is still retrievable — but it ranks below one that
has, and a lesson that keeps failing is exactly what a human should see when
reviewing the store.

## Grounding

204 wiki pages are cached locally so the agent's advice can cite mechanics
(`smartrim.wiki fetch/convert`). The registry's tool descriptions and the
capability catalog are the *runtime* grounding; the wiki is the *reference*
grounding. Neither requires network access at poll time.

## Why this is the deliverable, not a feature

The point of SmartRim is not "an agent that plays RimWorld". It is an agent
whose behaviour is *explainable after the fact*: every recommendation traces to
a lesson and a snapshot, every action traces to a policy decision, and every
lesson traces to the run that produced it. The learning loop is what turns a
session into evidence.
