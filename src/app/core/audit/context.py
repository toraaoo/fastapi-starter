"""Who is acting, from where: the context every audit row carries.

The row-level trigger (``audit_capture_row``, migration ``a7d3e9c1f5b2``) reads
the context from the transaction-local setting ``<slug>.audit_ctx`` (``slug``
from ``APP_SLUG``). A
session ``after_begin`` hook sets it at the start of every transaction from
the ``ContextVar`` below, so writes are attributed without any endpoint having
to remember to log:

* API requests: ``AuditContextMiddleware`` sets the client IP, user agent,
  request id and source (portal/app/api). There is no auth yet, so the actor
  stays empty unless code names one with ``set_audit_actor``.
* CLI and scripts: ``set_default_audit_context(source="cli")`` at start-up.
* Scheduled jobs: ``use_audit_context(source="system", job=...)``.
* Alembic: ``env.py`` sets ``source="migration"`` on its connection.

A write with no context at all (someone in psql) is filed with
``source="db"`` and the database user.
"""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterator, Optional
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.orm import Session

from ..config import settings

# Postgres custom settings the trigger reads; namespaced by APP_SLUG.
SETTING_NAMESPACE = settings.app.slug
SETTING_NAME = f"{SETTING_NAMESPACE}.audit_ctx"
# Set to 'on' in a session (psql) to skip auditing.
OFF_SETTING_NAME = f"{SETTING_NAMESPACE}.audit_off"

# Where a change came from. "db" is only ever set by the trigger itself.
SOURCE_PORTAL = "portal"
SOURCE_APP = "app"
SOURCE_API = "api"
SOURCE_CLI = "cli"
SOURCE_SYSTEM = "system"
SOURCE_MIGRATION = "migration"
SOURCE_DB = "db"
SOURCES = (
    SOURCE_PORTAL,
    SOURCE_APP,
    SOURCE_API,
    SOURCE_CLI,
    SOURCE_SYSTEM,
    SOURCE_MIGRATION,
    SOURCE_DB,
)

_MAX_TEXT = 512


def _clip(value: Optional[str], limit: int = _MAX_TEXT) -> Optional[str]:
    if value is None:
        return None
    value = value.replace("\x00", "")
    return value[:limit] or None


@dataclass(frozen=True)
class AuditContext:
    source: str = SOURCE_SYSTEM
    actor_id: Optional[UUID] = None
    request_id: Optional[str] = None
    ip: Optional[str] = None
    user_agent: Optional[str] = None
    method: Optional[str] = None
    path: Optional[str] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    def with_actor(self, actor_id: Optional[UUID]) -> "AuditContext":
        return replace(self, actor_id=actor_id)

    def to_setting(self) -> str:
        """The JSON the trigger reads. Keys match ``audit_capture_row``."""
        payload: Dict[str, Any] = {
            "source": self.source,
            "actor_id": str(self.actor_id) if self.actor_id else None,
            "request_id": _clip(self.request_id, 64),
            "ip": _clip(self.ip, 64),
            "user_agent": _clip(self.user_agent),
            "method": _clip(self.method, 16),
            "path": _clip(self.path),
            "meta": self.meta or None,
        }
        return json.dumps(
            {k: v for k, v in payload.items() if v is not None}, default=str
        )


_default_context = AuditContext(source=SOURCE_SYSTEM)
_current: ContextVar[Optional[AuditContext]] = ContextVar("audit_context", default=None)


def current_audit_context() -> AuditContext:
    """The context of the running request or job, else the process default."""
    return _current.get() or _default_context


def set_default_audit_context(source: str, **meta: Any) -> None:
    """Process-wide fallback for work outside any request (CLI, scripts)."""
    global _default_context
    _default_context = AuditContext(source=source, meta=dict(meta))


def set_audit_context(ctx: Optional[AuditContext]):
    """Set the context for the current task; returns the reset token."""
    return _current.set(ctx)


def reset_audit_context(token) -> None:
    _current.reset(token)


@contextmanager
def use_audit_context(source: str, **meta: Any) -> Iterator[AuditContext]:
    """Attribute every transaction begun inside the block to ``source``
    (e.g. a scheduled job: ``use_audit_context("system", job="...")``)."""
    ctx = AuditContext(source=source, meta=dict(meta))
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)


def _set_config_statement():
    return text("SELECT set_config(:name, :value, true)")


def _apply_on_begin(session: Session, transaction, connection) -> None:
    """``after_begin``: hand the context to the trigger for this transaction.

    ``set_config(..., is_local => true)`` lasts until the transaction ends, so
    a pooled connection never carries one request's actor into the next.
    """
    connection.execute(
        _set_config_statement(),
        {"name": SETTING_NAME, "value": current_audit_context().to_setting()},
    )


def install_session_hook() -> None:
    """Register the ``after_begin`` hook on every ORM session (idempotent)."""
    if not event.contains(Session, "after_begin", _apply_on_begin):
        event.listen(Session, "after_begin", _apply_on_begin)


async def set_audit_actor(session, actor_id: Optional[UUID]) -> None:
    """Name the actor mid-request, e.g. once a reset token proves who is
    setting a password. Updates the context and, when a transaction is
    already open, the setting the trigger reads."""
    _current.set(current_audit_context().with_actor(actor_id))
    if session.in_transaction():
        connection = await session.connection()
        await connection.execute(
            _set_config_statement(),
            {"name": SETTING_NAME, "value": current_audit_context().to_setting()},
        )
