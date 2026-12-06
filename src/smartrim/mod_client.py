"""HTTP client for the SmartRim mod API (localhost:8788).

The mod exposes an authenticated JSON-RPC endpoint that operates directly
against the running RimWorld game state.
"""

import threading
import time
from typing import Any
from urllib.parse import urlsplit

import requests

from smartrim import config


class ModError(Exception):
    """Base exception for mod client errors."""


LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def validate_mod_url(url: str) -> str:
    """Return a normalized loopback URL or reject a token-bearing remote target."""
    parts = urlsplit(str(url or "").strip())
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.hostname.lower() not in LOOPBACK_HOSTS
        or parts.username is not None
        or parts.password is not None
    ):
        raise ModError("MOD_URL must be an absolute loopback HTTP(S) URL without credentials")
    return parts.geturl()


READ_METHODS = frozenset({
    "counselor.mode.get",
    "state.summary",
    "state.pawns",
    "state.bills",
    "state.stockpiles",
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
    "mod.health",
    "time.now",
    "counselor.advice.get",
    "counselor.advice.history",
    "counselor.feedback.get",
    "reflex.status",
    "counselor.soft_limits",
    "tasks.get",
    "tasks.player.list",
})


class ModClient:
    def __init__(self, url: str | None = None, delay: float = 0.1, max_retries: int = 3,
                 token: str | None = None) -> None:
        self.url = validate_mod_url(url or config.MOD_URL)
        self.token = config.load_mod_token() if token is None else token.strip()
        self.id_counter = 0
        self.delay = delay
        self.max_retries = max_retries
        self._last_call = 0.0
        self._rpc_lock = threading.Lock()
        # The shared bearer token must never be inherited by a proxy from the
        # environment. A dedicated session also keeps proxy/auth state isolated.
        self._session = requests.Session()
        self._session.trust_env = False

    def _ensure_token(self) -> bool:
        if not self.token:
            self.token = config.load_mod_token()
        return bool(self.token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def ping(self, timeout: float = 3.0) -> tuple[bool, str | None]:
        """Authenticated health check; HTTP 2xx alone is not success."""
        try:
            response = self.call("mod.health", timeout=timeout)
        except (ModError, requests.RequestException, ValueError) as exc:
            return False, str(exc)
        if not response.get("ok"):
            return False, str(response.get("error") or "SmartRim mod health check failed")
        result = response.get("result")
        if not isinstance(result, dict):
            return False, "SmartRim mod health check returned no result"
        return True, None

    def _throttle(self) -> None:
        now = time.time()
        elapsed = now - self._last_call
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_call = time.time()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0,
             correlation_id: str | None = None) -> dict[str, Any]:
        """Call a mod RPC method.

        Returns the parsed JSON-RPC response dict with 'ok', 'result', 'error'.
        """
        if not self._ensure_token():
            raise ModError(f"mod auth token unavailable (expected {config.MOD_TOKEN_FILE})")
        call_params = dict(params or {})
        if correlation_id:
            call_params.setdefault("correlationId", correlation_id)
        with self._rpc_lock:
            self.id_counter += 1
            payload = {
                "jsonrpc": "2.0",
                "id": self.id_counter,
                "method": method,
                "params": call_params,
            }
            self._throttle()

        last_err = None
        # Only read-only RPCs are safe to repeat after an ambiguous timeout.
        attempts = self.max_retries if method in READ_METHODS else 1
        for attempt in range(attempts):
            try:
                with self._rpc_lock:
                    self._throttle()
                    resp = self._session.post(
                        self.url, json=payload, timeout=timeout, headers=self._headers()
                    )
                resp.raise_for_status()
                result = resp.json()
                if not isinstance(result, dict):
                    raise ValueError("JSON-RPC response must be an object")
                if result.get("id") != payload["id"]:
                    raise ValueError("JSON-RPC response id mismatch")
                if result.get("ok") is True and "result" not in result:
                    raise ValueError("JSON-RPC success response is missing result")
                return result
            except (requests.RequestException, ValueError) as e:
                last_err = e
                if attempt < attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
        raise ModError(f"transport error calling {method}: {last_err}")

    def get_mode(self) -> str:
        """Get current counselor mode from mod."""
        resp = self.call("counselor.mode.get")
        if resp.get("ok"):
            return resp.get("result", {}).get("mode", "off")
        return "off"

    def set_mode(self, mode: str) -> bool:
        """Set counselor mode on mod."""
        resp = self.call("counselor.mode.set", {"mode": mode})
        return bool(resp.get("ok"))

    def get_summary(self) -> dict[str, Any] | None:
        """Get colony summary from mod."""
        resp = self.call("state.summary")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def get_pawns(self) -> list[dict[str, Any]]:
        """Get colonist list from mod."""
        resp = self.call("state.pawns")
        if resp.get("ok"):
            return resp.get("result", {}).get("pawns", [])
        return []

    def show_message(self, message: str, msg_type: str = "info") -> bool:
        """Show a message in-game via mod."""
        resp = self.call("ui.show_message", {"message": message, "type": msg_type})
        return bool(resp.get("ok"))

    def select_pawn(self, pawn_name: str) -> bool:
        """Select a pawn in-game via mod."""
        resp = self.call("ui.select_pawn", {"pawn": pawn_name})
        return bool(resp.get("ok"))

    def highlight_thing(self, x: int, z: int) -> bool:
        """Highlight a cell in-game via mod."""
        resp = self.call("ui.highlight_thing", {"x": x, "z": z})
        return bool(resp.get("ok"))

    def get_bills(self) -> list[dict[str, Any]]:
        """Get bills from mod."""
        resp = self.call("state.bills")
        if resp.get("ok"):
            return resp.get("result", {}).get("bills", [])
        return []

    def get_stockpiles(self) -> list[dict[str, Any]]:
        """Get stockpiles from mod."""
        resp = self.call("state.stockpiles")
        if resp.get("ok"):
            return resp.get("result", {}).get("stockpiles", [])
        return []

    def get_quests(self) -> list[dict[str, Any]]:
        """Get quests from mod."""
        resp = self.call("state.quests")
        if resp.get("ok"):
            return resp.get("result", {}).get("quests", [])
        return []

    def get_research(self) -> dict[str, Any] | None:
        """Get research from mod."""
        resp = self.call("state.research")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def get_factions(self) -> list[dict[str, Any]]:
        """Get factions from mod."""
        resp = self.call("state.factions")
        if resp.get("ok"):
            return resp.get("result", {}).get("factions", [])
        return []

    def get_health(self) -> dict[str, Any] | None:
        """Get mod health from mod."""
        resp = self.call("mod.health")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def get_time(self) -> dict[str, Any] | None:
        """Get in-game time from mod."""
        resp = self.call("time.now")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def push_advice(self, message: str, source: str = "counselor", tick: int | None = None,
                    advice_id: str | None = None) -> bool:
        """Push advice to the mod for display in MainTab/Advice Window."""
        params: dict[str, Any] = {"message": message, "source": source}
        if tick is not None:
            params["tick"] = tick
        if advice_id:
            params["adviceId"] = advice_id
        resp = self.call("counselor.advice.push", params)
        return bool(resp.get("ok"))

    def get_advice(self) -> dict[str, Any] | None:
        """Get latest advice from mod."""
        resp = self.call("counselor.advice.get")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def get_advice_history(self, limit: int = 50) -> dict[str, Any] | None:
        """Get recent advice history from mod."""
        resp = self.call("counselor.advice.history", {"limit": limit})
        if resp.get("ok"):
            return resp.get("result")
        return None

    def push_tasks(self, tasks: list[dict[str, Any]], plan: str = "") -> bool:
        """Push task board to the mod for display in the Tasks tab."""
        resp = self.call("tasks.push", {"tasks": tasks, "plan": plan})
        return bool(resp.get("ok"))

    def get_tasks(self) -> dict[str, Any] | None:
        """Get current task board from mod."""
        resp = self.call("tasks.get")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def _raise_if_unsupported_rpc(self, method: str, resp: dict[str, Any]) -> None:
        err = str(resp.get("error") or "")
        if "method not found" in err.lower():
            raise ModError(
                f"{method} is unsupported by the installed SmartRim mod; update the mod to a version with player task RPCs"
            )

    def add_player_task(self, task: dict[str, Any]) -> dict[str, Any] | None:
        """Add a player/counselor task to the mod."""
        resp = self.call("tasks.player.add", {"task": task})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.add", resp)
        return None

    def update_player_task(self, task_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Update a player/counselor task in the mod."""
        resp = self.call("tasks.player.update", {"id": task_id, "patch": patch})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.update", resp)
        return None

    def list_player_tasks(self, state: str | None = None) -> dict[str, Any] | None:
        """List player/counselor tasks from the mod."""
        params: dict[str, Any] = {}
        if state:
            params["state"] = state
        resp = self.call("tasks.player.list", params)
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.list", resp)
        return None

    def accept_player_task(self, task_id: str) -> dict[str, Any] | None:
        resp = self.call("tasks.player.accept", {"id": task_id})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.accept", resp)
        return None

    def reject_player_task(self, task_id: str) -> dict[str, Any] | None:
        resp = self.call("tasks.player.reject", {"id": task_id})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.reject", resp)
        return None

    def dismiss_player_task(self, task_id: str) -> dict[str, Any] | None:
        resp = self.call("tasks.player.dismiss", {"id": task_id})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.dismiss", resp)
        return None

    def rate_player_task(self, task_id: str, rating: str, note: str | None = None) -> dict[str, Any] | None:
        params: dict[str, Any] = {"id": task_id, "rating": rating}
        if note:
            params["note"] = note
        resp = self.call("tasks.player.rate", params)
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.player.rate", resp)
        return None

    def drain_task_events(self, max_events: int = 100) -> dict[str, Any] | None:
        resp = self.call("tasks.events.drain", {"max": max_events})
        if resp.get("ok"):
            return resp.get("result")
        self._raise_if_unsupported_rpc("tasks.events.drain", resp)
        return None

    def record_feedback(self, advice_id: str, rating: str) -> bool:
        """Record player feedback (helpful/harmful/neutral) for advice."""
        resp = self.call("counselor.feedback", {"adviceId": advice_id, "rating": rating})
        return bool(resp.get("ok"))

    def get_feedback(self, advice_id: str) -> str:
        """Get player feedback rating for advice."""
        resp = self.call("counselor.feedback.get", {"adviceId": advice_id})
        if resp.get("ok"):
            return resp.get("result", {}).get("rating", "none")
        return "none"

    def push_alert(self, message: str, alert_type: str = "warning", correlation_id: str | None = None) -> bool:
        """Push a reflex alert to the mod."""
        params = {"message": message, "type": alert_type}
        if correlation_id:
            params["correlationId"] = correlation_id
        resp = self.call("reflex.alert", params)
        return bool(resp.get("ok"))

    def get_reflex_status(self) -> dict[str, Any] | None:
        """Get reflex status from mod."""
        resp = self.call("reflex.status")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def execute_plan(self, actions: list[dict[str, Any]], correlation_id: str | None = None) -> dict[str, Any] | None:
        """Execute a plan of actions on the mod (full_auto mode)."""
        params = {"actions": actions}
        if correlation_id:
            params["correlationId"] = correlation_id
        resp = self.call("counselor.execute_plan", params, correlation_id=correlation_id)
        if resp.get("ok"):
            return resp.get("result")
        return {"error": resp.get("error") or "full-auto plan execution refused"}

    def get_soft_limits(self) -> dict[str, Any] | None:
        """Get soft limits status from mod."""
        resp = self.call("counselor.soft_limits")
        if resp.get("ok"):
            return resp.get("result")
        return None

    def reset_human_input(self) -> bool:
        """Reset human input tracker on mod."""
        resp = self.call("counselor.reset_human_input")
        return bool(resp.get("ok"))