"""Shared fixtures and constants for resource-level integration tests."""

import random
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from strr_api.enums.enum import ApplicationType, RegistrationStatus
from strr_api.models import Application, Registration, User
from tests.shared_test_constants import ACCOUNT_ID, MOCK_INVOICE_RESPONSE, MOCK_PAYMENT_COMPLETED_RESPONSE
from tests.unit.utils.auth_helpers import PUBLIC_USER, create_header

__all__ = [
    "ACCOUNT_ID",
    "MOCK_INVOICE_RESPONSE",
    "MOCK_PAYMENT_COMPLETED_RESPONSE",
    "mock_create_invoice",
    "renewal_headers",
    "make_registration",
    "make_renewal",
]


@pytest.fixture
def mock_create_invoice():
    """Patch strr_pay.create_invoice for the duration of a test."""
    with patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE) as m:
        yield m


@pytest.fixture
def renewal_headers(jwt):
    """Public user headers for the test account."""
    headers = create_header(jwt, [PUBLIC_USER], "Account-Id")
    headers["Account-Id"] = ACCOUNT_ID
    return headers


@pytest.fixture
def make_registration(session):
    """Return a function that saves an active registration expiring the given number of days from now."""

    def _make(days_to_expiry, registration_type="HOST"):
        user = User(
            username="testUser",
            firstname="Test",
            lastname="User",
            iss="test",
            sub=f"sub{random.randint(0, 999999)}",
            idp_userid="testUserID",
            login_source="testLogin",
        )
        user.save()
        expiry = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=days_to_expiry)
        registration = Registration(
            start_date=expiry - timedelta(days=364),
            expiry_date=expiry,
            status=RegistrationStatus.ACTIVE,
            registration_type=registration_type,
            sbc_account_id=ACCOUNT_ID,
            registration_number=f"H{random.randint(100000000, 999999999)}",
            user_id=user.id,
        )
        registration.save()
        return registration

    return _make


@pytest.fixture
def make_renewal(session):
    """Return a function that saves a renewal application for a registration, with the given status."""

    def _make(registration, status, header=None):
        application = Application(
            application_json={"header": header or {}, "registration": {}},
            application_number=str(random.randint(10**13, 10**14 - 1)),
            type=ApplicationType.RENEWAL.value,
            registration_type="HOST",
            status=status,
            registration_id=registration.id,
            payment_account=str(ACCOUNT_ID),
            application_date=datetime.now(timezone.utc),
        )
        application.save()
        return application

    return _make
