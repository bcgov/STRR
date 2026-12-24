"""Integration tests for which renewals stop the later renewal reminders (Postgres via strr-test-utils)."""

from datetime import datetime
from datetime import time
from datetime import timedelta
from uuid import uuid4

import pytest
from strr_api.enums.enum import RegistrationStatus
from strr_api.models import Application
from strr_api.models import Registration
from strr_api.models import User
from strr_api.utils.date_util import DateUtil
from strr_api.utils.renewal_window import RenewalWindow

from renewal_reminders.job import has_renewal_in_progress_or_approved
from renewal_reminders.job import send_fourteen_days_reminder
from renewal_reminders.job import send_thirty_days_reminder_for_strata_hotels
from renewal_reminders.job import send_three_days_reminder

pytestmark = pytest.mark.integration

APPROVED = Application.Status.AUTO_APPROVED


def _add_registration(session, registration_type=Registration.RegistrationType.HOST, days=14):
    """Add an active registration that expires at the end of the Vancouver day ``days`` from now."""
    user = User()
    session.add(user)
    session.flush()
    expiry_day = DateUtil.now_as_legislation_timezone().date() + timedelta(days=days)
    registration = Registration(
        registration_type=registration_type,
        registration_number=f"T{uuid4().hex[:12]}",
        sbc_account_id=1,
        status=RegistrationStatus.ACTIVE,
        user_id=user.id,
        start_date=datetime.combine(expiry_day - timedelta(days=365), time(8)),
        expiry_date=datetime.combine(expiry_day, time(23, 59, 59)),
    )
    session.add(registration)
    session.flush()
    return registration


def _add_renewal(session, registration, status, application_date, app_type="renewal"):
    session.add(
        Application(
            type=app_type,
            application_json={},
            application_number=Application.generate_unique_application_number(),
            registration_id=registration.id,
            registration_type=registration.registration_type,
            status=status,
            application_date=application_date,
        )
    )
    session.flush()


def _window_start(registration):
    return RenewalWindow.for_registration(registration).start_utc


@pytest.mark.parametrize(
    ("status", "when", "app_type", "expected"),
    [
        # A renewal approved in an earlier cycle doesn't count (REGBACKLOG-524).
        (APPROVED, "earlier_cycle", "renewal", False),
        (APPROVED, "just_before_window", "renewal", False),
        (APPROVED, "window_start", "renewal", True),
        (Application.Status.PROVISIONAL_REVIEW, "in_window", "renewal", True),
        (Application.Status.FULL_REVIEW_APPROVED, "in_window", "renewal", True),
        # A submitted renewal still in progress counts, whenever it was submitted.
        (Application.Status.FULL_REVIEW, "earlier_cycle", "renewal", True),
        (Application.Status.DRAFT, "in_window", "renewal", False),
        (Application.Status.PAYMENT_DUE, "in_window", "renewal", False),
        (Application.Status.DECLINED, "in_window", "renewal", False),
        # Only renewals count, not the original application.
        (APPROVED, "in_window", "registration", False),
    ],
)
def test_has_renewal_in_progress_or_approved(session, app, status, when, app_type, expected):
    registration = _add_registration(session)
    window_start = _window_start(registration)
    application_date = {
        "earlier_cycle": window_start - timedelta(days=300),
        "just_before_window": window_start - timedelta(microseconds=1),
        "window_start": window_start,
        "in_window": window_start + timedelta(days=1),
    }[when]
    _add_renewal(session, registration, status, application_date, app_type)

    assert has_renewal_in_progress_or_approved(registration) is expected


def test_has_renewal_in_progress_or_approved_without_renewal(session, app):
    assert has_renewal_in_progress_or_approved(_add_registration(session)) is False


@pytest.mark.parametrize(
    ("handler", "registration_type", "days"),
    [
        (send_fourteen_days_reminder, Registration.RegistrationType.HOST, 14),
        (send_three_days_reminder, Registration.RegistrationType.HOST, 3),
        (send_fourteen_days_reminder, Registration.RegistrationType.PLATFORM, 14),
        (
            send_thirty_days_reminder_for_strata_hotels,
            Registration.RegistrationType.STRATA_HOTEL,
            30,
        ),
    ],
)
def test_later_reminder_sent_when_only_renewal_is_from_earlier_cycle(
    session, app, mocker, handler, registration_type, days
):
    """PL728364950's case: last year's approved renewal doesn't stop this year's reminders."""
    registration = _add_registration(session, registration_type, days)
    _add_renewal(session, registration, APPROVED, _window_start(registration) - timedelta(days=300))
    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )

    if registration_type == Registration.RegistrationType.STRATA_HOTEL:
        handler(app)
    else:
        handler(app, registration_type)

    sent_ids = [c.kwargs["registration"].id for c in mock_email.call_args_list]
    assert registration.id in sent_ids
