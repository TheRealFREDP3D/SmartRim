"""Capability registry: the game's tool surface, introspected and policy-gated.

RimMolt exposes every tool via MCP ``tools/list`` with a JSON schema. This
module owns that catalog: it fetches it once per process, merges an explicit
policy overlay (``memory/capability_policy.yaml``) and answers the two
questions the rest of the sidecar asks:

- is this tool read-only?   (retry policy in ``mcp_client``)
- may a write run live, run dry, or not at all?   (dispatch gate)

Hand-maintained tool lists rot: the old ``READ_ONLY_TOOLS`` set named a tool
the server does not have (``get_map_info``) and missed ~30 real read-only
tools. The server's catalog is authoritative and self-updating.

Classification is by naming convention (``get_``/``list_``/``read_``/... plus
a few known extras) because RimMolt's catalog carries no machine-readable
read-only annotation; the policy file covers everything the convention misses.
"""

from dataclasses import dataclass

from smartrim import config
from smartrim.logging_config import get_logger

logger = get_logger(__name__)

# Read-only naming convention. Kept intentionally small: any tool whose name
# does not match defaults to the write policy instead (dry-run unless allowed).
READ_PREFIXES = ("get_", "list_", "read_", "inspect_", "search_", "find_")
READ_EXTRAS = frozenset({
    "help", "learning_helper", "entity_codex", "room_graph", "screenshot",
})

POLICY_READ = "read"
POLICY_ALLOW = "allow"
POLICY_DRY = "dry-run"
POLICY_FORBID = "forbid"


def is_read_name(name: str) -> bool:
    """True when a tool name follows the read-only naming convention."""
    return name in READ_EXTRAS or name.startswith(READ_PREFIXES)


def _summarize(description) -> str:
    """One-line summary for LLM context: first sentence, capped."""
    text = " ".join(str(description or "").split())
    if not text:
        return ""
    head = text.split(". ")[0]
    if len(head) > 160:
        head = head[:157].rstrip() + "..."
    return head


@dataclass(frozen=True)
class ToolSpec:
    """One entry of the server's tool catalog."""

    name: str
    description: str
    schema: dict | None = None
    summary: str = ""
    category: str | None = None

    def to_dict(self) -> dict:
        """JSON-ready view (schema omitted: it is large and rarely shown)."""
        return {
            "name": self.name,
            "summary": self.summary,
            "description": self.description,
            "category": self.category,
            "has_schema": bool(self.schema),
        }


class CapabilityRegistry:
    """The introspected tool catalog plus the policy overlay."""

    def __init__(self, tools=None, policy=None, cache_path=None):
        self.cache_path = cache_path or config.CATALOG_CACHE_FILE
        self.allow = set((policy or {}).get("allow") or ())
        self.forbid = set((policy or {}).get("forbid") or ())
        self._tools: dict[str, ToolSpec] = {}
        for raw in tools or []:
            self._add(raw)

    def __len__(self):
        return len(self._tools)

    def knows(self, name: str) -> bool:
        return name in self._tools

    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def _add(self, raw) -> None:
        if not isinstance(raw, dict) or not raw.get("name"):
            return
        name = str(raw["name"])
        self._tools[name] = ToolSpec(
            name=name,
            description=str(raw.get("description") or ""),
            schema=raw.get("inputSchema") if isinstance(raw.get("inputSchema"), dict) else None,
            summary=_summarize(raw.get("description")),
            category=raw.get("category"),
        )

    def load(self, client) -> int:
        """Replace/refresh the catalog from the server and cache it."""
        for raw in client.list_tools() or []:
            self._add(raw)
        self.save_cache()
        return len(self._tools)

    def save_cache(self, path=None):
        path = path or self.cache_path
        if not path:
            return None
        import json
        import os
        from datetime import datetime

        payload = {
            "version": 1,
            "fetched_at": datetime.now().isoformat(),
            "tools": [
                {"name": s.name, "description": s.description,
                 "inputSchema": s.schema, "category": s.category}
                for s in self.tools()
            ],
        }
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=1)
        os.replace(tmp, path)
        return path

    @classmethod
    def load_cache(cls, policy=None, cache_path=None):
        """Build a registry from the derived catalog cache, or None if absent."""
        import json

        path = cache_path or config.CATALOG_CACHE_FILE
        try:
            with open(path, encoding="utf-8") as f:
                payload = json.load(f)
        except (OSError, json.JSONDecodeError):
            return None
        return cls(tools=payload.get("tools") or [], policy=policy, cache_path=path)

    def is_read_only(self, name: str) -> bool:
        return is_read_name(name)

    def policy_for(self, name: str) -> str:
        """The effective policy for one tool name.

        ``forbid`` outranks the read convention: the policy file promises a
        forbid-listed tool is "never callable from the sidecar, whatever else
        says otherwise", and a read-prefixed name used to sneak past it.
        """
        if name in self.forbid:
            return POLICY_FORBID
        if self.is_read_only(name):
            return POLICY_READ
        if name in self.allow:
            return POLICY_ALLOW
        return POLICY_DRY

    def tools(self, policy=None) -> list[ToolSpec]:
        specs = [self._tools[n] for n in sorted(self._tools)]
        if policy is None:
            return specs
        return [s for s in specs if self.policy_for(s.name) == policy]

    def catalog_summary(self) -> list[dict]:
        """Compact index for LLM context: name + one-line summary + policy."""
        return [
            {"name": s.name, "summary": s.summary, "policy": self.policy_for(s.name)}
            for s in self.tools()
        ]

    def dispatch(self, name, arguments=None, actor="monitor", client=None):
        """The single choke point for tool calls made on the sidecar's account.

        Reads run immediately; writes obey the policy overlay:
        allow -> run, dry-run -> intent only (nothing is sent), forbid -> refuse.
        """
        if not self.knows(name):
            return {"error": "unknown tool", "tool": name, "actor": actor}
        policy = self.policy_for(name)
        if policy == POLICY_FORBID:
            return {"error": "forbidden", "tool": name, "policy": policy, "actor": actor}
        if policy == POLICY_DRY:
            return {"dry_run": True, "tool": name, "arguments": arguments or {},
                    "policy": policy, "actor": actor}
        if client is None:
            return {"error": "no client", "tool": name, "actor": actor}
        return client.call_tool(name, arguments or {})


def _policy_names(value) -> list[str]:
    """A policy list, a single name, or nothing -> a clean list of names.

    ``allow: say`` used to iterate into ["s", "a", "y"], silently inventing
    three tool names; a scalar means one tool.
    """
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(n) for n in value if n]


def load_policy(path=None) -> dict:
    """Load the policy overlay; missing/unreadable files yield safe defaults."""
    path = path or config.CAPABILITY_POLICY_FILE
    try:
        import yaml
    except ImportError:  # pragma: no cover - pyyaml is a dependency
        return {"allow": [], "forbid": []}
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, ValueError, yaml.YAMLError):
        # A syntax error in the policy file must not escape: callers (bootstrap,
        # the CLI, the dashboard) only tolerate the safe default.
        return {"allow": [], "forbid": []}
    if not isinstance(data, dict):
        return {"allow": [], "forbid": []}
    return {"allow": _policy_names(data.get("allow")),
            "forbid": _policy_names(data.get("forbid"))}


_DEFAULT: CapabilityRegistry | None = None


def _set_default(reg: CapabilityRegistry | None) -> None:
    global _DEFAULT
    _DEFAULT = reg


def get_default() -> CapabilityRegistry | None:
    return _DEFAULT


def bootstrap(client, policy_path=None, cache_path=None) -> CapabilityRegistry:
    """Load the catalog from the server, falling back to the derived cache.

    Never raises: with no server and no cache the registry simply has no tools
    yet, and the prefix heuristic still classifies retries.
    """
    policy = load_policy(policy_path)
    reg = CapabilityRegistry(policy=policy, cache_path=cache_path)
    try:
        reg.load(client)
        logger.info("capability catalog: %d tools from server", len(reg))
    except Exception as e:  # a catalog fetch must never block startup
        cached = CapabilityRegistry.load_cache(policy=policy, cache_path=cache_path)
        if cached is not None:
            reg = cached
            logger.warning("capability catalog fetch failed (%s); using cached catalog (%d tools)",
                           e, len(reg))
        else:
            logger.warning("capability catalog fetch failed (%s); policies apply after a poll", e)
    _set_default(reg)
    return reg


def is_read_only(name: str) -> bool:
    """Process-wide read-only check (registry knowledge when loaded)."""
    reg = _DEFAULT
    if reg is not None and reg.knows(name):
        return reg.is_read_only(name)
    return is_read_name(name)
