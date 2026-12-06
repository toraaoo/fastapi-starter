"""Business-day helpers.

The business runs in ``APP_TIMEZONE`` while the API containers run on UTC, so
``date.today()`` can be a different day than the business's. Anything that
means "today" for the business (due dates, dashboards, reports) must use
:func:`local_today`.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..config import settings

BUSINESS_TZ = ZoneInfo(settings.app.timezone)


def local_today() -> date:
    """Today's date in the business timezone, regardless of the server's."""
    return datetime.now(BUSINESS_TZ).date()


def local_date(value: datetime) -> date:
    """The business-timezone calendar date of an instant (naive values are taken as UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(BUSINESS_TZ).date()
