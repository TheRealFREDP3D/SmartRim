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

import contextlib
import contextvars
import uuid
from dataclasses import dataclass

from smartrim import action_audit, action_controls, config
from smartrim.logging_config import get_logger

logger = get_logger(__name__)

_ACTOR = contextvars.ContextVar("smartrim_action_actor", default="mcp")
_HUMAN = contextvars.ContextVar("smartrim_action_human", default=False)
_CORRELATION_ID = contextvars.ContextVar("smartrim_action_correlation_id", default=None)


@contextlib.contextmanager
def action_context(actor="mcp", *, human=False, correlation_id=None):
    """Tag low-level calls made by one high-level action or CLI command."""
    actor_token = _ACTOR.set(actor)
    human_token = _HUMAN.set(bool(human))
    correlation_token = _CORRELATION_ID.set(correlation_id)
    try:
        yield
    finally:
        _CORRELATION_ID.reset(correlation_token)
        _HUMAN.reset(human_token)
        _ACTOR.reset(actor_token)


def current_action() -> tuple[str, bool, str | None]:
    return _ACTOR.get(), _HUMAN.get(), _CORRELATION_ID.get()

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


def validate_tool_arguments(spec: ToolSpec | None, arguments) -> list[str]:
    """Validate the JSON-Schema subset used by RimMolt tool arguments."""
    if not isinstance(arguments, dict):
        return ["arguments must be an object"]
    if spec is None or not isinstance(spec.schema, dict):
        return []
    schema = spec.schema
    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    required = schema.get("required")
    required = required if isinstance(required, list) else []
    errors = [f"missing required argument: {key}" for key in required if key not in arguments]
    if schema.get("additionalProperties") is False:
        errors.extend(
            f"unknown argument: {key}" for key in arguments if key not in properties
        )

    def type_ok(value, expected):
        if expected == "object":
            return isinstance(value, dict)
        if expected == "array":
            return isinstance(value, list)
        if expected == "string":
            return isinstance(value, str)
        if expected == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        if expected == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if expected == "boolean":
            return isinstance(value, bool)
        if expected == "null":
            return value is None
        return True

    for key, value in arguments.items():
        rule = properties.get(key)
        if not isinstance(rule, dict):
            continue
        expected = rule.get("type")
        expected_types = expected if isinstance(expected, list) else [expected]
        if expected is not None and not any(type_ok(value, item) for item in expected_types):
            errors.append(f"{key} must be {'|'.join(str(t) for t in expected_types)}")
            continue
        if "enum" in rule and value not in rule["enum"]:
            errors.append(f"{key} must be one of {rule['enum']}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in rule and value < rule["minimum"]:
                errors.append(f"{key} must be >= {rule['minimum']}")
            if "maximum" in rule and value > rule["maximum"]:
                errors.append(f"{key} must be <= {rule['maximum']}")
        if isinstance(value, str):
            if "minLength" in rule and len(value) < rule["minLength"]:
                errors.append(f"{key} is shorter than {rule['minLength']}")
            if "maxLength" in rule and len(value) > rule["maxLength"]:
                errors.append(f"{key} is longer than {rule['maxLength']}")
        if isinstance(value, list):
            if "minItems" in rule and len(value) < rule["minItems"]:
                errors.append(f"{key} has fewer than {rule['minItems']} items")
            if "maxItems" in rule and len(value) > rule["maxItems"]:
                errors.append(f"{key} has more than {rule['maxItems']} items")
    return errors


def _normalize_tool_result(raw, *, tool, arguments, actor, policy, correlation_id):
    data = dict(raw) if isinstance(raw, dict) else {"value": raw}
    failed = bool(data.get("error")) or data.get("ok") is False or data.get("success") is False
    dry_run = bool(data.get("dry_run"))
    executed = raw is not None and not failed and not dry_run
    if failed and not data.get("error"):
        data["error"] = data.get("message") or data.get("reason") or "tool reported failure"
    data.update({
        "ok": executed,
        "executed": executed,
        "dry_run": dry_run,
        "tool": tool,
        "arguments": arguments or {},
        "actor": actor,
        "policy": policy,
        "correlation_id": correlation_id,
        "audited": True,
    })
    return data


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

    def dispatch(self, name, arguments=None, actor="monitor", client=None,
                 correlation_id=None, human=False):
        """Validate, policy-gate, audit, and execute one game tool call."""
        args = {} if arguments is None else arguments
        correlation_id = correlation_id or uuid.uuid4().hex[:12]
        policy = self.policy_for(name) if self.knows(name) else None

        def refuse(error, *, dry_run=False):
            result = {
                "ok": False,
                "executed": False,
                "dry_run": dry_run,
                "tool": name,
                "arguments": args,
                "actor": actor,
                "policy": policy,
                "correlation_id": correlation_id,
                "human_override": bool(human),
                "audited": True,
            }
            if error is not None:
                result["error"] = error
            action_audit.record_action(
                tool=name,
                arguments=args,
                result=result,
                actor=actor,
                correlation_id=correlation_id,
                policy=policy,
                dry_run=dry_run,
                executed=False,
                human_override=human,
            )
            return result

        if not self.knows(name):
            return refuse("unknown tool")
        errors = validate_tool_arguments(self.get(name), args)
        if errors:
            return refuse("invalid arguments: " + "; ".join(errors))
        if policy == POLICY_READ:
            try:
                raw_call = getattr(client, "_call_tool_raw", None) or client.call_tool
                return raw_call(name, args)
            except Exception as exc:
                return refuse(f"transport error: {exc}")
        if policy == POLICY_FORBID and not human:
            return refuse("forbidden")
        if policy == POLICY_DRY and not human:
            return refuse(None, dry_run=True)
        if client is None:
            return refuse("no client")
        if not human and action_controls.human_recent():
            return refuse("human_action")
        try:
            # Real MCP clients expose a raw method so this explicit dispatch does
            # not re-enter the automatic write dispatcher. Fakes remain compatible.
            raw_call = getattr(client, "_call_tool_raw", None) or client.call_tool
            raw = raw_call(name, args)
        except Exception as exc:
            return refuse(f"transport error: {exc}")
        result = _normalize_tool_result(
            raw,
            tool=name,
            arguments=args,
            actor=actor,
            policy=policy,
            correlation_id=correlation_id,
        )
        action_audit.record_action(
            tool=name,
            arguments=args,
            result=result,
            actor=actor,
            correlation_id=correlation_id,
            policy=policy,
            dry_run=result["dry_run"],
            executed=result["executed"],
            human_override=human,
        )
        return result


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


def ensure_default(client) -> CapabilityRegistry:
    """Return the process registry, loading the cache or catalog on demand."""
    current = get_default()
    if current is not None:
        return current
    cached = CapabilityRegistry.load_cache(policy=load_policy())
    if cached is not None:
        _set_default(cached)
        return cached
    return bootstrap(client)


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
