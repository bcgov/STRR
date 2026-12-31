"""Unit tests for renewal reminder job (no database)."""

from __future__ import annotations

from datetime import datetime
from datetime import timezone
from functools import partial
import logging
from unittest.mock import call
from unittest.mock import MagicMock
from unittest.mock import patch

from freezegun import freeze_time
from ldclient.integrations.test_data import TestData as FlagData
import pytest
from strr_api.models.rental import Registration
from strr_api.services.events_service import Events
from strr_api.services.flags import flags
from strr_api.services.flags import RENEWAL_GRACE_PERIOD

from renewal_reminders.job import create_app
from renewal_reminders.job import renewal_job_key
from renewal_reminders.job import run
from renewal_reminders.job import send_forty_days_reminder
from renewal_reminders.job import send_fourteen_days_reminder
from renewal_reminders.job import send_sixty_days_reminder_for_strata_hotels
from renewal_reminders.job import send_thirty_days_reminder_for_strata_hotels
from renewal_reminders.job import send_three_days_reminder


@pytest.fixture
def job_app(mocker):
    mocker.patch("renewal_reminders.app.db.init_app")
    return create_app("unittest")


@pytest.fixture
def mock_flask_app_for_run(mocker):
    """Minimal Flask app stub used when exercising ``run()`` in isolation."""
    mock_app = MagicMock(config={}, extensions={})
    context = MagicMock()
    context.__enter__ = MagicMock(return_value=None)
    context.__exit__ = MagicMock(return_value=False)
    mock_app.app_context.return_value = context
    return mock_app


def _registration_query_mock(registrations):
    filter_result = MagicMock()
    filter_result.all.return_value = registrations
    query_mock = MagicMock()
    query_mock.filter.return_value = filter_result
    return query_mock


def test_renewal_job_key_format():
    assert (
        renewal_job_key(datetime(2027, 3, 15, tzinfo=timezone.utc), 14)
        == "2027:RENEWAL_REMINDER:14"
    )


@freeze_time("2026-06-01 12:00:00+00:00")
def test_send_forty_days_reminder_sends_email_and_event(job_app, mocker):
    reg = MagicMock()
    reg.id = 101

    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )
    mock_events = mocker.patch("renewal_reminders.job.EventsService.save_event")

    with job_app.app_context():
        with patch(
            "renewal_reminders.job.Registration.query",
            _registration_query_mock([reg]),
        ):
            send_forty_days_reminder(job_app, Registration.RegistrationType.HOST)

    expected_key = "2026:RENEWAL_REMINDER:40"
    mock_email.assert_called_once_with(registration=reg, interaction=expected_key)
    mock_events.assert_called_once_with(
        event_type=Events.EventType.REGISTRATION,
        event_name=Events.EventName.RENEWAL_REMINDER_SENT,
        registration_id=101,
    )


@freeze_time("2026-06-01 12:00:00+00:00")
def test_send_forty_days_reminder_no_registrations(job_app, mocker):
    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )
    mock_events = mocker.patch("renewal_reminders.job.EventsService.save_event")

    with job_app.app_context():
        with patch(
            "renewal_reminders.job.Registration.query",
            _registration_query_mock([]),
        ):
            send_forty_days_reminder(job_app, Registration.RegistrationType.PLATFORM)

    mock_email.assert_not_called()
    mock_events.assert_not_called()


@pytest.mark.parametrize(
    ("handler", "registration_type_arg", "days"),
    [
        (send_fourteen_days_reminder, Registration.RegistrationType.HOST, 14),
        (send_three_days_reminder, Registration.RegistrationType.HOST, 3),
        (send_fourteen_days_reminder, Registration.RegistrationType.PLATFORM, 14),
        (send_thirty_days_reminder_for_strata_hotels, None, 30),
    ],
)
@pytest.mark.parametrize("renewal_under_way", [False, True])
@freeze_time("2026-06-01 12:00:00+00:00")
def test_later_reminder_is_sent_unless_renewal_under_way(
    job_app, mocker, handler, registration_type_arg, days, renewal_under_way
):
    """The 14-, 3- and 30-day reminders go out only when no renewal is under way."""
    reg = MagicMock()
    reg.id = 77

    mock_under_way = mocker.patch(
        "renewal_reminders.job.has_renewal_in_progress_or_approved",
        return_value=renewal_under_way,
    )
    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )
    mock_events = mocker.patch("renewal_reminders.job.EventsService.save_event")
    args = (job_app,) if registration_type_arg is None else (job_app, registration_type_arg)

    with job_app.app_context():
        with patch(
            "renewal_reminders.job.Registration.query",
            _registration_query_mock([reg]),
        ):
            handler(*args)

    mock_under_way.assert_called_once_with(reg)
    if renewal_under_way:
        mock_email.assert_not_called()
        mock_events.assert_not_called()
    else:
        mock_email.assert_called_once_with(
            registration=reg, interaction=f"2026:RENEWAL_REMINDER:{days}"
        )
        mock_events.assert_called_once()


@freeze_time("2026-06-01 12:00:00+00:00")
def test_send_sixty_days_strata_hotel_sends_without_application_query(job_app, mocker):
    reg = MagicMock()
    reg.id = 200

    mock_email = mocker.patch(
        "renewal_reminders.job.EmailService.send_renewal_reminder_for_registration"
    )
    mock_events = mocker.patch("renewal_reminders.job.EventsService.save_event")

    with job_app.app_context():
        with patch(
            "renewal_reminders.job.Registration.query",
            _registration_query_mock([reg]),
        ):
            send_sixty_days_reminder_for_strata_hotels(job_app)

    mock_email.assert_called_once_with(registration=reg, interaction="2026:RENEWAL_REMINDER:60")
    mock_events.assert_called_once()


@pytest.mark.parametrize("enabled", [False, True])
def test_run_invokes_all_reminder_steps(mocker, job_app, enabled, caplog):
    data = FlagData.data_source()
    data.update(data.flag(RENEWAL_GRACE_PERIOD).variation_for_all(enabled))
    mocker.patch.object(flags, "init_app", partial(flags.init_app, td=data))
    m40 = mocker.patch("renewal_reminders.job.send_forty_days_reminder")
    m14 = mocker.patch("renewal_reminders.job.send_fourteen_days_reminder")
    m3 = mocker.patch("renewal_reminders.job.send_three_days_reminder")
    m60 = mocker.patch("renewal_reminders.job.send_sixty_days_reminder_for_strata_hotels")
    m30 = mocker.patch("renewal_reminders.job.send_thirty_days_reminder_for_strata_hotels")

    with caplog.at_level(logging.INFO):
        run(job_app)

    assert f"startup {RENEWAL_GRACE_PERIOD}={enabled}" in caplog.text
    assert "featureflags" not in job_app.extensions

    host = Registration.RegistrationType.HOST
    platform = Registration.RegistrationType.PLATFORM

    m40.assert_has_calls(
        [
            call(job_app, registration_type=host),
            call(job_app, registration_type=platform),
        ]
    )
    m14.assert_has_calls(
        [
            call(job_app, registration_type=host),
            call(job_app, registration_type=platform),
        ]
    )
    m3.assert_called_once_with(job_app, registration_type=host)
    m60.assert_called_once_with(job_app)
    m30.assert_called_once_with(job_app)


def test_run_creates_app_when_none(mocker, mock_flask_app_for_run):
    mock_create = mocker.patch(
        "renewal_reminders.job.create_app", return_value=mock_flask_app_for_run
    )
    mocker.patch("renewal_reminders.job.send_forty_days_reminder")
    mocker.patch("renewal_reminders.job.send_fourteen_days_reminder")
    mocker.patch("renewal_reminders.job.send_three_days_reminder")
    mocker.patch("renewal_reminders.job.send_sixty_days_reminder_for_strata_hotels")
    mocker.patch("renewal_reminders.job.send_thirty_days_reminder_for_strata_hotels")

    run()

    mock_create.assert_called_once_with()
    mock_flask_app_for_run.logger.info.assert_called()


def test_run_logs_on_unexpected_error(mocker, mock_flask_app_for_run):
    mocker.patch(
        "renewal_reminders.job.send_forty_days_reminder",
        side_effect=RuntimeError("boom"),
    )

    run(mock_flask_app_for_run)

    mock_flask_app_for_run.logger.error.assert_called()
    assert mock_flask_app_for_run.logger.error.call_count >= 2
