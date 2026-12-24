"""Integration tests for which expiry dates each renewal reminder selects (Postgres via strr-test-utils)."""

from datetime import date
from datetime import datetime
from datetime import time
from datetime import timedelta
from uuid import uuid4

from freezegun import freeze_time
import pytest
from strr_api.enums.enum import RegistrationStatus
from strr_api.models import Registration
from strr_api.models import User

from renewal_reminders.job import send_forty_days_reminder
from renewal_reminders.job import send_fourteen_days_reminder
from renewal_reminders.job import send_sixty_days_reminder_for_strata_hotels
from renewal_reminders.job import send_thirty_days_reminder_for_strata_hotels
from renewal_reminders.job import send_three_days_reminder

pytestmark = pytest.mark.integration

HOST = Registration.RegistrationType.HOST
PLATFORM = Registration.RegistrationType.PLATFORM
STRATA_HOTEL = Registration.RegistrationType.STRATA_HOTEL


@pytest.mark.parametrize(
    ("now_utc", "vancouver_today"),
    [
        # Daylight time: 6 pm, 11:59:59 pm and midnight in Vancouver.
        ("2026-06-02 01:00:00", date(2026, 6, 1)),
        ("2026-06-02 06:59:59", date(2026, 6, 1)),
        ("2026-06-02 07:00:00", date(2026, 6, 2)),
        # Standard time (before March 9, 2026): 11:59:59 pm and midnight in Vancouver.
        ("2026-01-16 07:59:59", date(2026, 1, 15)),
        ("2026-01-16 08:00:00", date(2026, 1, 16)),
    ],
)
@pytest.mark.parametrize(
    ("handler", "registration_type", "days"),
    [
        (send_forty_days_reminder, HOST, 40),
        (send_fourteen_days_reminder, HOST, 14),
        (send_three_days_reminder, HOST, 3),
        (send_forty_days_reminder, PLATFORM, 40),
        (send_fourteen_days_reminder, PLATFORM, 14),
        (send_sixty_days_reminder_for_strata_hotels, STRATA_HOTEL, 60),
        (send_thirty_days_reminder_for_strata_hotels, STRATA_HOTEL, 30),
    ],
)
def test_reminder_counts_days_from_the_vancouver_date(
    session, app, mocker, handler, registration_type, days, now_utc, vancouver_today
):
    """Only the registration expiring exactly ``days`` after today in Vancouver gets the reminder."""
    user = User()
    session.add(user)
    session.flush()
    registrations = {}
    for offset in (-1, 0, 1):
        expiry_day = vancouver_today + timedelta(days=days + offset)
        registrations[offset] = Registration(
            registration_type=registration_type,
            registration_number=f"T{uuid4().hex[:12]}",
            sbc_account_id=1,
            status=RegistrationStatus.ACTIVE,
            user_id=user.id,
            start_date=datetime.combine(expiry_day - timedelta(days=365), time(8)),
            expiry_date=datetime.combine(expiry_day, time(23, 59, 59)),
        )
    session.add_all(registrations.values())
    session.flush()
    ids = {offset: registration.id for offset, registration in registrations.items()}
    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )

    with freeze_time(now_utc):
        if registration_type == STRATA_HOTEL:
            handler(app)
        else:
            handler(app, registration_type)

    sent_ids = {c.kwargs["registration"].id for c in mock_email.call_args_list}
    assert sent_ids & set(ids.values()) == {ids[0]}
