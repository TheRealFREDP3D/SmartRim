# SmartRim — The Tool-Maker Loop (Phase 5)

## The idea

The board can only run capabilities that exist. When it finds a gap it cannot
act on — no meditation spot, no research bench, a need nobody anticipated — the
old answer was "say it to the human and wait". The tool-maker loop asks instead:
**can we propose a capability for this?**

A proposal is a recipe the planner wrote that has not been reviewed. It is
inert by construction. The loop's value is that proposing is cheap and reviewing
is honest.

## The path, end to end

1. **Detect.** `situation.infra_gaps()` plus the board's own gaps produce a task
   whose `action` is empty — a gap with no capability.
2. **Propose.** `capability_store.propose(gap, registry, generate)` builds a
   prompt containing the recipe format, the read-only sources, the raw-string
   rule, the gap, the existing recipe ids, and up to 60 tool names with their
   policy and one-line summary.
3. **Parse.** The reply's YAML is pulled out of a code fence if present and
   parsed by `recipes.parse_recipe()` — the *same* parser the recipe loader
   uses, so a proposal and a shipped recipe are held to identical shape rules.
4. **Validate.** `recipes.validate_recipe()` runs against the live catalog:
   unknown tools, unknown arguments, missing required arguments and out-of-enum
   literals are all rejected here, not at run time.
5. **Park.** A valid proposal is written to `memory/capabilities/pending/` with
   a `proposed_by` / `proposed_at` / `rationale` / `evidence` header. Nothing
   loads that directory, so nothing runs.
6. **Human review.** `python -m smartrim.cli capability list|validate|promote|reject`.
7. **Promotion.** `promote` moves the file into `memory/capabilities/recipes/`
   **with `policy: dry-run` unless `--allow` is passed**, never overwrites an
   existing recipe id, and strips the proposal-only headers.
8. **Only then** does the capability exist — and even then it does nothing live
   until its policy is flipped to `allow`.

## What is refused

Every failure returns `(False, detail, None)`; none is raised, because a bad
proposal is normal and the loop must keep running.

| Condition | Detail |
|---|---|
| No LLM configured | `no LLM configured` |
| Provider outage | `llm: <error>` |
| Reply has no recipe | `llm returned no recipe` |
| Unparseable YAML | `unparseable: <error>` |
| Schema violation | `does not validate: ...` |
| `policy: allow` | `policy must be dry-run` |
| Same id already pending | `<file> is already pending` |

The `policy: allow` refusal is the important one: **this loop cannot ship
anything live.** No model reply can make a capability executable; only an
operator command plus a policy flip can.

## Rejection is recorded

`reject` keeps the proposal in `memory/capabilities/rejected/` with
`# reason: ...` appended, and the loop checks *pending* against the evidence key
before proposing again — so a reviewed-and-rejected idea does not come back on
the next restart. The rejected directory is the memory of what was already
tried and why.

## The CLI surface

```shell
python -m smartrim.cli capability list [--offline]      # what is waiting, valid or not
python -m smartrim.cli capability validate              # every pending file vs the catalog
python -m smartrim.cli capability promote <id>          # -> recipes/ as dry-run
python -m smartrim.cli capability promote <id> --allow  # ... and flips policy to allow
python -m smartrim.cli capability reject <id> --reason "too expensive for day 3"
```

`--offline` validates against the cached catalog
(`runtime/control/catalog.json`) so a proposal can be reviewed without a running
game. Exit codes: `0` on success, `1` on failure or when `validate` finds an
invalid proposal.

## Why this is the interesting part

The tool-maker loop closes the distance between *noticing a need* and *having a
skill*, without ever shortening the distance between *having a skill* and *being
trusted with it*. The agent can now extend its own repertoire; the human still
decides what runs. That is the same trade the rest of the architecture makes,
one level up.
