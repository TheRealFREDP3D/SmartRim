"""HTTP client for the SmartRim mod API (localhost:8788).

The mod exposes a JSON-RPC endpoint that mirrors the MCP interface but
operates directly against the running RimWorld game state.
"""

import json
import threading
import time
from typing import Any

import requests

from smartrim import config


class ModError(Exception):
    """Base exception for mod client errors."""


class ModClient:
    def __init__(self, url: str | None = None, delay: float = 0.1, max_retries: int = 3) -> None:
        self.url = url or config.MOD_URL
        self.id_counter = 0
        self.delay = delay
        self.max_retries = max_retries
        self._last_call = 0.0
        self._rpc_lock = threading.Lock()

    def ping(self, timeout: float = 3.0) -> tuple[bool, str | None]:
        """Quick check if mod server is reachable."""
        payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "counselor.mode.get",
            "params": {},
        }
        try:
            resp = requests.post(self.url, json=payload, timeout=timeout)
            resp.raise_for_status()
            return True, None
        except requests.RequestException as e:
            return False, str(e)

    def _throttle(self) -> None:
        now = time.time()
        elapsed = now - self._last_call
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_call = time.time()

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        """Call a mod RPC method.

        Returns the parsed JSON-RPC response dict with 'ok', 'result', 'error'.
        """
        with self._rpc_lock:
            self.id_counter += 1
            payload = {
                "jsonrpc": "2.0",
                "id": self.id_counter,
                "method": method,
                "params": params or {},
            }
            self._throttle()

        last_err = None
        for attempt in range(self.max_retries):
            self._throttle()
            try:
                resp = requests.post(self.url, json=payload, timeout=timeout)
                resp.raise_for_status()
                result = resp.json()
                return result
            except (requests.RequestException, ValueError) as e:
                last_err = e
                if attempt < self.max_retries - 1:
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

    def get_time(self) -> dict[str, Any] | None:
        """Get in-game time from mod."""
        resp = self.call("time.now")
        if resp.get("ok"):
            return resp.get("result")
        return None