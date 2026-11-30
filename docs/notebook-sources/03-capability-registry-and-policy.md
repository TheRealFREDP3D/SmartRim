# SmartRim — The Capability Registry and Policy Overlay

## The problem it solves

Before the registry, "what the sidecar is allowed to do" lived in a Python
constant (`READ_ONLY_TOOLS`) that had to be updated by hand every time the mod
changed. It was already stale. Worse, the *only* way to give the agent a new
ability was to write Python, which meant every new capability touched the
whitelist, the CLI, the dashboard and the reflex table.

The registry inverts that: **the game's tool surface is data.**

## How it is built

1. At monitor startup (and on demand) the client reads the SmartRim mod capability catalog.
2. Each entry becomes a `ToolSpec`: name, description, JSON schema, and a
   one-line summary.
3. `memory/capability_policy.yaml` is loaded and overlaid.
4. The merged catalog is cached to `runtime/control/catalog.json` — derived and
   gitignored, so it can be deleted freely.

From then on, every component asks the registry rather than guessing:

```python
reg = registry.bootstrap(client)
reg.policy_for("build")        # "allow"
reg.policy_for("save_game")    # "forbid"
reg.policy_for("designate")    # "dry-run"
reg.knows("add_bill")          # True
reg.dispatch("add_bill", {...}, actor="planner", client=client)
```

## The policy overlay file

```yaml
# memory/capability_policy.yaml (committed)
allow:  [add_bill, build, designate, set_research, set_work_priority, ...]
forbid: [save_game, load_game, return_to_title, main_menu]
```

12 tools are allowed to write, 5 are forbidden (session-level operations that
would end or replace a run), and the remaining 49 writable tools are dry-run —
their intents are recorded and nothing is sent. Reads (48) are always allowed.

The allow list is short on purpose. Being *on* the list is a decision an operator
makes explicitly, not a default the system drifts into.

## Why reads are classified by naming convention

`get_*`, `list_*`, `read_*`, `inspect_*`, `search_*`, `find_*`, plus a small set
of named tools (`help`, `learning_helper`, `entity_codex`, `room_graph`,
`screenshot`), are reads. That convention is what keeps the registry honest: when
the mod adds `list_gravship_engines`, it is immediately readable and immediately
*not* writable, with no code change at all.

An unknown tool is never allowed by default. `dispatch()` returns
`{"error": "unknown tool"}` rather than forwarding the call.

## What dispatch() actually does

```python
def dispatch(self, name, arguments=None, actor="monitor", client=None):
    if not self.knows(name):
        return {"error": "unknown tool", "tool": name, "actor": actor}
    policy = self.policy_for(name)
    if policy == POLICY_FORBID:
        return {"error": "forbidden", "tool": name, "policy": policy, ...}
    if policy == POLICY_DRY:
        return {"dry_run": True, "tool": name, "arguments": ..., ...}
    if client is None:
        return {"error": "no client", "tool": name, "actor": actor}
    return client.call(name, arguments or {})
```

Note the ordering: unknown → forbidden → dry-run → allowed. A write can only
reach the client through the last branch, which requires both a policy of
`allow` *and* an injected client. Calling `dispatch()` without a client is a
no-op by construction, which is what makes tests and offline tooling safe.

## Consumers

| Consumer | What it asks the registry |
|---|---|
| `reflex_actor` | Is this action's tool forbidden? Is it dry-run? (a dry-run tool *demotes* a live action to a dry run) |
| `recipes` | Is a `call` step read-only or a write? Validation of unknown/forbidden tools and argument schemas |
| `tasks` | The action vocabulary (allowed + dry-run tools + recipe ids) and the dispatch gate for planner tasks |
| `monitor` | Bootstraps the catalog at startup so the cache exists for offline runs |
| `cli capability` | Validates proposals against the live catalog, or the cached one with `--offline` |

## Explicit contracts (what the registry guarantees)

The adapter publishes a bounded, code-versioned catalog instead of forwarding
arbitrary method names. Current contracts include:

- **`list_things` validates its filters.** `state.things` rejects unknown
  categories, invalid limits, unmatched near coordinates, and out-of-bounds
  coordinates rather than silently returning the whole map.
- **`list_colonists` carries stable identity and position.** `state.pawns`
  includes `id`/`ThingID`, `x`, `z`, drafting state, skills, and top skills, so
  spatial recipes no longer need to guess a colonist location.
- **New RPCs are opt-in at the adapter boundary.** A mod method that is not yet
  published by `SmartRimClient` is unknown to the registry and fails closed.

The schema is the contract, and the registry is the only component that applies
it before dispatch.
