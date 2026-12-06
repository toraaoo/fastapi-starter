from datetime import datetime
from typing import TypeVar, List, Optional

from pydantic import Field

from ..core.base import BaseModel

T = TypeVar("T", bound=BaseModel)

# Upper bound on a requested page number: past it (page - 1) * limit can
# overflow the database's int64 OFFSET, a 500 rather than a 400.
MAX_PAGE = 1_000_000


class PaginationParams(BaseModel):
    """
    Common pagination parameters for API requests.
    """

    page: int = Field(default=1, ge=1, le=MAX_PAGE)
    # Ceiling raised 100 -> 500 so reference-data loads (all users / brands /
    # categories for dropdowns, a warehouse's full SKU list for order stock
    # checks, a client's order history) can be fetched in a single page instead
    # of 422-ing. Still bounded; existing 100-page paginators are unaffected.
    limit: int = Field(default=10, ge=1, le=500)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


class PaginationInfo(BaseModel):
    """
    Common pagination information for API responses.
    """

    total_items: int
    total_pages: int
    current_page: int
    items_per_page: int
    has_next: bool
    has_previous: bool
    next_page_url: Optional[str] = None
    previous_page_url: Optional[str] = None
    # Delta-sync marker (J-054): set only by lists that accept `updatedSince`.
    # The UTC time the list was read, taken BEFORE the query, so a client can
    # send it back as its next `updatedSince` (minus a safety overlap). Its
    # presence also tells the app this backend honours `updatedSince` here; an
    # older backend omits it and the app falls back to full pulls.
    server_time: Optional[datetime] = None


class PaginatedResponse[T](BaseModel):
    """
    Common paginated response schema.
    """

    items: List[T]
    pagination: PaginationInfo
