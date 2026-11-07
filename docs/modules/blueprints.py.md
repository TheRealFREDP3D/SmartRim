# blueprints.py — Remembered Colony Layouts

**A layout that proved itself — or one that did not — as a reviewable artifact.**

A blueprint is promoted from a **colony survey** by a human, and then becomes a
first-class retrieval source: the planner proposes "reinforce the choke" knowing
which choke held, and the tool-maker proposes recipes that extend a proven
layout instead of inventing one.

## The store

```
memory/blueprints/<section>/<id>.yaml     committed, one file per blueprint
runtime/control/blueprints.json           derived lookup cache, like lessons.sqlite
```

Sections mirror the survey's: `rooms`, `defense`, `freezer`, `production`,
`resources`, `power`. There is no index file to keep in sync — the YAML files are
the authority; `blueprint reindex` rebuilds the cache after hand edits.

## The record

```yaml
id: choke-point-wood-v2
section: defense
kind: layout                  # layout (worked) | cautionary (did not)
title: Wood choke point at the north gap
description: ...
tags: [defense, choke, wood]
outcome: pending              # pending | helped | failed | retired
source_run: run-015-adv       # provenance
source_survey: .../day-6.json
source_day: 6
ascii: |                      # the game's own grid, verbatim
  #####
  #...#...
legend: |
  #  constructed wall
bounds: {minX: 100, ...}
center: {x: 125, z: 118}
notes: |
  Held a 4-raider raid on day 7. Cost ~40 wood.
times_used: 0 ; times_helped: 0 ; times_failed: 0 ; confidence: 0.3
```

**The `ascii` is evidence, not a drawing.** It is the grid `get_area` returned
when the survey was taken, stored exactly as the game rendered it — no LLM ever
produces or edits it, and nothing regenerates it. Promotion takes the *fine*
terrain layer over the coarse overview, because a blueprint is about a specific
rectangle.

## The rules

| Rule | Why |
|---|---|
| Promotion is from a survey, by a human | a layout nobody saw is a guess |
| A promoted blueprint is `pending` until judged | `outcome` is earned, not declared |
| Counters use the lesson arithmetic | `outcomes._apply_verdict_counters` — one implementation for layouts, tasks and lessons |
| A task that follows a blueprint teaches it | a task carrying `blueprint_ref` judges that blueprint when its own verdict lands |
| Cautionary blueprints are kept | the failure is the lesson |
| Nothing here executes | a blueprint may inform a recipe; it never runs one |

`usable` is the "build on this" predicate: `kind == "layout"` and not retired.

## Judging

```python
judge("choke-point-wood-v2", "helped", run_id=..., note="...")  # +0.1, helped+1
judge("choke-point-wood-v2", "failed", run_id=..., note="...")  # -0.15, failed+1
retire("choke-point-wood-v2", "superseded by v3")
```

The same verdict that decides a task decides its blueprint, so a layout's
confidence is earned exactly like a lesson's. Three failures with no helps leave
it marked for review — and it is still retrievable, because *that* is the
warning.

## Retrieval

```python
retrieve(section="defense", tags=["defense", "choke"], limit=5,
         include_cautionary=True) -> list[Blueprint]
```

Ranking: most-proven → most tag hits → least-failed → confidence → recency.
`include_cautionary=False` is the "what should I build on" query; the default is
the planning query, where knowing what *failed* matters as much as knowing what
worked.

`prompt_lines(blueprints)` renders three of them for an LLM prompt — the
tool-maker's proposal prompt carries them, which is the Phase D closed loop: a
proposed capability extends a proven layout rather than inventing one.

## API
```python
promote(survey, section, title, description=, tags=, kind=, notes=) -> (ok, detail, bp)
judge(bid, verdict, run_id=None, note="") / retire(bid, reason="")
load_blueprints(section=None, outcome=None, kind=None) / get_blueprint(bid)
retrieve(section=None, tags=None, outcome=None, limit=5, include_cautionary=True)
prompt_lines(blueprints, limit=3) / summary() / rebuild_index()
```

## Surfaces
- `smartrim blueprint list|show|promote|judge|retire|reindex`.
- The dashboard's **🧱 Blueprints** view: counts, a section filter, each
  blueprint's map in a monospace block with its legend and notes, and two-step
  helped/failed judging (same `blueprints.judge` the CLI calls).
- `Task.blueprint_ref`, judged automatically by
  `tasks.close_board_outcomes` — the closed loop from a task's outcome back to
  the layout it used.

## Editing (`edit`)
```python
EDITABLE_BLUEPRINT_FIELDS = (title, description, tags, notes, kind, outcome,
                             section)
edit(bid, changes, actor="dashboard", note="") -> (ok, detail)
```
Same contract as the lesson edit: validate first, refuse anything outside the
editable set, and record the edit in the trail. The read-only set is the
blueprint's **evidence** — `ascii`, `legend`, `bounds`, `center` and the
`source_*` provenance — because a UI must not rewrite what the agent saw. A
section change moves the file and removes the old one, so the loader never finds
a stale record.

## Tests
`tests/test_memory_edit.py` (30 tests) covers both edit paths: field edits,
trigger-slice merging, coercion, schema refusal before a write, locked fields on
both record types, a section move, counters surviving an edit, the edit trail
(ordering, bounded, unwritable-not-fatal), and that the verdict arithmetic is
shared between layouts and lessons.
