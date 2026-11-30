# counselor.py — High-Level SmartRim Mod Capability Wrappers

Reusable capability library for game interaction through the SmartRim mod API.
Thin wrappers around `ModClient.call()` with argument building and response
parsing.

## Architecture
- Module-level `_client = ModClient(MOD_URL, MOD_DELAY)`
- Internal `_call(name, arguments)` handles errors, returns `{"error": str(e)}` on failure
- All public functions are thin: validate args → `_call()` → return dict
- Coordinates are `(x, z)` throughout — the map's third axis is `z`, not `y`

## Function Categories

### Game State (Read-Only)
| Function | Capability | Returns |
|----------|----------|---------|
| `ping(timeout=1.5)` | `mod.health` (via `ModClient.ping`) | `(bool, error)` |
| `status()` | `get_status` | Full game state |
| `conditions()` | `get_conditions` | Date, weather, temperature |
| `colonists()` | `list_colonists` | Colonist list with health/mood/jobs |
| `alerts()` | `get_alerts` | Active alerts |
| `resources()` | `get_resources` | Stockpile counts |
| `research()` | `get_research` | Research progress |
| `zones()` | `list_zones` | Zone definitions |
| `wildlife()` | `list_wildlife` | Animals on map |
| `pawns(include_hostiles=False)` | `list_things` (`category=pawn`) | All pawns |
| `things(def_name=None, category=None, label=None, limit=20)` | `list_things` | All things |
| `get_map()` | `get_map` | Map data |
| `power()` | `list_power_grids` | Power network |
| `world()` | `get_world` | World data |
| `ensure_research_project()` | `get_research`, `set_research` | Pick a project when the bench is idle; `bool` |
| `game_state()` | `get_status` + `get_conditions` + `get_alerts` + `get_resources` + `get_research` + `list_colonists` + `list_things(category=building)` + `list_zones` + `list_power_grids` | Bundled state dict |
| `daily_summary()` | via `game_state()`, then `say` | Composite summary, said in-game |

`game_state()` makes **one** `list_things(category="building")` call and splits the
result locally by label (`_BED_LABEL` / `_WALL_LABEL`): `list_things` has no
`bed`/`wall` category — its enum is `all|pawn|building|item|plant|filth|blueprint|
frame|construction`, and an out-of-enum filter is silently ignored by the server,
which turns "count the beds" into "count the whole map".

### Game Flow
| Function | Capability | Args |
|----------|----------|------|
| `pause()` | `set_speed` | `{"action": "pause"}` |
| `resume()` | `set_speed` | `{"action": "unpause"}` |
| `wait(hours=1)` | `wait_for_event` | `{"maxGameHours": n, "pause": "always"}`; retries once after clearing a stuck wait |
| `save(name=None)` | `save_game` | `{"name": name}` |
| `say(text)` | `say` | `{"text": text}` |
| `read_letter(letter_id)` | `read_letter` | `{"id": letter_id}` |
| `screenshot()` | `screenshot` | `{}` |

### New Game Setup
| Function | Capability |
|----------|----------|
| `main_menu(action="new_colony")` | `main_menu` |
| `game_setup_status()` | `game_setup_status` |
| `select_scenario(name)` | `select_scenario` |
| `select_storyteller(storyteller, difficulty=None)` | `select_storyteller` |
| `create_world()` | `create_world` |
| `select_starting_site(tile_id=None, x=None, z=None)` | `select_starting_site` |
| `start_game()` | `start_game` |
| `edit_starting_pawn(action, index=None, to=None)` | `edit_starting_pawn` |

### Colonist Management
| Function | Capability | Args |
|----------|----------|------|
| `set_priority(colonist, work_type, priority)` | `set_work_priority` | `{"name", "workType", "priority"}` |
| `draft(colonists)` | `draft` | `{"action": "draft", "ids": ...}` |
| `undraft(colonists)` | `draft` | `{"action": "undraft", "ids": ...}` |
| `order(colonist, target_id, command=None)` | `order_pawn` | `{"id", "targetId", "command"}` |
| `do_action(thing_id, label)` | `do_thing_action` | `{"id", "label"}` |
| `assign(colonist, building_id)` | `assign_building` | `{"pawn", "building"}` |
| `equip(colonist, weapon=None, apparel=None)` | `manage_gear` | `{"name", "op": "equip"/"wear", "item"}` |
| `inspect(x=None, z=None, thing_id=None)` | `inspect_thing` | `{"id"}` or `{"x", "z"}` |
| `area(x1, z1, x2, z2, summary=False, render=None)` | `get_area` | `{"minX", "minZ", "maxX", "maxZ"}` |

### Construction & Zoning
| Function | Capability |
|----------|----------|
| `build(def_name, x, z, stuff=None, rotation=None, verify=True, call=None)` | `build` (+ `order_pawn` / `inspect_thing` / `do_thing_action` when verifying) |
| `designate(designator, x1, z1, x2=None, z2=None, x=None, z=None)` | `designate` |
| `growing_zone(x1, z1, x2, z2, plant="Plant_Rice")` | `designate` (GrowingZone) + `set_growing_zone` |
| `stockpile(x1, z1, x2, z2)` | `designate` (Stockpile) |
| `set_research(project)` | `set_research` |
| `start_food_zone(center=None, plant=FOOD_PLANT, width=8, height=6)` | `get_area` (terrain summary) + `growing_zone` |

`build()` is the one *primitive* here that is more than a wrapper: with
`verify=True` it cancels blueprints no colonist could ever construct (skill or
reachability) instead of leaving dead materials on the map. `call=` lets a
recipe runner inject its own transport, so `build` stays usable as the
construction-feasibility guard inside a declarative recipe.

### Moved out: colony infrastructure
`ensure_beds`, `ensure_walls`, `ensure_stockpile`, `ensure_cooking_bill`,
`build_wall` and their private helpers are gone — they are recipes now
(`memory/capabilities/recipes/*.yaml`, run through `recipes.run_recipe_id`).
Composition belongs in data; this module keeps the SmartRim mod API primitives
and the construction-feasibility check.

### Utility
| Function | Capability |
|----------|----------|
| `unforbid_all()` | `list_unmanaged_items` + `do_thing_action` ("Allow") |
| `survey(x1, z1, x2, z2)` | `get_area` (`summary=true`) |
| `find_rich_soil()` | `get_area` (`summary=true`) over a 10-cell grid |
| `chop_trees(x1, z1, x2, z2)` | `designate` (`Designator_PlantsHarvestWood`) |
| `raid_status()` | `list_things` (`category=pawn`) + `get_alerts` |
| `find_corpses()` | `list_things` (`category=item`) |
| `scan_area(x1, z1, x2, z2)` | `inspect_thing` per cell |

## Notes
- 725 lines
- All functions return `dict` (parsed JSON) or `{"error": "..."}`; `wait()`,
  `growing_zone()` and `start_food_zone()` return `(ok, detail)` tuples and
  `ensure_research_project()` returns a bool
- Used by CLI, monitor, reflex_actor, dashboard, debrief
