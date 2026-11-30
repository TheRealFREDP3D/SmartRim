"""Pure security helpers for the Streamlit dashboard.

Streamlit does not expose a trustworthy client IP: ``st.context.ip_address`` is
connection-derived but documented as spoofable.  Mutation authorization therefore
uses the *server bind address*, which the operator controls, plus a configured
secret.  An unset Streamlit address means an all-interface listener and fails
closed for writes.  Read-only rendering remains available.
"""

from __future__ import annotations

import html
import ipaddress
import secrets
from dataclasses import dataclass


@dataclass(frozen=True)
class MutationAccess:
    """The write-access decision for one dashboard session/request."""

    allowed: bool
    authenticated: bool
    loopback: bool
    reason: str

    @property
    def read_only(self) -> bool:
        return not self.allowed


def escape_html(value: object) -> str:
    """Escape an untrusted value for interpolation into an HTML template."""
    return html.escape("" if value is None else str(value), quote=True)


def is_loopback_address(address: object) -> bool:
    """Return whether *address* is a literal loopback host.

    ``localhost`` (with an optional DNS root dot) is accepted.  Other hostnames
    are rejected rather than resolved: DNS and proxy configuration must not turn
    an all-interface listener into an apparently local one.
    """
    if address is None:
        return False
    host = str(address).strip().lower()
    if host.endswith("."):
        host = host[:-1]
    if host == "localhost":
        return True
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        parsed = ipaddress.ip_address(host)
    except ValueError:
        return False
    if parsed.is_loopback:
        return True
    # An IPv4-mapped IPv6 loopback address is still a loopback listener.
    mapped = getattr(parsed, "ipv4_mapped", None)
    return bool(mapped and mapped.is_loopback)


def bearer_token(authorization: object) -> str | None:
    """Extract one Bearer credential; reject ambiguous/malformed headers."""
    if authorization is None:
        return None
    parts = str(authorization).split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return parts[1]


def authorize_mutation(
    *,
    server_address: object,
    configured_token: object,
    authorization: object = None,
    session_token: object = None,
    allow_remote: bool = False,
) -> MutationAccess:
    """Decide whether this request may perform a dashboard mutation.

    Writes require a non-empty configured token and a constant-time matching
    Bearer header or dashboard session token.  They are loopback-only unless the
    operator explicitly opts into authenticated remote writes.  Missing or
    malformed configuration always denies writes; it never blocks read-only use.
    """
    expected = str(configured_token or "").strip()
    header_token = bearer_token(authorization)
    browser_token = "" if session_token is None else str(session_token).strip()

    def matches(candidate: str) -> bool:
        # Bytes keep compare_digest constant-time for non-ASCII session input too.
        return secrets.compare_digest(expected.encode("utf-8"), candidate.encode("utf-8"))

    authenticated = bool(expected) and (
        matches(header_token or "") or matches(browser_token)
    )
    loopback = is_loopback_address(server_address)

    if not loopback and not allow_remote:
        return MutationAccess(
            allowed=False,
            authenticated=authenticated,
            loopback=False,
            reason=(
                "Dashboard mutations are disabled: bind Streamlit to a loopback "
                "address (for example --server.address=127.0.0.1)."
            ),
        )
    if not expected:
        return MutationAccess(
            allowed=False,
            authenticated=False,
            loopback=loopback,
            reason=(
                "Dashboard mutations are disabled: configure "
                "SMARTRIM_DASHBOARD_TOKEN to enable authenticated writes."
            ),
        )
    if not authenticated:
        return MutationAccess(
            allowed=False,
            authenticated=False,
            loopback=loopback,
            reason="Authentication required for dashboard mutations.",
        )
    location = "loopback" if loopback else "explicitly permitted remote listener"
    return MutationAccess(
        allowed=True,
        authenticated=True,
        loopback=loopback,
        reason=f"Dashboard mutations authenticated on {location}.",
    )


__all__ = [
    "MutationAccess",
    "authorize_mutation",
    "bearer_token",
    "escape_html",
    "is_loopback_address",
]
