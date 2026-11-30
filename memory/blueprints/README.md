# Blueprints

Remembered colony layouts, one YAML file each, promoted from a **colony survey**
and judged by a human. Two kinds live here on purpose:

- **`kind: layout`** — something that worked. Retrieved *for*: the planner
  proposes "reinforce the choke" knowing which choke held.
- **`kind: cautionary`** — something that did not. Retrieved *against*: "do not
  build a long-corridor freezer — it failed here, and here is why."

A failure kept with its reason is worth more than a success nobody can explain.

## What a blueprint is

```yaml
version: 1
id: choke-point-wood-v2
section: defense
kind: layout
title: Wood choke point at the north gap
description: Two-tile-wide gap, walled both sides, doors on the flanks.
tags: [defense, choke, wood, early]
outcome: pending          # pending | helped | failed | retired
source_run: run-015-adv
source_survey: runtime/run-015-adv/surveys/day-6.json
source_day: 6
ascii: |                  # the game's own grid, verbatim - never redrawn
  #####
  #...#...
legend: |
  #  constructed wall
bounds: [100, 100, 130, 130]
center: {x: 125, z: 118}
notes: |
  Held a 4-raider raid on day 7. Cost ~40 wood.
times_used: 0
times_helped: 0
times_failed: 0
confidence: 0.3
```

The `ascii` block is evidence, not a drawing: it is the grid `get_area`
returned when the survey was taken, stored exactly as the game rendered it. No
LLM ever produces or edits it, and nothing regenerates it.

## The rules

| Rule | Why |
|---|---|
| Promotion is from a survey, by a human | a layout nobody saw is a guess |
| A promoted blueprint is `pending` until judged | `outcome` is earned, not declared |
| Counters use the lesson arithmetic | `outcomes._apply_verdict_counters`, one implementation, so confidence means the same thing for a layout, a task and a lesson |
| A blueprint that follows a task teaches it | a task carrying `blueprint_ref` judges that blueprint when its own verdict lands |
| Cautionary blueprints are kept, not deleted | the failure is the lesson |
| Nothing here executes | a blueprint may *inform* a recipe; it never runs one |

## Reviewing

```shell
python -m smartrim.cli blueprint list                      # the library
python -m smartrim.cli blueprint show <id> [--ascii]       # one, with its map
python -m smartrim.cli blueprint promote --section defense \
    --title "Wood choke at the north gap" [--from-survey] [--tags defense,wood]
python -m smartrim.cli blueprint judge <id> helped|failed [--note "why"]
python -m smartrim.cli blueprint retire <id> [--note "why"]
python -m smartrim.cli blueprint reindex                   # refresh runtime lookup
```

`promote` uses the **latest survey** by default and stores its fine terrain
layer; `--from-survey <path>` promotes a specific artifact.

## Retrieval

`blueprints.retrieve(section=..., tags=..., outcome=...)` ranks by
most-proven → most tag hits → least failed → confidence → recency.
`include_cautionary=False` is the "build on this" query; the default is the
planning query, where knowing what failed matters as much as knowing what
worked. The tool-maker's proposal prompt carries three of them, so a proposed
recipe extends a proven layout instead of inventing one.

## Index

`runtime/control/blueprints.json` is a derived lookup cache, like
`lessons.sqlite`. These files are the authority; `blueprint reindex` rebuilds
the cache after hand edits.
