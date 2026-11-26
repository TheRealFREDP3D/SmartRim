"""Focused safety and transport tests for the read-only MCP server."""

import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import CallToolRequestParams

from smartrim import simple_mcp_server as simple

ROOT = Path(__file__).resolve().parents[1]
WRITE_TOOLS = {
    "build",
    "designate",
    "equip",
    "order_pawn",
    "pause",
    "resume",
    "save",
    "set_speed",
    "unforbid_all",
}


def test_default_transport_is_stdio():
    with patch.object(simple, "run_stdio", new_callable=AsyncMock) as run_stdio:
        assert simple.main([]) == 0
    run_stdio.assert_awaited_once_with()


def test_legacy_http_transport_is_explicitly_disabled(capsys):
    with patch("asyncio.run") as run, pytest.raises(SystemExit) as exc:
        simple.main(["--http"])
    assert exc.value.code == 2
    assert "legacy HTTP/SSE transport is disabled" in capsys.readouterr().err
    run.assert_not_called()


def test_tool_catalog_is_read_only():
    names = {tool.name for tool in simple.TOOLS}
    assert names
    assert names.isdisjoint(WRITE_TOOLS)
    assert all(tool.input_schema.get("type") == "object" for tool in simple.TOOLS)


def test_unknown_write_tool_fails_closed():
    params = CallToolRequestParams(name="build", arguments={"thingDef": "Steel"})
    result = asyncio.run(simple._call_tool(None, params))
    assert result.is_error is True
    assert "Unknown tool: build" in result.content[0].text


def test_backend_error_is_an_mcp_error_result():
    params = CallToolRequestParams(name="get_status", arguments={})
    with patch.object(simple, "counselor_status", return_value={"error": "offline"}):
        result = asyncio.run(simple._call_tool(None, params))
    assert result.is_error is True
    assert "offline" in result.content[0].text


def test_stdio_server_initializes_and_serves_only_read_only_tools():
    """Exercise a real MCP handshake without requiring a running game."""

    async def probe():
        env = os.environ.copy()
        source = str(ROOT / "src")
        env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "smartrim.simple_mcp_server"],
            cwd=ROOT,
            env=env,
        )
        with anyio.fail_after(20):
            async with (
                stdio_client(params) as (read, write),
                ClientSession(read, write) as session,
            ):
                initialized = await session.initialize()
                assert initialized.server_info.name == "smartrim-readonly"
                listed = await session.list_tools()
                names = {tool.name for tool in listed.tools}
                assert names == {tool.name for tool in simple.TOOLS}
                assert names.isdisjoint(WRITE_TOOLS)
                refused = await session.call_tool("build", arguments={})
                assert refused.is_error is True

    asyncio.run(probe())
