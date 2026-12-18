# pylint: disable=C0114, C0116
"""Integration tests for provisional-approval job (Postgres + migrations via strr-test-utils)."""

from unittest.mock import patch

import pytest
from strr_api.models.application import Application
from strr_api.models.events import Events
from strr_api.models.rental import Registration
from strr_test_utils.approval_fixtures import (
    UPLOADED_AT,
    host_application_json,
    host_document,
    seed_approved_host_registration,
    stored_document_times,
)

from provisional_approval.job import (
    get_applications_in_full_review_status,
    process_applications,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    "registration_type",
    [
        Registration.RegistrationType.HOST,
        Registration.RegistrationType.STRATA_HOTEL,
    ],
    ids=["host", "strata_hotel"],
)
def test_returns_eligible_renewal_in_full_review(
    session,
    app,
    seed_full_review_host_renewal_application,
    registration_type,
):
    data = seed_full_review_host_renewal_application(
        registration_type=registration_type,
    )
    session.commit()

    rows = list(get_applications_in_full_review_status(app))

    assert len(rows) == 1
    assert rows[0].id == data["application"].id


def test_excludes_non_full_review_status(
    session, app, seed_full_review_host_renewal_application
):
    seed_full_review_host_renewal_application(status=Application.Status.PAID)
    session.commit()

    assert list(get_applications_in_full_review_status(app)) == []


def test_excludes_non_renewal_type(
    session, app, seed_full_review_host_renewal_application
):
    seed_full_review_host_renewal_application(type="registration")
    session.commit()

    assert list(get_applications_in_full_review_status(app)) == []


def test_excludes_non_eligible_registration_type(
    session, app, seed_full_review_host_renewal_application
):
    seed_full_review_host_renewal_application(
        registration_type=Registration.RegistrationType.PLATFORM,
    )
    session.commit()

    assert list(get_applications_in_full_review_status(app)) == []


@pytest.mark.conf(BATCH_SIZE="1")
def test_respects_batch_size(
    session, app, inject_config, seed_full_review_host_renewal_application
):
    first = seed_full_review_host_renewal_application()
    seed_full_review_host_renewal_application()
    session.commit()

    rows = list(get_applications_in_full_review_status(app))

    assert len(rows) == 1
    assert rows[0].id == first["application"].id


def test_process_applications_updates_status(
    session, app, seed_full_review_host_renewal_application
):
    """Approval path updates application when ApprovalService succeeds (mocked)."""
    data = seed_full_review_host_renewal_application()
    application = data["application"]
    session.commit()

    with patch(
        "provisional_approval.job.ApprovalService.approve_application",
        return_value=1,
    ) as mock_approve:
        with app.app_context():
            process_applications([application])

    mock_approve.assert_called_once_with(
        application=application,
        status=Application.Status.PROVISIONAL_REVIEW,
        event=Events.EventName.AUTO_APPROVAL_PROVISIONAL,
    )


def test_process_applications_renews_registration(session, app, mock_email_publisher):
    """The real approval renews the registration and keeps each document's upload time."""
    registration = seed_approved_host_registration(session)
    previous_expiry = registration.expiry_date
    application = Application(
        type="renewal",
        status=Application.Status.FULL_REVIEW,
        registration_type=Registration.RegistrationType.HOST,
        registration_id=registration.id,
        submitter_id=registration.user_id,
        payment_account=str(registration.sbc_account_id),
        application_number=Application.generate_unique_application_number(),
        application_json=host_application_json(
            renews_registration_id=registration.id,
            documents=[host_document("renewal-document")],
        ),
    )
    session.add(application)
    session.commit()

    process_applications([application])

    assert application.status == Application.Status.PROVISIONAL_REVIEW
    assert application.registration_id == registration.id
    assert registration.provisional_extension_applied
    assert registration.expiry_date > previous_expiry
    events = {
        event.event_name
        for event in Events.query.filter_by(application_id=application.id)
    }
    assert events == {
        Events.EventName.AUTO_APPROVAL_PROVISIONAL,
        Events.EventName.REGISTRATION_CREATED,
    }
    mock_email_publisher.assert_called_once()
    assert stored_document_times(session, registration.id) == {
        "renewal-document": UPLOADED_AT
    }
