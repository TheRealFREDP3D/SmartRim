# survey.py — Colony Surveys

**What the agent believes the base looks like, as an artifact.**

A survey is one bounded, versioned observation of the colony's *space*: an
ASCII grid per layer plus section summaries, written to
`runtime/<run>/surveys/day-<N>.json` with a `.txt` ASCII companion. It exists so
construction is planned against a stable, reviewable model instead of a stream of
one-off reads — and so an operator can see exactly what the sidecar saw when it
proposed a wall line.

## The game draws the map

`get_area(render="ascii")` already returns a character grid with a legend, so
this module **selects layers and scale** and stores the result verbatim:

| Layer | Grain | Why |
|---|---|---|
| `overview` | coarse (`scale=8`, whole map) | "where is everything" at a glance |
| `terrain` | fine (1 char = 1 cell, ±20 cells around the centre) | planning a specific rectangle |

The live payload shape (confirmed 2026-11-07 against a running colony) is
`{grid: [row strings], legend: {char: meaning}, orientation, scale, bounds}`.
Extractors accept the documented alternatives (`ascii`/`grid` as one joined
string, `legend` as a list), because tolerating an unexpected shape is cheaper
than a survey that raises.

## Sections

| Section | Sources | What it reports |
|---|---|---|
| `rooms` | `room_graph(stats=true)` | count by role, doorless rooms, rooms that never reach the outdoors, plain-sentence `problems` |
| `defense` | `list_things(summary)` | walls / doors / turrets / sandbag counts (counts, not perimeter analysis) |
| `freezer` | `list_things(summary)` | cooler + vent counts, `has_freezer` |
| `resources` | `get_resource_readout`, `list_zones` | per-item counts, stockpile zones, mean fill |
| `power` | `list_power_grids` | nets, gain/stored watts, deficit, unconnected devices |
| `tasks` | `runtime/<run>/tasks.json` | open board tasks by category |
| `map` | `get_map` | size, biome, wealth, centre |

## Honesty rules

- **A count of `0` is an answer; a missing count is not.** `_things_summary()`
  returns `None` on a failed read so `_defense`/`_freezer` can report
  `available: false` rather than a confident `walls: 0`.
- **One unreadable section costs one section.** Every reader catches its own
  failure; the survey saves whatever it learned.
- **"Available" means the survey learned something**, not that `get_status`
  reported a colony — that flag has proved unreliable (a colony can be queryable
  while it says otherwise).
- **The LLM never draws a cell.** It can select a survey and read its findings.

## Persistence

`day-<N>.json` keys off the in-game day, so one survey per day is one file; a
timestamp stem is the fallback when the day is unknown. The artifact carries the
grids, the legend, the orientation note, the sections, and the findings.

## The recipe escape hatch

`survey()` is a registered callable in `recipes.SOURCES`, like `center()` and
`free_cells()`. It collects and — unless the run is a **dry run** — persists the
artifact, returning `null` when nothing was learned. So `policy: allow` is what
actually produces artifacts, and a dry-run survey still performs its reads.

## Phase B: findings as board evidence

`spatial_gaps(survey)` turns a survey into task-shaped findings with stable
evidence keys, so they dedupe and **auto-resolve** through the board's existing
rules — a finding absent from the next survey closes the task:

| Evidence | Finding | Tier |
|---|---|---|
| `survey:no_freezer` | No cooler on map | high |
| `survey:sealed_rooms` | Rooms with no door at all | normal |
| `survey:unreachable_rooms` | Rooms that never reach the outdoors | normal |
| `survey:no_defense` | No walls on map | high |
| `survey:no_stockpile` | No stockpile zone | high |
| `survey:power_deficit` | Power nets consuming more than they produce | high |

Each carries `action: survey-map`, which is what makes the finding actionable
rather than merely observable.

## The `needs:` gate

A recipe may declare what must be true before it runs:

```yaml
needs:
  survey: fresh        # or: any, or a number of hours
```

- `fresh` — a survey from the same in-game day (or within `SURVEY_FRESH_HOURS`,
  default 12, when the day is unknown).
- `any` — at least one survey exists.
- a number — an explicit hour budget.

`validate_recipe()` rejects unknown needs and nonsense values **at load time**;
`run_recipe()` blocks the run and reports `blocked: "survey='fresh'"` with
`detail: "waiting on needs: ..."`. A need is a precondition on *evidence*, not
on the game, so it **defers** rather than fails — "no survey yet" is not an
error.

## API
```python
build_survey(client=None, run_id=None, day=None, layers=True, with_tasks=True)
save_survey(survey, run_id=None, day=None)          # -> path | None
load_surveys(run_id=None, limit=20)                 # newest last
latest_survey(run_id=None)                          # dict | None
survey_is_fresh(survey, max_age_hours=None, day=None)
spatial_gaps(survey)  → task-shaped findings
survey_summary(survey) → one line for logs, say and the dashboard
```

## Surfaces
- `python -m smartrim.cli survey [--ascii] [--json] [--save] [--day N]` (four
  integer arguments still do the legacy area scan — one name, dispatching on shape).
- The dashboard's **🗺 Survey** view: layer radio, ASCII in a monospace code
  block, legend, section expanders, findings, and survey history. Loaders live
  in `data.py` so a TUI view needs no new plumbing.
- The monitor writes one survey per day, off the poll loop, in every mode.

## Tests
`tests/test_survey.py` (50 tests): the real payload shapes, section extractors,
every-tools-fail vs one-tool-works, persistence and staleness, spatial findings
merging into the board, the `survey()` source's dry-run/no-persist contract, the
`needs:` gate at load and run time, and the shipped `survey-map` recipe.
