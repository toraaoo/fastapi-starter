"""Which tables the audit trigger watches, and how their rows are filed.

Every table in the SQLModel metadata is audited unless it is listed in
``EXCLUDED_TABLES``. ``ensure_audit_triggers`` (run after every Alembic upgrade
and every ``database push``) attaches the trigger to any audited table that
lacks it, so a new table can't slip by unaudited.
"""

from typing import Dict, Iterable, List, Optional, Tuple

# Table -> why it is not audited.
EXCLUDED_TABLES: Dict[str, str] = {
    "audit_logs": "the audit log itself",
}

# Child table -> (parent table, foreign-key column). A child row is filed under
# its parent as well, so a record's history shows changes to the rows it owns
# (e.g. a user's roles).
PARENTS: Dict[str, Tuple[str, str]] = {}

# Link tables with a composite key and no ``id`` column: the column that
# identifies the row within its parent.
ENTITY_ID_COLUMNS: Dict[str, str] = {}

TRIGGER_NAME = "audit_row_change"
TRIGGER_FUNCTION = "audit_capture_row"
TRUNCATE_TRIGGER_NAME = "audit_truncate"
TRUNCATE_TRIGGER_FUNCTION = "audit_capture_truncate"


def audited_tables(table_names: Iterable[str]) -> List[str]:
    """The given tables minus the exclusions, sorted."""
    return sorted(name for name in table_names if name not in EXCLUDED_TABLES)


def trigger_args(table: str) -> Tuple[str, str, str]:
    """``(parent table, parent column, entity id column)`` for the trigger;
    empty strings where they don't apply."""
    parent_table, parent_column = PARENTS.get(table, ("", ""))
    return parent_table, parent_column, ENTITY_ID_COLUMNS.get(table, "")


def parent_of(table: str) -> Optional[Tuple[str, str]]:
    return PARENTS.get(table)
