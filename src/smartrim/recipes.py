"""Declarative recipes: small step lists interpreted over the game's tool catalog.

A recipe is data. It names the tools it calls, the arguments it passes, and a
short expression vocabulary for guards and verification::

    id: ensure-stockpile
    policy: allow
    guards:
      - count(zones(kind=stockpile)) == 0
    steps:
      - set: c = center()
      - call: designate
        args:
          designator: Designator_ZoneAddStockpile_Resources
          minX: "${c.x - 8}"

Expressions are a fixed grammar (literals, names, arithmetic, comparisons,
``and``/``or``/``not``, calls to the source/builtin tables, dict-field access)
--- never Python. Sources are the read-only data providers (``things``, ``bills``,
``zones``, ``colonists``, ``center``, ``free_cells``, ...). A source whose logic
is genuinely complex (colony centre, free construction cells) is a registered
callable: the escape hatch the plan allows.

Writes only happen through a ``call:`` step, and they obey the recipe's
``policy``: ``dry-run`` (the default for a new recipe) records the intent and
touches nothing; ``allow`` executes. Reads always run, because the plan step is
what makes the verb meaningful.
"""

import os
import re
import uuid

from smartrim import config
from smartrim import registry as capability_registry
from smartrim.game_client import SmartRimClient, SmartRimError
from smartrim.logging_config import get_logger
from smartrim.survey import cell_grid

logger = get_logger(__name__)

RECIPE_POLICY_ALLOW = "allow"
RECIPE_POLICY_DRY = "dry-run"

_client = None


class RecipeError(Exception):
    """A recipe is malformed or a step failed."""


class _ExprError(RecipeError):
    """An expression could not be parsed or evaluated."""


# ---------------------------------------------------------------------------
# expression grammar
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<number>\d+(?:\.\d+)?)
    | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
    | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
    | (?P<op>==|!=|<=|>=|~|<|>|\+|-|\*|/|%|\(|\)|\[|\]|,|\.|=)
    """,
    re.VERBOSE,
)


def _tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match:
            raise _ExprError(f"unexpected character at {pos}: {text[pos:pos + 12]!r}")
        pos = match.end()
        kind = match.lastgroup
        if kind != "ws":
            tokens.append((kind, match.group()))
    return tokens


class _Parser:
    """Recursive-descent parser for the recipe expression subset."""

    def __init__(self, text):
        self.text = text
        self.tokens = _tokenize(text)
        self.pos = 0

    def parse(self):
        node = self._or()
        if self.pos != len(self.tokens):
            raise _ExprError(f"unexpected token {self.tokens[self.pos][1]!r} in {self.text!r}")
        return node

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else (None, None)

    def _take(self, value=None):
        kind, token = self._peek()
        if kind is None or (value is not None and token != value):
            raise _ExprError(f"expected {value or 'token'} in {self.text!r}")
        self.pos += 1
        return kind, token

    def _accept(self, value):
        if self._peek()[1] == value:
            self.pos += 1
            return True
        return False

    def _or(self):
        node = self._and()
        while self._accept("or"):
            node = ("or", node, self._and())
        return node

    def _and(self):
        node = self._not()
        while self._accept("and"):
            node = ("and", node, self._not())
        return node

    def _not(self):
        if self._accept("not"):
            return ("not", self._not())
        return self._compare()

    def _compare(self):
        node = self._sum()
        kind, token = self._peek()
        if kind == "op" and token in ("==", "!=", "<", "<=", ">", ">=", "~"):
            self.pos += 1
            node = ("cmp", token, node, self._sum())
        return node

    def _sum(self):
        node = self._product()
        while self._peek()[1] in ("+", "-"):
            op = self._take()[1]
            node = ("bin", op, node, self._product())
        return node

    def _product(self):
        node = self._unary()
        while self._peek()[1] in ("*", "/", "%"):
            op = self._take()[1]
            node = ("bin", op, node, self._unary())
        return node

    def _unary(self):
        if self._accept("-"):
            return ("un", "-", self._unary())
        return self._postfix()

    def _postfix(self):
        node = self._primary()
        while True:
            if self._accept("."):
                node = ("attr", node, self._take()[1])
            elif self._accept("["):
                index = self._or()
                self._take("]")
                node = ("index", node, index)
            else:
                return node

    def _primary(self):
        kind, token = self._peek()
        if kind == "number":
            self.pos += 1
            return ("lit", float(token) if "." in token else int(token))
        if kind == "string":
            self.pos += 1
            return ("lit", _unquote(token))
        if kind == "name":
            self.pos += 1
            if token == "true":
                return ("lit", True)
            if token == "false":
                return ("lit", False)
            if token in ("null",):
                return ("lit", None)
            if self._accept("("):
                posargs, kwargs = [], []
                if not self._accept(")"):
                    while True:
                        posargs, kwargs = self._arg(posargs, kwargs)
                        if self._accept(")"):
                            break
                        self._take(",")
                return ("call", token, posargs, kwargs)
            return ("name", token)
        if self._accept("("):
            node = self._or()
            self._take(")")
            return node
        if self._accept("["):
            items = []
            if not self._accept("]"):
                while True:
                    items.append(self._or())
                    if self._accept("]"):
                        break
                    self._take(",")
            return ("list", items)
        raise _ExprError(f"unexpected token {token!r} in {self.text!r}")

    def _arg(self, posargs, kwargs):
        kind, token = self._peek()
        if kind == "name" and self.pos + 1 < len(self.tokens):
            nxt = self.tokens[self.pos + 1][1]
            if nxt in ("=", "~"):
                self.pos += 2
                kwargs.append((token, nxt == "~", self._or()))
                return posargs, kwargs
        posargs.append(self._or())
        return posargs, kwargs


def _unquote(token):
    """Strip the quotes only: recipe strings are raw, so regexes survive.

    ``'(?i)\\bbed'`` must reach ``re`` with its backslash intact, which rules out
    Python's escape processing; only an escaped delimiter is unescaped.
    """
    quote = token[0]
    return token[1:-1].replace("\\" + quote, quote)


_PARSE_CACHE = {}


def _parse(text):
    node = _PARSE_CACHE.get(text)
    if node is None:
        node = _Parser(str(text)).parse()
        _PARSE_CACHE[text] = node
    return node


# ---------------------------------------------------------------------------
# sources: the read-only data providers (registered callables = escape hatch)
# ---------------------------------------------------------------------------

def _as_list(result, keys):
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if isinstance(result, dict):
        if "error" in result:
            raise _ExprError(f"tool error: {result['error']}")
        for key in keys:
            if isinstance(result.get(key), list):
                return [item for item in result[key] if isinstance(item, dict)]
    return []


def _filter(items, **where):
    out = []
    for item in items:
        matched = True
        for key, expected in where.items():
            if key.endswith("_matches"):
                field = key[:-8]
                if not re.search(str(expected), str(item.get(field) or "")):
                    matched = False
                    break
            elif key.endswith("_contains"):
                field = key[:-9]
                if str(expected).lower() not in str(item.get(field) or "").lower():
                    matched = False
                    break
            elif item.get(key) != expected:
                matched = False
                break
        if matched:
            out.append(item)
    return out


def _legal_category(category) -> str:
    """Reject a category the server would silently ignore.

    An out-of-enum ``category`` is dropped by the server, which turns "count
    the walls" into "count the whole map" --- the exact failure that kept
    has_no_beds / has_no_walls permanently False. Fail loudly instead.
    """
    if category is None:
        return None
    text = str(category)
    if text not in THING_CATEGORIES:
        raise _ExprError(
            f"list_things has no category {text!r}; use one of "
            f"{sorted(THING_CATEGORIES)} and filter on label/def")
    return text


def _source_things(ctx, category=None, limit=None, **where):
    args = {}
    if category is not None:
        args["category"] = _legal_category(category)
    def_name = where.pop("def", None)
    if def_name is not None:
        args["defName"] = str(def_name)
        where["def"] = def_name
    args["limit"] = int(limit) if limit is not None else 200
    items = _as_list(ctx.read("list_things", args), ("things", "items", "buildings"))
    return _filter(items, **where)


def _source_things_summary(ctx, **where):
    """Per-def counts (``{def, label, count}``) instead of individual things.

    ``list_things(summary=true)`` is one small record per def, so a recipe can
    ask "does the colony have a stove?" without paging through thousands of
    individual buildings.
    """
    args = {"summary": True}
    for key in ("category", "faction"):
        value = where.pop(key, None)
        if value is not None:
            args[key] = str(value) if key == "faction" else _legal_category(value)
    if "mapIndex" in where:
        args["mapIndex"] = int(where.pop("mapIndex"))
    groups = _as_list(ctx.read("list_things", args), ("groups",))
    return _filter(groups, **where)


def _source_bills(ctx, **where):
    thing_id = where.pop("id", None)
    if thing_id is None:
        raise _ExprError("bills() needs an id")
    result = ctx.read("list_bills", {"id": str(thing_id)})
    bills = _as_list(result, ("bills",))
    for bill in bills:
        # Bills carry their recipe label in either field depending on the server
        # build; expose one name so recipes can match consistently.
        if not bill.get("recipe"):
            bill["recipe"] = bill.get("label")
    return _filter(bills, **where)


def _source_zones(ctx, **where):
    return _filter(_as_list(ctx.read("list_zones", {}), ("zones",)), **where)


def _source_colonists(ctx, **where):
    result = ctx.read("list_colonists", {})
    return _filter(_as_list(result, ("colonists",)), **where)


def _mean_cell(items):
    """Average of the integer x/z on a list of records, or None."""
    cells = [
        (item["x"], item["z"]) for item in items
        if isinstance(item.get("x"), int) and isinstance(item.get("z"), int)
    ]
    if not cells:
        return None
    return {
        "x": sum(x for x, _ in cells) // len(cells),
        "z": sum(z for _, z in cells) // len(cells),
    }


def _map_center(ctx):
    """The map's centre cell, or None when the size cannot be read.

    ``get_map`` answers with ``size`` as ``[width, height]`` (or ``sizeX`` /
    ``sizeZ`` on some builds), so the centre is derivable with no pawn, zone or
    bed at all - which is what makes placement possible on a day-0 colony where
    nothing has been built yet.
    """
    try:
        payload = ctx.read("get_map", {})
    except _ExprError:
        return None
    if not isinstance(payload, dict):
        return None
    size = payload.get("size")
    if isinstance(size, (list, tuple)) and len(size) == 2:
        width, height = size
    else:
        width = payload.get("sizeX")
        height = payload.get("sizeZ")
    try:
        return {"x": int(width) // 2, "z": int(height) // 2}
    except (TypeError, ValueError):
        return None


def _source_center(ctx):
    """Where the colony is: colonist cells, pawn cells, zones, beds, map centre.

    Every fallback exists because the one before it fails on a real colony:
    SmartRim's ``list_colonists`` carries no coordinates, a fresh colony has no
    zones and no beds, and ``get_pawn`` is per-pawn so it costs a call each. The
    map centre is the last resort - a placeholder rather than a *good* site, but
    strictly better than ``None``, which made every placement recipe fail on day
    0 ("cannot locate the colony centre" during the 2026-11-08 autonomy run).
    """
    center = _mean_cell(_as_list(ctx.read("list_colonists", {}), ("colonists",)))
    if center:
        return center
    # Pawns are things, so their cells come back from the one tool that always
    # carries them - a single call for every colonist, and it still works when
    # get_pawn cannot answer (a pawn off every map, a caravan in transit).
    # Player faction only: a raider's position is not the colony.
    center = _mean_cell(_as_list(ctx.read("list_things", {
        "category": "pawn", "faction": "player", "limit": 20}),
        ("things", "items")))
    if center:
        return center
    # SmartRim's list_colonists does not always carry coordinates (the server
    # build decides); get_pawn does carry x/z per pawn, so ask each colonist
    # directly before falling back to structure. Without this, a fresh colony
    # with no zones/beds yet has no anchor at all and every placement recipe
    # (beds, stockpiles, growing zones) fails "cannot locate the colony centre".
    colonist_rows = _as_list(ctx.read("list_colonists", {}), ("colonists",))
    if colonist_rows:
        positioned = []
        for row in colonist_rows:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            try:
                pawn = ctx.read("get_pawn", {"id": str(row["id"])})
            except (_ExprError, OSError, ValueError, TypeError, KeyError):
                continue
            if isinstance(pawn, dict):
                positioned.append(pawn)
            else:
                positioned.extend(_as_list(pawn, ("pawns",)))
        center = _mean_cell(positioned)
        if center:
            return center
    center = _mean_cell(_as_list(ctx.read("list_zones", {}), ("zones",)))
    if center:
        return center
    center = _mean_cell(_as_list(
        ctx.read("list_things", {"defName": "Bed", "limit": 50}),
        ("things", "items", "buildings"),
    ))
    if center:
        return center
    return _map_center(ctx)


def _bed_pairs(ctx):
    """``[(pawn_id, bed_id)]``: every bed with no owner, paired with a free colonist.

    ``assign_building``'s own candidate list is the mapping the sidecar used to
    claim it could not read ("bed building ids are not on the alert"): a bed with
    a free slot, and a colonist with no current assignment. Reading it is what
    turns "assign beds" from advice into an order the game accepts.
    """
    pairs = []
    bed_rows = _as_list(
        ctx.read("list_things", {"category": "building", "defName": "Bed",
                                 "confirm": True, "limit": 200}),
        ("things", "buildings"),
    )
    taken = {row.get("id") for row in _as_list(
        ctx.read("list_colonists", {}), ("colonists",))
        if isinstance(row, dict) and (row.get("bed_id") or row.get("bed"))}
    for bed in bed_rows:
        if not isinstance(bed, dict) or bed.get("id") is None:
            continue
        info = ctx.read("assign_building", {"id": str(bed["id"]), "action": "list"})
        if not isinstance(info, dict) or info.get("assigned"):
            continue
        for candidate in info.get("candidates") or []:
            if not isinstance(candidate, dict) or candidate.get("hasOtherAssignment"):
                continue
            pawn_id = candidate.get("id")
            if pawn_id in taken:
                continue
            taken.add(pawn_id)
            pairs.append({"pawn": str(pawn_id), "bed": str(bed["id"])})
            break
    return pairs


def _source_bed_pairs(ctx):
    return _bed_pairs(ctx)


def _source_free_beds(ctx):
    """Beds on the map with no owner - the ones a colonist can still claim."""
    return [pair["bed"] for pair in _bed_pairs(ctx)]


def _source_unassigned_colonists(ctx):
    colonists = _as_list(ctx.read("list_colonists", {}), ("colonists",))
    return [
        c for c in colonists
        if not c.get("downed") and not c.get("bed_id") and not c.get("bed")
    ]


def _zone_mask(ctx, center, margin):
    """Cells already claimed by a zone (or a wall/door), or ``set()``.

    A room recipe that ignores zones walls its ring around - and sometimes
    *through* - whatever is already designated: the day-1 stockpile room ate 36
    of the 63 rice cells the same reflex had just planted. ``list_zones`` only
    carries each zone's anchor and cell count, so the per-cell answer comes from
    the ``zones`` ASCII layer (one read, '.' means free).
    """
    try:
        payload = ctx.read("get_area", {
            "minX": center["x"] - margin, "minZ": center["z"] - margin,
            "maxX": center["x"] + margin, "maxZ": center["z"] + margin,
            "render": "ascii", "layer": "zones", "scale": 1,
        })
    except _ExprError:
        return set()
    cells = cell_grid(payload) or {}
    return {cell for cell, char in cells.items() if char != "."}


def _source_free_rect(ctx, width=9, height=7, radius=18, min_distance=6):
    """A clear WxH footprint for a walled room, as its south-west corner.

    Storage has to be *indoors* (items left outside deteriorate), so the recipe
    needs ground where a full wall ring + door can be placed without a hole.
    Occupancy is read for buildings, plants, loose items and existing zones: a
    wall blueprint on any of those is a phantom room - the game rejects the
    cell, the outline keeps a gap, and the room never seals. Candidates are
    scanned outward from the colony centre, never closer than ``min_distance``
    (so the colonists' own area is not walled in), and the first fully clear
    block wins.
    """
    center = _source_center(ctx)
    if not center:
        return None
    width, height = int(width), int(height)
    radius, min_distance = int(radius), int(min_distance)
    margin = radius + 2
    occupied = _zone_mask(ctx, center, margin)
    occupied |= _occupied_cells(ctx, center, margin)
    # The game rejects a blueprint on fogged ground ("Cannot place in
    # undiscovered areas"), which is exactly what a room scan over an unexplored
    # tile does: the outline then keeps a gap and the room never seals.
    seen = _discovered_cells(ctx, center, margin)
    if seen is not None:
        occupied |= {cell for cell in seen_window(center, margin) if cell not in seen}
    # Nearest-first: examine offsets by Chebyshev distance, then a stable scan
    # order so the same map always yields the same spot (recipes must be
    # deterministic for the dry-run tests).
    offsets = []
    for d in range(min_distance, radius + 1):
        for dx in range(-d, d + 1):
            for dz in range(-d, d + 1):
                if max(abs(dx), abs(dz)) == d:
                    offsets.append((dx, dz))
    for dx, dz in offsets:
        sx, sz = center["x"] + dx, center["z"] + dz
        cells = [(sx + ix, sz + iz)
                 for ix in range(width) for iz in range(height)]
        if all(cell not in occupied for cell in cells):
            return {"x": sx, "z": sz, "width": width, "height": height}
    return None


def _source_architect(ctx, category=None):
    """Architect buildables as ``[{def, label, type}]`` for the given category.

    Reading the game's own Architect list is how a recipe knows whether a
    research unlock exists yet: a locked designator is not listed, so the
    freezer recipe can gate on the Cooler actually being buildable.
    """
    args = {"category": str(category)} if category else {}
    rows = _as_list(ctx.read("list_architect", args), ("designators",))
    out = []
    for row in rows:
        def_name = row.get("buildDef") or row.get("defName") or ""
        item = dict(row)
        item["def"] = str(def_name)
        item["label"] = str(row.get("label") or def_name)
        out.append(item)
    return out


def _source_grids(ctx):
    """Power nets on the map (the freezer's cooler needs one)."""
    result = ctx.read("list_power_grids", {})
    return _as_list(result, ("nets", "grids", "powerGrids"))


def _source_newest_zone(ctx, kind=None):
    """The most recently created zone of ``kind`` (highest id), or None.

    A recipe that just designated a zone needs its id to set the storage filter
    and priority, and the designate result is not bindable. Zones are issued
    increasing ids, so the newest stockpile *is* the one just created.
    """
    zones = _source_zones(ctx, **({"kind": kind} if kind else {}))
    zones = [z for z in zones if isinstance(z.get("id"), int)]
    if not zones:
        return None
    return max(zones, key=lambda z: z["id"])


def seen_window(center, margin):
    """Every cell in a square window around ``center`` - the fog-check universe."""
    cx, cz = center["x"], center["z"]
    return {(cx + dx, cz + dz)
            for dx in range(-margin, margin + 1)
            for dz in range(-margin, margin + 1)}


def _discovered_cells(ctx, center, margin):
    """Cells the colony can actually see, or ``None`` when unreadable.

    The game refuses a designator on undiscovered ground ("Cannot place in
    undiscovered areas"), so a placement source that skips this hands the recipe
    a cell in fog and the build fails. ``get_area``'s ASCII ``terrain`` layer
    marks fog ``?``.
    """
    try:
        payload = ctx.read("get_area", {
            "minX": center["x"] - margin, "minZ": center["z"] - margin,
            "maxX": center["x"] + margin, "maxZ": center["z"] + margin,
            "render": "ascii", "layer": "terrain", "scale": 1,
        })
    except _ExprError:
        return None
    cells = cell_grid(payload) or {}
    return {cell for cell, glyph in cells.items() if glyph != "?"} or None


# What counts as "this cell is taken". ``construction`` is the union of the
# blueprint (planned) and frame (under construction) categories the server offers
# - a blueprint is a cell the game will not build on again, so a second room
# planned over it lands "Space already occupied".
_OCCUPANCY_CATEGORIES = ("building", "construction", "plant", "item")


def _occupied_cells(ctx, center, margin):
    """Cells that already hold something, as a ``set`` of ``(x, z)``."""
    occupied = set()
    for category in _OCCUPANCY_CATEGORIES:
        try:
            rows = _as_list(ctx.read("list_things", {
                "category": category,
                "nearX": center["x"], "nearZ": center["z"],
                "radius": margin, "limit": 500, "confirm": True,
            }), ("things", "items", "plants", "buildings"))
        except _ExprError:
            continue
        for row in rows:
            x, z = row.get("x"), row.get("z")
            if isinstance(x, int) and isinstance(z, int):
                occupied.add((x, z))
    return occupied


def _source_bedroom_sites(ctx, count=1, width=5, height=5, radius=18,
                          min_distance=4):
    """One small walled room per colonist: ``[{x, z, width, height}]``.

    A colonist who sleeps outside takes a mood penalty, and a bed standing in the
    open is what "need colonist beds" used to produce. Each site is clear ground
    for a wall ring plus a bed inside, rooms never overlap each other or an
    existing zone/building/fog, and ``min_distance`` keeps them off the colonists'
    own working area. Blocks are scanned nearest-first so the bedrooms sit next to
    the rest of the colony, like the stockpile and freezer rooms do.
    """
    center = _source_center(ctx)
    if not center:
        return []
    count, width, height = int(count), int(width), int(height)
    radius, min_distance = int(radius), int(min_distance)
    if count <= 0:
        return []
    # The room is a wall ring + interior, so the footprint is 2 cells wider.
    pad = 2
    step_w, step_h = width + pad, height + pad
    margin = radius + step_w + 2
    occupied = _zone_mask(ctx, center, margin)
    occupied |= _occupied_cells(ctx, center, margin)
    seen = _discovered_cells(ctx, center, margin)
    if seen is not None:
        occupied |= {cell for cell in seen_window(center, margin)
                     if cell not in seen}
    sites = []
    for dz in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if max(abs(dx), abs(dz)) < min_distance:
                continue
            x0, z0 = center["x"] + dx, center["z"] + dz
            cells = [(x0 + ix, z0 + iz)
                     for ix in range(step_w) for iz in range(step_h)]
            if any(cell in occupied for cell in cells):
                continue
            sites.append({"x": x0, "z": z0, "width": width, "height": height})
            # Reserve the footprint (plus one cell of breathing room) so the next
            # room is a different room, not a wall shared with this one.
            for ix in range(step_w + 1):
                for iz in range(step_h + 1):
                    occupied.add((x0 + ix, z0 + iz))
            if len(sites) >= count:
                return sites
    return sites


def _source_free_cells(ctx, radius=6):
    """Cells around the colony centre with no building on them.

    Nearest-first ``list_things`` anchored on the centre keeps this cheap: only
    things inside the scan square are returned, so the occupancy set is complete
    for the cells we are about to offer. Fogged cells are dropped, because the
    game rejects a blueprint there.
    """
    center = _source_center(ctx)
    if not center:
        return []
    radius = int(radius)
    occupied = _occupied_cells(ctx, center, radius + 2)
    seen = _discovered_cells(ctx, center, radius + 2)
    cells = []
    for dz in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            cell = (center["x"] + dx, center["z"] + dz)
            if cell in occupied or (seen is not None and cell not in seen):
                continue
            cells.append({"x": cell[0], "z": cell[1]})
    return cells


def _source_survey(ctx, save=None, layers=True):
    """Collect a colony survey, and persist it unless the run is a dry run.

    The artifact is written to ``runtime/<run>/surveys/`` --- never to the game.
    A dry-run survey still collects (reads always happen, which is what makes a
    survey dry-run informative) but does not persist, so ``policy: allow`` is
    what actually produces the artifact.
    """
    from smartrim import survey as _survey

    payload = _survey.build_survey(ctx.client, run_id=ctx.run_id, layers=layers,
                                   with_tasks=False)
    if not payload.get("available"):
        return None
    if save is None:
        save = not ctx.dry_run
    path = _survey.save_survey(payload, ctx.run_id) if save else None
    return dict(payload, saved_to=path)


def _source_unmanaged_items(ctx, limit=None, **where):
    """Ground items not in storage (``list_unmanaged_items``) - the drop-pod
    cargo the colony needs unfobidden.

    ``list_things`` samples the whole map in arbitrary order, so a
    ``forbidden=true`` filter over it can miss the very stacks that matter;
    the dedicated ground-items tool returns exactly the unmanaged ones.
    """
    args = {"limit": int(limit) if limit is not None else 500, "confirm": True}
    items = _as_list(ctx.read("list_unmanaged_items", args), ("items",))
    return _filter(items, **where)


SOURCES = {
    "things": _source_things,
    "things_summary": _source_things_summary,
    "bills": _source_bills,
    "zones": _source_zones,
    "colonists": _source_colonists,
    "center": _source_center,
    "unassigned_colonists": _source_unassigned_colonists,
    "free_cells": _source_free_cells,
    "free_rect": _source_free_rect,
    "bedroom_sites": _source_bedroom_sites,
    "bed_pairs": _source_bed_pairs,
    "free_beds": _source_free_beds,
    "architect": _source_architect,
    "grids": _source_grids,
    "newest_zone": _source_newest_zone,
    "unmanaged_items": _source_unmanaged_items,
    "survey": _source_survey,
}

# Literal arguments a source hands to a tool: reject values the tool's own
# schema would reject (an out-of-enum category is silently ignored by the
# server, which turns "count the beds" into "count the whole map").
THING_CATEGORIES = frozenset({
    "all", "pawn", "building", "item", "plant", "filth", "blueprint", "frame",
    "construction",
})

_SOURCE_ENUM_ARGS = {
    "things": {"category": THING_CATEGORIES},
    "things_summary": {"category": THING_CATEGORIES},
}

BUILTINS = {
    "count": lambda items: len(items or []),
    "len": lambda items: len(items or []),
    "any": lambda items: any(bool(item) for item in (items or [])),
    "all": lambda items: all(bool(item) for item in (items or [])),
    "none": lambda items: not any(bool(item) for item in (items or [])),
    "first": lambda items: next(iter(items or []), None),
    "last": lambda items: (items or [None])[-1],
    "sum": lambda items: sum(items or []),
    "min": lambda items: min(items) if items else None,
    "max": lambda items: max(items) if items else None,
    "int": lambda value: int(value),
    "str": lambda value: str(value),
    "lower": lambda value: str(value).lower(),
    "upper": lambda value: str(value).upper(),
}


def _eval(node, scope, ctx):
    kind = node[0]
    if kind == "lit":
        return node[1]
    if kind == "list":
        return [_eval(item, scope, ctx) for item in node[1]]
    if kind == "name":
        if node[1] in scope:
            return scope[node[1]]
        if node[1] in SOURCES:
            return SOURCES[node[1]](ctx)
        raise _ExprError(f"unknown name {node[1]!r}")
    if kind == "attr":
        target = _eval(node[1], scope, ctx)
        if isinstance(target, dict):
            return target.get(node[2])
        raise _ExprError(f"cannot read {node[2]!r} from {type(target).__name__}")
    if kind == "index":
        target = _eval(node[1], scope, ctx)
        index = _eval(node[2], scope, ctx)
        try:
            return target[index]
        except (KeyError, IndexError, TypeError) as e:
            raise _ExprError(f"index failed: {e}") from e
    if kind == "not":
        return not bool(_eval(node[1], scope, ctx))
    if kind == "and":
        return bool(_eval(node[1], scope, ctx)) and bool(_eval(node[2], scope, ctx))
    if kind == "or":
        return bool(_eval(node[1], scope, ctx)) or bool(_eval(node[2], scope, ctx))
    if kind == "un":
        return -_eval(node[1], scope, ctx)
    if kind == "bin":
        left = _eval(node[2], scope, ctx)
        right = _eval(node[3], scope, ctx)
        try:
            return {
                "+": lambda: left + right, "-": lambda: left - right,
                "*": lambda: left * right, "/": lambda: left / right,
                "%": lambda: left % right,
            }[node[1]]()
        except (TypeError, ZeroDivisionError) as e:
            raise _ExprError(f"arithmetic failed: {e}") from e
    if kind == "cmp":
        left = _eval(node[2], scope, ctx)
        right = _eval(node[3], scope, ctx)
        try:
            return {
                "==": lambda: left == right, "!=": lambda: left != right,
                "<": lambda: left < right, "<=": lambda: left <= right,
                ">": lambda: left > right, ">=": lambda: left >= right,
                "~": lambda: bool(re.search(str(right), str(left or ""))),
            }[node[1]]()
        except TypeError as e:
            raise _ExprError(f"comparison failed: {e}") from e
    if kind == "call":
        return _eval_call(node, scope, ctx)
    raise _ExprError(f"bad expression node {kind!r}")


def _eval_call(node, scope, ctx):
    _, name, posargs, kwargs = node
    named = {}
    for key, is_regex, value in kwargs:
        named[key + "_matches" if is_regex else key] = _eval(value, scope, ctx)
    if name == "call":
        if not posargs or posargs[0][0] != "name":
            raise _ExprError("call() needs a literal tool name")
        tool = posargs[0][1]
        if not capability_registry.is_read_only(tool):
            raise _ExprError(f"call() is read-only; use a call: step for {tool!r}")
        return ctx.read(tool, named)
    args = [_eval(arg, scope, ctx) for arg in posargs]
    if name == "filter":
        if not args:
            raise _ExprError("filter() needs a list")
        return _filter(args[0] or [], **named)
    if name == "sum" and named.get("key"):
        key = str(named["key"])
        return sum(
            item.get(key) or 0
            for item in (args[0] if args else []) or []
            if isinstance(item, dict)
        )
    if name in BUILTINS:
        return BUILTINS[name](args[0]) if args else BUILTINS[name]([])
    if name in SOURCES:
        try:
            return SOURCES[name](ctx, *args, **named)
        except TypeError as e:
            raise _ExprError(f"{name}() arguments: {e}") from e
    raise _ExprError(f"unknown function {name!r}")


def _truth(value):
    return bool(value)


# ---------------------------------------------------------------------------
# recipes
# ---------------------------------------------------------------------------

INTERP_RE = re.compile(r"\$\{([^}]+)\}")


def _interpolate(value, scope, ctx):
    if not isinstance(value, str):
        return value
    whole = INTERP_RE.fullmatch(value)
    if whole:
        return _eval(_parse(whole.group(1)), scope, ctx)

    def repl(match):
        return str(_eval(_parse(match.group(1)), scope, ctx))

    return INTERP_RE.sub(repl, value)


def _interpolate_args(args, scope, ctx):
    return {key: _interpolate(value, scope, ctx) for key, value in (args or {}).items()}


class Recipe:
    """One declarative capability: guards, steps, and the policy it runs under."""

    def __init__(self, rid, steps, description="", policy=RECIPE_POLICY_DRY,
                 guards=None, tools=None, guard_failure=None, noop=None, path=None,
                 needs=None):
        self.id = rid
        self.description = description
        self.policy = policy
        self.guards = list(guards or [])
        self.steps = list(steps or [])
        self.tools = list(tools or [])
        self.guard_failure = guard_failure
        self.noop = noop
        self.path = path
        self.needs = dict(needs or {})

    def __repr__(self):  # pragma: no cover - debugging aid
        return f"Recipe({self.id!r}, policy={self.policy!r})"


def load_recipe_file(path):
    """Read one recipe YAML file. Raises RecipeError when the shape is wrong."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise RecipeError(f"{path}: {e}") from e
    return parse_recipe(text, origin=path)


def parse_recipe(text, origin="recipe"):
    """Parse recipe YAML text into a ``Recipe``. Raises RecipeError on bad shape.

    Shared by the on-disk loader and the capability-proposal path, so a proposed
    recipe is held to exactly the same shape rules as a shipped one.
    """
    try:
        import yaml
    except ImportError as e:  # pragma: no cover - pyyaml is a dependency
        raise RecipeError("pyyaml is required to load recipes") from e
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise RecipeError(f"{origin}: invalid YAML: {e}") from e
    if not isinstance(data, dict):
        raise RecipeError(f"{origin}: recipe must be a mapping")
    rid = str(data.get("id") or "").strip()
    if not rid:
        raise RecipeError(f"{origin}: missing id")
    policy = str(data.get("policy") or RECIPE_POLICY_DRY)
    if policy not in (RECIPE_POLICY_ALLOW, RECIPE_POLICY_DRY):
        raise RecipeError(f"{origin}: policy must be 'allow' or 'dry-run', not {policy!r}")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise RecipeError(f"{origin}: steps must be a non-empty list")
    needs = data.get("needs") or {}
    if not isinstance(needs, dict):
        # RecipeError, not ValueError: capability_store and the proposal path
        # only catch the former, and a list-shaped needs used to escape both.
        raise RecipeError(f"{origin}: needs must be a mapping, not {type(needs).__name__}")
    return Recipe(
        rid=rid,
        description=str(data.get("description") or ""),
        policy=policy,
        guards=list(data.get("guards") or []),
        steps=steps,
        tools=list(data.get("tools") or []),
        guard_failure=data.get("guard_failure"),
        noop=data.get("noop"),
        path=origin,
        needs=needs,
    )


def load_recipes(directory=None):
    """Load every ``*.yaml`` recipe in the capability store, keyed by id.

    One unreadable file is skipped with a loud log rather than raised: every
    caller (the planner's action vocabulary, the dashboard, the monitor's
    planner inputs) treats a RecipeError here as fatal, and a single typo in a
    shipped recipe must not take the process down or disable the other recipes.
    """
    directory = directory or config.RECIPES_DIR
    recipes = {}
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return recipes
    for name in names:
        if not name.endswith((".yaml", ".yml")):
            continue
        try:
            recipe = load_recipe_file(os.path.join(directory, name))
        except RecipeError as e:
            logger.error("skipping unreadable recipe: %s", e)
            continue
        recipes[recipe.id] = recipe
    return recipes


def get_recipe(recipe_id, directory=None):
    return load_recipes(directory).get(recipe_id)


# --- validation -------------------------------------------------------------

_CALL_NAMES = {"call", "filter", "count", "len", "any", "all", "none", "first",
               "last", "sum", "min", "max", "int", "str", "lower", "upper"}
_STEP_KEYS = {
    "set": {"set"},
    "if": {"if"},
    "call": {"call"},
    "for_each": {"for_each"},
    "fail": {"fail"},
}


def _walk_expr(text, path, errors):
    try:
        node = _parse(text)
    except _ExprError as e:
        errors.append(f"{path}: {e}")
        return
    _walk_node(node, path, errors)


def _walk_node(node, path, errors):
    kind = node[0]
    if kind == "call":
        _, name, posargs, kwargs = node
        if name not in SOURCES and name not in _CALL_NAMES:
            errors.append(f"{path}: unknown function {name!r}")
        allowed_args = _SOURCE_ENUM_ARGS.get(name) or {}
        for key, _is_regex, value in kwargs:
            allowed = allowed_args.get(key)
            if allowed and value[0] == "lit" and value[1] not in allowed:
                errors.append(
                    f"{path}: {name}({key}={value[1]!r}) is not one of "
                    f"{sorted(allowed)}"
                )
        for arg in posargs:
            _walk_node(arg, path, errors)
        for _, _, value in kwargs:
            _walk_node(value, path, errors)
    elif kind in ("lit", "name"):
        return
    elif kind == "list":
        for item in node[1]:
            _walk_node(item, path, errors)
    elif kind == "attr":
        _walk_node(node[1], path, errors)
    elif kind == "index":
        _walk_node(node[1], path, errors)
        _walk_node(node[2], path, errors)
    elif kind == "not":
        _walk_node(node[1], path, errors)
    elif kind in ("and", "or"):
        _walk_node(node[1], path, errors)
        _walk_node(node[2], path, errors)
    elif kind == "un":
        _walk_node(node[1], path, errors)
    elif kind == "bin" or kind == "cmp":
        _walk_node(node[2], path, errors)
        _walk_node(node[3], path, errors)


def _validate_expr_value(value, path, errors):
    if not isinstance(value, str):
        return
    for match in INTERP_RE.finditer(value):
        _walk_expr(match.group(1), path, errors)
    if INTERP_RE.fullmatch(value) or "${" in value:
        return
    _walk_expr(value, path, errors)


def _validate_template(value, path, errors):
    """Only the ``${...}`` pieces of a message/argument are expressions."""
    if not isinstance(value, str):
        return
    for match in INTERP_RE.finditer(value):
        _walk_expr(match.group(1), path, errors)


def _validate_steps(steps, recipe, registry, errors, where="steps"):
    for index, step in enumerate(steps):
        loc = f"{recipe.id}:{where}[{index}]"
        if not isinstance(step, dict):
            errors.append(f"{loc}: step must be a mapping")
            continue
        kinds = [key for key in step if key in _STEP_KEYS]
        if len(kinds) != 1:
            errors.append(f"{loc}: step needs exactly one of set/if/call/for_each/fail")
            continue
        kind = kinds[0]
        if kind == "set":
            spec = str(step["set"])
            if "=" not in spec:
                errors.append(f"{loc}: set must look like 'name = expression'")
                continue
            _walk_expr(spec.split("=", 1)[1], loc, errors)
        elif kind == "if":
            _validate_expr_value(step["if"], loc, errors)
            for branch in ("then", "else"):
                if step.get(branch):
                    _validate_steps(step[branch], recipe, registry, errors,
                                    f"{where}[{index}].{branch}")
        elif kind == "fail":
            _validate_template(step["fail"], loc, errors)
        elif kind == "for_each":
            _validate_expr_value(step["for_each"], loc, errors)
            if step.get("limit") is not None:
                _validate_expr_value(step["limit"], loc + ".limit", errors)
            _validate_steps(step.get("do") or [], recipe, registry, errors,
                            f"{where}[{index}].do")
        elif kind == "call":
            _validate_call_step(step, recipe, registry, errors, loc)


def _validate_call_step(step, recipe, registry, errors, loc):
    tool = str(step.get("call") or "")
    if not tool:
        errors.append(f"{loc}: call step needs a tool name")
        return
    if registry is not None:
        spec = registry.get(tool)
        if spec is None:
            errors.append(f"{loc}: unknown tool {tool!r}")
            return
        # The policy check used to cover only the optional ``tools:``
        # declaration, so a recipe could declare one list and call another.
        # Validate the tool the step actually reaches for.
        policy = registry.policy_for(tool)
        if policy == capability_registry.POLICY_FORBID:
            errors.append(f"{loc}: tool {tool!r} is forbidden by policy")
        schema = spec.schema or {}
        props = schema.get("properties") or {}
        required = schema.get("required") or []
        args = step.get("args") or {}
        if props:
            for key in args:
                if key not in props:
                    errors.append(f"{loc}: {tool} has no argument {key!r}")
        for key in required:
            if key not in args:
                errors.append(f"{loc}: {tool} requires argument {key!r}")
        for key, value in args.items():
            allowed = (props.get(key) or {}).get("enum")
            if allowed and isinstance(value, str) and "${" not in value and value not in allowed:
                errors.append(
                    f"{loc}: {tool}.{key} must be one of {allowed}, not {value!r}"
                )
    if step.get("verify"):
        _validate_expr_value(step["verify"], loc + ".verify", errors)
    for value in (step.get("args") or {}).values():
        _validate_template(value, loc + ".args", errors)


def validate_recipe(recipe, registry=None):
    """Static checks: expressions parse, step shapes are valid, tools/args exist."""
    errors = []
    for guard in recipe.guards:
        _validate_expr_value(guard, f"{recipe.id}:guard", errors)
    _validate_steps(recipe.steps, recipe, registry, errors)
    if registry is not None:
        for tool in recipe.tools:
            if registry.get(tool) is None:
                errors.append(f"{recipe.id}: unknown tool {tool!r}")
            elif registry.policy_for(tool) == capability_registry.POLICY_FORBID:
                errors.append(f"{recipe.id}: tool {tool!r} is forbidden by policy")
    _validate_needs(recipe, errors)
    return errors


def validate_shipped(registry, directory=None):
    """``{recipe_id: [errors]}`` for shipped recipes this catalog cannot run.

    Startup calls this once so a missing mod RPC surfaces as a loud warning at
    launch instead of as a half-built room in the middle of a raid.
    """
    problems = {}
    for recipe in load_recipes(directory).values():
        errors = validate_recipe(recipe, registry)
        if errors:
            problems[recipe.id] = errors
    return problems


def _validate_needs(recipe, errors):
    """``needs:`` declares what must be true before the recipe may run."""
    needs = recipe.needs or {}
    if not isinstance(needs, dict):
        errors.append(f"{recipe.id}: needs must be a mapping")
        return
    for key, value in needs.items():
        if key not in NEEDS_SATISFIERS:
            errors.append(f"{recipe.id}: unknown need {key!r} "
                          f"(known: {sorted(NEEDS_SATISFIERS)})")
            continue
        problem = NEEDS_VALUE_CHECKS.get(key)
        if problem is not None:
            try:
                problem(value)
            except ValueError as e:
                errors.append(f"{recipe.id}: needs.{key}: {e}")
                continue
        try:
            NEEDS_SATISFIERS[key](value, None, None)
        except (TypeError, ValueError) as e:
            errors.append(f"{recipe.id}: needs.{key}: {e}")


def _check_survey_value(value) -> None:
    """``survey`` takes ``fresh``, ``any``, or a number of hours."""
    if value in (True, False, None, "fresh", "any", ""):
        return
    try:
        float(value)
    except (TypeError, ValueError) as e:
        raise ValueError("expected fresh, any, or a number of hours, "
                         f"not {value!r}") from e


# Value checks run at load time, when no survey exists to consult.
NEEDS_VALUE_CHECKS = {"survey": _check_survey_value}


def _needs_survey(value, run_id=None, day=None) -> bool:
    """``needs: {survey: fresh}`` --- a recent survey artifact exists.

    ``fresh`` (or ``true``) requires one inside ``SURVEY_FRESH_HOURS`` or the
    same in-game day; a number is an explicit hour budget; ``any`` only requires
    that one exists.
    """
    from smartrim import survey as _survey

    survey = _survey.latest_survey(run_id)
    if survey is None:
        return False
    mode = "fresh" if value in (True, None, "fresh") else str(value)
    if mode in ("any", ""):
        return bool(survey.get("available"))
    if mode == "fresh":
        return _survey.survey_is_fresh(survey, day=day)
    try:
        return _survey.survey_is_fresh(survey, max_age_hours=float(mode), day=day)
    except (TypeError, ValueError) as e:
        raise ValueError(f"expected fresh, any, or hours, not {value!r}") from e


# A need name maps to a satisfier(value, run_id, day) -> bool.
NEEDS_SATISFIERS = {"survey": _needs_survey}


def _needs_blocking(recipe, run_id=None, day=None):
    """The first unmet need, or None when the recipe may run."""
    needs = recipe.needs or {}
    if not needs:
        return None
    for key, value in needs.items():
        satisfier = NEEDS_SATISFIERS.get(key)
        if satisfier is None:
            return f"unknown need {key!r}"
        try:
            if not satisfier(value, run_id, day):
                return f"{key}={value!r}"
        except (TypeError, ValueError):
            return f"{key}={value!r} (invalid)"
    return None


# ---------------------------------------------------------------------------
# execution
# ---------------------------------------------------------------------------

class _Context:
    """Read/write transport plus the intent ledger for one recipe run."""

    def __init__(self, client, actor, registry, dry_run, run_id=None,
                 correlation_id=None):
        self.client = client
        self.actor = actor
        self.registry = registry
        self.dry_run = dry_run
        self.run_id = run_id
        self.correlation_id = correlation_id or uuid.uuid4().hex[:12]
        self.reads = 0
        self.writes = 0
        self.calls = []
        self.intents = []
        self.last_detail = None
        self.last_error = None

    def read(self, tool, args):
        self.reads += 1
        result = self.client.call_tool(tool, args or {})
        self.calls.append({
            "tool": tool,
            "arguments": dict(args or {}),
            "result": result,
            "correlation_id": self.correlation_id,
            "kind": "read",
        })
        if isinstance(result, dict) and (
            result.get("error") or result.get("ok") is False or result.get("success") is False
        ):
            detail = result.get("error") or result.get("message") or "tool reported failure"
            raise _ExprError(f"{tool} failed: {detail}")
        return result

    def transport(self, tool, args=None):
        # Everything that is not a plain read goes through the registry's choke
        # point. A real SmartRim client also enforces this automatically, so the
        # no-registry fallback is safe for the only callers that need it: fakes
        # and offline tests.
        if self.registry is not None:
            result = self.registry.dispatch(
                tool,
                args or {},
                actor=self.actor,
                client=self.client,
                correlation_id=self.correlation_id,
            )
        else:
            result = self.client.call_tool(tool, args or {})
        self.calls.append({
            "tool": tool,
            "arguments": dict(args or {}),
            "result": result,
            "correlation_id": self.correlation_id,
            "kind": "write",
        })
        if not self.dry_run and _is_ok(result) and not (
            isinstance(result, dict) and result.get("dry_run")
        ):
            # Count at the transport boundary: an adapter may perform a write
            # and then fail during verification, which is still partial success.
            self.writes += 1
        return result

    def write(self, tool, args):
        if self.dry_run:
            intent = {"tool": tool, "arguments": dict(args or {}), "policy": "dry-run",
                      "actor": self.actor, "correlation_id": self.correlation_id}
            self.intents.append(intent)
            logger.info("recipe dry-run: would call %s %s", tool, args)
            return {"dry_run": True, **intent}
        result = _call_tool(self, tool, args)
        return result


def _adapter_build(ctx, args):
    """The one adapter: keep the construction-feasibility guard on single cells."""
    from smartrim import counselor

    params = dict(args)
    if any(key in params for key in ("minX", "minZ", "maxX", "maxZ")):
        return ctx.transport("build", params)
    def_name = params.pop("def")
    x = params.pop("x")
    z = params.pop("z")
    stuff = params.pop("stuff", None)
    rotation = params.pop("rot", None)
    verify = bool(params.pop("verify", True))
    def build_call(tool, args=None):
        if capability_registry.is_read_only(tool):
            return ctx.read(tool, args)
        return ctx.transport(tool, args)

    return counselor.build(def_name, x, z, stuff=stuff, rotation=rotation,
                           verify=verify, call=build_call)


_ADAPTERS = {"build": _adapter_build}


def _call_tool(ctx, tool, args):
    if tool in _ADAPTERS:
        return _ADAPTERS[tool](ctx, args)
    return ctx.transport(tool, args)


def _is_ok(result):
    if isinstance(result, dict):
        if result.get("dry_run"):
            return True
        if result.get("error"):
            return False
        if result.get("ok") is False or result.get("success") is False:
            return False
    return True


def _result_detail(result):
    if isinstance(result, dict):
        for key in ("message", "detail", "reason", "warning", "error", "text"):
            if result.get(key):
                return str(result[key])
    return None


def _run_steps(steps, scope, ctx):
    for step in steps:
        if not isinstance(step, dict):
            raise RecipeError("step must be a mapping")
        if "set" in step:
            target, _, expression = str(step["set"]).partition("=")
            scope[target.strip()] = _eval(_parse(expression.strip()), scope, ctx)
        elif "fail" in step:
            raise RecipeError(str(_interpolate(step["fail"], scope, ctx)))
        elif "if" in step:
            branch = "then" if _truth(_eval(_parse(step["if"]), scope, ctx)) else "else"
            _run_steps(step.get(branch) or [], scope, ctx)
        elif "for_each" in step:
            _run_for_each(step, scope, ctx)
        elif "call" in step:
            _run_call(step, scope, ctx)
        else:
            raise RecipeError(f"unknown step: {step!r}")


def _run_call(step, scope, ctx):
    tool = str(step["call"])
    args = _interpolate_args(step.get("args"), scope, ctx)
    on_error = str(step.get("on_error") or "fail")
    if capability_registry.is_read_only(tool):
        result = ctx.read(tool, args)
    else:
        result = ctx.write(tool, args)
    if step.get("store"):
        scope[str(step["store"])] = result
    ok = _is_ok(result)
    if ok and step.get("verify") and not ctx.dry_run:
        ok = _truth(_eval(_parse(step["verify"]), {**scope, "result": result}, ctx))
    if not ok:
        detail = _result_detail(result) or str(result)
        ctx.last_error = f"{tool} failed: {detail}"
        if on_error == "continue":
            return False
        raise RecipeError(ctx.last_error)
    # A registry-held write (a live recipe calling a dry-run-policy tool) is an
    # intent, not an execution: it belongs in the ledger, never in ctx.writes,
    # or a run that changed nothing would report executed=True. In a dry-run
    # recipe _Context.write already recorded the intent, so nothing is added.
    held = (not ctx.dry_run and isinstance(result, dict)
            and bool(result.get("dry_run")))
    if held:
        ctx.intents.append({"tool": tool, "arguments": dict(args),
                            "policy": (result or {}).get("policy"),
                            "actor": ctx.actor})
        logger.info("recipe policy held %s at %s", tool, (result or {}).get("policy"))
    detail = _result_detail(result)
    if detail and not ctx.dry_run:
        ctx.last_detail = detail
    return True


def _run_for_each(step, scope, ctx):
    items = _eval(_parse(step["for_each"]), scope, ctx) or []
    limit = step.get("limit")
    if limit is not None:
        limit_value = _interpolate(limit, scope, ctx) if isinstance(limit, str) else limit
        try:
            capped = int(limit_value)
        except (TypeError, ValueError) as e:
            # run_recipe promises never to raise; a non-numeric limit used to
            # escape as a bare ValueError.
            raise RecipeError(f"limit must be a number, not {limit_value!r}") from e
        items = list(items)[:max(0, capped)]
    as_name = str(step.get("as") or "item")
    on_error = str(step.get("on_error") or "fail")
    stop_on_success = bool(step.get("stop_on_success"))
    for item in items:
        iteration = {**scope, as_name: item}
        writes_before = ctx.writes
        try:
            _run_steps(step.get("do") or [], iteration, ctx)
        except RecipeError:
            if on_error != "continue":
                raise
        scope.update(iteration)
        if stop_on_success and ctx.writes > writes_before:
            break


def _default_client():
    global _client
    if _client is None:
        _client = SmartRimClient(config.MOD_URL, delay=config.MOD_DELAY)
    return _client


def run_recipe(recipe, client=None, actor="reflex", dry_run=None, registry=None,
               correlation_id=None):
    """Run one recipe. Reads always happen; writes follow policy/dry_run.

    Returns a result dict with ``ok``/``executed``/``dry_run``/``detail`` plus
    the calls and intents the run produced. Never raises.
    """
    reg = registry or capability_registry.get_default()
    # Policy can only make a run drier: an explicit dry_run=True always wins,
    # and a recipe whose policy is dry-run never executes a write.
    dry = (recipe.policy != RECIPE_POLICY_ALLOW) or bool(dry_run)
    # Validate before the first read. A recipe that names a tool the mod does not
    # have (or one policy forbids) used to fail halfway through a room: the walls
    # got built and the door never did. Refusing the whole run is the honest
    # answer, and the error names the step.
    problems = validate_recipe(recipe, reg) if reg is not None else []
    if problems:
        return {
            "recipe": recipe.id,
            "correlation_id": correlation_id,
            "ok": False,
            "executed": False,
            "dry_run": dry,
            "last_error": "invalid recipe",
            "partial_success": False,
            "detail": "invalid recipe: " + "; ".join(problems),
            "calls": [],
            "intents": [],
            "reads": 0,
            "noop": False,
            "validation_errors": problems,
        }
    ctx = _Context(client or _default_client(), actor, reg, dry,
                   run_id=config.resolve_run_id(), correlation_id=correlation_id)
    scope = {}
    ok = False
    detail = None
    blocked = None
    # A need is a precondition on *evidence*, not on the game: it defers the
    # run instead of failing it, so "no survey yet" is not an error.
    blocked = _needs_blocking(recipe, run_id=ctx.run_id)
    try:
        if blocked is not None:
            detail = f"waiting on needs: {blocked}"
        else:
            for guard in recipe.guards:
                if not _truth(_eval(_parse(guard), scope, ctx)):
                    detail = recipe.guard_failure or f"guard failed: {guard}"
                    break
            else:
                _run_steps(recipe.steps, scope, ctx)
                ok = True
    except (RecipeError, SmartRimError) as e:
        detail = str(e)
    executed = ctx.writes > 0
    if detail is None:
        if executed:
            detail = ctx.last_detail or f"{recipe.id} applied"
        elif ctx.intents:
            detail = f"dry-run: would call {ctx.intents[0]['tool']}"
        else:
            detail = ctx.last_error or recipe.noop or f"{recipe.id}: nothing to do"
    ok = bool(ok and (executed or ctx.intents or not _has_writes(recipe)))
    result = {
        "recipe": recipe.id,
        "correlation_id": ctx.correlation_id,
        "ok": ok,
        "executed": executed,
        "dry_run": dry,
        "last_error": ctx.last_error,
        "partial_success": bool(executed and (ctx.last_error or not ok)),
        "detail": detail,
        "calls": ctx.calls,
        "intents": ctx.intents,
        "reads": ctx.reads,
        # A recipe that declares a `noop` reason and then produced no writes has
        # nothing left to do *because the need is already met* ("meal bill
        # already present"). The task board must resolve that, not count it as a
        # failed attempt - counting it made the planner retry an already-done
        # cooking bill three times and then re-plan it from the still-low food.
        "noop": bool(
            recipe.noop and not executed and not ctx.intents
            and detail == recipe.noop
        ),
    }
    if blocked is not None:
        result["blocked"] = blocked
    return result


def _has_writes(recipe):
    return any(step for step in _iter_steps(recipe.steps) if "call" in step)


def _iter_steps(steps):
    for step in steps:
        if not isinstance(step, dict):
            continue
        yield step
        for branch in ("then", "else", "do"):
            yield from _iter_steps(step.get(branch) or [])


def run_recipe_id(recipe_id, directory=None, **kwargs):
    """Load and run a recipe by id. A missing recipe is a clean failure."""
    recipe = get_recipe(recipe_id, directory)
    if recipe is None:
        return {"recipe": recipe_id, "ok": False, "executed": False,
                "dry_run": True, "detail": f"unknown recipe {recipe_id}",
                "calls": [], "intents": [], "reads": 0}
    return run_recipe(recipe, **kwargs)


__all__ = [
    "Recipe",
    "RecipeError",
    "get_recipe",
    "load_recipe_file",
    "load_recipes",
    "run_recipe",
    "run_recipe_id",
    "validate_recipe",
    "validate_shipped",
]
