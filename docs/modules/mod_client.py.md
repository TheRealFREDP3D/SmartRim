# mod_client.py — SmartRim Mod JSON-RPC Client

`ModClient` is the Python client for the SmartRim in-game mod on
`http://localhost:8788/`. See [docs/MOD-API.md](../MOD-API.md) for the wire format,
authentication, and method catalog.

## Class

```python
ModClient(
    url: str | None = None,
    delay: float = 0.1,
    max_retries: int = 3,
    token: str | None = None,
)
```

The URL defaults to `config.MOD_URL`. The token comes from `token`, then
`SMARTRIM_MOD_TOKEN`, then `config.MOD_TOKEN_FILE` (`~/.smartrim/mod-token.txt` by
default).

## Core methods

| Method | Purpose |
|---|---|
| `ping(timeout=3.0)` | Call `counselor.mode.get`; return `(ok, error)` |
| `call(method, params=None, timeout=30.0, correlation_id=None)` | Send one JSON-RPC request and return the response dict |
| `get_mode()` / `set_mode(mode)` | Read or set counselor mode |
| `get_summary()` / `get_pawns()` | Read colony summary or colonists |
| `get_bills()` / `get_stockpiles()` | Read bills or stockpiles |
| `get_quests()` / `get_research()` / `get_factions()` | Read colony context |
| `get_health()` / `get_time()` | Read mod health or game time |
| `show_message(message, msg_type="info")` | Display an in-game message |
| `select_pawn(pawn_name)` / `highlight_thing(x, z)` | Direct in-game attention |
| `push_advice(...)` / `get_advice()` | Push or read counselor advice |
| `record_feedback(...)` / `get_feedback(...)` | Record or read advice feedback |
| `push_alert(...)` / `get_reflex_status()` | Push or inspect reflex alerts |
| `execute_plan(actions, correlation_id=None)` | Request bounded full-auto plan execution |
| `get_soft_limits()` / `reset_human_input()` | Inspect or reset full-auto deferral state |

## Behavior

- Requests use JSON-RPC 2.0 with an incrementing `id`.
- `_rpc_lock` protects id assignment and throttle bookkeeping.
- `_throttle()` enforces the configured delay between calls.
- Only methods in `READ_METHODS` are retried after ambiguous transport failures;
  write methods are attempted once.
- A correlation id is added as `correlationId` when supplied.
- Transport and parse failures raise `ModError`; JSON-RPC refusals remain in the
  returned response as `{"ok": false, "error": ...}`.

## Usage

```python
from smartrim.mod_client import ModClient

client = ModClient()
summary = client.get_summary()
if summary is None:
    raise RuntimeError("SmartRim mod state is unavailable")
client.show_message(f"Colonists: {summary['colonists']['total']}")
```
