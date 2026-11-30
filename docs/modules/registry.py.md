# registry.py — SmartRim Capability Registry

**The supported tool surface as data**: one explicit `SmartRimClient` catalog
plus a policy overlay, shared by the reflex actor, recipes, planner, dashboard,
and CLI.

## Why

The in-game mod exposes authenticated JSON-RPC methods, while the Python runtime
uses a stable tool-style interface. `SmartRimClient` publishes that interface as
a code-versioned catalog with argument schemas. The registry merges the catalog
with `memory/capability_policy.yaml`; it does not probe arbitrary methods or
forward unknown names anywhere else.

This keeps the safety boundary explicit: a new mod RPC is unavailable to the
runtime until the adapter publishes a tool for it. Unknown tools fail closed.

## Policy overlay (`memory/capability_policy.yaml`, committed)

```yaml
allow:  [say, set_speed]                       # supported writes that may run live
forbid: [save_game, load_game, return_to_title, main_menu, world_object_action]
```

Effective policy per tool (`policy_for`) — `forbid` is checked **before** the read
convention, so a read-prefixed name cannot sneak past a forbid-listed tool:

| Order | Verdict | Meaning |
|-------|---------|---------|
| 1 | `forbid` | In `forbid`: refuse, whatever else says otherwise |
| 2 | `read` | Name matches the read convention and is present in the supported catalog |
| 3 | `allow` | In `allow`: supported writes may execute |
| 4 | `dry-run` | Everything else: intent only, nothing is sent |

The current adapter publishes two writes, `say` and `set_speed`. Other historical
write names may remain in reflex or planner configuration, but they are absent
from the supported catalog and are rejected as unknown.

## API

| Member | Purpose |
|--------|---------|
| `CapabilityRegistry(tools=None, policy=None, cache_path=None)` | Build from explicit client catalog entries |
| `load(client)` | Refresh from `client.list_tools()`, then write the derived cache |
| `load_cache(policy=None)` | Offline fallback from `runtime/control/catalog.json` |
| `get(name)` / `knows(name)` / `names()` / `__len__()` | Catalog access |
| `policy_for(name)` | `read` \| `allow` \| `dry-run` \| `forbid` |
| `is_read_only(name)` | Read-convention check |
| `tools(policy=None)` / `catalog_summary()` | Filtered specs / compact LLM index |
| `dispatch(name, arguments=None, actor="monitor", client=None)` | Single choke point: runs reads, gates writes by policy |

`dispatch()` never guesses: an unknown tool returns `{"error": "unknown tool"}`,
`forbid` returns `{"error": "forbidden"}`, and `dry-run` returns an intent dict
(`{"dry_run": True, "tool": ..., "arguments": ...}`) without calling the mod.

## Module-level helpers

```python
bootstrap(client, policy_path=None, cache_path=None) -> CapabilityRegistry
get_default() -> CapabilityRegistry | None      # set by bootstrap()
load_policy(path=None) -> {"allow": [...], "forbid": [...]}
is_read_only(name) -> bool                      # delegates to the default registry
```

`bootstrap()` is called once by the monitor and by CLI capability commands when
needed. With no live client and no cache it degrades to an empty registry, which
callers treat as "no policy opinion" rather than silently inventing tools.

## Consumers

- `reflex_actor._policy_decision()` — a forbidden or unknown tool skips an
  action; a `dry-run` tool demotes a live action to a dry run.
- `recipes` — `is_read_only()` decides read vs write for `call:` steps, and
  `validate_recipe()` refuses unknown or forbidden tools and invalid arguments.
- `tasks` — the action vocabulary and dispatch gate for planner tasks.
- `monitor` — bootstraps the explicit catalog at startup so the cache exists for
  offline runs and the dashboard.
- `cli capability` — validates proposals against the supported catalog, or the
  cached one with `--offline`.

## Cache

`runtime/control/catalog.json` (`config.CATALOG_CACHE_FILE`) is derived and
gitignored: delete `runtime/` freely, the next bootstrap reloads the explicit
catalog from `SmartRimClient`.
