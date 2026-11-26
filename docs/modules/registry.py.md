# registry.py — Introspected Capability Registry

**The game's tool surface as data**: one `tools/list` snapshot plus a policy
overlay, shared by the reflex actor, recipes, and (Phase 4) the planner.

## Why
RimMolt answers `tools/list` with a version-dependent set of tools, each carrying
a JSON schema and an LLM-facing description. Hardcoding a subset meant a hand-rotted allow-list
(`READ_ONLY_TOOLS`, already stale) and new tools never being reachable. The
registry reads the catalog instead. The catalog's own `category` field is `null`
for every tool in the cache (`runtime/control/catalog.json`), so no category count
is verifiable — tools are classified by name, not by category.

## Policy overlay (`memory/capability_policy.yaml`, committed)
```yaml
allow:   [build, designate, add_bill, set_research, ...]   # writes that may run live
forbid:  [save_game, load_game, return_to_title, main_menu] # session-level ops
```
Effective policy per tool (`policy_for`) — `forbid` is checked **before** the read
convention, so a read-prefixed name cannot sneak past a forbid-listed tool:

| Order | Verdict | Meaning |
|-------|---------|---------|
| 1 | `forbid` | In `forbid` (`memory/capability_policy.yaml`): refuse, whatever else says otherwise |
| 2 | `read` | Name matches the read convention (`get_/list_/read_/inspect_/search_/find_`, plus `help`, `learning_helper`, `entity_codex`, `room_graph`, `screenshot`) — always allowed |
| 3 | `allow` | In `allow`: writes may execute |
| 4 | `dry-run` | Everything else: intent only, nothing is sent |

Catalog size and policy counts are discovered at runtime; they intentionally are
not hard-coded in documentation because RimMolt updates and local policy changes
alter them.

Reads are classified by naming convention, not by hand: that is what keeps the
registry honest when the server adds tools.

## API
| Member | Purpose |
|--------|---------|
| `CapabilityRegistry(tools=None, policy=None, cache_path=None)` | Build from raw catalog entries (`tools/list` shape) |
| `load(client)` | Refresh from the server, then write the derived cache |
| `load_cache(policy=None)` | Offline fallback from `runtime/control/catalog.json` |
| `get(name)` / `knows(name)` / `names()` / `__len__` | Catalog access |
| `policy_for(name)` | `read` \| `allow` \| `dry-run` \| `forbid` |
| `is_read_only(name)` | Read-convention check |
| `tools(policy=None)` / `catalog_summary()` | Filtered specs / compact LLM index |
| `dispatch(name, arguments=None, actor="monitor", client=None)` | The single choke point: runs reads, gates writes by policy |

`dispatch()` never guesses: an unknown tool returns `{"error": "unknown tool"}`,
`forbid` returns `{"error": "forbidden"}`, and `dry-run` returns an intent dict
(`{"dry_run": True, "tool": ..., "arguments": ...}`) without calling the server.

## Module-level helpers
```python
bootstrap(client, policy_path=None, cache_path=None) -> CapabilityRegistry
get_default() -> CapabilityRegistry | None      # set by bootstrap()
load_policy(path=None) -> {"allow": [...], "forbid": [...]}
is_read_only(name) -> bool                      # delegates to the default registry
```

`bootstrap()` is called once by the monitor (and by `recipes`/reflex when they
need it); with no server and no cache it degrades to an empty registry, which
callers treat as "no policy opinion" rather than a failure.

## Consumers
- `reflex_actor._policy_decision()` — a forbidden tool skips an action; a
  `dry-run` tool demotes a live action to a dry run.
- `recipes` — `is_read_only()` decides read vs write for `call:` steps, and
  `validate_recipe()` refuses unknown or forbidden tools and unknown/required
  arguments (including out-of-enum literals).
- `monitor` — bootstraps the catalog at startup so the cache exists for offline
  runs and the dashboard.

## Cache
`runtime/control/catalog.json` (`config.CATALOG_CACHE_FILE`) is derived and
gitignored: delete `runtime/` freely, the next bootstrap re-fetches.
