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


API_VERSION = 2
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
]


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
        return {"error": f"unsupported SmartRim tool: {name}"}
