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
— never Python. Sources are the read-only data providers (``things``, ``bills``,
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

from smartrim import config
from smartrim import registry as capability_registry
from smartrim.logging_config import get_logger
from smartrim.mcp_client import McpClient, McpError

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


def _source_things(ctx, category=None, limit=None, **where):
    args = {}
    if category is not None:
        args["category"] = category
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
            args[key] = str(value)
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


def _source_center(ctx):
    """Where the colony is: colonist positions, else zone centres, else beds.

    RimMolt's ``list_colonists`` does not always carry coordinates, so the
    fallbacks are what make placement recipes work on a live colony at all.
    """
    center = _mean_cell(_as_list(ctx.read("list_colonists", {}), ("colonists",)))
    if center:
        return center
    center = _mean_cell(_as_list(ctx.read("list_zones", {}), ("zones",)))
    if center:
        return center
    return _mean_cell(_as_list(
        ctx.read("list_things", {"defName": "Bed", "limit": 50}),
        ("things", "items", "buildings"),
    ))


def _source_unassigned_colonists(ctx):
    colonists = _as_list(ctx.read("list_colonists", {}), ("colonists",))
    return [
        c for c in colonists
        if not c.get("downed") and not c.get("bed_id") and not c.get("bed")
    ]


def _source_free_cells(ctx, radius=6):
    """Cells around the colony centre with no building on them.

    Nearest-first ``list_things`` anchored on the centre keeps this cheap: only
    things inside the scan square are returned, so the occupancy set is complete
    for the cells we are about to offer.
    """
    center = _source_center(ctx)
    if not center:
        return []
    radius = int(radius)
    occupied = set()
    items = _as_list(
        ctx.read("list_things", {
            "category": "building", "nearX": center["x"], "nearZ": center["z"],
            "radius": radius + 2, "limit": 500,
        }),
        ("things", "items", "buildings"),
    )
    for item in items:
        x, z = item.get("x"), item.get("z")
        if isinstance(x, int) and isinstance(z, int):
            occupied.add((x, z))
    cells = []
    for dz in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            cell = (center["x"] + dx, center["z"] + dz)
            if cell not in occupied:
                cells.append({"x": cell[0], "z": cell[1]})
    return cells


def _source_survey(ctx, save=None, layers=True):
    """Collect a colony survey, and persist it unless the run is a dry run.

    The artifact is written to ``runtime/<run>/surveys/`` — never to the game.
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


SOURCES = {
    "things": _source_things,
    "things_summary": _source_things_summary,
    "bills": _source_bills,
    "zones": _source_zones,
    "colonists": _source_colonists,
    "center": _source_center,
    "unassigned_colonists": _source_unassigned_colonists,
    "free_cells": _source_free_cells,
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
        needs=data.get("needs") or {},
    )


def load_recipes(directory=None):
    """Load every ``*.yaml`` recipe in the capability store, keyed by id."""
    directory = directory or config.RECIPES_DIR
    recipes = {}
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return recipes
    for name in names:
        if not name.endswith((".yaml", ".yml")):
            continue
        recipe = load_recipe_file(os.path.join(directory, name))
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
    """``needs: {survey: fresh}`` — a recent survey artifact exists.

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

    def __init__(self, client, actor, registry, dry_run, run_id=None):
        self.client = client
        self.actor = actor
        self.registry = registry
        self.dry_run = dry_run
        self.run_id = run_id
        self.reads = 0
        self.writes = 0
        self.calls = []
        self.intents = []
        self.last_detail = None
        self.last_error = None

    def read(self, tool, args):
        self.reads += 1
        result = self.client.call_tool(tool, args or {})
        if isinstance(result, dict) and result.get("error"):
            raise _ExprError(f"{tool} failed: {result['error']}")
        return result

    def transport(self, tool, args):
        self.calls.append({"tool": tool, "arguments": dict(args or {})})
        return self.client.call_tool(tool, args or {})

    def write(self, tool, args):
        if self.dry_run:
            intent = {"tool": tool, "arguments": dict(args or {}), "policy": "dry-run",
                      "actor": self.actor}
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
    return counselor.build(def_name, x, z, stuff=stuff, rotation=rotation,
                           verify=verify, call=ctx.transport)


_ADAPTERS = {"build": _adapter_build}


def _call_tool(ctx, tool, args):
    if tool in _ADAPTERS:
        return _ADAPTERS[tool](ctx, args)
    return ctx.transport(tool, args)


def _is_ok(result):
    if isinstance(result, dict):
        if result.get("error"):
            return False
        if result.get("ok") is False:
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
    if not ctx.dry_run:
        ctx.writes += 1
    detail = _result_detail(result)
    if detail and not ctx.dry_run:
        ctx.last_detail = detail
    return True


def _run_for_each(step, scope, ctx):
    items = _eval(_parse(step["for_each"]), scope, ctx) or []
    limit = step.get("limit")
    if limit is not None:
        limit_value = _interpolate(limit, scope, ctx) if isinstance(limit, str) else limit
        items = list(items)[:max(0, int(limit_value))]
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
        _client = McpClient(config.MCP_URL, delay=config.MCP_DELAY)
    return _client


def run_recipe(recipe, client=None, actor="reflex", dry_run=None, registry=None):
    """Run one recipe. Reads always happen; writes follow policy/dry_run.

    Returns a result dict with ``ok``/``executed``/``dry_run``/``detail`` plus
    the calls and intents the run produced. Never raises.
    """
    reg = registry or capability_registry.get_default()
    # Policy can only make a run drier: an explicit dry_run=True always wins,
    # and a recipe whose policy is dry-run never executes a write.
    dry = (recipe.policy != RECIPE_POLICY_ALLOW) or bool(dry_run)
    ctx = _Context(client or _default_client(), actor, reg, dry,
                   run_id=config.resolve_run_id())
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
    except (RecipeError, McpError) as e:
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
        "ok": ok,
        "executed": executed,
        "dry_run": dry,
        "detail": detail,
        "calls": ctx.calls,
        "intents": ctx.intents,
        "reads": ctx.reads,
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
]
