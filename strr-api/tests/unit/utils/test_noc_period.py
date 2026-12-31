from datetime import datetime, timezone

import pytest
from freezegun import freeze_time

from strr_api.utils.noc_period import get_noc_period


@pytest.mark.parametrize(
    "now, start_utc, end_utc",
    [
        # The example in REGBACKLOG-90: sent April 21, ends April 29 at 11:59:59 pm Vancouver
        ("2026-04-21T19:00:00Z", datetime(2026, 4, 22, 7), datetime(2026, 4, 30, 6, 59, 59)),
        # 6 pm on April 21 in Vancouver is already April 22 in UTC
        ("2026-04-22T01:00:00Z", datetime(2026, 4, 22, 7), datetime(2026, 4, 30, 6, 59, 59)),
        # Winter: this also fails if the timezone data predates permanent daylight saving time
        ("2026-12-23T20:00:00Z", datetime(2026, 12, 24, 7), datetime(2027, 1, 1, 6, 59, 59)),
    ],
)
def test_noc_ends_at_the_end_of_the_eighth_vancouver_day(now, start_utc, end_utc):
    with freeze_time(now):
        start, end = get_noc_period(8)

    assert start == start_utc.replace(tzinfo=timezone.utc)
    assert end == end_utc.replace(tzinfo=timezone.utc)
