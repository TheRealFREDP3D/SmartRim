# mcp_client.py — MCP JSON-RPC Client

Thin client for the RimMolt MCP server (Model Context Protocol).

## Class: `McpClient`

```python
McpClient(url: str, delay: float = 0.15, max_retries: int = 3)
```

### Methods

| Method | Description |
|--------|-------------|
| `ping(timeout=1.5)` | Quick health check → `(bool, error_msg)` |
| `list_tools(timeout=5.0)` | Fetch the server's tool catalog (MCP `tools/list`) |
| `call_tool(name, arguments)` | Execute MCP tool, return parsed JSON |

### Behavior
- **Throttling**: Enforces `delay` between calls (`_throttle()`)
- **Retries**: The attempt count comes from `registry.is_read_only(name)`
  (`mcp_client.py:85`) — read-only tools retry up to `max_retries` (3), write tools
  try once. There is no hand-maintained tool list here; the registry owns the
  read/write split so a new server tool is classified the moment it appears.
- **Locking**: `id_counter` and the pre-request throttle run under `_rpc_lock` (the
  monitor hands one client to its background worker), while the request itself runs
  outside the lock so a 30s timeout on one call cannot stall every other call.
- **Response parsing**: Extracts `result.content[0].text` and parses as JSON
- **Errors**: Returns `{"error": ...}` for MCP errors; returns the raw result when
  there is no `content[0].text`; raises `McpError` for transport/parse failures

### Exception
```python
class McpError(Exception): ...
```

## Usage
```python
client = McpClient("http://localhost:8787/")
status = client.call_tool("get_status")
colonists = client.call_tool("list_colonists")
```

## Notes
- 108 lines
- The registry (`registry.is_read_only`) is the only source of the read/write
  classification; the old module-level `READ_ONLY_TOOLS` set is gone (it named
  `get_map_info`, a tool the server does not have, and missed ~30 real read-only
  tools).
