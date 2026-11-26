import json
import threading
import time
from typing import Any

import requests

from smartrim import registry


class McpError(Exception):
    """Base exception for MCP client errors."""


class McpClient:
    def __init__(self, url: str, delay: float = 0.15, max_retries: int = 3) -> None:
        self.url = url
        self.id_counter = 0
        self.delay = delay
        self.max_retries = max_retries
        self._last_call = 0.0
        # The monitor hands one client to its background worker while the poll
        # loop keeps using it, so id assignment and throttling must be atomic:
        # an unsynchronized `self.id_counter += 1` puts two in-flight requests
        # on the wire with the same JSON-RPC id.
        self._rpc_lock = threading.Lock()

    def ping(self, timeout: float = 1.5) -> tuple[bool, str | None]:
        """Quick check if MCP server is reachable.

        Returns (True, None) if reachable, or (False, error_message).
        """
        payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "tools/list",
            "params": {},
        }
        try:
            resp = requests.post(self.url, json=payload, timeout=timeout)
            resp.raise_for_status()
            return True, None
        except requests.RequestException as e:
            return False, str(e)

    def list_tools(self, timeout: float = 5.0) -> list[dict[str, Any]]:
        """Fetch the server's tool catalog (MCP tools/list).

        The registry is the single consumer; every tool arrives with its full
        description and input schema, so no hand-maintained list is needed.
        """
        payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "tools/list",
            "params": {},
        }
        resp = requests.post(self.url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            raise McpError(f"tools/list error: {data['error']}")
        return data.get("result", {}).get("tools") or []

    def _throttle(self) -> None:
        now = time.time()
        elapsed = now - self._last_call
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        self._last_call = time.time()

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None,
                  correlation_id: str | None = None) -> dict[str, Any]:
        """Route writes through the central dispatcher; keep reads direct."""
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

    def _call_tool_raw(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._rpc_lock:
            self.id_counter += 1
            payload = {
                "jsonrpc": "2.0",
                "id": self.id_counter,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments or {}},
            }
            self._throttle()
        # The request itself runs outside the lock: a 30s timeout on one call
        # must not stall every other call the sidecar wants to make.
        last_err = None
        max_attempts = self.max_retries if registry.is_read_only(name) else 1
        for attempt in range(max_attempts):
            self._throttle()
            try:
                resp = requests.post(self.url, json=payload, timeout=30)
                resp.raise_for_status()
                result = resp.json()
                if "error" in result:
                    return {"error": result["error"]}
                if "result" in result and "content" in result["result"]:
                    content = result["result"].get("content") or []
                    if not content or not isinstance(content[0], dict) or "text" not in content[0]:
                        return result
                    text = content[0]["text"]
                    try:
                        return json.loads(text)
                    except (json.JSONDecodeError, TypeError):
                        return {"text": text}
                return result
            except (requests.exceptions.RequestException, ValueError) as e:
                last_err = e
                if attempt < max_attempts - 1:
                    time.sleep(0.5 * (attempt + 1))
        raise McpError(f"transport/parse error calling {name}: {last_err}")
