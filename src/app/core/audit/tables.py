"""Which tables the audit trigger watches, and how their rows are filed.

Every table in the SQLModel metadata is audited unless it is listed in
``EXCLUDED_TABLES``. ``tests/test_audit_log.py`` fails when a model's table is
in neither the audited set nor the exclusions, so a new table can't slip by
unaudited, and ``ensure_audit_triggers`` (run after every ``migrate push``)
attaches the trigger to any audited table that lacks it.
"""

from typing import Dict, Iterable, List, Optional, Tuple

# Table -> why it is not audited.
EXCLUDED_TABLES: Dict[str, str] = {
    "audit_logs": "the audit log itself",
    "tokens": "refresh, reset and invitation secrets; churns on every sign-in",
    "push_subscriptions": "browser push keys (secrets)",
    "location_snapshots": "GPS pings every few minutes; not a change anyone makes",
    "notifications": "system-generated inbox rows and read flags",
    "inventory_alerts": "derived by the over-booking job from stock levels",
}

# Child table -> (parent table, foreign-key column). A child row is filed under
# its parent as well, so a record's history shows changes to the rows it owns
# (a user's roles, an order's items, a shipment's POD).
PARENTS: Dict[str, Tuple[str, str]] = {
    "user_roles": ("users", "user_id"),
    "user_permissions": ("users", "user_id"),
    "user_districts": ("users", "user_id"),
    "notification_preferences": ("users", "user_id"),
    "office_hours_configs": ("users", "user_id"),
    "role_permissions": ("roles", "role_id"),
    "invitation_roles": ("invitations", "invitation_id"),
    "invitation_permissions": ("invitations", "invitation_id"),
    "order_items": ("orders", "order_id"),
    "order_status_history": ("orders", "order_id"),
    "payment_terms": ("orders", "order_id"),
    "credit_memorandums": ("orders", "order_id"),
    "payment_allocations": ("payments", "payment_id"),
    "payment_status_history": ("payments", "payment_id"),
    "payment_methods": ("payments", "payment_id"),
    "payment_method_movement_status_histories": (
        "payment_methods",
        "payment_method_id",
    ),
    "shipment_items": ("shipments", "shipment_id"),
    "shipment_status_history": ("shipments", "shipment_id"),
    "shipment_collections": ("shipments", "shipment_id"),
    "shipment_delivery_lines": ("shipments", "shipment_id"),
    "shipment_check_ins": ("shipments", "shipment_id"),
    "delivery_receipts": ("shipments", "shipment_id"),
    "proof_of_deliveries": ("shipments", "shipment_id"),
    "proof_of_delivery_photos": ("proof_of_deliveries", "proof_of_delivery_id"),
    "return_notice_items": ("return_notices", "return_notice_id"),
    "expense_line_items": ("expense_reports", "expense_report_id"),
    "blitz_assignments": ("blitzes", "blitz_id"),
    "blitz_districts": ("blitzes", "blitz_id"),
    "blitz_status_history": ("blitzes", "blitz_id"),
    "coverage_areas": ("coverage_plans", "coverage_plan_id"),
    "coverage_schedules": ("coverage_plans", "coverage_plan_id"),
    "coverage_plan_status_history": ("coverage_plans", "coverage_plan_id"),
    "client_notes": ("clients", "client_id"),
    "dentists": ("clients", "client_id"),
    "product_variants": ("products", "product_id"),
    "bundle_items": ("products", "product_id"),
    "product_variant_images": ("product_variants", "variant_id"),
    "inventory_movements": ("inventory_items", "inventory_item_id"),
    "inventory_lot_movements": ("inventory_movements", "movement_id"),
    "warehouse_districts": ("warehouses", "warehouse_id"),
    "work_sessions": ("workdays", "workday_id"),
}

# Link tables with a composite key and no ``id`` column: the column that
# identifies the row within its parent.
ENTITY_ID_COLUMNS: Dict[str, str] = {
    "user_districts": "district_id",
    "blitz_districts": "district_id",
    "warehouse_districts": "district_id",
}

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
