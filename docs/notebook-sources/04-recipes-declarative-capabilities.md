# SmartRim — Declarative Capabilities (Recipes)

## What a capability is

A capability is a **composed game action expressed as data**: guards, steps, and
the policy it runs under. A recipe replaces a hand-written Python helper with a
YAML file that can be read, diffed, reviewed and dry-run.

```yaml
version: 1
id: ensure-stockpile
description: Designate a stockpile zone near the colony centre when none exists.
policy: allow
tools: [list_zones, list_colonists, list_things, designate]
guards:
  - count(zones(kind="stockpile")) == 0
steps:
  - set: c = center()
  - if: c == null
    then:
      - fail: cannot locate the colony centre (no colonists, zones or beds)
  - call: designate
    args:
      designator: Designator_ZoneAddStockpile_Resources
      minX: "${c.x - 8}"
      minZ: "${c.z - 8}"
      maxX: "${c.x + 8}"
      maxZ: "${c.z + 8}"
```

## The interpreter's contract

**Read-only expression language.** A fixed grammar: literals, names, arithmetic
(`+ - * / %`), comparisons (`== != < <= > >=`), regex match (`~`), boolean
operators, indexing (`a[i]`), field access (`a.b`) and function calls. There is
no Python evaluation, no `eval`, and no code generation anywhere in the path.

**Builtins.** `count/len/any/all/none/first/last/min/max/int/str/lower/upper`,
`sum(items)` or `sum(items, key="count")`, `filter(items, field=value,
field~"regex")`, and `call(tool, ...)` for a one-off *read-only* tool call.

**Sources** are the read-only data providers:

| Source | Reads | Notes |
|---|---|---|
| `things(...)` | `list_things` | Individual things with ids/coords |
| `things_summary(...)` | `list_things` (`summary=true`) | Per-def `{def,label,count}` groups — the only reliable way to count on a live map |
| `bills(id=...)` | `list_bills` | Normalizes `label` → `recipe` |
| `zones(kind=...)` | `list_zones` | |
| `colonists(...)` | `list_colonists` | |
| `unassigned_colonists()` | `list_colonists` | Excludes downed and bed-owning colonists |
| `center()` | colonists → zones → beds | Colony anchor with fallbacks |
| `free_cells(radius=6)` | `list_things` (`nearX/nearZ/radius`) | Cells near the centre with no building on them |
| `survey(...)` | `survey.build_survey` | Collects and — outside a dry run — persists the survey artifact; returns `null` when nothing was learned |

**Steps.** `set` (name = expression), `if`/`then`/`else`, `call` (a tool with
interpolated arguments), `for_each` (iterate a source, with `limit`,
`on_error: continue` and `stop_on_success`), and `fail` (a message with
`${interpolation}`).

**Two subtleties that matter.** String literals are *raw* — `'(?i)\bbed'`
reaches the regex engine with its backslash intact, so a YAML double-quoted
scalar would silently turn `\b` into a backspace and break the filter. And
`${...}` interpolates whole values (`x: "${cell.x}"` passes an integer), so
messages must not contain a bare `${`.

## Safety model

- **Every recipe is born dry-run.** `policy:` defaults to `dry-run`; writes
  become recorded *intents* and nothing is sent.
- **`policy: allow` is an explicit promotion**, and policy can only make a run
  drier: `dry = (policy != "allow") or dry_run`.
- **`validate_recipe()` refuses** unknown tools, arguments the tool does not
  accept, missing required arguments, out-of-enum literal values, forbidden
  tools, a `needs:` that is not a mapping, and any expression that does not parse.
  A `call:` step's tool is policy-checked at validation: a `forbid`ed tool is
  rejected there, not discovered at run time. Validation runs at load time
  against the *live* catalog, so a recipe cannot rot into a bad call.
- **The LLM never generates code.** It selects a recipe and fills arguments; the
  engine decides what is permitted.

## Shipped recipes

| Recipe | Policy | Purpose |
|---|---|---|
| `ensure-beds` | allow | One bed per unassigned colonist, near the centre |
| `ensure-walls` | allow | Outline wall choke line when the colony has no walls |
| `ensure-stockpile` | allow | Designate a stockpile when none exists |
| `ensure-cooking-bill` | allow | Add a forever simple-meal bill to the first stove lacking one |
| `ensure-freezer` | allow | Create/maintain freezer storage for perishables |
| `ensure-power` | allow | Place basic power generation (fueled generator path) |
| `survey-map` | allow | Collect and persist a colony survey (`survey()`'s consumer) |

These shipped recipes are `allow` because they were reviewed/promoted capabilities; a recipe written by the tool-maker loop lands as `policy: dry-run` until an operator promotes it.
store existed; the port preserved behaviour exactly and the audit rows still
match. A recipe written by the tool-maker loop lands as `policy: dry-run` until an
operator promotes it.

## Execution API

```python
run_recipe(recipe, client=None, actor="reflex", dry_run=None, registry=None) -> dict
run_recipe_id("ensure-stockpile", client=..., dry_run=True) -> dict
```

Result keys: `recipe`, `ok`, `executed`, `dry_run`, `detail`, `calls`,
`intents`, `reads`. Reads always happen (that is what makes a dry run
informative), `executed` counts successful writes, and `ok` is true when the run
completed and either wrote something, planned at least one write, or had no write
steps at all.

## The escape hatch, used sparingly

`center()` and `free_cells()` are registered Python callables rather than
expressions, because occupancy testing and coordinate fallback are genuinely
awkward as data and the plan explicitly allows that escape hatch. Everything else
— including the construction-feasibility check that cancels a blueprint no
colonist could ever build — is expressed as data or delegated to the one
primitive that owns it (`counselor.build()` with its injectable transport).

## What this bought the project

Adding a capability is now a YAML file in `memory/capabilities/recipes/`. There
is no Python to write, no whitelist entry to synchronise, and no way for the new
capability to bypass the policy gate. That is what makes the Phase 5 tool-maker
loop possible: a proposed capability is just another recipe file.
