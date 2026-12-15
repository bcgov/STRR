"""Integration tests for auto-approval processing through the real approval path."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from strr_api.models import User
from strr_api.models.application import Application
from strr_api.models.events import Events
from strr_api.models.rental import Registration
from strr_api.services import ApprovalService
from strr_test_utils.approval_fixtures import (
    UPLOADED_AT,
    host_application_json,
    host_document,
    stored_document_times,
)

from auto_approval.job import process_applications

pytestmark = pytest.mark.integration

# A local government that allows short-term rentals, exempts the principal-residence
# requirement and needs no business licence: the host application is approved outright.
PERMISSIVE_JURISDICTION = {
    "organizationNm": "Test Municipality",
    "isStrProhibited": False,
    "isPrincipalResidenceRequired": False,
    "isBusinessLicenceRequired": False,
}


@pytest.mark.parametrize(
    "extra_unit_details",
    [{}, {"jurisdiction": "Test Municipality"}],
    ids=["schema_fields_only", "with_unit_details_jurisdiction"],
)
def test_auto_approves_host_application(
    session, app, mock_email_publisher, extra_unit_details
):
    """A qualifying host application is approved, and each document keeps its upload time."""
    user = User()
    session.add(user)
    session.flush()
    application = Application(
        type="registration",
        status=Application.Status.PAID,
        registration_type=Registration.RegistrationType.HOST,
        submitter_id=user.id,
        payment_account="1234",
        application_date=datetime.now(timezone.utc),
        application_number=Application.generate_unique_application_number(),
        application_json=host_application_json(
            documents=[host_document("application-document")],
            extra_unit_details=extra_unit_details,
        ),
    )
    session.add(application)
    session.commit()

    with (
        patch("auto_approval.job.AuthService.get_service_client_token"),
        patch.object(
            ApprovalService,
            "getSTRDataForAddress",
            return_value=PERMISSIVE_JURISDICTION,
        ),
    ):
        process_applications(app, [application])

    # Errors are caught and the application sent to an examiner, so the status is the signal.
    assert application.status == Application.Status.AUTO_APPROVED
    registration = session.get(Registration, application.registration_id)
    assert registration.registration_type == Registration.RegistrationType.HOST
    events = {
        event.event_name
        for event in Events.query.filter_by(application_id=application.id)
    }
    assert events == {
        Events.EventName.AUTO_APPROVAL_APPROVED,
        Events.EventName.REGISTRATION_CREATED,
    }
    mock_email_publisher.assert_called_once()
    assert stored_document_times(session, registration.id) == {
        "application-document": UPLOADED_AT
    }
