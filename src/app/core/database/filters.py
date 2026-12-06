"""
Filter utility functions for repository queries.

This module provides utility functions to create filter conditions
for use with Repository methods like all(), exists(), and count().

Example usage:
    from authentication.core.base.filters import gt, ilike, in_array, Q

    # Using filter functions
    await repo.all(
        expires_at=gt(datetime.now()),
        token=ilike("%abc%"),
        user_id=in_array([uuid1, uuid2])
    )

    # Using OR conditions with | operator
    await repo.all(
        Q(email=ilike("%@example.com")) | Q(username=ilike("admin%"))
    )

    # Using AND conditions with & operator
    await repo.all(
        Q(created_at=gt(datetime.now())) & Q(is_active=True)
    )

    # Complex nested conditions
    await repo.all(
        (Q(role="admin") | Q(role="moderator")) & Q(is_active=True)
    )
"""

from abc import ABC, abstractmethod
from datetime import date, datetime, timedelta
from numbers import Number
from typing import Any, List, Optional, Tuple, Union, Dict

from sqlalchemy import Column, or_ as sa_or, and_ as sa_and

from ..base import AppObject


class Filter(ABC, AppObject):
    """Base class for all filter conditions."""

    @abstractmethod
    def apply(self, field: Column) -> Any:
        """
        Applies the filter condition to a SQLAlchemy field.

        :param field: The SQLAlchemy field to apply the filter to (optional for composite filters).
        :return: A SQLAlchemy condition expression.
        """
        pass


class GreaterThan(Filter):
    """Filter for greater than comparison."""

    def __init__(self, value: Number):
        self.value = value

    def apply(self, field: Column) -> Any:
        return field > self.value


class GreaterThanOrEqual(Filter):
    """Filter for greater than or equal comparison."""

    def __init__(self, value: Number):
        self.value = value

    def apply(self, field: Column) -> Any:
        return field >= self.value


class LessThan(Filter):
    """Filter for less than comparison."""

    def __init__(self, value: Number):
        self.value = value

    def apply(self, field: Column) -> Any:
        return field < self.value


class LessThanOrEqual(Filter):
    """Filter for less than or equal comparison."""

    def __init__(self, value: Number):
        self.value = value

    def apply(self, field: Column) -> Any:
        return field <= self.value


class NotEqual(Filter):
    """Filter for not equal comparison."""

    def __init__(self, value: Any):
        self.value = value

    def apply(self, field: Column) -> Any:
        return field != self.value


class Like(Filter):
    """Filter for SQL LIKE pattern matching (case-sensitive)."""

    def __init__(self, pattern: str):
        self.pattern = pattern

    def apply(self, field: Column) -> Any:
        return field.like(self.pattern)


class ILike(Filter):
    """Filter for SQL ILIKE pattern matching (case-insensitive)."""

    def __init__(self, pattern: str):
        self.pattern = strip_nul(pattern)

    def apply(self, field: Column) -> Any:
        return field.ilike(self.pattern)


class In(Filter):
    """Filter for IN clause."""

    def __init__(self, values: Union[List[Any], Tuple[Any, ...]]):
        if not isinstance(values, (list, tuple)):
            raise ValueError(f"In filter requires a list or tuple, got {type(values)}")
        self.values = values

    def apply(self, field: Column) -> Any:
        return field.in_(self.values)


class InSubquery(Filter):
    """Filter for IN (subquery) clause.

    Unlike :class:`In`, this accepts a SQLAlchemy selectable (subquery) so
    callers can filter a column against the result set of another query —
    used e.g. to filter Payments whose id appears in a select over
    payment_methods with a specific method.
    """

    def __init__(self, subquery: Any):
        self.subquery = subquery

    def apply(self, field: Column) -> Any:
        return field.in_(self.subquery)


class NotInSubquery(Filter):
    """Filter for NOT IN (subquery) clause.

    The negated counterpart of :class:`InSubquery` — used e.g. to exclude
    payment methods whose parent payment appears in a select over payments
    with a given status.
    """

    def __init__(self, subquery: Any):
        self.subquery = subquery

    def apply(self, field: Column) -> Any:
        return ~field.in_(self.subquery)


class NotIn(Filter):
    """Filter for NOT IN clause."""

    def __init__(self, values: Union[List[Any], Tuple[Any, ...]]):
        if not isinstance(values, (list, tuple)):
            raise ValueError(
                f"NotIn filter requires a list or tuple, got {type(values)}"
            )
        self.values = values

    def apply(self, field: Column) -> Any:
        return ~field.in_(self.values)


class IsNull(Filter):
    """Filter for IS NULL condition."""

    def apply(self, field: Column) -> Any:
        return field.is_(None)


class IsNotNull(Filter):
    """Filter for IS NOT NULL condition."""

    def apply(self, field: Column) -> Any:
        return field.is_not(None)


class Q(AppObject):
    """
    Query object for building complex filter conditions with OR and AND operations.

    Supports | (OR) and & (AND) operators for combining conditions.

    Example:
        Q(email="user@example.com") | Q(username="admin")
        Q(is_active=True) & Q(role="admin")
        (Q(role="admin") | Q(role="moderator")) & Q(is_active=True)
    """

    def __init__(self, **conditions: Any):
        """
        Initialize a Q object with field conditions.

        :param conditions: Field-value pairs where values can be plain values or Filter instances.
        """
        self.conditions: Dict[str, Any] = conditions
        self.operator: str = "AND"  # Default operator for multiple conditions in same Q
        self.children: List[Union["Q", tuple]] = []

    def __or__(self, other: "Q") -> "Q":
        """
        Combine two Q objects with OR logic using the | operator.

        Example:
            Q(email="a@example.com") | Q(email="b@example.com")
        """
        if not isinstance(other, Q):
            raise TypeError(f"Cannot combine Q with {type(other)}")

        new_q = Q()
        new_q.operator = "OR"
        new_q.children = [self, other]
        return new_q

    def __and__(self, other: "Q") -> "Q":
        """
        Combine two Q objects with AND logic using the & operator.

        Example:
            Q(is_active=True) & Q(role="admin")
        """
        if not isinstance(other, Q):
            raise TypeError(f"Cannot combine Q with {type(other)}")

        new_q = Q()
        new_q.operator = "AND"
        new_q.children = [self, other]
        return new_q

    def resolve(self, model: type) -> Any:
        """
        Resolve the Q object into a SQLAlchemy condition.

        :param model: The model class to resolve fields against.
        :return: SQLAlchemy condition expression.
        """
        # If this Q has children (combined with | or &)
        if self.children:
            conditions = []
            for child in self.children:
                if isinstance(child, Q):
                    conditions.append(child.resolve(model))
                else:
                    conditions.append(child)

            if self.operator == "OR":
                return sa_or(*conditions)
            else:
                return sa_and(*conditions)

        # Otherwise, resolve the direct conditions
        conditions = []
        for field_name, value in self.conditions.items():
            if not hasattr(model, field_name):
                raise ValueError(f"Invalid filter attribute: {field_name}")

            field = getattr(model, field_name)
            condition = (
                value.apply(field) if isinstance(value, Filter) else field == value
            )
            conditions.append(condition)

        # Multiple conditions in the same Q() are combined with AND by default
        if len(conditions) == 1:
            return conditions[0]
        return sa_and(*conditions)


# Utility functions for creating filters
def gt(value: Any) -> GreaterThan:
    """
    Creates a greater than filter.

    :param value: The value to compare against.
    :return: A GreaterThan filter instance.
    """
    return GreaterThan(value)


def gte(value: Any) -> GreaterThanOrEqual:
    """
    Creates a greater than or equal filter.

    :param value: The value to compare against.
    :return: A GreaterThanOrEqual filter instance.
    """
    return GreaterThanOrEqual(value)


def lt(value: Any) -> LessThan:
    """
    Creates a less than filter.

    :param value: The value to compare against.
    :return: A LessThan filter instance.
    """
    return LessThan(value)


def lte(value: Any) -> LessThanOrEqual:
    """
    Creates a less than or equal filter.

    :param value: The value to compare against.
    :return: A LessThanOrEqual filter instance.
    """
    return LessThanOrEqual(value)


def ne(value: Any) -> NotEqual:
    """
    Creates a not equal filter.

    :param value: The value to compare against.
    :return: A NotEqual filter instance.
    """
    return NotEqual(value)


def like(pattern: str) -> Like:
    """
    Creates a LIKE filter (case-sensitive pattern matching).

    :param pattern: The pattern to match (supports % and _ wildcards).
    :return: A Like filter instance.
    """
    return Like(pattern)


def ilike(pattern: str) -> ILike:
    """
    Creates an ILIKE filter (case-insensitive pattern matching).

    :param pattern: The pattern to match (supports % and _ wildcards).
    :return: An ILike filter instance.
    """
    return ILike(pattern)


def in_array(values: Union[List[Any], Tuple[Any, ...]]) -> In:
    """
    Creates an IN filter.

    :param values: A list or tuple of values to match against.
    :return: An In filter instance.
    """
    return In(values)


def not_in_array(values: Union[List[Any], Tuple[Any, ...]]) -> NotIn:
    """
    Creates a NOT IN filter.

    :param values: A list or tuple of values to exclude.
    :return: A NotIn filter instance.
    """
    return NotIn(values)


def is_null() -> IsNull:
    """
    Creates an IS NULL filter.

    :return: An IsNull filter instance.
    """
    return IsNull()


def is_not_null() -> IsNotNull:
    """
    Creates an IS NOT NULL filter.

    :return: An IsNotNull filter instance.
    """
    return IsNotNull()


def strip_nul(value: Optional[str]) -> str:
    """``value`` without NUL characters (None becomes "").

    Postgres text can't hold NUL, so a pasted one reaching a query fails it
    with a 500 instead of simply matching nothing.
    """
    return (value or "").replace("\x00", "")


def normalize_search_text(value: str) -> str:
    """Normalize a search term for lenient name matching (#1).

    Strips apostrophes and periods, then lower-cases, so "Ralph's" and
    "Ralphs" (or "St." and "St") compare equal. Scoped narrowly to ' and . —
    accents/diacritics are intentionally left alone for now. Applied
    SYMMETRICALLY with ``lenient_name_clause`` so the column and the term get
    the exact same treatment. NUL characters are dropped from the term only:
    a column can't contain one.
    """
    return strip_nul(value).replace("'", "").replace(".", "").lower()


def lenient_name_clause(column: Any, term: str) -> Any:
    """Build a case-insensitive, apostrophe/period-lenient contains clause (#1).

    Normalizes BOTH the SQL column expression and the search term the same way
    (strip ' and ., lower-case) and does a LIKE contains match, so "Ralph's"
    matches "Ralphs". This is a function-based match (no index used); acceptable
    for the current data sizes — revisit with pg_trgm if these tables grow.

    :param column: The SQLAlchemy column/expression to match against.
    :param term: The raw user-supplied search term.
    :return: A SQLAlchemy boolean expression.
    """
    from sqlalchemy import func

    normalized_column = func.lower(func.replace(func.replace(column, "'", ""), ".", ""))
    pattern = f"%{normalize_search_text(term)}%"
    return normalized_column.like(pattern)


def day_range_bounds(
    date_from: Optional[Union[date, datetime]] = None,
    date_to: Optional[Union[date, datetime]] = None,
) -> Tuple[Optional[date], Optional[date]]:
    """Half-open ``[start, end)`` day bounds for filtering a timestamp column.

    Date pickers hand us whole calendar days, but the columns they filter
    (``created_at`` and friends) are timestamps. Comparing ``column <= date_to``
    casts that day to *midnight at its start*, so every row created during the
    last day of the range is dropped — a same-day range like "Jul 18 – Jul 18"
    matched nothing at all. The returned upper bound is therefore the day AFTER
    ``date_to`` and must be applied with ``lt`` (exclusive), not ``lte``.

    Datetimes are truncated to their calendar day: callers filter at day
    granularity, and truncating keeps both bounds symmetric. ``date_to`` of
    ``date.max`` has no day after it, and every day is on or before it, so it
    yields no upper bound.

    :param date_from: Inclusive first day of the range, or None.
    :param date_to: Inclusive last day of the range, or None.
    :return: ``(start_inclusive, end_exclusive)``, either side possibly None.
    """

    def as_day(value: Union[date, datetime]) -> date:
        return value.date() if isinstance(value, datetime) else value

    start = as_day(date_from) if date_from is not None else None
    end = None
    if date_to is not None and as_day(date_to) != date.max:
        end = as_day(date_to) + timedelta(days=1)
    return start, end


def day_range_q(
    field: str,
    date_from: Optional[Union[date, datetime]] = None,
    date_to: Optional[Union[date, datetime]] = None,
) -> Optional[Q]:
    """Build an inclusive calendar-day range ``Q`` for a timestamp column.

    Wraps :func:`day_range_bounds` so both bounds land on the same field:
    ``field >= date_from AND field < date_to + 1 day``.

    :param field: Name of the timestamp column to filter (e.g. ``created_at``).
    :param date_from: Inclusive first day of the range, or None.
    :param date_to: Inclusive last day of the range, or None.
    :return: The combined Q, or None when neither bound was given.
    """
    start, end = day_range_bounds(date_from, date_to)
    q: Optional[Q] = None
    if start is not None:
        q = Q(**{field: gte(start)})
    if end is not None:
        upper = Q(**{field: lt(end)})
        q = upper if q is None else q & upper
    return q


def excluding_id(exclude_id: Optional[Any], **filters: Any) -> Dict[str, Any]:
    """Uniqueness-check filters that ignore the row currently being updated.

    ``AppCRUDRouter`` passes the target id into ``exists_callback`` on update so
    a record can be saved without changing its unique fields; on create there is
    no id to exclude and the filters pass through unchanged.

    :param exclude_id: The id being updated, or None on create.
    :param filters: The field values whose uniqueness is being checked.
    :return: Filter kwargs suitable for ``Repository.exists``.
    """
    if exclude_id is None:
        return filters
    return {**filters, "id": ne(exclude_id)}


__all__ = [
    "Filter",
    "GreaterThan",
    "GreaterThanOrEqual",
    "LessThan",
    "LessThanOrEqual",
    "NotEqual",
    "Like",
    "ILike",
    "In",
    "NotIn",
    "IsNull",
    "IsNotNull",
    "Q",
    "gt",
    "gte",
    "lt",
    "lte",
    "ne",
    "like",
    "ilike",
    "in_array",
    "not_in_array",
    "is_null",
    "is_not_null",
    "strip_nul",
    "normalize_search_text",
    "lenient_name_clause",
    "day_range_bounds",
    "day_range_q",
    "excluding_id",
]
