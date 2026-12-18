"""Helpers for integration tests that run the real approval path.

``ApprovalService.approve_application`` creates or renews a registration and copies the
application's documents onto it. These helpers build application JSON that path accepts,
seed an approved registration to renew, and read back what was stored, so job tests can
run the strr-api version they are pinned to against the schema at migration head.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session
from strr_api.enums.enum import ApplicationType
from strr_api.models import Registration, User
from strr_api.services.registration_service import RegistrationService

# An upload time late in the UTC day: storing only its date would lose the time of day.
UPLOAD_DATE = "2026-12-01T22:30:00.000Z"
UPLOADED_AT = datetime(2026, 12, 1, 22, 30, tzinfo=timezone.utc)

_HOST_REGISTRATION = {
    "registrationType": "HOST",
    "primaryContact": {
        "firstName": "Test",
        "lastName": "Host",
        "dateOfBirth": "1986-10-23",
        "phoneNumber": "604-999-9999",
        "emailAddress": "host@example.com",
        "mailingAddress": {
            "country": "CA",
            "address": "123 Test St",
            "city": "MAPLE RIDGE",
            "province": "BC",
            "postalCode": "V2X 6K6",
        },
    },
    "unitDetails": {
        "propertyType": "SINGLE_FAMILY_HOME",
        "ownershipType": "OWN",
        "rentalUnitSpaceType": "ENTIRE_HOME",
        "hostResidence": "SAME_UNIT",
        "isUnitOnPrincipalResidenceProperty": True,
        "numberOfRoomsForRent": 1,
    },
    "unitAddress": {
        "country": "CA",
        "streetNumber": "12166",
        "streetName": "GREENWELL ST",
        "city": "MAPLE RIDGE",
        "province": "BC",
        "postalCode": "V2X 7N1",
    },
    "listingDetails": [],
}


def host_document(file_key: str, upload_date: str = UPLOAD_DATE) -> dict[str, Any]:
    """A document entry as the host app puts it in ``registration.documents``."""
    return {
        "fileName": f"{file_key}.pdf",
        "fileType": "application/pdf",
        "fileKey": file_key,
        "documentType": "BC_DRIVERS_LICENSE",
        "uploadDate": upload_date,
    }


def host_application_json(
    *,
    documents: list[dict[str, Any]] | None = None,
    renews_registration_id: int | None = None,
    extra_unit_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Application JSON for a host registration, or a renewal of one when given its ID."""
    registration = copy.deepcopy(_HOST_REGISTRATION)
    registration["documents"] = documents or []
    registration["unitDetails"].update(extra_unit_details or {})
    header = (
        {
            "applicationType": ApplicationType.RENEWAL.value,
            "registrationId": renews_registration_id,
        }
        if renews_registration_id is not None
        else {"applicationType": ApplicationType.REGISTRATION.value}
    )
    return {"header": header, "registration": registration}


def seed_approved_host_registration(session: Session) -> Registration:
    """Create a host registration the way an approval does, ready to be renewed."""
    user = User()
    session.add(user)
    session.flush()
    registration = RegistrationService.create_registration(
        user.id, 1234, host_application_json()
    )
    session.commit()
    # Reload from the database, as a job run would, instead of reusing the request's raw values.
    session.expire_all()
    return registration


def stored_document_times(
    session: Session, registration_id: int
) -> dict[str, datetime]:
    """``documents.added_on`` by file key, read with SQL so the model's column type can't alter it."""
    rows = session.execute(
        text("SELECT path, added_on FROM documents WHERE registration_id = :id"),
        {"id": registration_id},
    )
    return {path: added_on for path, added_on in rows}


@pytest.fixture
def mock_email_publisher():
    """Stop approval emails at the Pub/Sub publisher; the queued interaction is still recorded."""
    with patch("strr_api.services.gcp_queue_publisher.publish_to_queue") as publish:
        yield publish
