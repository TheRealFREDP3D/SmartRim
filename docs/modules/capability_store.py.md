# capability_store.py — Capability Proposals

**The tool-maker loop: proposals in, one human gate, recipes out.**

A proposal is a recipe the planner wrote that has not been reviewed. It lives in
`memory/capabilities/pending/`, is schema-validated against the live tool
catalog, and is inert until an operator promotes it. There is no path from the
LLM to a live action that does not pass through a human and a policy flip.

## Files
| Path | Role |
|---|---|
| `memory/capabilities/pending/` | Proposals awaiting review (committed) |
| `memory/capabilities/rejected/` | Rejected proposals with their reason (committed) |
| `memory/capabilities/recipes/` | Where a promoted proposal lands (`config.RECIPES_DIR`) |

Both directories are read through `config.CAPABILITY_PENDING_DIR` /
`config.CAPABILITY_REJECTED_DIR` at call time, so tests and installs can point
them elsewhere without an import-time constant.

## API
```python
list_proposals(directory=None) -> list[Proposal]
find_proposal(id, directory=None) -> Proposal | None
validate(proposal, registry=None) -> list[str]        # recipes.validate_recipe
promote(id, registry=None, allow=False) -> (ok, detail)
reject(id, reason="") -> (ok, detail)
propose(gap, registry=None, generate=None) -> (ok, detail, path)
build_proposal_prompt(gap, catalog_summary, existing_recipes) -> str
```

`Proposal` carries the parsed recipe plus the parse errors, the rationale, the
evidence key, and the proposal header. `ok` means "parsed and no errors".

## Promote
- Validate against the live catalog first; an invalid proposal is refused with
  the reasons.
- Write to the recipe store as `policy: dry-run` unless `allow=True` — making a
  capability runnable is not the same as making it live.
- Never overwrite an existing recipe id.
- Strip proposal-only headers (`proposed_by`, `proposed_at`, `rationale`,
  `evidence`): a shipped recipe describes behaviour, not its review history.
- Remove the pending file on success.

## Reject
Keep the file in `rejected/` with `# rejected at <ts>` and `# reason: ...`
appended. A proposal that does not parse cannot be rejected as a recipe (there is
nothing to preserve) — delete it.

## Propose
`build_proposal_prompt()` sends the recipe format, the read-only sources, the
raw-string-literal rule, the gap, the existing recipe ids, and up to 60 tool
names with their policy and one-line summary. The reply's YAML is extracted from
a code fence if present, then parsed and validated exactly like a shipped file.

Refusals (all returned as `(False, detail, None)`, never raised):

| Condition | Detail |
|---|---|
| No LLM configured | `no LLM configured` |
| Provider outage | `llm: <error>` |
| Reply has no recipe | `llm returned no recipe` |
| Unparseable YAML | `unparseable: <error>` |
| Schema violation | `does not validate: ...` |
| `policy: allow` | `policy must be dry-run` |
| Same id already pending | `<file> is already pending` |

The monitor calls this from `_submit_proposals` for gaps whose `action` is
empty, once per gap per process, off the poll loop. The gap's evidence key is
checked against `pending/` first, so a reviewed-and-rejected gap is not proposed
again on the next restart.

## CLI
```shell
python -m smartrim.cli capability list [--offline]
python -m smartrim.cli capability validate
python -m smartrim.cli capability promote <id> [--allow]
python -m smartrim.cli capability reject <id> --reason "why"
```
`--offline` skips live SmartRim mod discovery and validates against the cached
capability catalog (`runtime/control/catalog.json`). Exit codes: `0` success, `1`
failure or an invalid proposal found by `validate`.

## Tests
`tests/test_capability_store.py` (33 tests): parsing, validation, promote
(dry-run default, explicit `--allow`, no overwrite, header stripping), reject
(with/without reason), propose (all refusal paths, no overwrite, LLM outage),
and the CLI subcommands.
