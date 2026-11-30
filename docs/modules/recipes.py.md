# recipes.py — Declarative Capabilities

**Composed game actions as data: guards, steps, and a policy, interpreted over the
capability registry's tool catalog.**

A recipe replaces a hand-written Python helper with a YAML file:

```yaml
id: ensure-stockpile
policy: allow
guards:
  - count(zones(kind="stockpile")) == 0
steps:
  - set: c = center()
  - call: designate
    args:
      designator: Designator_ZoneAddStockpile_Resources
      minX: "${c.x - 8}"
      minZ: "${c.z - 8}"
```

## Files
- Recipes: `memory/capabilities/recipes/*.yaml` (`config.RECIPES_DIR`), committed.
- No recipe state is kept in `runtime/`; a run's reads, writes and dry-run intents
  are returned to the caller and audited by whoever called it.

## Safety model
- **Dry-run is the default.** A recipe without `policy:` is `dry-run`: every read
  runs, every write is recorded as an *intent* and never sent.
- `policy: allow` is an explicit promotion, and policy can only make a run
  **drier**: `dry = (policy != "allow") or dry_run`.
- `validate_recipe()` refuses unknown tools, arguments the tool does not accept,
  missing required arguments, out-of-enum literal values, forbidden tools
  (`capability_policy.yaml`), a `needs:` that is not a mapping, and expressions
  that do not parse. A `call:` step's tool is policy-checked here: a `forbid`ed
  tool is rejected at validation rather than at run time.
- There is no LLM-generated code path: the vocabulary below is the whole
  language.

## Recipe shape
| Key | Meaning |
|-----|---------|
| `id` | Unique recipe name (used by `run_recipe_id`) |
| `description` | One line for humans and the planner |
| `policy` | `allow` or `dry-run` (default) |
| `guards` | Expressions; the first falsy one stops the run |
| `guard_failure` | Detail when a guard stops the run (default `guard failed: <expr>`) |
| `noop` | Detail when the recipe made no change |
| `tools` | Tools the recipe (or its adapter) may touch; checked against policy |
| `steps` | Ordered step list |

## Steps
| Step | Shape |
|------|-------|
| `set` | `set: name = expression` |
| `if` | `if: expr` + `then:` / `else:` step lists |
| `call` | `call: tool`, `args:` (interpolated), `store:`, `verify:`, `on_error: fail\|continue` |
| `for_each` | `for_each: expr`, `as:`, `limit:`, `on_error:`, `stop_on_success:`, `do:` |
| `fail` | `fail: "message with ${interpolation}"` |

`${...}` is whole-value interpolation: `x: "${cell.x}"` passes an int, while
`"at ${c.x}"` produces a string. Literal text containing `${` but no closing
brace would be misinterpreted, so keep messages free of bare `${`.

## Expressions
A fixed grammar — literals, names, arithmetic (`+ - * / %`), comparisons
(`== != < <= > >=`), regex match (`~`), `and` / `or` / `not`, indexing
(`a[i]`), field access (`a.b`), and calls.

**String literals are raw**: `'(?i)\bbed'` keeps its backslash for `re`. Write
regexes as single-quoted YAML scalars too — a double-quoted YAML scalar would
turn `\b` into a backspace before the recipe ever sees it.

Builtins: `count/len/any/all/none/first/last/min/max/int/str/lower/upper`,
`sum(items)` or `sum(items, key="count")`, `filter(items, field=value,
field~"regex")`, and `call(tool, args...)` for a one-off **read-only** tool call.

### Sources (read-only data providers)
| Source | Reads | Notes |
|--------|-------|-------|
| `things(category=..., def=..., limit=...)` | `list_things` | Individual things with ids/coords; `def=` becomes an exact `defName` |
| `things_summary(category=..., label~...)` | `list_things` (`summary=true`) | Per-def `{def,label,count}` groups — the only reliable way to count on a live map |
| `bills(id=...)` | `list_bills` | Normalizes `label` → `recipe` so matching is stable |
| `zones(kind=...)` | `list_zones` | |
| `colonists(field=...)` | `list_colonists` | |
| `unassigned_colonists()` | `list_colonists` | Excludes downed and bed-owning colonists |
| `center()` | colonists → zones → beds | Colony anchor; falls back because `list_colonists` often has no `x`/`z` |
| `free_cells(radius=6)` | `list_things` (`nearX/nearZ/radius`) | Cells near the centre with no building on them |
| `survey(save=None, layers=True)` | `survey.build_survey` | Collects the survey artifact; persists it unless the run is a dry run, and returns `null` when nothing was learned |

`category` must be a real `list_things` category (`all`, `pawn`, `building`,
`item`, `plant`, `filth`, `blueprint`, `frame`, `construction`); an invalid one
is silently ignored by the server, which turns "count the beds" into "count the
whole map", so `_legal_category()` **raises** instead of letting the bad value
through.

Sources whose logic is genuinely awkward to express as data (`center`,
`free_cells`) are registered callables — the escape hatch the plan allows.

### Adapters
One tool has behaviour the generic call step must not lose: `build` keeps
`counselor.build()`'s construction-feasibility verification (`order_pawn` probe,
blueprint cancel on permanent blockers). `_adapter_build()` routes single-cell
`build` calls through it; rectangle builds go straight to the tool.

## Execution API
```python
run_recipe(recipe, client=None, actor="reflex", dry_run=None, registry=None) -> dict
run_recipe_id("ensure-stockpile", client=..., dry_run=True) -> dict
```

Result keys: `recipe`, `ok`, `executed`, `dry_run`, `detail`, `calls`, `intents`,
`reads`.

- Reads always happen (they are what makes a dry run informative).
- `executed` counts successful writes; in a dry run it is always `False`.
- `ok` is true when the run completed and either wrote something, planned at
  least one write, or had no write steps at all.
- `calls` records every write transport call (including reads made inside
  adapters); `intents` records the writes a dry run *would* have made.

## Reflex integration
`reflex_actor` resolves each infrastructure action to a recipe through an
injectable `recipe_runner` (`lambda rid: run_recipe_id(rid, actor="reflex")`) and
treats "recipe is dry-run by policy" as a skipped action, so a demoted recipe
never looks like a failed one.

## Loading & validation
```python
load_recipes(directory=None)   # {id: Recipe}
get_recipe(recipe_id)          # Recipe | None
load_recipe_file(path)         # Recipe (raises RecipeError on bad shape)
validate_recipe(recipe, registry)  # list[str] of errors
```

## Shipped recipes
| Recipe | Policy | Purpose |
|--------|--------|---------|
| `ensure-beds` | allow | One bed per unassigned colonist, near the centre |
| `ensure-walls` | allow | Outline wall choke line when the colony has no walls |
| `ensure-stockpile` | allow | Designate a stockpile when none exists |
| `ensure-cooking-bill` | allow | Add a forever simple-meal bill to the first stove lacking one |
| `survey-map` | allow | Collect and persist a colony survey (the `survey()` source's consumer) |

All five ship `allow` because they were live actions before the capability store
existed; a new recipe starts dry-run until an operator promotes it.
`capability_store.promote()` writes `policy: dry-run` unless `--allow` is passed.

## `needs:`
A recipe may declare what must be true before it runs (currently only `survey:`
is defined: `fresh`, `any`, or a number of hours). The value is validated at load
time (`_validate_needs` rejects unknown keys and nonsense values) and checked
again by `_needs_blocking()` at run time, which defers the run rather than failing
it. A `needs:` that is not a mapping raises `RecipeError` in
`parse_recipe()` — capability_store and the proposal path only catch
`RecipeError`, so a list-shaped `needs` survives promotion as a parse failure
rather than escaping both.
