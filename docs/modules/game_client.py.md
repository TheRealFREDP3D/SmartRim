# game_client.py — SmartRim Tool-Style Client

`SmartRimClient` adapts the SmartRim in-game mod's authenticated JSON-RPC methods
to the tool-style interface used by the monitor, capability registry, recipes,
dashboard, and CLI. It is the only game transport used by the Python runtime.
See [docs/MOD-API.md](../MOD-API.md) for the wire format and RPC contracts.

## Class

```python
SmartRimClient(
    url: str | None = None,
    delay: float | None = None,
    max_retries: int = 3,
    token: str | None = None,
)
```

The URL defaults to `config.MOD_URL`; the delay defaults to `config.MOD_DELAY`.
Authentication is delegated to `ModClient`.

## Surface

`list_tools()` returns an explicit, code-versioned catalog:

- Reads: `get_status`, `get_conditions`, `list_colonists`, `get_alerts`,
  `get_resources`, `get_research`, `get_map`, `list_zones`, `list_things`,
  `get_pawn`, `get_quest`, `list_architect`, `list_power_grids`, `get_world`,
  `list_wildlife`
- Guarded writes: `say`, `set_speed`

The adapter composes RPCs where necessary. For example, `get_status` combines
`state.summary` with `time.now`, `get_world` combines `state.map` with
`state.factions`, and `list_wildlife` filters `state.things` to pawns.

## Safety behavior

- Read calls map directly to mod RPCs.
- Writes go through `registry.dispatch()` for policy, schema, precondition, and
  audit enforcement.
- `say` maps to `ui.show_message`.
- `set_speed` accepts only `pause` or `unpause` and maps to `time.set_speed`.
- Mod transport failures and JSON-RPC refusals raise `SmartRimError`.
- Unknown tools and unsupported writes fail closed. There is no fallback game
  transport.

## Usage

```python
from smartrim.game_client import SmartRimClient

client = SmartRimClient()
status = client.call_tool("get_status")
colonists = client.call_tool("list_colonists")
client.call_tool("say", {"text": "Food is low"})
```
