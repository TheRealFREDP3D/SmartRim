"""Simple read-only MCP server for RimWorld game state.

This server replaces the RimMold MCP server with a minimal interface that only
exposes read-only tools for observing the colony. It does NOT provide any
tools for controlling the colony (no build, order_pawn, designate, etc.).

Tools exposed:
- get_status: Full game status including bundled colonists and alerts
- get_conditions: Current game conditions (date, weather, temperature)
- list_colonists: All colonists with health, mood, jobs
- get_alerts: Active alerts and letters
- get_resources: Stockpiled resources and wealth
- get_research: Research status
- get_map: Map overview (biome, size, name)
- list_zones: All zones
- list_power_grids: Power grid status
- list_things: Things on map (with filters)
- inspect_thing: Inspect a thing at coordinates or by ID
- get_area: Area info (terrain, zones, etc.)
- get_world: World info
- list_wildlife: Wildlife on map
"""

import json
import logging
import sys
from typing import Any

from mcp.server import Server
from mcp.server.lowlevel.server import ServerRequestContext
from mcp.server.sse import SseServerTransport
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Mount, Route

from smartrim.counselor import (
    alerts as counselor_alerts,
)
from smartrim.counselor import (
    area as counselor_area,
)
from smartrim.counselor import (
    colonists as counselor_colonists,
)
from smartrim.counselor import (
    conditions as counselor_conditions,
)
from smartrim.counselor import (
    get_map as counselor_get_map,
)
from smartrim.counselor import (
    inspect as counselor_inspect,
)
from smartrim.counselor import (
    power as counselor_power,
)
from smartrim.counselor import (
    research as counselor_research,
)
from smartrim.counselor import (
    resources as counselor_resources,
)
from smartrim.counselor import (
    status as counselor_status,
)
from smartrim.counselor import (
    things as counselor_things,
)
from smartrim.counselor import (
    wildlife as counselor_wildlife,
)
from smartrim.counselor import (
    world as counselor_world,
)
from smartrim.counselor import (
    zones as counselor_zones,
)

logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger(__name__)


TOOLS = [
    Tool(
        name="get_status",
        description="Get full game status including bundled colonists and alerts",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_conditions",
        description="Get current game conditions (date, weather, temperature)",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_colonists",
        description="List all colonists with health, mood, jobs",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_alerts",
        description="Get active alerts and letters",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_resources",
        description="Get stockpiled resources and wealth",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_research",
        description="Get research status",
        inputSchema={"type": "object", "properties": {"list": {"type": "string"}}},
    ),
    Tool(
        name="get_map",
        description="Get map overview (biome, size, name)",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_zones",
        description="List all zones",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_power_grids",
        description="Get power grid status",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_things",
        description="List things on map with optional filters",
        inputSchema={
            "type": "object",
            "properties": {
                "def_name": {"type": "string"},
                "category": {"type": "string"},
                "label": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
                "summary": {"type": "boolean"},
                "confirm": {"type": "boolean"},
                "nearX": {"type": "integer"},
                "nearZ": {"type": "integer"},
            },
        },
    ),
    Tool(
        name="inspect_thing",
        description="Inspect a thing at coordinates or by ID",
        inputSchema={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "z": {"type": "integer"},
                "id": {"type": "string"},
            },
        },
    ),
    Tool(
        name="get_area",
        description="Get area info (terrain, zones, things)",
        inputSchema={
            "type": "object",
            "properties": {
                "minX": {"type": "integer"},
                "minZ": {"type": "integer"},
                "maxX": {"type": "integer"},
                "maxZ": {"type": "integer"},
                "summary": {"type": "boolean"},
                "render": {"type": "string"},
                "layer": {"type": "string"},
                "scale": {"type": "integer"},
            },
            "required": ["minX", "minZ", "maxX", "maxZ"],
        },
    ),
    Tool(
        name="get_world",
        description="Get world info",
        inputSchema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_wildlife",
        description="List wildlife on map",
        inputSchema={"type": "object", "properties": {}},
    ),
]


def _tool_result(result: Any) -> list[TextContent]:
    """Convert a result to MCP tool result format."""
    if isinstance(result, dict) and result.get("error"):
        return [TextContent(type="text", text=json.dumps({"error": result["error"]}))]
    return [TextContent(type="text", text=json.dumps(result, default=str))]


async def _list_tools(
    context: ServerRequestContext, params: Any | None
) -> ListToolsResult:
    """List all available read-only tools."""
    return ListToolsResult(tools=TOOLS)


async def _call_tool(
    context: ServerRequestContext, params: Any
) -> CallToolResult:
    """Handle tool calls - all read-only."""
    name = params.name
    args = params.arguments or {}

    try:
        if name == "get_status":
            result = counselor_status()
        elif name == "get_conditions":
            result = counselor_conditions()
        elif name == "list_colonists":
            result = counselor_colonists()
        elif name == "get_alerts":
            result = counselor_alerts()
        elif name == "get_resources":
            result = counselor_resources()
        elif name == "get_research":
            result = counselor_research(args.get("list"))
        elif name == "get_map":
            result = counselor_get_map()
        elif name == "list_zones":
            result = counselor_zones()
        elif name == "list_power_grids":
            result = counselor_power()
        elif name == "list_things":
            result = counselor_things(
                def_name=args.get("def_name"),
                category=args.get("category"),
                label=args.get("label"),
                limit=args.get("limit", 20),
            )
        elif name == "inspect_thing":
            result = counselor_inspect(
                x=args.get("x"),
                z=args.get("z"),
                thing_id=args.get("id"),
            )
        elif name == "get_area":
            result = counselor_area(
                x1=args["minX"],
                z1=args["minZ"],
                x2=args["maxX"],
                z2=args["maxZ"],
                summary=args.get("summary", False),
                render=args.get("render"),
            )
        elif name == "get_world":
            result = counselor_world()
        elif name == "list_wildlife":
            result = counselor_wildlife()
        else:
            return CallToolResult(
                content=[TextContent(type="text", text=json.dumps({"error": f"Unknown tool: {name}"}))]
            )

        content = _tool_result(result)
        return CallToolResult(content=content)

    except Exception as e:
        logger.exception(f"Tool {name} failed")
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps({"error": str(e)}))]
        )


server = Server(
    "smartrim-readonly",
    on_list_tools=_list_tools,
    on_call_tool=_call_tool,
)

sse = SseServerTransport("/messages/")


async def handle_sse(request):
    """Handle SSE connection."""
    async with sse.connect_sse(request.scope, request.receive, request._send) as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


async def handle_messages(request):
    """Handle POST messages."""
    return await sse.handle_post_message(request.scope, request.receive, request._send)


def create_http_app() -> Starlette:
    """Create the Starlette app for HTTP/SSE transport."""
    return Starlette(
        routes=[
            Route("/sse", handle_sse, methods=["GET"]),
            Route("/messages/", handle_messages, methods=["POST"]),
            Mount("/", app=Response("SmartRim Read-Only MCP Server", media_type="text/plain")),
        ]
    )


async def run_stdio():
    """Run the MCP server over stdio."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


async def run_http(host: str = "localhost", port: int = 8787):
    """Run the MCP server over HTTP/SSE."""
    import uvicorn
    app = create_http_app()
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    await server.serve()


def main():
    """Main entry point - supports stdio (default) or HTTP."""
    import argparse
    parser = argparse.ArgumentParser(description="SmartRim Read-Only MCP Server")
    parser.add_argument("--http", action="store_true", help="Run as HTTP/SSE server")
    parser.add_argument("--host", default="localhost", help="Host for HTTP server")
    parser.add_argument("--port", type=int, default=8787, help="Port for HTTP server")
    args = parser.parse_args()

    import asyncio
    if args.http:
        asyncio.run(run_http(args.host, args.port))
    else:
        asyncio.run(run_stdio())


if __name__ == "__main__":
    main()