"""Notice of Consideration (NOC) period, the same for applications and registrations."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from strr_api.utils.date_util import DateUtil


def get_noc_period(days: int) -> tuple[datetime, datetime]:
    """Return the start and end of an NOC sent now, as Vancouver times.

    The day the NOC is sent isn't counted: the period starts at the beginning of the next day
    and ends at 11:59:59 pm on the last day, e.g. sent on April 21 with 8 days, it ends on April 29.
    """
    vancouver = ZoneInfo(DateUtil.LEGISLATIVE_TIMEZONE)
    sent_date = DateUtil.now_as_legislation_timezone().date()
    start = datetime.combine(sent_date + timedelta(days=1), time.min, tzinfo=vancouver)
    end = datetime.combine(sent_date + timedelta(days=days), time(23, 59, 59), tzinfo=vancouver)
    return start, end
