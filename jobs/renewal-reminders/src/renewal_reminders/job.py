# Copyright © 2025 Province of British Columbia
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Registration Renewal Reminder Job."""

from datetime import date
from datetime import timedelta
import logging
import os
import traceback

from flask import Flask
from flask_migrate import Migrate
from sqlalchemy import and_
from sqlalchemy import exists
from sqlalchemy import func
from sqlalchemy import or_
from strr_api.enums.enum import ApplicationType
from strr_api.enums.enum import RegistrationStatus
from strr_api.models import CustomerInteraction
from strr_api.models import db
from strr_api.models.application import Application
from strr_api.models.rental import Registration
from strr_api.services.application_service import RENEWAL_APPROVED_STATES
from strr_api.services.application_service import RENEWAL_FINISHED_STATES
from strr_api.services.email_service import EmailService
from strr_api.services.events_service import Events
from strr_api.services.events_service import EventsService
from strr_api.services.flags import flags
from strr_api.services.flags import RENEWAL_GRACE_PERIOD
from strr_api.utils.date_util import DateUtil
from strr_api.utils.renewal_window import RenewalWindow

from renewal_reminders.config import _Config
from renewal_reminders.config import CONFIGURATION
from renewal_reminders.utils.logging import setup_logging

from .app import create_app

setup_logging(os.path.join(os.path.abspath(os.path.dirname(__file__)), "logging.conf"))


def vancouver_date_in(days: int) -> date:
    """Return the date ``days`` from today in Vancouver.

    The stored expiry_date is a Vancouver date with no time zone, so compare it with this date.
    """
    return DateUtil.now_as_legislation_timezone().date() + timedelta(days=days)


def renewal_job_key(target_date: date, days: int = 0) -> str:
    """create a job key for this particular type of run."""
    return f"{target_date.year}:RENEWAL_REMINDER:{days}"


def has_renewal_in_progress_or_approved(registration: Registration) -> bool:
    """Return True if the registration's renewal is under way, so later reminders aren't needed.

    This is the rule /todos uses to hide Renew: a submitted renewal that is still in progress,
    whenever it was submitted, or a renewal submitted in the current renewal window that was
    approved, provisionally or in full. A renewal approved in an earlier window, a declined
    renewal, a draft and a renewal waiting for payment don't count.
    """
    window_start = RenewalWindow.for_registration(registration).start_utc
    not_in_progress = [
        Application.Status.DRAFT.value,
        Application.Status.PAYMENT_DUE.value,
        *[status.value for status in RENEWAL_FINISHED_STATES],
    ]
    approved = [status.value for status in RENEWAL_APPROVED_STATES]
    return db.session.query(
        exists().where(
            Application.registration_id == registration.id,
            Application.type == ApplicationType.RENEWAL.value,
            or_(
                Application.status.notin_(not_in_progress),
                and_(
                    Application.status.in_(approved),
                    Application.application_date >= window_start,
                ),
            ),
        )
    ).scalar()


def send_forty_days_reminder(app, registration_type):
    """Send the reminder before 40 days."""
    with app.app_context():
        app.logger.info("Starting 40 days renewal notifications")

        days = 40
        target_date = vancouver_date_in(days)
        job_key = renewal_job_key(target_date, days)

        # Create the subquery correlating CustomerInteraction to Registrations
        interaction_exists = exists().where(
            CustomerInteraction.registration_id == Registration.id,
            CustomerInteraction.idempotency_key == job_key,
        )

        # Filter the registrations (Database-level exclusion)
        registrations = Registration.query.filter(
            Registration.registration_type == registration_type,
            Registration.status == RegistrationStatus.ACTIVE,
            func.date(Registration.expiry_date) == target_date,
            ~interaction_exists,  # Only return records that lack this specific interaction
        ).all()

        app.logger.info(f"Found {len(registrations)} active registrations expiring in 40 days.")

        for reg in registrations:
            app.logger.info(
                f"Sending reminder for registration ID: {reg.id} using job key {job_key}"
            )

            EmailService.send_renewal_reminder_for_registration(
                registration=reg, interaction=job_key
            )
            EventsService.save_event(
                event_type=Events.EventType.REGISTRATION,
                event_name=Events.EventName.RENEWAL_REMINDER_SENT,
                registration_id=reg.id,
            )
        app.logger.info("Finished sending 40 days renewal notifications")


def send_three_days_reminder(app, registration_type):
    """Send the reminder 3 days before expiry."""
    with app.app_context():
        app.logger.info("Starting 3 days renewal notifications")

        days = 3
        target_date = vancouver_date_in(days)
        job_key = renewal_job_key(target_date, days)

        # Create the subquery correlating CustomerInteraction to Registrations
        interaction_exists = exists().where(
            CustomerInteraction.registration_id == Registration.id,
            CustomerInteraction.idempotency_key == job_key,
        )
        registrations = Registration.query.filter(
            Registration.registration_type == registration_type,
            Registration.status == RegistrationStatus.ACTIVE,
            func.date(Registration.expiry_date) == target_date,
            ~interaction_exists,
        ).all()
        app.logger.info(f"Found {len(registrations)} active registrations expiring in 3 days.")
        for reg in registrations:
            if not has_renewal_in_progress_or_approved(reg):
                app.logger.info(f"Sending reminder for registration ID: {reg.id}")
                EmailService.send_renewal_reminder_for_registration(
                    registration=reg, interaction=job_key
                )
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.RENEWAL_REMINDER_SENT,
                    registration_id=reg.id,
                )
        app.logger.info("Finished sending 3 days renewal notifications.")


def send_fourteen_days_reminder(app, registration_type):
    """Send the reminder before 14 days."""
    with app.app_context():
        app.logger.info("Starting 14 days renewal notifications")
        days = 14
        target_date = vancouver_date_in(days)
        job_key = renewal_job_key(target_date, days)

        # Create the subquery correlating CustomerInteraction to Registrations
        interaction_exists = exists().where(
            CustomerInteraction.registration_id == Registration.id,
            CustomerInteraction.idempotency_key == job_key,
        )

        registrations = Registration.query.filter(
            Registration.registration_type == registration_type,
            Registration.status == RegistrationStatus.ACTIVE,
            func.date(Registration.expiry_date) == target_date,
            ~interaction_exists,
        ).all()
        app.logger.info(f"Found {len(registrations)} active registrations expiring in 14 days.")
        for reg in registrations:
            if not has_renewal_in_progress_or_approved(reg):
                app.logger.info(f"Sending reminder for registration ID: {reg.id}")
                EmailService.send_renewal_reminder_for_registration(
                    registration=reg, interaction=job_key
                )
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.RENEWAL_REMINDER_SENT,
                    registration_id=reg.id,
                )
        app.logger.info("Finished sending 14 days renewal notifications")


def send_sixty_days_reminder_for_strata_hotels(app):
    """Send the reminder before 60 days."""
    with app.app_context():
        app.logger.info("Starting 60 days renewal notifications")
        days = 60
        target_date = vancouver_date_in(days)
        job_key = renewal_job_key(target_date, days)

        # Create the subquery correlating CustomerInteraction to Registrations
        interaction_exists = exists().where(
            CustomerInteraction.registration_id == Registration.id,
            CustomerInteraction.idempotency_key == job_key,
        )

        registrations = Registration.query.filter(
            Registration.registration_type == Registration.RegistrationType.STRATA_HOTEL,
            Registration.status == RegistrationStatus.ACTIVE,
            func.date(Registration.expiry_date) == target_date,
            ~interaction_exists,
        ).all()
        app.logger.info(
            f"Found {len(registrations)} active strata hotel registrations expiring in 60 days."
        )
        for reg in registrations:
            app.logger.info(f"Sending reminder for registration ID: {reg.id}")
            EmailService.send_renewal_reminder_for_registration(
                registration=reg, interaction=job_key
            )
            EventsService.save_event(
                event_type=Events.EventType.REGISTRATION,
                event_name=Events.EventName.RENEWAL_REMINDER_SENT,
                registration_id=reg.id,
            )
        app.logger.info("Finished sending 60 days renewal notifications")


def send_thirty_days_reminder_for_strata_hotels(app):
    """Send the reminder before 30 days."""
    with app.app_context():
        app.logger.info("Starting 30 days renewal notifications")
        days = 30
        target_date = vancouver_date_in(days)
        job_key = renewal_job_key(target_date, days)

        # Create the subquery correlating CustomerInteraction to Registrations
        interaction_exists = exists().where(
            CustomerInteraction.registration_id == Registration.id,
            CustomerInteraction.idempotency_key == job_key,
        )

        registrations = Registration.query.filter(
            Registration.registration_type == Registration.RegistrationType.STRATA_HOTEL,
            Registration.status == RegistrationStatus.ACTIVE,
            func.date(Registration.expiry_date) == target_date,
            ~interaction_exists,
        ).all()
        app.logger.info(f"Found {len(registrations)} active registrations expiring in 30 days.")
        for reg in registrations:
            if not has_renewal_in_progress_or_approved(reg):
                app.logger.info(f"Sending reminder for registration ID: {reg.id}")
                EmailService.send_renewal_reminder_for_registration(
                    registration=reg, interaction=job_key
                )
                EventsService.save_event(
                    event_type=Events.EventType.REGISTRATION,
                    event_name=Events.EventName.RENEWAL_REMINDER_SENT,
                    registration_id=reg.id,
                )
        app.logger.info("Finished sending 30 days renewal notifications")


def run(app: Flask = None):
    """Run the renewal reminder job."""
    if app is None:
        app = create_app()
    try:
        flags.init_app(app, (RENEWAL_GRACE_PERIOD,))
        with app.app_context():
            app.logger.info("Starting renewal reminder job")
            send_forty_days_reminder(app, registration_type=Registration.RegistrationType.HOST)
            send_fourteen_days_reminder(app, registration_type=Registration.RegistrationType.HOST)
            send_three_days_reminder(app, registration_type=Registration.RegistrationType.HOST)
            send_forty_days_reminder(app, registration_type=Registration.RegistrationType.PLATFORM)
            send_fourteen_days_reminder(
                app, registration_type=Registration.RegistrationType.PLATFORM
            )
            send_sixty_days_reminder_for_strata_hotels(app)
            send_thirty_days_reminder_for_strata_hotels(app)
            app.logger.info("Renewal reminder job completed")
    except Exception as err:  # pylint: disable=broad-except
        app.logger.error(f"Unexpected error: {str(err)}")
        app.logger.error(traceback.format_exc())
    finally:
        flags.close(app)
