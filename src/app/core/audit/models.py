"""Append-only audit trail: who changed what, to which record, and when.

Rows are written by the ``audit_capture_row`` and ``audit_capture_truncate``
triggers on every audited table (see ``core/audit``). A BEFORE
UPDATE/DELETE/TRUNCATE trigger refuses any change to existing rows unless
``<slug>.audit_off`` is 'on' for the transaction.

There is deliberately no foreign key: a hard-deleted user or record keeps its
history, and the trigger never waits on a lock in ``users``.
"""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

import arrow
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Column,
    DateTime,
    Identity,
    Index,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel


class AuditLog(SQLModel, table=True):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_occurred_at", "occurred_at"),
        Index("ix_audit_logs_actor", "actor_id", "occurred_at"),
        Index("ix_audit_logs_entity", "entity_type", "entity_id", "occurred_at"),
        Index("ix_audit_logs_parent", "parent_type", "parent_id", "occurred_at"),
        Index("ix_audit_logs_request_id", "request_id"),
    )

    id: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, Identity(always=False), primary_key=True),
    )
    occurred_at: datetime = Field(
        default_factory=lambda: arrow.utcnow().datetime,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    actor_id: Optional[UUID] = Field(
        default=None, sa_column=Column(PG_UUID(as_uuid=True), nullable=True)
    )
    # portal | app | api | cli | system | migration | db
    source: str = Field(sa_column=Column(String(16), nullable=False))
    # create | update | delete | soft_delete | restore | deactivate |
    # reactivate, or a dotted event name such as auth.login
    action: str = Field(sa_column=Column(String(32), nullable=False))
    # The table name for row changes.
    entity_type: str = Field(sa_column=Column(String(64), nullable=False))
    entity_id: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    parent_type: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    parent_id: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    changed_fields: Optional[List[str]] = Field(
        default=None, sa_column=Column(ARRAY(Text), nullable=True)
    )
    old_values: Optional[Dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True)
    )
    new_values: Optional[Dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True)
    )
    request_id: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    ip_address: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    user_agent: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    http_method: Optional[str] = Field(
        default=None, sa_column=Column(String(16), nullable=True)
    )
    path: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    transaction_id: Optional[int] = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    # Set only when no context reached the trigger (a direct database edit).
    db_user: Optional[str] = Field(
        default=None, sa_column=Column(String(64), nullable=True)
    )
    meta: Optional[Dict[str, Any]] = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True)
    )
