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
"""registration Expiry Job."""

import logging
import os
import traceback
from datetime import datetime, time

from flask import Flask
from sentry_sdk.integrations.logging import LoggingIntegration
from sqlalchemy import and_
from strr_api.enums.enum import RegistrationStatus
from strr_api.models import db
from strr_api.models.events import Events
from strr_api.models.rental import Registration
from strr_api.services.events_service import EventsService
from strr_api.services.flags import RENEWAL_GRACE_PERIOD, flags
from strr_api.utils.date_util import DateUtil

from registration_expiry.config import CONFIGURATION
from registration_expiry.utils.logging import setup_logging

setup_logging(os.path.join(os.path.abspath(os.path.dirname(__file__)), "logging.conf"))

SENTRY_LOGGING = LoggingIntegration(event_level=logging.ERROR)  # send errors as events


def create_app(run_mode=os.getenv("FLASK_ENV", "production")):
    """Return a configured Flask App using the Factory method."""
    app = Flask(__name__)
    app.config.from_object(CONFIGURATION[run_mode])
    db.init_app(app)
    register_shellcontext(app)
    return app


def register_shellcontext(app):
    """Register shell context objects."""

    def shell_context():
        """Shell context objects."""
        return {"app": app}

    app.shell_context_processor(shell_context)


def update_status_for_registration_expired_applications(app):
    """Expire the active and suspended registrations whose expiry date has passed in Vancouver.

    The stored expiry_date is a Vancouver date with no time zone, so it is compared as is. A
    registration stays valid until the end of its expiry date.
    """
    start_of_today = datetime.combine(
        DateUtil.now_as_legislation_timezone().date(), time.min
    )

    rentals = Registration.query.filter(
        and_(
            Registration.status.in_(
                [RegistrationStatus.ACTIVE.value, RegistrationStatus.SUSPENDED.value]
            ),
            Registration.expiry_date < start_of_today,
        )
    ).all()

    # Update registration status to expired.
    for rental in rentals:
        try:
            app.logger.info(f"Processing registration # {str(rental.id)}")
            app.logger.info(f"Updating status for registration {str(rental.id)}")
            rental.status = RegistrationStatus.EXPIRED.value
            rental.save()
            EventsService.save_event(
                event_type=Events.EventType.REGISTRATION,
                event_name=Events.EventName.REGISTRATION_EXPIRED,
                registration_id=rental.id,
            )
            app.logger.info(f"Registration {str(rental.id)} status updated to expired")
        except Exception as err:  # pylint: disable=broad-except
            app.logger.error(f"Unexpected error: {str(err)}")
            app.logger.error(traceback.format_exc())


def run():
    """Run the registration-expiry job."""
    app = create_app()
    try:
        flags.init_app(app, (RENEWAL_GRACE_PERIOD,))
        with app.app_context():
            app.logger.info("Starting registration expiry job")
            update_status_for_registration_expired_applications(app)
    except Exception as err:  # pylint: disable=broad-except
        app.logger.error(f"Unexpected error: {str(err)}")
    finally:
        flags.close(app)
