# Capability proposals

This directory holds recipes the planner **proposed** but that no human has
reviewed. It is inert: nothing here is loaded by `recipes.load_recipes()`, so a
proposal can never run — not even dry — until it is promoted.

## The loop

1. The planner notices a gap with no capability (`no meditation spot`, and
   anything the shipped recipes do not cover).
2. It asks the LLM for one recipe, in the documented format, using only method
   and capability names from the live SmartRim mod API catalog.
3. The reply is parsed with `recipes.parse_recipe` and validated with
   `recipes.validate_recipe` against the same catalog — unknown tools, unknown
   arguments, missing required arguments and out-of-enum literals are all
   rejected here, not at run time.
4. A valid proposal is written here with a `proposed_by` / `proposed_at` /
   `rationale` / `evidence` header. A proposal whose `policy` is not `dry-run`
   is refused: this loop cannot ship anything live.

## Reviewing

```shell
python -m smartrim.cli capability list                 # what is waiting, valid or not
python -m smartrim.cli capability validate             # every pending file, against the catalog
python -m smartrim.cli capability promote <id>         # -> memory/capabilities/recipes/
python -m smartrim.cli capability promote <id> --allow # ... and flips policy to allow
python -m smartrim.cli capability reject <id> --reason "why"
```

`promote` writes the recipe into `memory/capabilities/recipes/` **with
`policy: dry-run`** unless `--allow` is passed. That is deliberate: promotion
makes a capability *runnable*, not live, and the file an operator then edits is
the same file the engine runs. `reject` keeps the proposal in
`memory/capabilities/rejected/` with the reason recorded, so the next proposer
can see what was already tried and why it was turned down.

Both directories are committed, like the rest of the capability store: a
proposal is a reviewable artifact, not runtime state. Deleting a file from
`pending/` is the same as rejecting it silently.
