"""SmartRim - Reusable tool library for interaction with the in-game mod."""

import json
import re

import requests

from smartrim import survey as survey_mod
from smartrim.game_client import SmartRimClient, SmartRimError
from smartrim.logging_config import get_logger

try:
    from smartrim.config import MOD_DELAY, MOD_URL
except ImportError:
    MOD_URL = "http://127.0.0.1:8788/"
    MOD_DELAY = 0.15
_client = SmartRimClient(MOD_URL, delay=MOD_DELAY)
logger = get_logger(__name__)

# ``list_things`` has no "bed"/"wall" category: its enum is
# all|pawn|building|item|plant|filth|blueprint|frame|construction, and the
# server silently ignores an out-of-enum filter, which turns "count the beds"
# into "count the whole map" (recipes.THING_CATEGORIES carries the same note).
# Ask for every building once and split the result locally by label, the way
# survey._defense_counts does it.
_BED_LABEL = re.compile(r"bed", re.I)
_WALL_LABEL = re.compile(r"^wall$|wall|sandbag|barricade|barrier", re.I)


def _call(name, arguments=None):
    """Make an SmartRim tool call and return parsed result."""
    try:
        return _client.call_tool(name, arguments)
    except SmartRimError as e:
        return {"error": str(e)}


# === Game State ===

def ping(timeout=1.5):
    """Check if the SmartRim SmartRim mod is running and reachable.
    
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

def _probe_construct(x, z, call=None):
    """Ask each colonist whether they could build the blueprint at (x, z).

    SmartRim's ``order_pawn`` lists the right-click float menu without executing
    anything, so a disabled "Cannot construct <thing>: <reason>" option tells us
    the blueprint can never be finished by that pawn. Returns
    ``(verdict, reasons)`` where ``verdict`` is True (at least one colonist can
    build it), False (every candidate said *why* it cannot) or None (the menu
    carried no construction option at all - usually because the cell is empty or
    the footprint spans more than one cell, which is NOT evidence that the
    blueprint is stranded).
    """
    call = call or _call
    reasons = []
    saw_option = False
    colonists = call("list_colonists").get("colonists") or []
    for colonist in colonists:
        options = call("order_pawn", {"id": colonist.get("id"), "x": x, "z": z})
        options = options.get("options") or []
        for option in options:
            if not option.get("disabled"):
                return True, []
            reason = str(option.get("label") or "").strip()
            if "cannot" not in reason.lower():
                # A disabled gizmo is not a construction verdict.
                continue
            saw_option = True
            if reason and reason not in reasons:
                reasons.append(reason)
    if not saw_option:
        return None, reasons
    return False, reasons


def build(def_name, x, z, stuff=None, rotation=None, verify=True, call=None):
    """Build a thing at coordinates.

    With ``verify`` (the default) a placed blueprint is checked against every
    colonist's construction options. If none of them can ever finish it - the
    usual cause is a construction-skill prerequisite above the colony's best
    builder - the blueprint is cancelled and the result reports ``ok: False``
    instead of leaving dead steel on the map.

    ``call`` lets a recipe runner supply its own transport; the default is this
    module's SmartRim client.
    """
    call = call or _call
    args = {"def": def_name, "x": x, "z": z}
    if stuff:
        args["stuff"] = stuff
    if rotation is not None:
        args["rot"] = rotation
    result = call("build", args)
    if not verify or not result.get("ok"):
        return result

    footprint = result.get("footprint") or {}
    center_x = (footprint.get("minX", x) + footprint.get("maxX", x)) // 2
    center_z = (footprint.get("minZ", z) + footprint.get("maxZ", z)) // 2
    feasible, reasons = _probe_construct(center_x, center_z, call=call)
    if feasible is not False:
        # True (someone can build it) or None (the menu gave no verdict, e.g. an
        # empty cell or a multi-cell footprint): keep the blueprint and let the
        # game report any real problem. Cancelling here is what turned a placed
        # bed into "no colonist can construct this".
        return result

    blockers = "; ".join(reasons) or "no colonist can reach or build it"
    permanent = any("skill" in reason.lower() for reason in reasons) and not any(
        "path" in reason.lower() or "reach" in reason.lower() for reason in reasons
    )
    thing = call("inspect_thing", {"x": center_x, "z": center_z})
    thing_id = thing.get("id")
    if permanent and thing_id:
        call("do_thing_action", {"id": thing_id, "label": "Cancel"})
        result["ok"] = False
        result["cancelled"] = True
        result["reason"] = f"No colonist can construct this: {blockers}"
        return result

    result["warning"] = f"No colonist can construct this right now: {blockers}"
    return result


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


# === Research ===

def set_research(project):
    """Set research project."""
    return _call("set_research", {"project": project})


# Ordered by how much each unlock helps a colony stand on its own feet.
RESEARCH_PRIORITY = (
    "Machining",
    "Electricity",
    "AirConditioning",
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
    return isinstance(result, dict) and bool(
        result.get("error")
        or result.get("ok") is False
        or result.get("success") is False
        or result.get("dry_run")
        or result.get("blocked")
    )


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
# Growth-relevant fertility per terrain, used to PLACE the farm, not just to
# check it. Rice on rich soil (1.2) grows ~20% faster than on plain soil (1.0)
# and about twice as fast as on gravel (~0.55) - the old gate accepted the first
# 80% arable rectangle, which happily meant gravel.
TERRAIN_FERTILITY = {
    "SoilRich": 1.2,
    "Soil": 1.0,
    "PackedDirt": 0.8,
    "Gravel": 0.55,
    "Sand": 0.5,
    "Mud": 0.9,
    "Moss": 0.9,
    "RichSoil": 1.2,
}


def _median(values):
    """Middle of a non-empty list of ints (ties settle on the lower one)."""
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def _colony_center():
    """Median colonist position, or None when nobody is on the map.

    The median, not the mean: three colonists are usually together and one is
    off hauling, and a single pawn 40 tiles out drags the average far enough to
    move every placement decision (the farm, the rooms) to the wrong side of the
    base.
    """
    colonists = _call("list_colonists").get("colonists") or []
    xs = [c.get("x") for c in colonists if isinstance(c.get("x"), int)]
    zs = [c.get("z") for c in colonists if isinstance(c.get("z"), int)]
    if not xs or not zs:
        # SmartRim's list_colonists does not always carry coordinates; get_pawn
        # does, so ask each colonist before declaring the map empty. Without
        # this, placement actions (the farm) fail "no colonists on map".
        xs, zs = [], []
        for c in colonists:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            pawn = _call("get_pawn", {"id": str(c["id"])})
            if not isinstance(pawn, dict):
                continue
            if isinstance(pawn.get("x"), int) and isinstance(pawn.get("z"), int):
                xs.append(pawn["x"])
                zs.append(pawn["z"])
        if not xs or not zs:
            return None
    return _median(xs), _median(zs)


# Placement rings around the colony centre. The NEAR ring is what the sidecar
# should use whenever it is viable: a farm 14 tiles from the beds beats an 81%-
# rich farm 35 tiles away, because the growers' walking time dominates the
# ~20% growth bonus rich soil gives. The wide ring is the fallback for maps
# whose only fertile ground is far out.
NEAR_RING = ((0, -8), (8, 0), (-8, 0), (0, 8),
             (11, -11), (-11, -11), (11, 11), (-11, 11))
WIDE_RING = ((0, -10), (10, 0), (-10, 0), (0, 10),
             (14, -14), (-14, -14), (14, 14), (-14, 14),
             (0, -20), (0, 20), (-20, 0), (20, 0),
             (24, -24), (-24, -24), (24, 24), (-24, 24))


# The farm is what a colony survives on, so it gets a real footprint and goes on
# the best ground available. A 12x9 rectangle feeds 3-4 colonists through a rice
# cycle with surplus; the old 9x7 was too small the moment the first raid or
# illness hit, and it shrank further when another run's stockpile room stole
# cells out of it.
FARM_WIDTH = 12
FARM_HEIGHT = 9
# How far from the colony centre to look for that ground. Rich soil is often a
# thin band on a fresh map, so the search has to reach past the colony proper:
# a 26-tile window found 67 rich cells and no rectangle could sit inside them.
FARM_RADIUS = 32
# Per-cell glyphs of the fertility layer that a crop can grow on. Rich soil
# ('+') grows rice ~20% faster than normal ('='), gravel ('-') is sand-poor and
# rock ('0') grows nothing.
ARABLE_GLYPHS = "=+"
RICH_GLYPH = "+"


def _ascii_cells(min_x, min_z, max_x, max_z, layer):
    """``{(x, z): char}`` for one ASCII layer over a rectangle, or ``None``.

    One ``get_area`` per layer instead of one per candidate rectangle: the
    per-cell grid is what lets placement *see* where the rich soil and the other
    zones actually are. The old ring scan asked for 8 summaries at 8 fixed
    offsets and never sampled anything between them.
    """
    payload = _call("get_area", {
        "minX": min_x, "minZ": min_z, "maxX": max_x, "maxZ": max_z,
        "render": "ascii", "layer": layer, "scale": 1,
    })
    if _is_error(payload) or not isinstance(payload, dict):
        return None
    return survey_mod.cell_grid(payload)


def find_farm_site(center, width=FARM_WIDTH, height=FARM_HEIGHT,
                   radius=FARM_RADIUS):
    """Best clear ``width x height`` farm rectangle near the colony, rich first.

    Scores every stride-2 rectangle inside ``radius`` by (rich cells, then
    proximity) and accepts one only when every cell is arable and not already
    claimed by a zone or a building - a farm drawn under the stockpile room
    loses those cells the moment the walls go up, which is how a 63-cell zone
    shrank to 27 on day 1.
    """
    cx, cz = center
    min_x, min_z = max(2, cx - radius), max(2, cz - radius)
    max_x, max_z = cx + radius, cz + radius
    fertility = _ascii_cells(min_x, min_z, max_x, max_z, "fertility")
    if not fertility:
        return None
    mask = _ascii_cells(min_x, min_z, max_x, max_z, "zones")
    free = {cell for cell, glyph in fertility.items()
            if glyph in ARABLE_GLYPHS
            and (mask is None or mask.get(cell, ".") == ".")}
    rich = {cell for cell, glyph in fertility.items() if glyph == RICH_GLYPH}
    best = None
    for z0 in range(min_z, max_z - height + 2, 2):
        for x0 in range(min_x, max_x - width + 2, 2):
            cells = [(x0 + ix, z0 + iz)
                     for ix in range(width) for iz in range(height)]
            if any(cell not in free for cell in cells):
                continue
            rich_cells = sum(1 for cell in cells if cell in rich)
            # Nearer wins a tie: walking time dominates the ~20% growth bonus.
            walk = abs(x0 + width // 2 - cx) + abs(z0 + height // 2 - cz)
            score = (rich_cells, -walk)
            if best is None or score > best[0]:
                best = (score, x0, z0, rich_cells)
    if best is None:
        return None
    _, x0, z0, rich_cells = best
    total = width * height
    if rich_cells == total:
        note = f"{total} rich-soil cells at ({x0},{z0})"
    elif rich_cells:
        share = rich_cells * 100 // total
        band = _rich_band(rich)
        note = (f"{rich_cells}/{total} rich-soil cells ({share}%) at ({x0},{z0})"
                f"; the rich band here is {band}")
    else:
        note = f"plain-soil cells at ({x0},{z0})"
    return {"x": x0, "z": z0, "width": width, "height": height,
            "rich": rich_cells, "cells": total, "note": note}


def _rich_band(rich):
    """``WxH`` of the rich cells in the window, for the placement note.

    A map with a thin diagonal band can never hold a full-size all-rich
    rectangle; saying so is the honest answer, and it is what tells the operator
    why the farm is not 100% rich.
    """
    if not rich:
        return "absent"
    xs = [cell[0] for cell in rich]
    zs = [cell[1] for cell in rich]
    return f"{max(xs) - min(xs) + 1}x{max(zs) - min(zs) + 1}"


def _scan_ring(cx, cz, offsets, width, height):
    """Best rectangle on one ring: ``(rich_frac, fertility, x1, z1, note)``.

    Returns ``(best, fallback, seen_terrain)``: the most rich-soil rectangle, the
    best plain-soil one, and whether any terrain summary was readable at all
    (the "proceed optimistically" case when the server does not answer).
    """
    best = None
    fallback = None
    seen_terrain = False
    for dx, dz in offsets:
        x1 = max(2, min(cx + dx - width // 2, 168))
        z1 = max(2, min(cz + dz - height // 2, 168))
        summary = _call("get_area", {
            "minX": x1, "minZ": z1, "maxX": x1 + width, "maxZ": z1 + height,
            "summary": True,
        })
        if _is_error(summary):
            continue
        # Tolerate every terrain-summary shape the server may emit.
        terrain = (summary.get("terrainSummary")
                   or summary.get("terrain")
                   or summary.get("terrainCounts")
                   or {})
        if not terrain:
            continue
        total = sum(terrain.values())
        if not total:
            continue
        seen_terrain = True
        fertility = sum(TERRAIN_FERTILITY.get(str(key), 0.0) * count
                        for key, count in terrain.items()) / total
        arable = sum(count for key, count in terrain.items()
                     if str(key) in ARABLE_TERRAIN)
        if arable / total < 0.8:
            continue
        rich_frac = sum(count for key, count in terrain.items()
                        if str(key).lower() in ("soilrich", "richsoil")) / total
        candidate = (rich_frac, fertility, x1, z1,
                     f"rich {rich_frac:.0%}, fertility {fertility:.2f} at ({x1},{z1})")
        # Rich-soil share ranks first: a pure pocket beats a diluted average.
        if best is None or rich_frac > best[0]:
            best = candidate
        if fallback is None or fertility > fallback[1]:
            fallback = candidate
    return best, fallback, seen_terrain


def start_food_zone(center=None, plant=FOOD_PLANT,
                    width=FARM_WIDTH, height=FARM_HEIGHT):
    """Create a growing zone of ``plant`` on the best ground near the colony.

    The per-cell fertility and zone layers decide the rectangle: rich soil first
    (rice grows ~20% faster there), then proximity, then plain soil. Gravel is
    refused outright, and any cell another zone or a wall already occupies is
    skipped - a farm the sidecar drew under its own stockpile room lost 36 of
    its 63 cells the same run, and "27 cells of rice" is why food stayed low.

    Falls back to the ring scan (``get_area`` summaries) on a server that does
    not render ASCII, so an older SmartRim still gets a farm.
    """
    center = center or _colony_center()
    if not center:
        return False, "no colonists on map (cannot place a farm)"
    cx, cz = center
    site = find_farm_site(center, width, height)
    if site is not None:
        if not site["rich"]:
            logger.info("no rich soil within %d of the colony; farm on plain soil",
                        FARM_RADIUS)
        ok, detail = growing_zone(site["x"], site["z"],
                                  site["x"] + site["width"] - 1,
                                  site["z"] + site["height"] - 1, plant=plant)
        if ok:
            return True, f"{detail} on {site['note']}"
        return ok, detail

    last_detail = "no fertile ground near the colony"
    optimistic = None
    best = None
    for offsets in (NEAR_RING, WIDE_RING):
        ring_best, ring_fallback, seen = _scan_ring(cx, cz, offsets, width, height)
        if not seen and optimistic is None:
            # No terrain data at all on this ring: keep one candidate to place
            # optimistically rather than silently doing nothing.
            for dx, dz in offsets:
                x1 = max(2, min(cx + dx - width // 2, 168))
                z1 = max(2, min(cz + dz - height // 2, 168))
                optimistic = (None, None, x1, z1, "no terrain data; placed optimistically")
                break
        if ring_best is not None and (ring_best[0] >= 0.5 or best is None):
            # Rich-soil majority: take it immediately, tight ring first.
            best = ring_best
            if ring_best[0] >= 0.5:
                break
        if ring_fallback is not None and ring_fallback[1] >= 0.9:
            # Full-fertility plain soil (1.0) is better than diluted rich.
            if best is None or ring_fallback[1] > best[1]:
                best = ring_fallback
            # Viable ground on the tight ring ends the search: proximity beats
            # a richer rectangle 35 tiles out.
            if offsets is NEAR_RING:
                break
    if best is None:
        best = optimistic
    if best is None:
        return False, last_detail
    rich_frac, fertility, fx, fz, note = best
    # Gravel wastelands are refused, not placed on: the old gate accepted any
    # 80%-arable rectangle, which a gravel field is.
    if rich_frac is not None and rich_frac < 0.5 and fertility < 0.65:
        return False, f"no fertile ground near the colony ({note})"
    ok, detail = growing_zone(fx, fz, fx + width, fz + height, plant=plant)
    if ok:
        return True, f"{detail} on {note}"
    return ok, detail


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


# --- freezer: the cooler -------------------------------------------------


def _zone_letters(payload, wanted_label):
    """The zone-layer glyphs whose legend names ``wanted_label``, or ``set()``.

    ``list_zones`` only carries a zone's anchor and size, so the *shape* comes
    from the ASCII ``zones`` layer, where every zone is lettered and its legend
    spells out which letter belongs to which zone.
    """
    legend = payload.get("legend") if isinstance(payload, dict) else None
    letters = set()
    if isinstance(legend, dict):
        for glyph, meaning in legend.items():
            if str(wanted_label).lower() in str(meaning).lower():
                letters.add(str(glyph))
    return letters


def freezer_room(label="freezer", radius=8):
    """The freezer zone's cells, its wall ring and its bounding box.

    Returns ``None`` when no zone carries the label; otherwise
    ``{"cells", "ring", "box": (x0, z0, x1, z1)}``. ``list_zones`` only carries a
    zone's anchor and size, so the *shape* comes from a bounded ASCII ``zones``
    render around that anchor - an unbounded render is auto-scaled (one character
    per several cells) and would put the cooler in the wrong wall.
    """
    anchor = None
    for zone in _zone_list(zones()):
        named = str(label).lower() in str(zone.get("label") or "").lower()
        placed = isinstance(zone.get("x"), int) and isinstance(zone.get("z"), int)
        if named and placed:
            anchor = (zone["x"], zone["z"])
            break
    if anchor is None:
        return None
    payload = _call("get_area", {
        "minX": anchor[0] - radius, "minZ": anchor[1] - radius,
        "maxX": anchor[0] + radius, "maxZ": anchor[1] + radius,
        "render": "ascii", "layer": "zones", "scale": 1,
    })
    if _is_error(payload) or not isinstance(payload, dict):
        return None
    grid = survey_mod.cell_grid(payload)
    if not grid:
        return None
    letters = _zone_letters(payload, label)
    if not letters:
        return None
    cells = [cell for cell, glyph in grid.items() if glyph in letters]
    if not cells:
        return None
    xs = [cell[0] for cell in cells]
    zs = [cell[1] for cell in cells]
    x0, x1, z0, z1 = min(xs), max(xs), min(zs), max(zs)
    ring = []
    for x in range(x0 - 1, x1 + 2):
        ring.append((x, z0 - 1))
        ring.append((x, z1 + 1))
    for z in range(z0, z1 + 1):
        ring.append((x0 - 1, z))
        ring.append((x1 + 1, z))
    return {"cells": cells, "ring": ring, "box": (x0, z0, x1, z1)}


def _built_cells(cells, def_name):
    """How many of ``cells`` already hold a built thing with that def."""
    if not cells:
        return 0
    payload = _call("list_things", {
        "category": "building", "def": def_name, "confirm": True, "limit": 2000,
    })
    rows = payload.get("things", []) if isinstance(payload, dict) else []
    built = {(row.get("x"), row.get("z")) for row in rows
             if isinstance(row.get("x"), int) and isinstance(row.get("z"), int)}
    return sum(1 for cell in cells if cell in built)


def list_beds():
    """Every finished bed on the map as ``[thing]``.

    ``defName`` is the filter key the server honours - passing ``def`` gets the
    whole map back, which is how a bed count once came back as 2,000 walls.
    Ancient ruin beds are left out: they satisfy a label match but no colonist
    can be assigned to one.
    """
    payload = _call("list_things", {"category": "building", "defName": "Bed",
                                    "confirm": True, "limit": 200})
    rows = payload.get("things", []) if isinstance(payload, dict) else []
    return [row for row in rows
            if isinstance(row, dict) and str(row.get("def") or "") == "Bed"]


def bed_assignments(bed_id):
    """``{"assigned": [...], "candidates": [...]}`` for one bed, or ``None``."""
    payload = _call("assign_building", {"id": str(bed_id), "action": "list"})
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    return payload


def assign_bed(bed_id, pawn_id):
    """Assign one pawn to one bed. Returns True when the game accepted it."""
    payload = _call("assign_building", {"id": str(bed_id), "action": "assign",
                                        "pawn": str(pawn_id)})
    return not _is_error(payload)


def unassigned_colonists_ready_for_beds():
    """Colonists who can be given a bed right now: ``[(pawn, bed_id)]``.

    The bed alert says "assign manually" because the sidecar had no way to know
    which bed belonged to whom. ``assign_building``'s own candidate list answers
    exactly that: a candidate with no current assignment, paired with the bed
    that has a free slot. Pairing them is a real order to the game, not advice.
    """
    colonists = {str(c.get("id")): c for c in _call("list_colonists").get("colonists", [])
                 if isinstance(c, dict) and c.get("id")}
    pairs = []
    for bed in list_beds():
        info = bed_assignments(bed.get("id"))
        if info is None or info.get("assigned"):
            continue
        for candidate in info.get("candidates") or []:
            if not isinstance(candidate, dict):
                continue
            if candidate.get("hasOtherAssignment"):
                continue
            pawn_id = str(candidate.get("id") or "")
            if pawn_id in colonists:
                pairs.append((colonists[pawn_id], bed.get("id")))
    return pairs


def place_freezer_cooler(label="freezer"):
    """Place the cooler that turns the freezer room into one, once it is walled.

    ``PlaceWorker_Cooler`` demands the cooler sit inside a wall, and SmartRim
    refuses the designator while that wall is still a blueprint - so the freezer
    recipe puts the room up, and this runs afterwards: it reads the room's real
    cells back off the zones layer, waits for the ring, then places the cooler in
    the south wall with its cold side facing into the room. Returns (ok, detail).
    """
    room = freezer_room(label)
    if room is None:
        return False, "no freezer zone to cool"
    x0, z0, x1, z1 = room["box"]
    coolers = _call("list_things", {"category": "building", "def": "Cooler",
                                    "confirm": True, "limit": 200})
    rows = coolers.get("things", []) if isinstance(coolers, dict) else []
    for row in rows:
        cx, cz = row.get("x"), row.get("z")
        if isinstance(cx, int) and isinstance(cz, int) \
                and x0 - 1 <= cx <= x1 + 1 and z0 - 1 <= cz <= z1 + 1:
            return True, "cooler already in the freezer room"
    walled = _built_cells(room["ring"], "Wall")
    if walled < len(room["ring"]):
        return False, f"freezer room not walled yet ({walled}/{len(room['ring'])} wall cells)"
    # South wall, away from any door, cold side facing into the room.
    target = None
    for x in range(x0 + 1, x1):
        cell = (x, z0 - 1)
        if cell in room["cells"] or _built_cells([cell], "Door"):
            continue
        target = cell
        break
    if target is None:
        return False, "no free wall cell in the freezer's south wall"
    result = _call("build", {"def": "Cooler", "x": target[0], "z": target[1],
                            "rot": 0})
    if _is_error(result):
        return False, f"build Cooler failed: {result.get('error')}"
    return True, f"cooler placed at ({target[0]},{target[1]})"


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


# Weapons are Item things whose defName carries one of these prefixes. The
# colony keeps them in the stockpile/on the ground, where manage_gear can order
# a walk-over pickup.
_WEAPON_DEF = re.compile(r"^(Gun_|MeleeWeapon_|Bow_)", re.IGNORECASE)


def pawn_weapon(pawn_id):
    """The label of the weapon a pawn has equipped, or None when unarmed.

    Only ``get_pawn``'s summary carries the equipped weapon; ``list_colonists``
    does not, which is why the "Combatant unarmed" alert cannot be answered from
    the colonists list alone.
    """
    pawn = _call("get_pawn", {"id": str(pawn_id)})
    if _is_error(pawn) or not isinstance(pawn, dict):
        return None
    for key in ("weapon", "equippedWeapon", "primaryEquipment", "equipment"):
        value = pawn.get(key)
        if isinstance(value, dict):
            value = value.get("label") or value.get("def")
        if value:
            return str(value)
    return None


def ground_weapons(limit=200):
    """Weapon items lying on a map, nearest-first from the colony centre.

    Returns ``[{id, def, label, x, z}]`` so the reflex layer can order a real
    weapon pickup by ThingID instead of inventing a defName ("weapon" /
    "steel longsword" are not defs and manage_gear rejects them).
    """
    center = _colony_center()
    args = {"category": "item", "limit": limit, "confirm": True}
    if center:
        # _colony_center returns an (x, z) TUPLE - indexing it by name raised
        # "tuple indices must be integers" on the first live unarmed alert.
        args.update({"nearX": center[0], "nearZ": center[1]})
    result = _call("list_things", args)
    things = result.get("things", []) if isinstance(result, dict) else []
    out = []
    for thing in things or []:
        def_name = str(thing.get("def") or "")
        if not _WEAPON_DEF.match(def_name):
            continue
        out.append({
            "id": thing.get("id"),
            "def": def_name,
            "label": thing.get("label") or def_name,
            "x": thing.get("x"),
            "z": thing.get("z"),
        })
    # Ranged first: a gun beats a knife when the fighter has never used either.
    out.sort(key=lambda w: 0 if w["def"].lower().startswith("gun_") else 1)
    return out


def equip_weapon(pawn_id, item):
    """Order a pawn to equip a weapon by ThingID (a real walk-over job)."""
    return _call("manage_gear", {"id": str(pawn_id), "op": "equip", "item": str(item)})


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
    except (SmartRimError, requests.RequestException, ValueError, KeyError, TypeError, OSError, AttributeError) as e:
        return {"error": str(e)}


def game_state():
    """Get a comprehensive game state summary."""
    s = _safe(status)
    c = _safe(conditions)
    a = _safe(alerts)
    r = _safe(resources)
    res = _safe(research)
    col = _safe(colonists)
    # One building read, split locally by label (see _BED_LABEL/_WALL_LABEL):
    # categories "bed"/"wall" are not in the tool's enum, so asking for them
    # returns the whole map and no gap ever registers.
    buildings = _safe(lambda: _call(
        "list_things", {"category": "building", "summary": True}))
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

    def _answered(payload, *keys):
        """True when a read produced its payload rather than an error.

        A failed read is ``{"ok": false, "message": ...}`` (main menu, frozen
        game), ``{"error": ...}``, or a refusal from the large-output guard
        which carries only *counts* (``{"items": 500, "largeOutput": true}``).
        Key presence alone is not enough: the large-output refusal has an
        ``items`` key whose value is an int, and treating that as "the read
        worked" both crashed the label match and marked an unread section
        readable. The key must hold a list.
        """
        if not isinstance(payload, dict):
            return False
        return any(isinstance(payload.get(k), list) for k in keys)

    # Per-def counts, not the full listing: `list_things` without summary=true
    # on a 1,449-building map trips the server's large-output guard (~25k chars)
    # and answers with counts only, so the cheap shape is also the reliable one.
    _groups = buildings.get("groups") if isinstance(buildings, dict) else None
    building_groups = [grp for grp in _groups
                       if isinstance(grp, dict)] if isinstance(_groups, list) else []

    def _counts(items, pattern):
        return [
            grp for grp in items
            if pattern.search(f"{grp.get('label') or ''} {grp.get('def') or ''}")
        ]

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
        "beds": _counts(building_groups, _BED_LABEL),
        "walls": _counts(building_groups, _WALL_LABEL),
        "zones": _zone_list(zones_r),
        "power": power_r if isinstance(power_r, dict) else {},
        # Which reads the gap predicates may trust: at the main menu the tools
        # answer "No colony is currently loaded", and an empty-looking section
        # from a failed read must not be reported as a missing bed or a missing
        # power grid.
        "sections_ok": {
            "beds": _answered(buildings, "groups"),
            "walls": _answered(buildings, "groups"),
            "zones": _answered(zones_r, "zones"),
            "power": _answered(power_r, "nets", "grids", "powerGrids", "loaded"),
            # A failed resource read must not be read as "the colony has no
            # wood", which would designate trees over and over on an empty map.
            "resources": _answered(r, "resources"),
        },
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
