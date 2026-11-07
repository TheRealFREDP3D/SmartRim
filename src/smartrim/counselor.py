"""SmartRim - Reusable tool library for game interaction via MCP."""

import json
import re

import requests

from smartrim.mcp_client import McpClient, McpError

try:
    from smartrim.config import MCP_DELAY, MCP_URL
except ImportError:
    MCP_URL = "http://localhost:8787/"
    MCP_DELAY = 0.15
_client = McpClient(MCP_URL, delay=MCP_DELAY)


def _call(name, arguments=None):
    """Make an MCP tool call and return parsed result."""
    try:
        return _client.call_tool(name, arguments)
    except McpError as e:
        return {"error": str(e)}


# === Game State ===

def ping(timeout=1.5):
    """Check if the RimMolt MCP server is running and reachable.
    
    Returns (True, None) or (False, error_message).
    """
    return _client.ping(timeout=timeout)


def status():
    """Get full game status including bundled colonists and alerts."""
    return _call("get_status")


def conditions():
    """Get current game conditions (date, weather, temperature)."""
    return _call("get_conditions")


def colonists():
    """List all colonists with health, mood, jobs."""
    return _call("list_colonists")


def alerts():
    """Get active alerts and letters."""
    return _call("get_alerts")


def resources():
    """Get stockpiled resources and wealth."""
    return _call("get_resources")


def research():
    """Get research status."""
    return _call("get_research")


def zones():
    """List all zones."""
    return _call("list_zones")


def wildlife():
    """List wildlife on map."""
    return _call("list_wildlife")


def pawns(include_hostiles=False):
    """List pawns on map."""
    args = {}
    if include_hostiles:
        args["includeHostiles"] = True
    return _call("list_things", {"category": "pawn", **args})


# === Game Flow (new game setup) ===


def main_menu(action: str = "new_colony") -> dict:
    """Main menu actions (new colony, load, return to title, etc.)."""
    return _call("main_menu", {"action": action})


def game_setup_status() -> dict:
    """Report where in the new-game flow the game currently is."""
    return _call("game_setup_status")


def select_scenario(name: str) -> dict:
    """Pick a scenario for a new game (e.g. "Crashlanded")."""
    return _call("select_scenario", {"name": name})


def select_storyteller(storyteller: str, difficulty: str | None = None) -> dict:
    """Choose storyteller + difficulty for a new game."""
    args: dict[str, str] = {"storyteller": storyteller}
    if difficulty:
        args["difficulty"] = difficulty
    return _call("select_storyteller", args)


def create_world() -> dict:
    """Generate the planet for a new game."""
    return _call("create_world")


def select_starting_site(tile_id: int | None = None, x: int | None = None, z: int | None = None) -> dict:
    """Choose a colony tile on the world map.

    Supply either ``tile_id`` or world-map ``x``/``z`` coordinates.
    """
    args: dict[str, int] = {}
    if tile_id is not None:
        args["tileId"] = tile_id
    if x is not None:
        args["x"] = x
    if z is not None:
        args["z"] = z
    return _call("select_starting_site", args)


def start_game() -> dict:
    """Finalize character creation and start the game."""
    return _call("start_game")


def edit_starting_pawn(action: str, index: int | None = None, to: int | None = None) -> dict:
    """Adjust starting colonists in the new-game pawn pool.

    ``action`` is typically ``"reorder"`` to swap pawn slots (first 3 slots
    are the starting colonists). ``index`` and ``to`` are the slot positions.
    """
    args: dict[str, str | int] = {"action": action}
    if index is not None:
        args["index"] = index
    if to is not None:
        args["to"] = to
    return _call("edit_starting_pawn", args)


# === Game Control ===


def pause():
    """Pause the game."""
    return _call("set_speed", {"action": "pause"})


def resume():
    """Resume the game (at last selected speed)."""
    return _call("set_speed", {"action": "unpause"})


def wait(hours=1):
    """Safely advance time by N game hours. Auto-pauses after.

    Retries once if a wait is already in progress (server-side stuck wait).
    """
    r = _call("wait_for_event", {"maxGameHours": hours, "pause": "always"})
    if isinstance(r, dict) and "already in progress" in str(r.get("error", "")).lower():
        _call("set_speed", {"action": "pause"})
        import time
        time.sleep(0.5)
        r = _call("wait_for_event", {"maxGameHours": hours, "pause": "always"})
    return r


def save(name=None):
    """Save the game."""
    args = {}
    if name:
        args["name"] = name
    return _call("save_game", args)


# === Building ===

def _probe_construct(x, z):
    """Ask each colonist whether they could build the blueprint at (x, z).

    RimMolt's ``order_pawn`` lists the right-click float menu without executing
    anything, so a disabled "Cannot construct <thing>: <reason>" option tells us
    the blueprint can never be finished by that pawn. Returns ``(feasible,
    reasons)``: ``feasible`` is True if at least one colonist could build it.
    """
    reasons = []
    colonists = _call("list_colonists").get("colonists") or []
    for colonist in colonists:
        options = _call("order_pawn", {"id": colonist.get("id"), "x": x, "z": z})
        options = options.get("options") or []
        for option in options:
            if not option.get("disabled"):
                return True, []
            reason = str(option.get("label") or "").strip()
            if reason and reason not in reasons:
                reasons.append(reason)
    return False, reasons


def build(def_name, x, z, stuff=None, rotation=None, verify=True):
    """Build a thing at coordinates.

    With ``verify`` (the default) a placed blueprint is checked against every
    colonist's construction options. If none of them can ever finish it - the
    usual cause is a construction-skill prerequisite above the colony's best
    builder - the blueprint is cancelled and the result reports ``ok: False``
    instead of leaving dead steel on the map.
    """
    args = {"def": def_name, "x": x, "z": z}
    if stuff:
        args["stuff"] = stuff
    if rotation is not None:
        args["rot"] = rotation
    result = _call("build", args)
    if not verify or not result.get("ok"):
        return result

    footprint = result.get("footprint") or {}
    center_x = (footprint.get("minX", x) + footprint.get("maxX", x)) // 2
    center_z = (footprint.get("minZ", z) + footprint.get("maxZ", z)) // 2
    feasible, reasons = _probe_construct(center_x, center_z)
    if feasible:
        return result

    blockers = "; ".join(reasons) or "no colonist can reach or build it"
    permanent = any("skill" in reason.lower() for reason in reasons) and not any(
        "path" in reason.lower() or "reach" in reason.lower() for reason in reasons
    )
    thing = _call("inspect_thing", {"x": center_x, "z": center_z})
    thing_id = thing.get("id")
    if permanent and thing_id:
        _call("do_thing_action", {"id": thing_id, "label": "Cancel"})
        result["ok"] = False
        result["cancelled"] = True
        result["reason"] = f"No colonist can construct this: {blockers}"
        return result

    result["warning"] = f"No colonist can construct this right now: {blockers}"
    return result


def build_wall(x1, z1, x2, z2, stuff="WoodLog"):
    """Build walls in a rectangle."""
    return _call("build", {
        "def": "Wall", "minX": x1, "minZ": z1,
        "maxX": x2, "maxZ": z2, "fill": "outline", "stuff": stuff,
    })


def inspect(x=None, z=None, thing_id=None):
    """Inspect a thing at coordinates or by ID."""
    if thing_id:
        return _call("inspect_thing", {"id": thing_id})
    return _call("inspect_thing", {"x": x, "z": z})


def area(x1, z1, x2, z2, summary=False, render=None):
    """Get area info."""
    args = {"minX": x1, "minZ": z1, "maxX": x2, "maxZ": z2}
    if summary:
        args["summary"] = True
    if render:
        args["render"] = render
    return _call("get_area", args)


# === Colonist Management ===

def set_priority(colonist, work_type, priority):
    """Set work priority for a colonist."""
    return _call("set_work_priority", {
        "name": colonist, "workType": work_type, "priority": priority,
    })


def draft(colonists):
    """Draft colonists (comma-separated names or list)."""
    if isinstance(colonists, list):
        colonists = ",".join(colonists)
    return _call("draft", {"action": "draft", "ids": colonists})


def undraft(colonists):
    """Undraft colonists."""
    if isinstance(colonists, list):
        colonists = ",".join(colonists)
    return _call("draft", {"action": "undraft", "ids": colonists})


def order(colonist, target_id, command=None):
    """Order a pawn. Omit command to list options."""
    args = {"id": colonist, "targetId": target_id}
    if command:
        args["command"] = command
    return _call("order_pawn", args)


def do_action(thing_id, label):
    """Execute a gizmo action on a thing."""
    return _call("do_thing_action", {"id": thing_id, "label": label})


def assign(colonist, building_id):
    """Assign a pawn to a building (bed, etc)."""
    return _call("assign_building", {"pawn": colonist, "building": building_id})


# === Colony infrastructure (early-game reflex helpers) ===

# Building defs the sidecar may place. Kept in one place so the whitelist and
# the executor agree on what "a bed" or "a wall" means.
BED_DEF = "Bed"
WALL_DEF = "Wall"
SAND_BAG_DEF = "Sandbag"
STOCKPILE_DEF = "Designator_ZoneAddStockpile_Resources"

# How many days of cooked food a new colony must aim for before it can relax.
FOOD_DAYS_TARGET = 3


def _beds():
    """List existing bed buildings on the map. Tolerates every list_things shape."""
    r = _call("list_things", {"category": "bed", "limit": 200})
    if isinstance(r, dict):
        return r.get("things") or r.get("beds") or r.get("items") or []
    return r if isinstance(r, list) else []


def _unassigned_colonists():
    """Colonists with no bed assigned, excluding downed."""
    out = []
    for c in (colonists().get("colonists", []) if isinstance(colonists(), dict) else []):
        if not isinstance(c, dict):
            continue
        if c.get("downed"):
            continue
        if c.get("bed_id") or c.get("bed"):
            continue
        out.append(c)
    return out


def _free_cells_near(center, radius=6, occupied=None):
    """Yield (x, z) cells near center that are not already occupied.

    Uses a cheap get_area summary when available; falls back to a plain ring.
    """
    occupied = occupied or set()
    cx, cz = center
    for dz in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            x, z = cx + dx, cz + dz
            if (x, z) in occupied:
                continue
            yield x, z


def _occupied_cells():
    """Best-effort set of (x, z) cells already holding a building."""
    cells = set()
    for category in ("bed", "wall", "furniture", "building"):
        r = _call("list_things", {"category": category, "limit": 500})
        items = []
        if isinstance(r, dict):
            items = r.get("things") or r.get("items") or r.get("buildings") or []
        elif isinstance(r, list):
            items = r
        for t in items:
            if not isinstance(t, dict):
                continue
            x, z = t.get("x"), t.get("z")
            if isinstance(x, int) and isinstance(z, int):
                cells.add((x, z))
    return cells


def ensure_beds(count=None, stuff="WoodLog"):
    """Build beds for every unassigned colonist near the colony center.

    Returns (ok, detail). A bed is only placed when no bed building exists for
    that colonist and a free, buildable cell is found. Never raises.
    """
    unassigned = _unassigned_colonists()
    if not unassigned:
        return True, "all colonists already assigned to beds"
    need = count if count else len(unassigned)
    existing = len(_beds())
    if existing >= need:
        return False, f"{existing} beds exist but {need} colonists are unassigned (assign manually)"
    center = _colony_center()
    if not center:
        return False, "no colonists on map (cannot place beds)"
    occupied = _occupied_cells()
    placed = 0
    reasons = []
    for cell in _free_cells_near(center, radius=8, occupied=occupied):
        if placed >= need - existing:
            break
        x, z = cell
        r = build(BED_DEF, x, z, stuff=stuff, verify=True)
        if isinstance(r, dict) and r.get("ok"):
            placed += 1
            occupied.add((x, z))
        else:
            detail = (r.get("reason") or r.get("warning") or "build failed") if isinstance(r, dict) else "build failed"
            reasons.append(f"({x},{z}): {detail}")
            if len(reasons) > 3:
                break
    if placed:
        return True, f"placed {placed} bed(s)"
    return False, "; ".join(reasons) or "no buildable cell found for beds"


def ensure_walls(count=None, stuff="WoodLog"):
    """Place a short sandbag/wall choke line near the colony center.

    Returns (ok, detail). Defensive reflex: only fires when there is no wall
    at all within the footprint, so it never rebuilds existing defenses.
    """
    center = _colony_center()
    if not center:
        return False, "no colonists on map (cannot place defenses)"
    existing = _call("list_things", {"category": "wall", "limit": 50})
    walls = (existing.get("things") or existing.get("items") or []) if isinstance(existing, dict) else (existing if isinstance(existing, list) else [])
    if walls:
        return False, f"{len(walls)} wall segment(s) already present"
    cx, cz = center
    length = 6
    x1, z1 = cx - length, cz - length
    x2, z2 = cx + length, cz + length
    r = build_wall(x1, z1, x2, z2, stuff=stuff)
    if isinstance(r, dict) and r.get("ok"):
        return True, f"choke wall placed at ({x1},{z1})-({x2},{z2})"
    return False, (r.get("error") or "wall build failed") if isinstance(r, dict) else "wall build failed"


def ensure_stockpile(count=1):
    """Designate a stockpile zone near the colony center if none exists."""
    zones_result = zones()
    existing = _zone_ids(zones_result, kind="stockpile")
    if existing:
        return False, "stockpile zone already present"
    center = _colony_center()
    if not center:
        return False, "no colonists on map (cannot place stockpile)"
    cx, cz = center
    r = stockpile(cx - 8, cz - 8, cx + 8, cz + 8)
    if _is_error(r):
        return False, f"stockpile designate failed: {r.get('error')}"
    return True, "stockpile zone designated"


# === Research ===

def set_research(project):
    """Set research project."""
    return _call("set_research", {"project": project})


# Ordered by how much each unlock helps a colony stand on its own feet.
RESEARCH_PRIORITY = (
    "Machining",
    "Electricity",
    "Batteries",
    "SolarPanels",
    "Smithing",
    "Stonecutting",
    "ComplexFurniture",
    "GunTurrets",
    "Hydroponics",
    "PackagedSurvivalMeal",
    "DrugProduction",
    "PenoxycylineProduction",
    "Devilstrand",
    "Brewing",
)


def ensure_research_project():
    """Pick a research project when the colony has none selected.

    Prefers the unlocks that most reduce dependence on luck (machine components,
    power, food preservation), then falls back to the cheapest startable project
    so the bench is never idle. Returns True when a project was set.
    """
    current = _call("get_research")
    if isinstance(current, dict) and current.get("current"):
        return False
    listing = _call("get_research", {"list": "unfinished"})
    projects = listing.get("projects") or []
    startable = {
        str(p.get("defName") or ""): p
        for p in projects
        if isinstance(p, dict) and p.get("canStartNow") and p.get("defName")
    }
    if not startable:
        return False
    for name in RESEARCH_PRIORITY:
        if name in startable:
            return bool(_call("set_research", {"project": name}).get("ok"))
    cheapest = min(startable.values(), key=lambda p: p.get("cost") or 10**6)
    return bool(_call("set_research", {"project": cheapest["defName"]}).get("ok"))


# === Zones ===

def designate(designator, x1, z1, x2=None, z2=None, x=None, z=None):
    """Apply a designator to an area or cell."""
    args = {"designator": designator}
    if x is not None and z is not None:
        args["x"] = x
        args["z"] = z
    else:
        args["minX"] = x1
        args["minZ"] = z1
        args["maxX"] = x2 if x2 else x1
        args["maxZ"] = z2 if z2 else z1
    return _call("designate", args)


def _is_error(result):
    return isinstance(result, dict) and "error" in result


def _zone_list(zones_result):
    """Tolerate every list_zones shape: bare list, {zones: [...]}, or error dict."""
    if isinstance(zones_result, list):
        return zones_result
    if isinstance(zones_result, dict):
        zones = zones_result.get("zones")
        if isinstance(zones, list):
            return zones
    return []


def _zone_ids(zones_result, kind=None):
    out = set()
    for zone in _zone_list(zones_result):
        if kind and zone.get("kind") != kind:
            continue
        if zone.get("id") is not None:
            out.add(zone["id"])
    return out


def growing_zone(x1, z1, x2, z2, plant="Plant_Rice"):
    """Create a growing zone; returns (ok, detail)."""
    before = zones()
    before_ids = _zone_ids(before, kind="growing")
    r = designate("Designator_ZoneAdd_Growing", x1, z1, x2, z2)
    if _is_error(r):
        return False, f"designate failed: {r.get('error')}"
    zones_list = zones()
    growing = [z for z in _zone_list(zones_list)
               if z.get("kind") == "growing" and z.get("id") not in before_ids]
    if not growing:
        growing = [z for z in _zone_list(zones_list) if z.get("kind") == "growing"]
    if growing:
        _call("set_growing_zone", {"id": growing[0]["id"], "plant": plant})
    return True, "growing zone created" if growing else "zone designated; plant not confirmed"


def stockpile(x1, z1, x2, z2):
    """Create a stockpile zone."""
    return designate("Designator_ZoneAddStockpile_Resources", x1, z1, x2, z2)


# === Food security ===

FOOD_PLANT = "Plant_Rice"
MEAL_RECIPE = "CookMealSimple"
ARABLE_TERRAIN = ("Soil", "SoilRich", "Gravel", "Sand", "PackedDirt")


def _colony_center():
    """Average colonist position, or None when nobody is on the map."""
    colonists = _call("list_colonists").get("colonists") or []
    xs = [c.get("x") for c in colonists if isinstance(c.get("x"), int)]
    zs = [c.get("z") for c in colonists if isinstance(c.get("z"), int)]
    if not xs or not zs:
        return None
    return sum(xs) // len(xs), sum(zs) // len(zs)


def start_food_zone(center=None, plant=FOOD_PLANT, width=8, height=6):
    """Create a growing zone of ``plant`` on mostly-arable ground near the colony.

    Returns (ok, detail). Ring of candidate offsets keeps the farm close to the
    colonists without needing a map scan: each candidate is validated with a
    cheap terrain summary first; if the terrain summary is missing or
    unparseable we proceed optimistically rather than silently do nothing.
    """
    center = center or _colony_center()
    if not center:
        return False, "no colonists on map (cannot place a farm)"
    cx, cz = center
    offsets = ((0, -10), (10, 0), (-10, 0), (0, 10),
               (14, -14), (-14, -14), (14, 14), (-14, 14))
    last_detail = "no arable ground found in scan ring"
    for dx, dz in offsets:
        x1 = max(2, min(cx + dx - width // 2, 168))
        z1 = max(2, min(cz + dz - height // 2, 168))
        summary = _call("get_area", {
            "minX": x1, "minZ": z1, "maxX": x1 + width, "maxZ": z1 + height,
            "summary": True,
        })
        if _is_error(summary):
            return False, f"get_area failed: {summary.get('error')}"
        # Tolerate every terrain-summary shape the server may emit; if none is
        # found, proceed optimistically instead of skipping the zone.
        terrain = (summary.get("terrainSummary")
                   or summary.get("terrain")
                   or summary.get("terrainCounts")
                   or {})
        if terrain:
            total = sum(terrain.values())
            arable = sum(count for key, count in terrain.items() if key in ARABLE_TERRAIN)
            if not total or arable / total < 0.8:
                last_detail = f"insufficient arable ground at ({x1},{z1})"
                continue
        ok, detail = growing_zone(x1, z1, x1 + width, z1 + height, plant=plant)
        if ok:
            return True, detail
        last_detail = detail
    return False, last_detail


_COOKING_DEF_RE = re.compile(r"stove|campfire|kitchen|oven|grill|brazier|cook", re.I)


def _cooking_building_defs():
    """Find cooking-capable building defs via the cheap summary, then exact ids."""
    summary = _call("list_things", {"category": "building", "summary": True})
    if _is_error(summary):
        return None, f"list_things failed: {summary.get('error')}"
    defs = []
    for group in summary.get("groups") or []:
        def_name = str(group.get("def") or "")
        if _COOKING_DEF_RE.search(def_name) and int(group.get("count") or 0) > 0:
            defs.append(def_name)
    if not defs:
        return [], None
    stoves = []
    for def_name in defs:
        result = _call("list_things", {"category": "building", "defName": def_name,
                                       "limit": 20})
        if _is_error(result):
            continue
        stoves.extend(t for t in (result.get("things") or []) if isinstance(t, dict))
    return stoves, None


def ensure_cooking_bill():
    """Add a forever 'cook simple meal' bill to a stove/campfire that has none.

    Returns (ok, detail): ok=True when a bill was added; otherwise detail says
    why not (no cooking building, everything already billed, or the MCP error).
    """
    stoves, error = _cooking_building_defs()
    if error:
        return False, error
    if stoves is None:
        return False, "list_things failed"
    if not stoves:
        return False, "no campfire or stove found"

    last_detail = "meal bill already present"
    for thing in stoves:
        bills = _call("list_bills", {"id": thing.get("id")})
        if _is_error(bills):
            last_detail = f"list_bills failed: {bills.get('error')}"
            continue
        bills = bills.get("bills") or []
        if any("meal" in str(b.get("label") or b.get("recipe") or "").lower() for b in bills):
            continue
        added = _call("add_bill", {
            "id": thing.get("id"), "recipe": MEAL_RECIPE, "repeatMode": "forever",
        })
        if _is_error(added):
            last_detail = f"add_bill failed: {added.get('error')}"
            continue
        return True, f"cook-simple-meal bill added to {thing.get('def')} (id {thing.get('id')})"
    return False, last_detail


# === Communication ===

def say(message):
    """Display a message in-game."""
    return _call("say", {"text": message})


def read_letter(letter_id):
    """Read a letter."""
    return _call("read_letter", {"id": letter_id})


# === Utility ===

def screenshot():
    """Take a screenshot."""
    return _call("screenshot", {})


def things(def_name=None, category=None, label=None, limit=20):
    """List things on map."""
    args = {"limit": limit}
    if def_name:
        args["def"] = def_name
    if category:
        args["category"] = category
    if label:
        args["label"] = label
    return _call("list_things", args)


def get_map():
    """Get map overview."""
    return _call("get_map", {})


def power():
    """Get power grid status."""
    return _call("list_power_grids", {})


def world():
    """Get world info."""
    return _call("get_world", {})


# === Consolidated tools (from scratchpad scripts) ===

def unforbid_all():
    """Unforbid every forbidden item on the map. Returns count."""
    r = _call("list_unmanaged_items", {"limit": 500, "confirm": True})
    ids = [t["id"] for t in (r.get("items", []) if isinstance(r, dict) else []) if t.get("forbidden")]
    done = 0
    for iid in ids:
        _call("do_thing_action", {"id": iid, "label": "Allow"})
        done += 1
    return {"unforbidden": done, "total_found": len(ids)}


def survey(x1, z1, x2, z2):
    """Survey an area: terrain, tree count, razor wire count."""
    a = _call("get_area", {"minX": x1, "minZ": z1, "maxX": x2, "maxZ": z2, "summary": True})
    tg = a.get("thingGroups", []) if isinstance(a, dict) else []
    trees = sum(g.get("count", 0) for g in tg if "Tree" in g.get("def", ""))
    razor = sum(g.get("count", 0) for g in tg if "Razor" in g.get("def", ""))
    return {
        "terrain": a.get("terrainSummary", {}),
        "trees": trees,
        "razor_wire": razor,
        "thing_groups": tg,
    }


def find_rich_soil():
    """Find 10x10 areas containing rich soil. Returns list of (x,z,cells)."""
    results = []
    for x in range(0, 250, 10):
        for z in range(0, 250, 10):
            a = _call("get_area", {"minX": x, "minZ": z, "maxX": x + 9, "maxZ": z + 9, "summary": True})
            ts = a.get("terrainSummary", {}) if isinstance(a, dict) else {}
            if ts.get("SoilRich", 0) > 0:
                results.append({"x": x, "z": z, "rich_cells": ts.get("SoilRich", 0)})
    return results


def chop_trees(x1, z1, x2, z2):
    """Designate trees in an area for harvesting."""
    return _call("designate", {"designator": "Designator_PlantsHarvestWood", "minX": x1, "minZ": z1, "maxX": x2, "maxZ": z2})


def raid_status():
    """Check for hostiles and raid alerts."""
    pawns = _call("list_things", {"category": "pawn", "limit": 200})
    hostiles = [t for t in (pawns.get("things", []) if isinstance(pawns, dict) else []) if t.get("hostile")]
    alerts = _call("get_alerts")
    active = alerts.get("activeAlerts", []) if isinstance(alerts, dict) else []
    raid_alerts = [a for a in active if any(k in a.get("label", "").lower() for k in ("raid", "enemy", "attack"))]
    return {
        "hostile_count": len(hostiles),
        "hostiles": [{"label": h.get("label"), "x": h.get("x"), "z": h.get("z"), "downed": h.get("downed")} for h in hostiles],
        "raid_alerts": raid_alerts,
    }


def equip(colonist, weapon=None, apparel=None):
    """Equip a weapon and/or apparel on a colonist."""
    results = {}
    if weapon:
        results["weapon"] = _call("manage_gear", {"name": colonist, "op": "equip", "item": weapon})
    if apparel:
        for item in (apparel if isinstance(apparel, list) else [apparel]):
            results[f"wear_{item}"] = _call("manage_gear", {"name": colonist, "op": "wear", "item": item})
    return results


def find_corpses():
    """Find unburied human corpses on the map."""
    # Use inspect on a grid is too slow; rely on list_things with category
    r = _call("list_things", {"category": "item", "limit": 200})
    things = r.get("things", []) if isinstance(r, dict) else []
    return [t for t in things if "corpse" in str(t.get("label", "")).lower() or "corpse" in str(t.get("def", "")).lower()]


def scan_area(x1, z1, x2, z2):
    """Scan a grid of cells, returning non-terrain items (weapons, gear, etc.)."""
    results = []
    for z in range(z1, z2 + 1):
        for x in range(x1, x2 + 1):
            r = _call("inspect_thing", {"x": x, "z": z})
            lab = r.get("label") or ""
            if lab and "Plant" not in lab and "Chunk" not in lab and "Grass" not in lab and "Rubble" not in lab:
                results.append({"x": x, "z": z, "label": lab, "id": r.get("id")})
    return results


# === Compound Operations ===

def _safe(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (McpError, requests.RequestException, ValueError, KeyError, TypeError, OSError, AttributeError) as e:
        return {"error": str(e)}


def game_state():
    """Get a comprehensive game state summary."""
    s = _safe(status)
    c = _safe(conditions)
    a = _safe(alerts)
    r = _safe(resources)
    res = _safe(research)
    col = _safe(colonists)
    beds = _safe(lambda: _call("list_things", {"category": "bed", "limit": 500}))
    walls = _safe(lambda: _call("list_things", {"category": "wall", "limit": 500}))
    zones_r = _safe(zones)
    power_r = _safe(power)

    def g(d, *keys, default=None):
        cur = d
        for k in keys:
            if not isinstance(cur, dict):
                return default
            cur = cur.get(k, default)
            if cur is None:
                return default
        return cur

    def _things(r):
        if isinstance(r, dict):
            return r.get("things") or r.get("items") or r.get("buildings") or []
        return r if isinstance(r, list) else []

    return {
        "colony": g(s, "colonyName"),
        "day": g(c, "date"),
        "hour": g(c, "hour"),
        "season": g(c, "seasonLabel"),
        "temp": g(c, "temperature", "outdoorC"),
        "weather": g(c, "weather", "current"),
        "colonists": (col.get("colonists", []) if isinstance(col, dict) else []),
        "alerts": (a.get("activeAlerts", []) if isinstance(a, dict) else []),
        "letters": (a.get("activeLetters", []) if isinstance(a, dict) else []),
        "resources": (r.get("resources", []) if isinstance(r, dict) else []),
        "wealth": g(r, "wealthTotal"),
        "research": (res.get("current", {}).get("label") if isinstance(res, dict) and res.get("current") else None),
        "research_progress": (res.get("current", {}).get("progressPercent", 0) if isinstance(res, dict) and res.get("current") else 0),
        "beds": _things(beds),
        "walls": _things(walls),
        "zones": _zone_list(zones_r),
        "power": power_r if isinstance(power_r, dict) else {},
    }


def daily_summary():
    """Generate and display a daily summary in-game."""
    gs = game_state()
    colonists_str = ", ".join(
        f"{c.get('name', '?')} (HP:{c.get('health', '?')}% Mood:{c.get('mood', '?')}%)" for c in gs["colonists"]
    )
    alerts_str = ", ".join(a.get("label", str(a)) for a in gs["alerts"]) or "None"
    res_str = ", ".join(f"{r.get('label', '?')}:{r.get('count', '?')}" for r in gs["resources"])

    message = (
        f"=== DAY {gs['day']} (Hour {gs['hour']}) ===\n"
        f"Weather: {gs['weather']} | Temp: {gs['temp']}C\n"
        f"Colonists: {colonists_str}\n"
        f"Alerts: {alerts_str}\n"
        f"Research: {gs['research']} ({gs['research_progress']}%)\n"
        f"Resources: {res_str}\n"
    )
    say(message)
    return gs


if __name__ == "__main__":
    # Quick test
    gs = game_state()
    print(json.dumps(gs, indent=2, default=str)[:2000])
