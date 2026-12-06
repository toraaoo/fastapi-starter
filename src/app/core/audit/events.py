"""Audit events that aren't a row change (row changes are audited by the
trigger on their own), such as sign-ins."""

from typing import Any, Dict, Optional
from uuid import UUID

from .context import current_audit_context


def build_audit_event(
    *,
    action: str,
    entity_type: str,
    entity_id: Optional[Any] = None,
    actor_id: Optional[UUID] = None,
    inherit_actor: bool = True,
    meta: Optional[Dict[str, Any]] = None,
):
    """An unsaved ``AuditLog`` carrying the current request context. Add it
    to the session; it is written with the caller's commit.

    :param inherit_actor: With no ``actor_id``, fall back to the request's
        signed-in user. False for events about someone else (a failed sign-in).
    """
    from .models import AuditLog

    ctx = current_audit_context()
    merged_meta = {**(ctx.meta or {}), **(meta or {})}
    return AuditLog(
        actor_id=actor_id or (ctx.actor_id if inherit_actor else None),
        source=ctx.source,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        request_id=(ctx.request_id or "")[:64] or None,
        ip_address=(ctx.ip or "")[:64] or None,
        user_agent=(ctx.user_agent or "")[:512] or None,
        http_method=(ctx.method or "")[:16] or None,
        path=(ctx.path or "")[:512] or None,
        meta=merged_meta or None,
    )
