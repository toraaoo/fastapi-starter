"""
Parsing helpers for list query params and bulk ``filters`` bodies.

Query models are bound with ``Depends()``, and FastAPI 0.122 does not catch a
pydantic ValidationError raised while constructing one — a ``field_validator``
or ``model_validator`` that rejects input there becomes a 500. So multi-value
params stay plain strings on the model and are parsed by these helpers from
``apply()``, which raise :class:`ValidationError` (400) on bad input.

Multi-value params are comma-separated (``types=hospital,clinic``). FastAPI
reads a list-typed dependency field from the body rather than the query
string, hence ``CsvParam`` is a string that also accepts a JSON array when the
same model validates a bulk ``filters`` body.
"""

from enum import Enum
from typing import Annotated, Any, Dict, List, Optional, Tuple, Type, TypeVar
from uuid import UUID

from pydantic import BeforeValidator
from sqlalchemy import ColumnElement, false, or_

from ..database.filters import Q
from ..exceptions import ValidationError

E = TypeVar("E", bound=Enum)

UNASSIGNED = "unassigned"


def join_if_sequence(value: Any) -> Any:
    """Collapse a JSON array into the ``"a,b"`` form a query string carries."""
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(item) for item in value)
    return value


CsvParam = Annotated[Optional[str], BeforeValidator(join_if_sequence)]


def split_csv(raw: Optional[str]) -> List[str]:
    """Split a comma-separated value into trimmed, non-empty tokens."""
    if not raw:
        return []
    return [token.strip() for token in raw.split(",") if token.strip()]


def parse_csv_enum(raw: Optional[str], enum_cls: Type[E], *, param: str) -> List[E]:
    """
    Parse ``"a,b"`` into enum members, matching values case-insensitively.

    :raises ValidationError: If any token is not a value of ``enum_cls``.
    """
    by_value = {str(member.value).lower(): member for member in enum_cls}
    members: List[E] = []
    for token in split_csv(raw):
        member = by_value.get(token.lower())
        if member is None:
            raise ValidationError(
                f"Invalid value '{token}' for {param}. "
                f"Allowed: {', '.join(str(m.value) for m in enum_cls)}"
            )
        if member not in members:
            members.append(member)
    return members


def parse_csv_uuids(
    raw: Optional[str], *, param: str, allow_unassigned: bool = False
) -> Tuple[List[UUID], bool]:
    """
    Parse ``"<uuid>,<uuid>[,unassigned]"`` into ids.

    :param allow_unassigned: Accept the ``unassigned`` token (column IS NULL).
    :return: ``(ids, include_unassigned)``.
    :raises ValidationError: On a malformed id, or ``unassigned`` when not allowed.
    """
    ids: List[UUID] = []
    include_unassigned = False
    for token in split_csv(raw):
        if allow_unassigned and token.lower() == UNASSIGNED:
            include_unassigned = True
            continue
        try:
            value = UUID(token)
        except ValueError:
            expected = "ids or 'unassigned'" if allow_unassigned else "ids"
            raise ValidationError(
                f"Invalid value '{token}' for {param}: "
                f"expected a comma-separated list of {expected}."
            )
        if value not in ids:
            ids.append(value)
    return ids, include_unassigned


def raw_q(*clauses: Any) -> Optional[Q]:
    """AND raw SQLAlchemy clauses into a Q (None clauses are skipped).

    :return: The Q, or None when no clause was given.
    """
    children = [clause for clause in clauses if clause is not None]
    if not children:
        return None
    q = Q()
    q.children = children
    return q


def merge_q(params: Dict[str, Any], *parts: Optional[Q]) -> Dict[str, Any]:
    """AND each non-None Q into ``params["q"]`` in place, keeping what is there.

    :return: ``params``, for chaining.
    """
    for part in parts:
        if part is None:
            continue
        existing = params.get("q")
        params["q"] = part if existing is None else existing & part
    return params


def in_or_null(column: Any, ids: List[UUID], include_null: bool) -> ColumnElement:
    """``column IN ids``, OR'd with ``column IS NULL`` for the unassigned token.

    Matches nothing when both are empty; callers skip the filter in that case.
    """
    conditions = []
    if ids:
        conditions.append(column.in_(ids))
    if include_null:
        conditions.append(column.is_(None))
    if not conditions:
        return false()
    return or_(*conditions)


def check_range(lo: Any, hi: Any, *, param: str) -> None:
    """Reject an inclusive range whose lower bound exceeds its upper bound.

    :raises ValidationError: If both bounds are given and ``lo > hi``.
    """
    if lo is not None and hi is not None and lo > hi:
        raise ValidationError(
            f"Invalid {param} range: the minimum is greater than the maximum."
        )


__all__ = [
    "UNASSIGNED",
    "CsvParam",
    "join_if_sequence",
    "split_csv",
    "parse_csv_enum",
    "parse_csv_uuids",
    "raw_q",
    "merge_q",
    "in_or_null",
    "check_range",
]
