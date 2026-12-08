"""Keep the audit trigger functions current and attached to every audited table.

The migration that created ``audit_capture_row`` attached it to the tables of
its day. ``ensure_audit_triggers`` runs after every Alembic upgrade (see
``migrations/env.py``) and every ``database push``: it re-applies the functions in ``sql.py`` and attaches
the triggers to any audited table that has since been added, so a new model is
audited without anyone remembering to. It also attaches the append-only guard
to ``audit_logs`` itself (``GUARD_FUNCTION`` in ``sql.py``).
"""

from typing import List, Set

from sqlalchemy import text
from sqlalchemy.engine import Connection

from .sql import (
    FUNCTIONS,
    GUARD_TRIGGER_FUNCTION,
    GUARD_TRIGGER_NAME,
    GUARD_TRUNCATE_TRIGGER_NAME,
)
from .tables import (
    TRIGGER_FUNCTION,
    TRIGGER_NAME,
    TRUNCATE_TRIGGER_FUNCTION,
    TRUNCATE_TRIGGER_NAME,
    audited_tables,
    trigger_args,
)


def _audit_table_exists(connection: Connection) -> bool:
    return (
        connection.execute(text("SELECT to_regclass('public.audit_logs')")).scalar()
        is not None
    )


def _existing_tables(connection: Connection) -> List[str]:
    return list(
        connection.execute(
            text("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
        ).scalars()
    )


def _tables_with_trigger(connection: Connection, name: str) -> Set[str]:
    rows = connection.execute(
        text(
            "SELECT c.relname FROM pg_trigger t "
            "JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE t.tgname = :name AND NOT t.tgisinternal"
        ),
        {"name": name},
    ).scalars()
    return set(rows)


def missing_audit_triggers(
    connection: Connection, model_tables, name: str = TRIGGER_NAME
) -> List[str]:
    """Audited model tables that exist in the database without the trigger."""
    existing = set(_existing_tables(connection))
    attached = _tables_with_trigger(connection, name)
    return [
        table
        for table in audited_tables(model_tables)
        if table in existing and table not in attached
    ]


def _ensure_append_only_guard(connection: Connection) -> bool:
    """Attach the append-only triggers to ``audit_logs`` where missing.

    :return: Whether a trigger was attached.
    """
    attached = False
    if "audit_logs" not in _tables_with_trigger(connection, GUARD_TRIGGER_NAME):
        connection.execute(
            text(
                f"CREATE TRIGGER {GUARD_TRIGGER_NAME} BEFORE UPDATE OR DELETE "
                f"ON audit_logs FOR EACH ROW "
                f"EXECUTE FUNCTION {GUARD_TRIGGER_FUNCTION}()"
            )
        )
        attached = True
    if "audit_logs" not in _tables_with_trigger(
        connection, GUARD_TRUNCATE_TRIGGER_NAME
    ):
        connection.execute(
            text(
                f"CREATE TRIGGER {GUARD_TRUNCATE_TRIGGER_NAME} BEFORE TRUNCATE "
                f"ON audit_logs FOR EACH STATEMENT "
                f"EXECUTE FUNCTION {GUARD_TRIGGER_FUNCTION}()"
            )
        )
        attached = True
    return attached


def ensure_audit_triggers(connection: Connection, model_tables) -> List[str]:
    """Re-apply the trigger functions, then attach the row and TRUNCATE
    triggers where missing, and the append-only guard on ``audit_logs``.
    No-op before the audit migration has run (or
    after it was downgraded). Triggers are only added: a changed PARENTS entry
    or a newly excluded table needs a migration.

    :return: The tables a trigger was attached to.
    """
    if not _audit_table_exists(connection):
        return []

    # CREATE OR REPLACE: cheap, takes no table locks, and brings a database
    # migrated with an older copy of the functions up to date.
    for function_sql in FUNCTIONS:
        connection.execute(text(function_sql))

    attached = ["audit_logs"] if _ensure_append_only_guard(connection) else []
    # Names come from the model metadata and core/audit/tables.py, never
    # from input.
    for table in missing_audit_triggers(connection, model_tables):
        parent_table, parent_column, entity_column = trigger_args(table)
        connection.execute(
            text(  # nosec B608
                f"CREATE TRIGGER {TRIGGER_NAME} AFTER INSERT OR UPDATE OR DELETE "
                f'ON "{table}" FOR EACH ROW EXECUTE FUNCTION {TRIGGER_FUNCTION}('
                f"'{parent_table}', '{parent_column}', '{entity_column}')"
            )
        )
        attached.append(table)
    for table in missing_audit_triggers(
        connection, model_tables, TRUNCATE_TRIGGER_NAME
    ):
        connection.execute(
            text(  # nosec B608
                f'CREATE TRIGGER {TRUNCATE_TRIGGER_NAME} AFTER TRUNCATE ON "{table}" '
                f"FOR EACH STATEMENT EXECUTE FUNCTION {TRUNCATE_TRIGGER_FUNCTION}()"
            )
        )
        if table not in attached:
            attached.append(table)
    return attached
