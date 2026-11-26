"""Simple read-only MCP server for RimWorld game state.

This server provides a minimal stdio interface for observing the colony. It
does NOT provide any tools for controlling the colony (no build, order_pawn,
designate, etc.). The legacy unauthenticated HTTP/SSE transport is disabled:
stdio avoids both an exposed network listener and a collision with RimMolt's
default HTTP port.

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

from mcp.server import Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)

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
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_conditions",
        description="Get current game conditions (date, weather, temperature)",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_colonists",
        description="List all colonists with health, mood, jobs",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_alerts",
        description="Get active alerts and letters",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_resources",
        description="Get stockpiled resources and wealth",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="get_research",
        description="Get research status",
        input_schema={"type": "object", "properties": {"list": {"type": "string"}}},
    ),
    Tool(
        name="get_map",
        description="Get map overview (biome, size, name)",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_zones",
        description="List all zones",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_power_grids",
        description="Get power grid status",
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_things",
        description="List things on map with optional filters",
        input_schema={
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
        input_schema={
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
        input_schema={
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
        input_schema={"type": "object", "properties": {}},
    ),
    Tool(
        name="list_wildlife",
        description="List wildlife on map",
        input_schema={"type": "object", "properties": {}},
    ),
]


def _tool_result(result: Any) -> list[TextContent]:
    """Convert a result to MCP tool result format."""
    if isinstance(result, dict) and result.get("error"):
        return [TextContent(type="text", text=json.dumps({"error": result["error"]}))]
    return [TextContent(type="text", text=json.dumps(result, default=str))]


async def _list_tools(
    context: ServerRequestContext, params: PaginatedRequestParams | None
) -> ListToolsResult:
    """List all available read-only tools."""
    return ListToolsResult(tools=TOOLS)


async def _call_tool(
    context: ServerRequestContext, params: CallToolRequestParams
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
                content=[
                    TextContent(type="text", text=json.dumps({"error": f"Unknown tool: {name}"}))
                ],
                is_error=True,
            )

        result_is_error = isinstance(result, dict) and bool(
            result.get("error") or result.get("ok") is False or result.get("success") is False
        )
        return CallToolResult(content=_tool_result(result), is_error=result_is_error)

    except Exception as e:
        logger.exception(f"Tool {name} failed")
        return CallToolResult(
            content=[TextContent(type="text", text=json.dumps({"error": str(e)}))],
            is_error=True,
        )


server = Server(
    "smartrim-readonly",
    on_list_tools=_list_tools,
    on_call_tool=_call_tool,
)


async def run_stdio():
    """Run the MCP server over stdio."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main(argv=None) -> int:
    """Run the stdio server; reject the removed HTTP/SSE transport explicitly."""
    import argparse
    import asyncio

    parser = argparse.ArgumentParser(description="SmartRim Read-Only MCP Server (stdio only)")
    parser.add_argument(
        "--http",
        action="store_true",
        help="legacy HTTP/SSE transport (disabled)",
    )
    args = parser.parse_args(argv)
    if args.http:
        parser.error(
            "the legacy HTTP/SSE transport is disabled; "
            "run this read-only server over stdio instead"
        )

    asyncio.run(run_stdio())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
