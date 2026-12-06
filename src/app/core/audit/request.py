"""Build the audit context of an API request.

The client IP comes from ``scope["client"]``, which uvicorn already resolved
from Traefik's ``X-Forwarded-For`` (the Dockerfile runs it with
``--forwarded-allow-ips '*'``; Traefik replaces any client-sent value).

The portal calls the API from its Next.js server, so for those calls the
resolved peer is the portal container (a private address such as
``172.17.0.1``), not the person's browser. The portal therefore forwards the
browser's IP, user agent and its own name in ``X-<slug>-*`` headers (``slug``
from ``APP_SLUG``, ``_`` written as ``-``). Those
headers are honoured only from a private (RFC 1918) or loopback peer: anyone on the
internet arrives with their public address and can't overwrite it.

Browser calls (the PWA, and the portal's client-side axios) carry an
``Origin``, which names the source when no trusted header does; the host
patterns come from ``AUDIT_PORTAL_ORIGIN_PATTERNS`` and
``AUDIT_APP_ORIGIN_PATTERNS``.
"""

import ipaddress
import re
from typing import Optional
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ..config import settings
from .context import (
    SOURCE_API,
    SOURCE_APP,
    SOURCE_PORTAL,
    AuditContext,
    reset_audit_context,
    set_audit_context,
)

_HEADER_PREFIX = f"x-{settings.app.slug.replace('_', '-')}"
FORWARDED_IP_HEADER = f"{_HEADER_PREFIX}-client-ip"
FORWARDED_USER_AGENT_HEADER = f"{_HEADER_PREFIX}-user-agent"
SOURCE_HEADER = f"{_HEADER_PREFIX}-source"

# Sources a request may claim through the trusted header.
_REQUEST_SOURCES = {SOURCE_PORTAL, SOURCE_APP, SOURCE_API}


def parse_ip(value: Optional[str]) -> Optional[str]:
    """The first address of a header value, normalised; None if invalid.

    An IPv6 zone id (``fe80::1%eth0``) is dropped: it is unbounded and says
    nothing about who the client is.
    """
    if not value:
        return None
    candidate = value.split(",")[0].strip().split("%")[0]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


# Docker bridge/overlay and loopback: the portal container, or local dev.
# Explicit, because ``ipaddress.is_private`` also covers documentation and
# other reserved ranges.
_INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(net)
    for net in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "::1/128",
        "fc00::/7",
    )
)


def is_internal_peer(ip: Optional[str]) -> bool:
    """An RFC 1918, unique-local or loopback address."""
    if not ip:
        return False
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    return any(
        address.version == net.version and address in net for net in _INTERNAL_NETWORKS
    )


_PORTAL_HOSTS = tuple(re.compile(p) for p in settings.audit.portal_origin_patterns)
_APP_HOSTS = tuple(re.compile(p) for p in settings.audit.app_origin_patterns)


def source_from_origin(origin: Optional[str]) -> Optional[str]:
    """``portal`` or ``app`` from a known ``Origin``. Any client can send any
    Origin, so this labels a call; it doesn't authenticate it."""
    if not origin:
        return None
    try:
        host = (urlsplit(origin).hostname or "").lower()
    except ValueError:
        return None
    if any(p.fullmatch(host) for p in _PORTAL_HOSTS):
        return SOURCE_PORTAL
    if any(p.fullmatch(host) for p in _APP_HOSTS):
        return SOURCE_APP
    return None


def build_request_context(scope: Scope) -> AuditContext:
    headers = Headers(scope=scope)
    client = scope.get("client")
    peer_ip = parse_ip(client[0]) if client else None

    ip = peer_ip
    user_agent = headers.get("user-agent")
    source: Optional[str] = None

    if is_internal_peer(peer_ip):
        ip = parse_ip(headers.get(FORWARDED_IP_HEADER)) or peer_ip
        user_agent = headers.get(FORWARDED_USER_AGENT_HEADER) or user_agent
        claimed = (headers.get(SOURCE_HEADER) or "").strip().lower()
        if claimed in _REQUEST_SOURCES:
            source = claimed

    if source is None:
        source = source_from_origin(headers.get("origin")) or SOURCE_API

    return AuditContext(
        source=source,
        request_id=str(uuid4()),
        ip=ip,
        user_agent=user_agent,
        method=scope.get("method"),
        # The path only: query strings can carry search terms and filters
        # nobody needs in an audit trail.
        path=scope.get("path"),
    )


class AuditContextMiddleware:
    """Sets the audit context for the duration of each HTTP request."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        token = set_audit_context(build_request_context(scope))
        try:
            await self.app(scope, receive, send)
        finally:
            reset_audit_context(token)
