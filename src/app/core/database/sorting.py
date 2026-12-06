"""
Allowlist-driven ``sort`` parsing for list endpoints.

A list's ``sort`` query param is ``field[,field…]`` with camelCase names; a
``-`` prefix sorts descending, ``+`` or no prefix ascending. Each name maps to a
zero-arg builder of the SQL expression to order by, so lookups against other
tables (a district name, a user's full name) are built only when requested.

Every clause is emitted ``NULLS LAST`` and the list always ends with the
tiebreaker (the primary key) ascending: offset paging over a non-unique sort
key (e.g. clients by ``type``) otherwise skips and repeats rows between pages.

Example:
    SORT_FIELDS = {
        "name": lambda: Client.name,
        "district": lambda: correlated_lookup(
            District.name, District.id == Client.district_id, Client
        ),
    }
    order_by = build_order_by(
        "-district,name", SORT_FIELDS, default="name",
        tiebreaker=Client.id, resource="clients",
    )
    # ORDER BY (SELECT districts.name …) DESC NULLS LAST,
    #          clients.name ASC NULLS LAST, clients.id ASC
"""

from typing import Any, Callable, List, Mapping, Optional, Tuple

from sqlalchemy import ColumnElement, ScalarSelect, select
from sqlalchemy.orm import InstrumentedAttribute

from ..exceptions import ValidationError

SortExpression = Callable[[], ColumnElement[Any]]

MAX_SORT_FIELDS = 3


def _parse_sort(raw: str) -> List[Tuple[str, bool]]:
    """Split ``"a,-b"`` into ``[("a", False), ("b", True)]`` (name, descending)."""
    specs: List[Tuple[str, bool]] = []
    for token in raw.split(","):
        token = token.strip()
        if not token:
            continue
        descending = token.startswith("-")
        if token[0] in "+-":
            token = token[1:].strip()
        specs.append((token, descending))
    return specs


def build_order_by(
    raw: Optional[str],
    allowed: Mapping[str, SortExpression],
    *,
    default: str,
    tiebreaker: InstrumentedAttribute,
    resource: str,
    max_fields: int = MAX_SORT_FIELDS,
) -> List[ColumnElement]:
    """
    Resolve a ``sort`` param into ORDER BY clauses through an allowlist.

    :param raw: The raw ``sort`` value (e.g. ``"-createdAt,name"``); None or
                blank falls back to ``default``.
    :param allowed: camelCase sort name -> zero-arg expression builder.
    :param default: Sort used when ``raw`` is empty. Same grammar, same allowlist.
    :param tiebreaker: Unique column appended ascending (normally ``Model.id``).
    :param resource: Plural resource name used in error messages.
    :param max_fields: Maximum number of sort fields accepted.
    :return: ORDER BY clauses, each NULLS LAST, ending with the tiebreaker.
    :raises ValidationError: On an unknown or duplicate field, or too many fields.
    """
    specs = _parse_sort(raw) if raw else []
    if not specs:
        specs = _parse_sort(default)

    if len(specs) > max_fields:
        raise ValidationError(
            f"Too many sort fields for {resource}: at most {max_fields} are allowed."
        )

    clauses: List[ColumnElement] = []
    seen: set[str] = set()
    for name, descending in specs:
        builder = allowed.get(name)
        if builder is None:
            raise ValidationError(
                f"Unknown sort field '{name}' for {resource}. "
                f"Allowed: {', '.join(allowed)}"
            )
        if name in seen:
            raise ValidationError(f"Duplicate sort field '{name}' for {resource}.")
        seen.add(name)

        expression = builder()
        ordered = expression.desc() if descending else expression.asc()
        clauses.append(ordered.nulls_last())

    clauses.append(tiebreaker.asc())
    return clauses


def correlated_lookup(
    value_expr: Any, where_clause: Any, outer_model: Any
) -> ScalarSelect:
    """
    A scalar subquery reading one value from a related table, correlated to the
    row being sorted — e.g. a client's district name for ``sort=district``.

    :param value_expr: The value to select (a column or aggregate).
    :param where_clause: Join condition against the outer model's columns.
    :param outer_model: The model the list selects from.
    """
    return (
        select(value_expr)
        .where(where_clause)
        .correlate(outer_model)
        .limit(1)
        .scalar_subquery()
    )


__all__ = [
    "MAX_SORT_FIELDS",
    "SortExpression",
    "build_order_by",
    "correlated_lookup",
]
