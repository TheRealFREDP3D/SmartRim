"""Colony surveys: what the agent believes the base looks like, as an artifact.

A survey is one bounded, versioned observation of the colony's *space* — an
ASCII grid per layer plus section summaries — written to
``runtime/<run>/surveys/day-XXXX.json`` (+ a ``.txt`` ASCII companion). It
exists for three reasons:

1. **Observation before action.** Construction recipes and the planner see a
   stable, reviewable model of the base instead of a stream of one-off reads.
2. **Explainability.** The operator can open the artifact and see exactly what
   the sidecar saw when it proposed a wall line.
3. **Learning (later phases).** Successful and failed layouts become blueprints
   with outcomes, like lessons.

Design rules, inherited from the rest of the sidecar:

- **The game draws the map.** ``get_area(render="ascii")`` already returns a
  character grid with a legend, so this module *selects layers and scale* and
  stores the result verbatim. Nothing here renders anything, and no LLM ever
  draws a cell.
- **Degrade, never block.** A survey with no ASCII, no ``room_graph``, or no
  colony loaded still saves whatever it could read. Every extractor tolerates an
  unexpected payload shape, because a failed survey must not stall the poll loop.
- **Reads only.** Every tool used is READ-classified in the registry; a survey
  never writes to the game. The artifact write is to ``runtime/`` (disposable).
- **The shape is validated tolerantly.** SmartRim's exact payload keys are
  confirmed lazily against a live colony; until then, extractors accept the
  documented plural forms and skip anything they do not recognise.
"""

import json
import os
from datetime import datetime

from smartrim import config

# Layers worth capturing, and why. ``terrain`` is the only one that can be
# rendered fine-grained cheaply; the rest are counted, not drawn, until a
# blueprint actually needs them.
ASCII_LAYERS = ("terrain", "buildings", "zones")
# Whole-map overview: coarse by construction (one char per ``OVERVIEW_SCALE``
# cells), so the artifact stays small enough to read.
OVERVIEW_SCALE = 8
# Fine-grained rectangle around the colony centre, in cells each way.
DETAIL_RADIUS = 20

SECTIONS = ("rooms", "defense", "freezer", "resources", "power", "tasks", "map")

# Section findings become planner evidence. The evidence key is what makes them
# dedupe and auto-resolve like every other gap: a finding that disappears from
# the next survey closes the task.
SPATIAL_GAPS = {
    "no_freezer": ("No cooler on map — no way to keep food from spoiling", "food"),
    "sealed_rooms": ("Rooms with no door at all — colonists cannot reach them", "infrastructure"),
    "unreachable_rooms": ("Rooms that never reach the outdoors", "infrastructure"),
    "no_defense": ("No walls on map — nothing slows a raid", "defense"),
    "no_stockpile": ("No stockpile zone — resources lie where they fall", "infrastructure"),
    "power_deficit": ("Power nets consuming more than they produce", "infrastructure"),
}


# ---------------------------------------------------------------------------
# payload helpers (tolerant by design)
# ---------------------------------------------------------------------------

def _as_list(payload, keys):
    """The first list found under ``keys`` in a mapping payload, else ``[]``."""
    if not isinstance(payload, dict):
        return []
    for key in keys:
        value = payload.get(key)
        if isinstance(value, list):
            return value
    return []


def _as_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _count(items):
    return len(items) if isinstance(items, list) else 0


def _sum(items, key):
    total = 0
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            try:
                total += float(item.get(key) or 0)
            except (TypeError, ValueError):
                continue
    return total


def _extract_ascii(payload):
    """The rendered grid out of a ``get_area(render="ascii")`` payload.

    SmartRim returns ``grid`` as a list of row strings (north-first) with a
    ``legend`` dict and an ``orientation`` note. Both spellings are accepted:
    a single joined string, or the list.
    """
    if not isinstance(payload, dict):
        return None
    grid = payload.get("grid")
    if isinstance(grid, list):
        rows = [str(row) for row in grid if isinstance(row, str)]
        if rows:
            return "\n".join(rows)
    for key in ("ascii", "map", "text", "output"):
        value = payload.get(key)
        if isinstance(value, str) and "\n" in value:
            return value
    return None


def cell_grid(payload):
    """Per-cell ``{(x, z): char}`` from a ``get_area(render="ascii")`` payload.

    The grids are drawn north-first, so row 0 is ``bounds["maxZ"]``; columns run
    west to east from ``bounds["minX"]``. A coarse (scaled) grid is refused on
    purpose: one character would stand for a block, and farm/room placement
    needs per-cell facts about fertility and occupancy.
    """
    if not isinstance(payload, dict):
        return None
    if payload.get("scale") not in (None, 1):
        return None
    rows = payload.get("grid")
    bounds = payload.get("bounds") or {}
    if not isinstance(rows, list) or not rows or not isinstance(bounds, dict):
        return None
    left, top = bounds.get("minX"), bounds.get("maxZ")
    if not isinstance(left, int) or not isinstance(top, int):
        return None
    cells = {}
    for r, row in enumerate(rows):
        if not isinstance(row, str):
            continue
        for c, char in enumerate(row):
            cells[(left + c, top - r)] = char
    return cells or None


def _extract_legend(payload):
    """The legend as text. SmartRim sends a dict of ``char: meaning``."""
    if not isinstance(payload, dict):
        return None
    legend = payload.get("legend")
    if isinstance(legend, dict):
        lines = [f"  {char}  {meaning}" for char, meaning in legend.items()]
        return "\n".join(lines) if lines else None
    if isinstance(legend, str) and legend.strip():
        return legend
    if isinstance(legend, list):
        text = "\n".join(str(line) for line in legend)
        return text or None
    return None


def _extract_orientation(payload):
    if isinstance(payload, dict):
        text = payload.get("orientation")
        if isinstance(text, str) and text.strip():
            return text.strip()
    return None


# ---------------------------------------------------------------------------
# readers (one per section; each never raises)
# ---------------------------------------------------------------------------

def _read(client, tool, arguments):
    try:
        return client.call_tool(tool, arguments or {})
    except Exception:  # a survey reads many tools; one failure loses one section
        return None


def _colony_center(client):
    """Where to centre the fine-grained grid: beds, then zones, then colonists."""
    from smartrim import recipes

    try:
        ctx = recipes._Context(client, "survey", None, True)
        return recipes._source_center(ctx)
    except Exception:
        return None


def _collect_ascii(client, center):
    """Terrain grids: one fine detail rectangle, one coarse whole-map overview."""
    layers = {}
    bounds = {}
    if center:
        cx, cz = int(center["x"]), int(center["z"])
        rect = [cx - DETAIL_RADIUS, cz - DETAIL_RADIUS,
                cx + DETAIL_RADIUS, cz + DETAIL_RADIUS]
        detail = _read(client, "get_area", {
            "render": "ascii", "layer": "terrain",
            "minX": rect[0], "minZ": rect[1], "maxX": rect[2], "maxZ": rect[3],
        })
        grid = _extract_ascii(detail)
        if grid:
            layers["terrain"] = _layer(detail, grid, scale=1)
            bounds["terrain"] = rect
    overview = _read(client, "get_area", {
        "render": "ascii", "layer": "terrain", "scale": OVERVIEW_SCALE,
    })
    grid = _extract_ascii(overview)
    if grid:
        layers["overview"] = _layer(overview, grid, scale=OVERVIEW_SCALE)
    return layers, bounds


def _layer(payload, grid, scale):
    """One ASCII layer as it is stored in the artifact."""
    layer = {"scale": _as_int(payload.get("scale"), scale) or scale,
             "ascii": grid,
             "legend": _extract_legend(payload)}
    if payload.get("bounds"):
        layer["bounds"] = payload["bounds"]
    orientation = _extract_orientation(payload)
    if orientation:
        layer["orientation"] = orientation
    return layer


def _rooms(client):
    payload = _read(client, "room_graph", {"stats": True})
    rooms = _as_list(payload, ("rooms", "nodes", "graph"))
    problems = _as_list(payload, ("problems", "issues", "warnings"))
    sealed = [r for r in rooms if isinstance(r, dict) and r.get("doorCount") == 0]
    unreachable = [
        r for r in rooms if isinstance(r, dict)
        and r.get("reachableFromOutside") is False
    ]
    return {
        "available": bool(rooms),
        "count": _count(rooms),
        "roles": _role_counts(rooms),
        "problems": [str(p) for p in problems],
        "sealed": len(sealed),
        "unreachable": len(unreachable),
        "cells": _sum(rooms, "cellCount") or _sum(rooms, "cells"),
    }


def _role_counts(rooms):
    counts = {}
    for room in rooms if isinstance(rooms, list) else []:
        if not isinstance(room, dict):
            continue
        role = str(room.get("role") or room.get("type") or "unknown")
        counts[role] = counts.get(role, 0) + 1
    return counts


def _things_summary(client, pattern=None):
    """Per-def building counts, or ``None`` when the read failed.

    The recipe source raises on a tool error; a survey must not propagate it,
    because one unreadable section should not cost the other five. ``None`` is
    the failure signal, because ``[]`` and a count of ``0`` are both legitimate
    answers.
    """
    from smartrim import recipes

    try:
        ctx = recipes._Context(client, "survey", None, True)
        groups = recipes._source_things_summary(ctx, category="building")
    except Exception:
        return None
    if pattern:
        groups = [g for g in groups if _matches(g, pattern)]
    return groups


def _matches(group, pattern):
    import re

    text = f"{group.get('def', '')} {group.get('label', '')}"
    return bool(re.search(pattern, text, re.I))


def _defense(counts=None):
    """Wall/door/turret counts. ``counts`` entries are ``None`` when unreadable."""
    counts = counts or {}
    return {
        # A count of 0 is a real answer; only a missing count means "unknown".
        "available": counts.get("walls") is not None,
        "walls": counts.get("walls") or 0,
        "doors": counts.get("doors") or 0,
        "turrets": counts.get("turrets") or 0,
        "sandbags": counts.get("sandbags") or 0,
        "note": "counts only; perimeter integrity is a blueprint-phase analysis",
    }


def _defense_counts(client):
    def total(pattern):
        groups = _things_summary(client, pattern)
        return None if groups is None else _total(groups)

    return {
        "walls": total(r"^wall$|wall|sandbag|barrier"),
        "doors": total(r"^door$|door"),
        "turrets": total(r"turret|mortar"),
        "sandbags": total(r"sandbag"),
    }


def _freezer(counts=None):
    counts = counts or {}
    coolers = counts.get("coolers")
    return {
        "available": coolers is not None,
        "coolers": coolers or 0,
        "vents": counts.get("vents") or 0,
        "has_freezer": bool(coolers),
        "note": "cooler count; room temperature comes from room_graph",
    }


def _freezer_counts(client):
    def total(pattern):
        groups = _things_summary(client, pattern)
        return None if groups is None else _total(groups)

    return {"coolers": total(r"cooler|air condition"), "vents": total(r"vent")}


def _resources(client):
    readout = _read(client, "get_resource_readout", {})
    zones = _read(client, "list_zones", {})
    stockpiles = [z for z in _as_list(zones, ("zones",))
                  if isinstance(z, dict) and z.get("kind") == "stockpile"]
    fill = [z.get("fullPercent") for z in stockpiles
            if isinstance(z.get("fullPercent"), (int, float))]
    return {
        # Truth-test the *data*, not the payload: an empty readout is still a
        # successful read, and `{"zones": []}` is a truthy dict with no zones.
        "available": bool(_resource_counts(readout)
                          or _as_list(zones, ("zones",))),
        "resources": _resource_counts(readout),
        "stockpile_zones": len(stockpiles),
        "mean_full_percent": round(sum(fill) / len(fill), 1) if fill else None,
    }


def _resource_counts(readout):
    """Flatten ``get_resource_readout``'s categories → ``{label: count}``."""
    if not isinstance(readout, dict):
        return {}
    items = []
    for category in readout.get("categories") or []:
        if isinstance(category, dict):
            items.extend(category.get("items") or [])
    items.extend(readout.get("resources") or [])
    items.extend(readout.get("items") or [])
    counts = {}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        label = item.get("label") or item.get("defName") or item.get("def")
        if label:
            counts[str(label)] = _as_int(item.get("count"), 0)
    return counts


def _power(client):
    payload = _read(client, "list_power_grids", {})
    nets = _as_list(payload, ("nets", "grids", "powerGrids"))
    problems = _as_list(payload, ("problems", "issues"))
    return {
        # A map with no powered buildings legitimately has zero nets: that is a
        # finding, not a failure, so availability is about the *answer*.
        "available": bool(isinstance(payload, dict) and payload.get("loaded")),
        "nets": len(nets),
        "gain_watts": round(_sum(nets, "gainWatts")),
        "stored": round(_sum(nets, "storedEnergy")),
        "deficit": round(_sum(nets, "gainWatts")) < 0,
        "problems": [str(p) for p in problems],
        "unconnected": _count(_as_list(payload, ("unconnected",))),
    }


def _map(client):
    payload = _read(client, "get_map", {})
    info = payload if isinstance(payload, dict) else {}
    size = info.get("size") or info.get("mapSize") or []
    return {
        "available": True,
        "size": [size[0], size[1]] if isinstance(size, list) and len(size) >= 2 else None,
        "biome": info.get("biome"),
        "wealth": info.get("wealth"),
    }


def _tasks(run_id=None):
    from smartrim import tasks as _tasks

    try:
        board = _tasks.load_board(run_id)
    except (OSError, ValueError, TypeError):
        return {"available": False, "open": 0, "by_category": {}}
    by_category = {}
    for task in _tasks.open_tasks(board):
        by_category[task.category] = by_category.get(task.category, 0) + 1
    return {"available": True, "open": len(_tasks.open_tasks(board)),
            "by_category": by_category}


def _total(groups):
    return round(_sum(groups, "count"))


# ---------------------------------------------------------------------------
# the survey itself
# ---------------------------------------------------------------------------

def build_survey(client=None, run_id=None, day=None, layers=True,
                 with_tasks=True) -> dict:
    """Collect one survey. Returns the artifact payload; never raises.

    ``client`` may be omitted, in which case a default one is built — surveys
    are also runnable as ``python -m smartrim.survey`` for a quick look.
    """
    from smartrim.game_client import SmartRimClient

    if client is None:
        client = SmartRimClient(config.MOD_URL, delay=config.MOD_DELAY)
    run_id = run_id or config.resolve_run_id()

    status = _read(client, "get_status", {})
    payload = {
        "available": True,
        "run_id": run_id,
        "loaded": bool(isinstance(status, dict) and status.get("loaded", True)),
        "day": day if day is not None else (
            status.get("daysPassed") if isinstance(status, dict) else None),
        "timestamp": _now(),
        "map": _map(client),
        "sections": {},
        "ascii_layers": {},
        "ascii_bounds": {},
    }
    center = _colony_center(client)
    if center:
        payload["map"]["center"] = center
    if layers:
        grids, bounds = _collect_ascii(client, center)
        payload["ascii_layers"] = grids
        payload["ascii_bounds"] = bounds
    payload["sections"] = {
        "rooms": _rooms(client),
        "defense": _defense(_defense_counts(client)),
        "freezer": _freezer(_freezer_counts(client)),
        "resources": _resources(client),
        "power": _power(client),
    }
    if with_tasks:
        payload["sections"]["tasks"] = _tasks(run_id)
    # "Available" means the survey actually learned something. A tool's own
    # ``loaded`` flag has proved unreliable (a colony can be queryable while
    # get_status reports otherwise), so the sections decide, not the flag.
    sections = payload["sections"]
    learned = any(
        (sections.get(name) or {}).get("available")
        for name in ("rooms", "defense", "freezer", "resources", "power")
    ) or bool(payload["ascii_layers"])
    if not learned:
        payload["available"] = False
        payload["reason"] = "no section returned data (no colony loaded?)"
        return payload
    payload["gaps"] = spatial_gaps(payload)
    return payload


def _now(now=None) -> str:
    return (now or datetime.now()).isoformat()


# ---------------------------------------------------------------------------
# persistence
# ---------------------------------------------------------------------------

def survey_dir(run_id=None, create=False):
    return config.run_subdir("surveys", run_id, create=create)


def survey_paths(run_id=None, day=None, create=False):
    """(json path, ascii path). Either may be None when no run is known."""
    directory = survey_dir(run_id, create=create)
    if not directory:
        return None, None
    stem = "day-" + _day_stem(run_id, day)
    return (os.path.join(directory, stem + ".json"),
            os.path.join(directory, stem + ".txt"))


def _day_stem(run_id, day=None):
    if day is not None:
        return _slug(day)
    # A survey without a day label still needs a unique, sortable stem.
    return datetime.now().strftime("%Y%m%d-%H%M%S")

def _slug(value) -> str:
    text = str(value).strip().lower()
    keep = [c if c.isalnum() else "-" for c in text]
    slug = "".join(keep).strip("-")
    return slug or "unknown"


def save_survey(survey, run_id=None, day=None) -> str | None:
    """Write the artifact + its ASCII companion. Returns the JSON path."""
    if not isinstance(survey, dict):
        return None
    # The file name keys off the in-game day when the survey knows it, so one
    # survey per day is one file; the timestamp is the fallback for ad-hoc runs.
    if day is None:
        day = survey.get("day")
    json_path, ascii_path = survey_paths(run_id, day, create=True)
    if not json_path:
        return None
    payload = dict(survey)
    ascii_text = ascii_text_from(survey)
    if ascii_text and ascii_path:
        with open(ascii_path, "w", encoding="utf-8") as f:
            f.write(ascii_text)
        payload["ascii_path"] = ascii_path
    tmp = json_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1, default=str)
    os.replace(tmp, json_path)
    return json_path


def ascii_text_from(survey) -> str:
    """The ``.txt`` companion: a header, then each layer's grid and legend."""
    lines = [
        f"# SmartRim survey — run {survey.get('run_id')}",
        f"# day {survey.get('day')} · {survey.get('timestamp')}",
        "",
    ]
    layers = survey.get("ascii_layers") or {}
    for name in ("overview", "terrain"):
        layer = layers.get(name)
        if not isinstance(layer, dict) or not layer.get("ascii"):
            continue
        bounds = (survey.get("ascii_bounds") or {}).get(name)
        lines.append(f"## {name}"
                     + (f" (bounds {bounds})" if bounds else "")
                     + f" — 1 char ≈ {layer.get('scale', 1)} cell(s)")
        lines.append(layer["ascii"].rstrip("\n"))
        if layer.get("legend"):
            lines.append("")
            lines.append("legend:")
            lines.append(str(layer["legend"]).rstrip("\n"))
        lines.append("")
    sections = survey.get("sections") or {}
    if sections:
        lines.append("## sections")
        for name, section in sections.items():
            lines.append(f"{name}: {json.dumps(section, default=str, sort_keys=True)}")
        lines.append("")
    gaps = survey.get("gaps") or []
    if gaps:
        lines.append("## findings")
        for gap in gaps:
            lines.append(f"- {gap.get('title')} (evidence {gap.get('evidence')})")
        lines.append("")
    return "\n".join(lines)


def load_surveys(run_id=None, limit=20) -> list[dict]:
    """Every survey in the run, newest last."""
    directory = survey_dir(run_id)
    if not directory or not os.path.isdir(directory):
        return []
    out = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as f:
                out.append(json.load(f))
        except (OSError, json.JSONDecodeError):
            continue
    return out[-limit:]


def latest_survey(run_id=None) -> dict | None:
    surveys = load_surveys(run_id, limit=1)
    return surveys[-1] if surveys else None


def survey_age_hours(survey, now=None) -> float | None:
    """How stale a survey is in wall-clock hours, or None when unreadable."""
    if not isinstance(survey, dict) or not survey.get("timestamp"):
        return None
    try:
        stamp = datetime.fromisoformat(str(survey["timestamp"]))
    except (TypeError, ValueError):
        return None
    return ((now or datetime.now()) - stamp).total_seconds() / 3600.0


def survey_is_fresh(survey, max_age_hours=None, day=None, now=None) -> bool:
    """Is this survey fresh enough for a recipe to rely on it?

    Prefers the in-game day when both are known (a run that sat paused for a
    real day has not aged its map); falls back to wall-clock age.
    """
    if not isinstance(survey, dict) or not survey.get("available"):
        return False
    if day is not None and survey.get("day") is not None:
        try:
            return int(survey["day"]) >= int(day)
        except (TypeError, ValueError):
            pass
    max_age = float(max_age_hours if max_age_hours is not None
                    else float(os.getenv("SURVEY_FRESH_HOURS", "12")))
    age = survey_age_hours(survey, now=now)
    return age is not None and age <= max_age


# ---------------------------------------------------------------------------
# Phase B: findings as planner evidence
# ---------------------------------------------------------------------------

def spatial_gaps(survey) -> list[dict]:
    """Task-shaped findings from a survey, with stable evidence keys.

    Same shape as ``tasks.collect_gaps`` entries so they merge, dedupe and
    auto-resolve through the board's existing rules: a finding absent from the
    next survey closes the task.
    """
    if not isinstance(survey, dict) or not survey.get("available"):
        return []
    sections = survey.get("sections") or {}
    findings = []

    def add(key, tier="normal"):
        title, category = SPATIAL_GAPS[key]
        findings.append({
            "title": title,
            "category": category,
            "tier": tier,
            "evidence": f"survey:{key}",
            "action": "survey-map",
            "rationale": f"From the {survey.get('day')} survey.",
            "kind": "gap",
        })

    if (sections.get("freezer") or {}).get("has_freezer") is False:
        add("no_freezer", "high")
    rooms = sections.get("rooms") or {}
    if rooms.get("sealed"):
        add("sealed_rooms")
    if rooms.get("unreachable"):
        add("unreachable_rooms")
    if (sections.get("defense") or {}).get("walls", 1) == 0:
        add("no_defense", "high")
    if (sections.get("resources") or {}).get("stockpile_zones") == 0:
        add("no_stockpile", "high")
    if (sections.get("power") or {}).get("deficit"):
        add("power_deficit", "high")
    return findings


def survey_summary(survey) -> str:
    """One line for logs, ``say`` and the dashboard."""
    if not isinstance(survey, dict):
        return "Survey: none."
    if not survey.get("available"):
        return f"Survey: unavailable ({survey.get('reason') or 'no data'})."
    sections = survey.get("sections") or {}
    parts = []
    rooms = sections.get("rooms") or {}
    if rooms.get("count"):
        parts.append(f"{rooms['count']} rooms")
    defense = sections.get("defense") or {}
    if defense.get("available"):
        parts.append(f"{defense.get('walls', 0)} walls")
    power = sections.get("power") or {}
    if power.get("available"):
        parts.append(f"{power.get('nets', 0)} power net(s)")
    layers = ", ".join(sorted(survey.get("ascii_layers") or {})) or "no ascii"
    body = ", ".join(parts) if parts else "no sections"
    return (f"Survey (day {survey.get('day')}): {body}; ascii layers: {layers}; "
            f"{len(survey.get('gaps') or [])} finding(s)")


__all__ = [
    "ASCII_LAYERS",
    "SECTIONS",
    "SPATIAL_GAPS",
    "ascii_text_from",
    "build_survey",
    "latest_survey",
    "load_surveys",
    "save_survey",
    "spatial_gaps",
    "survey_age_hours",
    "survey_dir",
    "survey_is_fresh",
    "survey_paths",
    "survey_summary",
]
