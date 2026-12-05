"""SmartRim-native game transport.

The in-game SmartRim mod is the only game boundary used by the sidecar. This
client adapts its authenticated JSON-RPC methods to the tool-style interface
used by the monitor and capability registry, including the same policy,
validation, correlation, and audit gates for writes.
"""

from __future__ import annotations

from typing import Any

from smartrim import config, registry
from smartrim.mod_client import ModClient, ModError


class SmartRimError(Exception):
    """Transport or mod-RPC failure."""


API_VERSION = 3
REQUIRED_METHODS = frozenset({
    "mod.health",
    "state.summary",
    "state.pawns",
    "state.quests",
    "state.research",
    "state.factions",
    "state.alerts",
    "state.map",
    "state.resources",
    "state.zones",
    "state.things",
    "state.architect",
    "state.power",
    "time.now",
    "time.set_speed",
    "ui.show_message",
    # Gameplay write/read surface added in API v3. A v2 mod cannot answer any of
    # these, and a recipe that calls one would fail halfway through a room.
    "game.build",
    "game.designate",
    "game.assign_building",
    "game.do_thing_action",
    "game.draft",
    "game.order_pawn",
    "game.add_bill",
    "game.list_bills",
    "game.rename_zone",
    "game.set_stockpile_filter",
    "game.set_stockpile_priority",
    "game.set_growing_zone",
    "game.set_work_priority",
    "game.set_research",
    "game.manage_gear",
    "game.inspect_thing",
    "game.get_area",
    "game.list_unmanaged_items",
    "game.room_graph",
    "game.get_resource_readout",
    "game.list_windows",
    "game.window_action",
    "game.screenshot",
    "game.save_game",
    "game.read_letter",
    "game.wait_for_event",
})


def _tool(name: str, description: str, properties: dict | None = None,
          required: list[str] | None = None) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
        },
    }


TOOLS = [
    _tool("get_status", "Colony status and day counter"),
    _tool("get_conditions", "Current date, hour, season, and weather"),
    _tool("list_colonists", "Colonists with health, mood, skills, and jobs"),
    _tool("get_alerts", "Active alerts and recent letters"),
    _tool("get_resources", "Stockpiled resource counts"),
    _tool("get_research", "Current and available research projects"),
    _tool("get_map", "Current map metadata"),
    _tool("list_zones", "Stockpiles, growing zones, and other zones"),
    _tool("list_things", "Things on the map", {
        "category": {"type": "string"}, "def_name": {"type": "string"},
        "defName": {"type": "string"}, "def": {"type": "string"},
        "label": {"type": "string"}, "limit": {"type": "integer"},
        "nearX": {"type": "integer"}, "nearZ": {"type": "integer"},
        "radius": {"type": "integer"}, "faction": {"type": "string"},
        "summary": {"type": "boolean"},
    }),
    _tool("get_pawn", "One colonist by stable id or name", {
        "id": {"type": "string"}, "name": {"type": "string"},
    }),
    _tool("get_quest", "Quest list or details", {"id": {"type": ["string", "integer"]}}),
    _tool("list_architect", "Architect categories and buildable designs", {
        "category": {"type": "string"},
    }),
    _tool("list_power_grids", "Power-grid status"),
    _tool("get_world", "World and faction metadata"),
    _tool("list_wildlife", "Wild animals on the map"),
    _tool("say", "Display an in-game message", {"text": {"type": "string"}}, ["text"]),
    _tool("set_speed", "Pause or unpause the game", {"action": {"type": "string"}}, ["action"]),

    # --- gameplay writes -------------------------------------------------
    # These are the tools the shipped recipes and the reflex layer already
    # name. The mod implements each one; the registry still decides whether it
    # may run (see memory/capability_policy.yaml).
    _tool("build", "Place construction blueprints", {
        "def": {"type": "string"},
        "x": {"type": "integer"}, "z": {"type": "integer"},
        "minX": {"type": "integer"}, "minZ": {"type": "integer"},
        "maxX": {"type": "integer"}, "maxZ": {"type": "integer"},
        "fill": {"type": "string", "enum": ["filled", "outline"]},
        "stuff": {"type": "string"}, "rot": {"type": "integer"},
    }, ["def"]),
    _tool("designate", "Apply a game designator to cells or a rectangle", {
        "designator": {"type": "string"},
        "x": {"type": "integer"}, "z": {"type": "integer"},
        "minX": {"type": "integer"}, "minZ": {"type": "integer"},
        "maxX": {"type": "integer"}, "maxZ": {"type": "integer"},
    }, ["designator"]),
    _tool("assign_building", "List, assign, or unassign an assignable building", {
        "id": {"type": "string"}, "building": {"type": "string"},
        "pawn": {"type": "string"},
        "action": {"type": "string", "enum": ["list", "assign", "unassign"]},
    }),
    _tool("do_thing_action", "Run a thing's gizmo action by label", {
        "id": {"type": "string"}, "label": {"type": "string"},
    }, ["id", "label"]),
    _tool("draft", "Draft or undraft colonists", {
        "action": {"type": "string", "enum": ["draft", "undraft"]},
        "ids": {"type": ["string", "array"]},
        "id": {"type": ["string", "array"]},
    }, ["action"]),
    _tool("order_pawn", "List a pawn's orders at a target, or run one", {
        "id": {"type": "string"}, "targetId": {"type": "string"},
        "x": {"type": "integer"}, "z": {"type": "integer"},
        "command": {"type": "string"},
    }, ["id"]),
    _tool("add_bill", "Add a production bill to a work table", {
        "id": {"type": "string"}, "recipe": {"type": "string"},
        "repeatMode": {"type": "string",
                       "enum": ["forever", "repeatCount", "targetCount"]},
        "count": {"type": "integer"}, "targetCount": {"type": "integer"},
    }, ["id", "recipe"]),
    _tool("list_bills", "Bills on one work table, or every table", {
        "id": {"type": "string"},
    }),
    _tool("rename_zone", "Rename a zone", {
        "id": {"type": "integer"}, "name": {"type": "string"},
    }, ["id", "name"]),
    _tool("set_stockpile_filter", "Allow or disallow item categories in a stockpile", {
        "id": {"type": "integer"},
        "allow": {"type": ["string", "array"]},
        "disallow": {"type": ["string", "array"]},
        "disallowAll": {"type": "boolean"},
    }, ["id"]),
    _tool("set_stockpile_priority", "Set a stockpile's storage priority", {
        "id": {"type": "integer"}, "priority": {"type": "string"},
    }, ["id", "priority"]),
    _tool("set_growing_zone", "Choose the plant in a growing zone", {
        "id": {"type": "integer"}, "plant": {"type": "string"},
    }, ["id", "plant"]),
    _tool("set_work_priority", "Set one work type's priority for a colonist", {
        "name": {"type": "string"}, "id": {"type": "string"},
        "workType": {"type": "string"}, "priority": {"type": "integer"},
    }, ["workType", "priority"]),
    _tool("set_research", "Set the current research project", {
        "project": {"type": "string"},
    }, ["project"]),
    _tool("manage_gear", "Order a colonist to equip or wear an item", {
        "id": {"type": "string"}, "name": {"type": "string"},
        "op": {"type": "string", "enum": ["equip", "wear"]},
        "item": {"type": "string"},
    }, ["op", "item"]),
    _tool("inspect_thing", "One thing's details by id or cell", {
        "id": {"type": "string"}, "x": {"type": "integer"}, "z": {"type": "integer"},
    }),
    _tool("get_area", "Render or summarize a map rectangle", {
        "minX": {"type": "integer"}, "minZ": {"type": "integer"},
        "maxX": {"type": "integer"}, "maxZ": {"type": "integer"},
        "render": {"type": "string", "enum": ["summary", "ascii"]},
        "layer": {"type": "string",
                  "enum": ["terrain", "fertility", "zones"]},
        "scale": {"type": "integer", "minimum": 1, "maximum": 32},
        "summary": {"type": "boolean"},
    }),
    _tool("list_unmanaged_items", "Ground items that are not in storage", {
        "limit": {"type": "integer"}, "forbidden": {"type": "boolean"},
        "confirm": {"type": "boolean"},
    }),
    _tool("room_graph", "Rooms, their role, doors, temperature, and reachability", {
        "stats": {"type": "boolean"},
    }),
    _tool("get_resource_readout", "Resource counts in the readout's shape"),
    _tool("list_windows", "Open UI windows"),
    _tool("window_action", "Act on an open UI window", {
        "index": {"type": "integer"}, "close": {"type": "boolean"},
    }, ["index"]),
    _tool("screenshot", "Take a screenshot and return its path", {
        "include_ui": {"type": "boolean"},
        "x": {"type": "integer"}, "z": {"type": "integer"},
        "w": {"type": "integer"}, "h": {"type": "integer"},
    }),
    _tool("save_game", "Save the colony", {"name": {"type": "string"}}),
    _tool("read_letter", "Open a letter", {"id": {"type": "string"}}, ["id"]),
    _tool("wait_for_event", "Run game time until a letter or the limit", {
        "maxGameHours": {"type": "number", "minimum": 0, "maximum": 24},
        "pause": {"type": "string", "enum": ["always", "never", "major"]},
    }),
]


# Tool name -> mod RPC. Every gameplay tool is a thin passthrough; the shape
# checks live in the game, and the policy gate lives in the registry.
_TOOL_RPCS = {
    "build": "game.build",
    "designate": "game.designate",
    "assign_building": "game.assign_building",
    "do_thing_action": "game.do_thing_action",
    "draft": "game.draft",
    "order_pawn": "game.order_pawn",
    "add_bill": "game.add_bill",
    "list_bills": "game.list_bills",
    "rename_zone": "game.rename_zone",
    "set_stockpile_filter": "game.set_stockpile_filter",
    "set_stockpile_priority": "game.set_stockpile_priority",
    "set_growing_zone": "game.set_growing_zone",
    "set_work_priority": "game.set_work_priority",
    "set_research": "game.set_research",
    "manage_gear": "game.manage_gear",
    "inspect_thing": "game.inspect_thing",
    "get_area": "game.get_area",
    "list_unmanaged_items": "game.list_unmanaged_items",
    "room_graph": "game.room_graph",
    "get_resource_readout": "game.get_resource_readout",
    "list_windows": "game.list_windows",
    "window_action": "game.window_action",
    "screenshot": "game.screenshot",
    "save_game": "game.save_game",
    "read_letter": "game.read_letter",
    "wait_for_event": "game.wait_for_event",
}


class SmartRimClient:
    """Tool-style client backed exclusively by the SmartRim mod."""

    catalog_source = "builtin"

    def __init__(self, url: str | None = None, delay: float | None = None,
                 max_retries: int = 3, token: str | None = None) -> None:
        self.mod = ModClient(
            url=url or config.MOD_URL,
            delay=config.MOD_DELAY if delay is None else delay,
            max_retries=max_retries,
            token=token,
        )
        self.url = self.mod.url

    def ping(self, timeout: float = 1.5) -> tuple[bool, str | None]:
        return self.mod.ping(timeout=timeout)

    def verify_api(self, *, require_map: bool = True, timeout: float = 5.0) -> dict:
        """Verify the deployed mod supports the adapter's complete API contract."""
        health = self._rpc("mod.health", timeout=timeout)
        try:
            version = int(health.get("apiVersion") or 0)
        except (TypeError, ValueError) as exc:
            raise SmartRimError("SmartRim mod did not report an API version") from exc
        if version < API_VERSION:
            raise SmartRimError(
                f"SmartRim mod API v{version} is too old; adapter requires v{API_VERSION}"
            )
        capabilities = health.get("capabilities")
        if not isinstance(capabilities, list):
            raise SmartRimError("SmartRim mod health response has no capability list")
        missing = sorted(REQUIRED_METHODS - set(capabilities))
        if missing:
            raise SmartRimError("SmartRim mod is missing RPCs: " + ", ".join(missing))
        if health.get("mainThreadAlive") is not True:
            raise SmartRimError("SmartRim mod main thread is not alive")
        if require_map and health.get("mapLoaded") is not True:
            raise SmartRimError("No colony map is loaded in RimWorld")
        return health

    def list_tools(self, timeout: float = 5.0) -> list[dict]:
        # The supported surface is explicit and versioned in code. Startup and
        # launcher preflight call verify_api() before this catalog is trusted.
        return [dict(tool) for tool in TOOLS]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None,
                  correlation_id: str | None = None) -> dict[str, Any]:
        current = registry.get_default()
        if current is not None and current.knows(name):
            if current.policy_for(name) == registry.POLICY_READ:
                return self._call_tool_raw(name, arguments)
        elif registry.is_read_only(name):
            return self._call_tool_raw(name, arguments)
        actor, human, context_correlation = registry.current_action()
        reg = registry.ensure_default(self)
        return reg.dispatch(
            name,
            arguments,
            actor=actor,
            client=self,
            human=human,
            correlation_id=correlation_id or context_correlation,
        )

    def _rpc(self, method: str, params: dict | None = None, *, timeout: float = 30.0) -> dict:
        try:
            response = self.mod.call(method, params, timeout=timeout)
        except ModError as exc:
            raise SmartRimError(str(exc)) from exc
        if not isinstance(response, dict) or not response.get("ok"):
            error = response.get("error") if isinstance(response, dict) else None
            if isinstance(error, dict):
                error = error.get("message") or error.get("code") or error
            raise SmartRimError(str(error or f"SmartRim RPC failed: {method}"))
        result = response.get("result")
        if not isinstance(result, dict):
            raise SmartRimError(f"SmartRim RPC {method} returned no object result")
        return dict(result)

    def push_advice(self, message: str, source: str = "counselor", tick: int | None = None,
                    advice_id: str | None = None) -> dict[str, Any]:
        """Push advice to the mod's counselor advice window/history."""
        params: dict[str, Any] = {"message": message, "source": source}
        if tick is not None:
            params["tick"] = tick
        if advice_id:
            params["adviceId"] = advice_id
        return self._rpc("counselor.advice.push", params)

    def push_tasks(self, tasks: list[dict[str, Any]], plan: str = "") -> dict[str, Any]:
        """Push the planner task board snapshot to the mod's Tasks tab."""
        return self._rpc("tasks.push", {"tasks": tasks, "plan": plan})

    def get_tasks(self) -> dict[str, Any]:
        """Get merged task board from the mod."""
        return self._rpc("tasks.get")

    def add_player_task(self, task: dict[str, Any]) -> dict[str, Any]:
        """Add a player/counselor task."""
        return self._rpc("tasks.player.add", {"task": task})

    def update_player_task(self, task_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Update a player/counselor task."""
        return self._rpc("tasks.player.update", {"id": task_id, "patch": patch})

    def list_player_tasks(self, state: str | None = None) -> dict[str, Any]:
        """List player/counselor tasks."""
        params: dict[str, Any] = {}
        if state:
            params["state"] = state
        return self._rpc("tasks.player.list", params)

    def accept_player_task(self, task_id: str) -> dict[str, Any]:
        return self._rpc("tasks.player.accept", {"id": task_id})

    def reject_player_task(self, task_id: str) -> dict[str, Any]:
        return self._rpc("tasks.player.reject", {"id": task_id})

    def dismiss_player_task(self, task_id: str) -> dict[str, Any]:
        return self._rpc("tasks.player.dismiss", {"id": task_id})

    def rate_player_task(self, task_id: str, rating: str, note: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"id": task_id, "rating": rating}
        if note:
            params["note"] = note
        return self._rpc("tasks.player.rate", params)

    def drain_task_events(self, max_events: int = 100) -> dict[str, Any]:
        return self._rpc("tasks.events.drain", {"max": max_events})

    @staticmethod
    def _percent(value: Any) -> Any:
        try:
            return round(float(value) * 100, 1)
        except (TypeError, ValueError):
            return value

    def _colonists(self) -> list[dict]:
        payload = self._rpc("state.pawns")
        colonists = []
        for pawn in payload.get("pawns") or []:
            if not isinstance(pawn, dict):
                continue
            row = dict(pawn)
            row["health"] = self._percent(row.get("health"))
            row["mood"] = self._percent(row.get("mood"))
            colonists.append(row)
        return colonists

    def _call_game(self, method: str, params: dict, *, timeout: float = 30.0) -> dict:
        """Run one gameplay RPC, keeping the mod's refusal as a result.

        A rejected placement or a missing pawn is an *answer* the caller needs
        (the reason goes into the audit trail and the reflex log), not a
        transport failure, so it is returned as ``{"ok": False, "error": ...}``
        instead of raised.
        """
        try:
            return self._rpc(method, params, timeout=timeout)
        except SmartRimError as exc:
            return {"ok": False, "error": str(exc)}

    def _call_tool_raw(self, name: str, arguments: dict[str, Any] | None = None) -> dict:
        args = dict(arguments or {})
        if name == "get_status":
            summary = self._rpc("state.summary")
            conditions = self._rpc("time.now")
            colonists = self._colonists()
            alerts = self._rpc("state.alerts")
            tick = int(conditions.get("tick") or summary.get("tick") or 0)
            status = {
                "loaded": True,
                "programState": "Playing",
                "colonistCount": len(colonists),
                "daysPassed": tick // 60000,
                "tick": tick,
                "date": conditions.get("date") or summary.get("date"),
                "difficulty": summary.get("difficulty") or summary.get("difficultyLabel"),
                "storyteller": summary.get("storyteller") or summary.get("storytellerLabel"),
                "biome": summary.get("biome"),
                "colonyName": summary.get("colonyName") or summary.get("name"),
                "mapName": summary.get("mapName") or summary.get("name"),
                "wealthTotal": summary.get("wealthTotal") or 0,
                "dangerByMap": summary.get("dangerByMap") or summary.get("danger") or {},
                "paused": conditions.get("paused"),
                "timeSpeed": conditions.get("timeSpeed"),
                "bundled": {
                    "list_colonists": {"colonists": colonists},
                    "get_alerts": alerts,
                    "get_conditions": conditions,
                },
            }
            return status
        if name == "get_conditions":
            conditions = self._rpc("time.now")
            conditions.setdefault("seasonLabel", conditions.get("season"))
            weather = conditions.get("weather")
            if isinstance(weather, str):
                conditions["weather"] = {
                    "current": weather,
                    "defName": conditions.get("weatherDefName"),
                }
            temperature = conditions.get("temperature")
            if isinstance(temperature, (int, float)):
                conditions["temperature"] = {"outdoorC": temperature}
            elif temperature is None and conditions.get("outdoorTemperatureC") is not None:
                conditions["temperature"] = {"outdoorC": conditions["outdoorTemperatureC"]}
            return conditions
        if name == "list_colonists":
            return {"colonists": self._colonists()}
        if name == "get_resources":
            return self._rpc("state.resources")
        if name == "get_research":
            return self._rpc("state.research")
        if name == "get_alerts":
            return self._rpc("state.alerts")
        if name == "get_map":
            return self._rpc("state.map")
        if name == "list_zones":
            return {"zones": self._rpc("state.zones").get("zones") or []}
        if name == "list_things":
            return self._rpc("state.things", args)
        if name == "get_pawn":
            ident = args.get("id") or args.get("name")
            for pawn in self._colonists():
                if ident in (pawn.get("id"), pawn.get("thingId"), pawn.get("ThingID"), pawn.get("name")):
                    return pawn
            return {"error": f"pawn not found: {ident}"}
        if name == "get_quest":
            quests = self._rpc("state.quests").get("quests") or []
            ident = args.get("id")
            if ident is None:
                return {"quests": quests}
            for quest in quests:
                if str(quest.get("id")) == str(ident):
                    return quest
            return {"error": f"quest not found: {ident}"}
        if name == "list_architect":
            return self._rpc("state.architect", args)
        if name == "list_power_grids":
            payload = self._rpc("state.power")
            return {"grids": payload.get("grids") or [], **payload}
        if name == "get_world":
            return {**self._rpc("state.map"), "factions": self._rpc("state.factions").get("factions") or []}
        if name == "list_wildlife":
            payload = self._rpc("state.things", {"category": "pawn", "limit": 200})
            animals = []
            for thing in payload.get("things") or []:
                if thing.get("isAnimal") is True or (
                    thing.get("isAnimal") is None and thing.get("faction") in (None, "none")
                ):
                    animals.append(thing)
            return {"animals": animals}
        if name == "say":
            text = str(args.get("text", ""))
            result = self._rpc("ui.show_message", {"message": text, "type": "info"})
            if result.get("queued") is not True:
                raise SmartRimError("SmartRim mod did not acknowledge the queued message")
            return {**result, "queued": True, "shown": True, "chars": len(text)}
        if name == "set_speed":
            action = str(args.get("action") or "").lower()
            if action not in ("pause", "unpause"):
                return {"error": "set_speed action must be pause or unpause"}
            result = self._rpc("time.set_speed", {"action": action})
            paused = result.get("paused")
            speed = result.get("timeSpeed")
            if not isinstance(paused, bool) or not isinstance(speed, str):
                raise SmartRimError("SmartRim mod returned an invalid pause result")
            if action == "pause" and speed.lower() != "paused":
                raise SmartRimError("SmartRim mod did not select pause speed")
            if action == "unpause" and speed.lower() == "paused":
                raise SmartRimError("SmartRim mod did not restore a running speed")
            return result
        rpc = _TOOL_RPCS.get(name)
        if rpc is not None:
            if name == "save_game" and not args.get("name"):
                args.pop("name", None)
            timeout = 300.0 if name == "wait_for_event" else 30.0
            result = self._call_game(rpc, args, timeout=timeout)
            if name == "screenshot" and any(key in args for key in ("x", "z", "w", "h")):
                # The mod captures the whole screen; region framing was dropped
                # with the old transport. Say so instead of pretending.
                result = {**result, "region_ignored": True,
                          "note": "region framing is unsupported; captured the full screen"}
            return result
        return {"error": f"unsupported SmartRim tool: {name}"}
