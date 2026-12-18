# Copyright © 2026 Province of British Columbia
#
# Licensed under the BSD 3 Clause License, (the "License");
# you may not use this file except in compliance with the License.
# The template for the license can be found here
#    https://opensource.org/license/bsd-3-clause/
#
# Redistribution and use in source and binary forms,
# with or without modification, are permitted provided that the
# following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its contributors
#    may be used to endorse or promote products derived from this software
#    without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS “AS IS”
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
# THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
"""Integration tests for machine-to-machine /registrations:query endpoint."""

# pylint: disable=redefined-outer-name,too-many-arguments,too-many-positional-arguments,too-many-lines

from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path

import pytest
import yaml
from sql_versioning import versioned_session
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from strr_api.enums.enum import OAuthScope, PropertyType, RegistrationStatus, RegistrationType, StrataHotelCategory
from strr_api.models import (
    Address,
    Application,
    Contact,
    Platform,
    PlatformBrand,
    PlatformRegistration,
    PlatformRepresentative,
    PropertyContact,
    PropertyManager,
    Registration,
    RentalProperty,
    StrataHotel,
    StrataHotelBuilding,
    StrataHotelRegistration,
    StrataHotelRepresentative,
    User,
    db,
)
from strr_api.services.application_service import ApplicationService
from strr_api.services.registration_service import RegistrationService
from tests.integration.helpers import assert_json_keys, assert_status
from tests.integration.registration_seed import seed_serializable_host_registration
from tests.unit.utils.auth_helpers import create_header

READ_SCOPE = OAuthScope.REGISTRATIONS_READ.value
EXPORT_SCOPE = OAuthScope.REGISTRATIONS_EXPORT.value
PII_SCOPE = OAuthScope.REGISTRATIONS_PII_READ.value


# ---------------------------------------------------------------------------
# Seed Helpers for Polymorphic Registrations
# ---------------------------------------------------------------------------


def seed_platform_registration(session, account_id: int, registration_number: str) -> Registration:
    """Insert a complete PLATFORM registration graph into the test database."""
    owner = User(username=f"owner_{registration_number}")
    session.add(owner)
    session.flush()

    addr = Address(
        country="CA",
        street_address="1055 W Georgia St",
        city="Vancouver",
        province="BC",
        postal_code="V6E 4N7",
    )
    session.add(addr)
    session.flush()

    contact = Contact(
        firstname="Alice",
        lastname="Wong",
        job_title="Director of Regulatory Compliance",
        email="alice.wong@example.com",
        phone_number="604-555-0144",
        address_id=addr.id,
    )
    session.add(contact)
    session.flush()

    brand = PlatformBrand(name="GlobalStay", website="https://www.globalstay.example.com")
    platform = Platform(
        legal_name="Global Booking Corp.",
        home_jurisdiction="BC, Canada",
        business_number="123456789BC0001",
        primary_non_compliance_notice_email="notices@example.com",
        primary_take_down_request_email="takedown@example.com",
        mailingAddress=addr,
        brands=[brand],
        representatives=[PlatformRepresentative(contact=contact)],
    )
    reg_plat = PlatformRegistration(platform=platform)
    now = datetime.now(timezone.utc)
    reg = Registration(
        registration_type=RegistrationType.PLATFORM.value,
        registration_number=registration_number,
        sbc_account_id=account_id,
        status=RegistrationStatus.ACTIVE,
        user_id=owner.id,
        start_date=now,
        expiry_date=now + timedelta(days=365),
        platform_registration=reg_plat,
    )
    session.add(reg)
    session.flush()
    return reg


def seed_strata_hotel_registration(session, account_id: int, registration_number: str) -> Registration:
    """Insert a complete STRATA_HOTEL registration graph into the test database."""
    owner = User(username=f"owner_{registration_number}")
    session.add(owner)
    session.flush()

    addr = Address(
        country="CA",
        street_address="4000 Whistler Way",
        city="Whistler",
        province="BC",
        postal_code="V8E 1J2",
    )
    bld_addr = Address(
        country="CA",
        street_address="4000 Whistler Way - North Tower",
        city="Whistler",
        province="BC",
        postal_code="V8E 1J2",
    )
    session.add_all([addr, bld_addr])
    session.flush()

    contact = Contact(
        firstname="David",
        lastname="Miller",
        job_title="General Manager",
        email="dmiller@whistlerpeak.example.com",
        phone_number="604-555-0188",
        address_id=addr.id,
    )
    session.add(contact)
    session.flush()

    sh = StrataHotel(
        legal_name="Whistler Peak Lodging Ltd.",
        home_jurisdiction="BC, Canada",
        business_number="888777666BC0001",
        brand_name="Whistler Peak Residences",
        website="https://whistlerpeak.example.com",
        number_of_units=120,
        mailingAddress=addr,
        location=addr,
        buildings=[StrataHotelBuilding(address=bld_addr)],
        representatives=[StrataHotelRepresentative(contact=contact)],
        unit_listings={
            "primary": "101\n 102, 103 \r\n 104 \n",
            "additional": ["201, 202\n203", "301\n302"],
        },
    )
    sh_reg = StrataHotelRegistration(strata_hotel=sh)
    now = datetime.now(timezone.utc)
    reg = Registration(
        registration_type=RegistrationType.STRATA_HOTEL.value,
        registration_number=registration_number,
        sbc_account_id=account_id,
        status=RegistrationStatus.ACTIVE,
        user_id=owner.id,
        start_date=now,
        expiry_date=now + timedelta(days=365),
        strata_hotel_registration=sh_reg,
    )
    session.add(reg)
    session.flush()
    return reg


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def auth_header_export_pii(jwt):
    """Header for caller with broad export and PII reading scopes (Ministry of Finance)."""
    return create_header(
        jwt,
        roles=[],
        username="m2m-finance-service",
        additional_claims={"scope": f"{EXPORT_SCOPE} {PII_SCOPE}"},
    )


@pytest.fixture
def auth_header_export_only(jwt):
    """Header for caller with broad export scope without PII (policy/analytics)."""
    return create_header(
        jwt,
        roles=[],
        username="m2m-analytics-service",
        additional_claims={"scope": EXPORT_SCOPE},
    )


@pytest.fixture
def auth_header_read_only(jwt):
    """Header for caller with targeted lookup scope (STR Data Portal)."""
    return create_header(
        jwt,
        roles=[],
        username="m2m-data-portal-service",
        additional_claims={"scope": READ_SCOPE},
    )


# ---------------------------------------------------------------------------
# 1. Authentication & Scope Authorization Tests
# ---------------------------------------------------------------------------


def test_query_unauthenticated_returns_401(client):
    """Calling query endpoint without an Authorization header returns 401 Unauthorized."""
    rv = client.post("/registrations:query", json={})
    assert_status(rv, HTTPStatus.UNAUTHORIZED)


def test_query_broad_sync_forbidden_without_export_scope(client, auth_header_read_only):
    """Attempting broad CDC sync without export scope is rejected with 403 Forbidden."""
    rv = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-01-01T00:00:00Z"},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:export" in rv.json.get("message", "")


def test_query_targeted_forbidden_without_read_scope(client, jwt):
    """Caller with token lacking read scope attempting targeted lookup is rejected with 403."""
    headers = create_header(
        jwt,
        roles=[],
        username="m2m-unauthorized-service",
        additional_claims={"scope": "unrelated.service:read"},
    )
    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H123456789"]},
        headers=headers,
    )
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:read" in rv.json.get("message", "")


def test_query_roles_alone_without_scope_rejected_403(client, jwt):
    """Caller presenting Keycloak roles but lacking OAuth2 scope is rejected with 403."""
    headers = create_header(
        jwt,
        roles=["strr_examiner", "staff"],
        username="staff-examiner",
    )
    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H123456789"]},
        headers=headers,
    )
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:read" in rv.json.get("message", "")


# ---------------------------------------------------------------------------
# 2. Polymorphic Snapshot Schemas (HOST, PLATFORM, STRATA_HOTEL)
# ---------------------------------------------------------------------------


def test_query_targeted_lookup_ok_and_pii_masked(client, session, auth_header_read_only, integration_account_id):
    """Targeted lookup with read-only scope returns requested HOST registration with masked PII."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H987654321",
    )
    session.commit()

    reg_num = seeded["registration_number"]
    payload = {"registrationNumbers": [reg_num]}

    rv = client.post("/registrations:query", json=payload, headers=auth_header_read_only)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items", "nextCursor")

    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["registrationNumber"] == reg_num
    assert item["registrationType"] == "HOST"
    assert item["status"] == "ACTIVE"

    # PII MUST be masked because caller only has strr.registrations:read
    primary = item["primaryContact"]
    assert primary["socialInsuranceNumber"] is None
    assert primary["dateOfBirth"] is None
    assert primary["emailAddress"] == "host@example.test"
    assert "unitAddress" in item
    assert "unitDetails" in item


def test_query_targeted_lookup_with_pii_unmasked(client, session, auth_header_export_pii, integration_account_id):
    """Caller with PII scope receives unmasked SIN and DOB."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H111222333",
    )
    reg = session.get(Registration, seeded["registration_id"])
    contact = reg.rental_property.contacts[0].contact
    contact.social_insurance_number = "123 456 789"
    session.commit()

    reg_num = seeded["registration_number"]
    payload = {"registrationNumbers": [reg_num]}

    rv = client.post("/registrations:query", json=payload, headers=auth_header_export_pii)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")

    item = data["items"][0]
    primary = item["primaryContact"]
    assert primary["socialInsuranceNumber"] == "123 456 789"
    assert primary["dateOfBirth"] == "1985-05-15"


def test_query_platform_snapshot_shape(client, session, auth_header_read_only, integration_account_id):
    """Verify that PLATFORM snapshot conforms to OpenAPI PlatformRegistrationSnapshot."""
    seed_platform_registration(
        session,
        account_id=integration_account_id,
        registration_number="PL100000001",
    )
    session.commit()

    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["PL100000001"]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert len(data["items"]) == 1

    item = data["items"][0]
    assert item["registrationNumber"] == "PL100000001"
    assert item["registrationType"] == "PLATFORM"
    assert "businessDetails" in item
    assert item["businessDetails"]["legalName"] == "Global Booking Corp."
    assert "platformDetails" in item
    assert len(item["platformDetails"]["brands"]) >= 1
    assert "platformRepresentatives" in item
    assert len(item["platformRepresentatives"]) >= 1


def test_query_strata_hotel_snapshot_shape(client, session, auth_header_read_only, integration_account_id):
    """Verify that STRATA_HOTEL snapshot conforms to OpenAPI StrataHotelRegistrationSnapshot with normalized unit listings."""
    seed_strata_hotel_registration(
        session,
        account_id=integration_account_id,
        registration_number="ST200000001",
    )
    session.commit()

    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["ST200000001"]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert len(data["items"]) == 1

    item = data["items"][0]
    assert item["registrationNumber"] == "ST200000001"
    assert item["registrationType"] == "STRATA_HOTEL"
    assert "businessDetails" in item
    assert "strataHotelDetails" in item

    sh_details = item["strataHotelDetails"]
    assert sh_details["numberOfUnits"] == 120
    assert sh_details["unitListings"]["primary"] == ["101", "102", "103", "104"]
    assert len(sh_details["buildings"]) >= 1


# ---------------------------------------------------------------------------
# 3. Request Validation (400 Bad Request)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("invalid_limit", [0, -1, 501, "invalid"])
def test_query_limit_validation(client, auth_header_export_pii, invalid_limit):
    """Limits outside 1..500 or non-integer are rejected with 400 Bad Request."""
    rv = client.post(
        "/registrations:query",
        json={"limit": invalid_limit},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_query_unknown_properties_rejected(client, auth_header_export_pii):
    """Payload with properties not defined in schema is rejected (additionalProperties: false)."""
    rv = client.post(
        "/registrations:query",
        json={"limit": 10, "unknownField": "unexpected"},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_query_invalid_timestamp_rejected(client, auth_header_export_pii):
    """Invalid updatedSince timestamp format is rejected with 400 Bad Request."""
    rv = client.post(
        "/registrations:query",
        json={"updatedSince": "not-a-datetime"},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_query_empty_numbers_array_rejected(client, auth_header_read_only):
    """Empty registrationNumbers array fails minItems: 1 validation with 400 Bad Request."""
    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": []},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_query_excessive_numbers_array_rejected(client, auth_header_read_only):
    """Arrays exceeding 500 items fail maxItems: 500 validation with 400 Bad Request."""
    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": [f"H{i:09d}" for i in range(501)]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


# ---------------------------------------------------------------------------
# 4. Error Reporting & Deduplication
# ---------------------------------------------------------------------------


def test_query_targeted_lookup_reports_invalid_and_not_found(
    client, session, auth_header_read_only, integration_account_id
):
    """Errors array correctly flags invalid numbers and not found registrations."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H555666777",
    )
    session.commit()

    payload = {"registrationNumbers": [seeded["registration_number"], "H000000000", "INVALID#NUM"]}

    rv = client.post("/registrations:query", json=payload, headers=auth_header_read_only)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items", "errors")

    assert len(data["items"]) == 1
    errors = data["errors"]
    assert any(e["registrationNumber"] == "H000000000" and e["code"] == "NOT_FOUND" for e in errors)
    assert any(e["registrationNumber"] == "INVALID#NUM" and e["code"] == "INVALID_REGISTRATION_NUMBER" for e in errors)


def test_query_targeted_deduplication(client, session, auth_header_read_only, integration_account_id):
    """Duplicate numbers in registrationNumbers are deduplicated without duplicate queries."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H777888999",
    )
    session.commit()

    reg_num = seeded["registration_number"]
    payload = {"registrationNumbers": [reg_num, reg_num, reg_num]}

    rv = client.post("/registrations:query", json=payload, headers=auth_header_read_only)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert len(data["items"]) == 1


# ---------------------------------------------------------------------------
# 5. Keyset Pagination & Cursor Security
# ---------------------------------------------------------------------------


def test_query_cdc_sync_and_keyset_pagination(client, session, auth_header_export_pii, integration_account_id):
    """Broad CDC feed sync with limit traverses pages via tamper-proof nextCursor."""
    seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H800000001",
    )
    seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H800000002",
    )
    session.commit()

    # Page 1
    rv1 = client.post(
        "/registrations:query",
        json={"limit": 1},
        headers=auth_header_export_pii,
    )
    assert_status(rv1, HTTPStatus.OK)
    page1 = assert_json_keys(rv1, "items", "nextCursor")
    assert len(page1["items"]) == 1
    cursor1 = page1["nextCursor"]
    assert cursor1 is not None

    # Page 2
    rv2 = client.post(
        "/registrations:query",
        json={"limit": 1, "cursor": cursor1},
        headers=auth_header_export_pii,
    )
    assert_status(rv2, HTTPStatus.OK)
    page2 = assert_json_keys(rv2, "items")
    assert len(page2["items"]) == 1
    assert page2["items"][0]["registrationNumber"] != page1["items"][0]["registrationNumber"]


def test_query_tampered_cursor_rejected(client, auth_header_export_pii):
    """Tampered or invalid cursor signature is rejected with 400 Bad Request."""
    rv = client.post(
        "/registrations:query",
        json={"cursor": "eyJhbGciOiJIUzI1NiJ9.invalidSignature"},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_query_cursor_scope_mismatch_rejected(client, app, auth_header_export_pii):
    """Reusing cursor generated for different filter scope is rejected with 400 Bad Request."""
    with app.app_context():
        scope_hash_a = RegistrationService.compute_scope_hash(datetime(2026, 1, 1, tzinfo=timezone.utc), None)
        cursor_a = RegistrationService.generate_cursor(
            position={"changed": "2026-01-01T00:00:00Z", "registrationId": 1},
            scope_hash=scope_hash_a,
        )

    # Calling with different updatedSince produces scope mismatch
    rv = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-06-01T00:00:00Z", "cursor": cursor_a},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)
    assert "scope does not match" in rv.json.get("message", "")


# ---------------------------------------------------------------------------
# 6. CDC Timestamp Filtering
# ---------------------------------------------------------------------------


def test_query_updated_since_filters_records(client, session, auth_header_export_pii, integration_account_id):
    """Records updated before updatedSince timestamp are excluded from CDC export."""
    older = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H100000010",
    )
    newer = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H100000020",
    )
    reg_old = session.get(Registration, older["registration_id"])
    reg_old.updated_date = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

    reg_new = session.get(Registration, newer["registration_id"])
    reg_new.updated_date = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    session.commit()

    # Query changes since March 2026
    rv = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-03-01T00:00:00Z"},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")

    returned_numbers = [item["registrationNumber"] for item in data["items"]]
    assert "H100000020" in returned_numbers
    assert "H100000010" not in returned_numbers


# ---------------------------------------------------------------------------
# 7. Method & Route Interchangeability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "route",
    [
        "/registrations:query",
        "/registrations/:query",
        "/registrations/query",
    ],
)
@pytest.mark.parametrize("method", ["POST", "QUERY"])
def test_query_routes_and_methods_interchangeable(
    client, session, auth_header_export_pii, integration_account_id, route, method
):
    """Verify that colon and slash routing variations support both POST and QUERY identically."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H999888777",
    )
    session.commit()

    body = {"registrationNumbers": [seeded["registration_number"]]}
    rv = client.open(route, method=method, json=body, headers=auth_header_export_pii)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert data["items"][0]["registrationNumber"] == seeded["registration_number"]


def test_query_api_independent_of_registration_json(client, session, auth_header_export_pii, integration_account_id):
    """Verify /registrations:query reads primaryContact.emailAddress from Contact and initiatedByPropertyManager from registration_json."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H777666555",
    )
    reg = session.get(Registration, seeded["registration_id"])
    pm_contact = Contact(firstname="Pat", lastname="Manager", email="pm@example.test")
    session.add(pm_contact)
    session.flush()

    reg.rental_property.property_manager = PropertyManager(
        property_manager_type=PropertyManager.PropertyManagerType.INDIVIDUAL,
        primary_contact_id=pm_contact.id,
    )
    reg.registration_json = {
        "primaryContact": {"emailAddress": "stale-override@example.test"},
        "propertyManager": {"initiatedByPropertyManager": True},
    }
    session.commit()

    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H777666555"]},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.OK)
    item = rv.get_json()["items"][0]
    assert item["primaryContact"]["emailAddress"] == "host@example.test"
    assert item["propertyManager"]["initiatedByPropertyManager"] is True


@pytest.mark.parametrize(
    "path",
    [
        "/v1/registrations:query",
        "/v1/registrations/:query",
        "/v1/registrations/query",
    ],
)
def test_v1_query_unauthenticated_returns_401(client, path):
    """Calling versioned /v1/ query endpoints without Authorization returns 401."""
    rv = client.post(path, json={})
    assert_status(rv, HTTPStatus.UNAUTHORIZED)


@pytest.mark.parametrize(
    "path",
    [
        "/v1/registrations:query",
        "/v1/registrations/:query",
        "/v1/registrations/query",
    ],
)
def test_v1_query_targeted_lookup_ok(client, session, auth_header_read_only, integration_account_id, path):
    """Versioned /v1/ registration query routes support targeted registration lookup."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H888777666",
    )
    rv = client.post(
        path,
        json={"registrationNumbers": [seeded["registration_number"]]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert len(data["items"]) == 1
    assert data["items"][0]["registrationNumber"] == seeded["registration_number"]


def test_query_host_unit_details_expanded_fields(client, session, auth_header_read_only, integration_account_id):
    """Verify HOST snapshot unitDetails includes all REGBACKLOG-466 fields and PropertyType.name."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466000001",
    )
    reg = session.get(Registration, seeded["registration_id"])
    rental = reg.rental_property
    rental.space_type = "ENTIRE_HOME"
    rental.host_residence = "SAME_UNIT"
    rental.is_unit_on_principal_residence_property = True
    rental.number_of_rooms_for_rent = 2
    session.commit()

    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H466000001"]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items")
    assert len(data["items"]) == 1

    unit_details = data["items"][0]["unitDetails"]
    assert unit_details["propertyType"] == "SINGLE_FAMILY_HOME"
    assert unit_details["ownershipType"] == "OWN"
    assert unit_details["rentalUnitSpaceType"] == "ENTIRE_HOME"
    assert unit_details["hostResidence"] == "SAME_UNIT"
    assert unit_details["isUnitOnPrincipalResidenceProperty"] is True
    assert unit_details["numberOfRoomsForRent"] == 2
    assert unit_details["parcelIdentifier"] == "PID-INT-001"
    assert unit_details["businessLicense"] == "BL-INT-001"


def test_query_host_unit_details_enum_values_and_oas_parity(
    client, session, auth_header_read_only, integration_account_id
):
    """Verify OTHER/SHARED_ACCOMMODATION/PropertyType.name serialize cleanly and OAS enums match Python models."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466000002",
    )
    reg = session.get(Registration, seeded["registration_id"])
    rental = reg.rental_property
    rental.property_type = PropertyType.CONDO_OR_APT
    rental.ownership_type = RentalProperty.OwnershipType.OTHER
    rental.space_type = RentalProperty.RentalUnitSpaceType.SHARED_ACCOMMODATION
    session.commit()

    rv = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H466000002"]},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.OK)
    unit_details = rv.json["items"][0]["unitDetails"]
    assert unit_details["propertyType"] == "CONDO_OR_APT"
    assert unit_details["ownershipType"] == "OTHER"
    assert unit_details["rentalUnitSpaceType"] == "SHARED_ACCOMMODATION"

    # Guard against OAS/model enum drift when running inside the full monorepo checkout.
    oas_path = Path(__file__).resolve().parents[4] / "docs" / "oas" / "registration-query.yaml"
    if oas_path.exists():
        oas = yaml.safe_load(oas_path.read_text(encoding="utf-8"))
        schemas = oas["components"]["schemas"]
        host_unit_props = schemas["HostUnitDetails"]["properties"]
        assert set(host_unit_props["ownershipType"]["enum"]) == {e.name for e in RentalProperty.OwnershipType}
        assert set(host_unit_props["rentalUnitSpaceType"]["enum"]) == {
            e.name for e in RentalProperty.RentalUnitSpaceType
        }
        assert set(schemas["PropertyType"]["enum"]) == {e.name for e in PropertyType}
        assert set(schemas["ApplicationStatus"]["enum"]) == {e.value for e in Application.Status}
        assert set(schemas["ApplicationUnitDetails"]["properties"].keys()) == set(
            ApplicationService.APPLICATION_UNIT_DETAIL_FIELDS
        )


def test_query_cdc_full_pagination_exhaustion_and_tiebreaker(
    client, session, auth_header_export_pii, integration_account_id
):
    """CDC keyset pagination breaks ties on registration id ASC and exhausts with nextCursor=None."""
    same_ts = datetime(2026, 7, 15, 10, 0, 0, tzinfo=timezone.utc)
    seeded_nums = ["H466100001", "H466100002", "H466100003"]
    for num in seeded_nums:
        seeded = seed_serializable_host_registration(
            session,
            account_id=integration_account_id,
            registration_number=num,
        )
        reg = session.get(Registration, seeded["registration_id"])
        reg.updated_date = same_ts
    session.commit()

    collected: list[str] = []
    cursor = None
    for _ in range(10):
        body: dict = {"limit": 1, "updatedSince": "2026-07-15T00:00:00Z"}
        if cursor:
            body["cursor"] = cursor
        rv = client.post("/registrations:query", json=body, headers=auth_header_export_pii)
        assert_status(rv, HTTPStatus.OK)
        page = assert_json_keys(rv, "items", "nextCursor")
        collected.extend(item["registrationNumber"] for item in page["items"])
        cursor = page["nextCursor"]
        if cursor is None:
            break

    assert cursor is None
    for num in seeded_nums:
        assert collected.count(num) == 1


def test_query_expired_cursor_rejected(client, app, auth_header_export_pii):
    """Expired cursor token is rejected with 400 Bad Request."""
    import base64
    import json

    with app.app_context():
        scope_hash = RegistrationService.compute_scope_hash(None, None)
        payload = {
            "version": 1,
            "position": {"changed": "2026-01-01T00:00:00Z", "registrationId": 1},
            "scopeHash": scope_hash,
            "expiresAt": "2020-01-01T00:00:00Z",
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        expired_cursor = f"{b64}.{RegistrationService._sign_cursor_payload(b64)}"  # pylint: disable=protected-access

    rv = client.post(
        "/registrations:query",
        json={"cursor": expired_cursor},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)
    assert "expired" in rv.json.get("message", "").lower()


def test_query_cdc_updated_date_reflects_max_changed_watermark(
    client, session, auth_header_export_pii, auth_header_read_only, integration_account_id
):
    """Returned updatedDate reflects effective max_changed across registrations and history, never stale updated_date."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466CDC001",
    )
    reg_id = seeded["registration_id"]
    session.commit()

    # Simulate legacy Prod/Test state where registrations_history.changed is much newer than registrations.updated_date.
    stale_ts = datetime(2025, 1, 15, 12, 0, 0)
    newer_ts = datetime(2026, 12, 16, 7, 5, 24, 123456)
    session.execute(
        text("UPDATE registrations SET updated_date = :stale WHERE id = :id"),
        {"stale": stale_ts, "id": reg_id},
    )
    session.execute(
        text("""
            INSERT INTO registrations_history (
                id, registration_type, registration_number, sbc_account_id, status,
                start_date, expiry_date, updated_date, user_id, version, changed
            )
            SELECT id, registration_type, registration_number, sbc_account_id, status,
                   start_date, expiry_date, updated_date, user_id, version + 1, :newer
            FROM registrations WHERE id = :id
            """),
        {"newer": newer_ts, "id": reg_id},
    )
    session.commit()

    rv_cdc = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-12-16T00:00:00Z", "limit": 500},
        headers=auth_header_export_pii,
    )
    assert_status(rv_cdc, HTTPStatus.OK)
    cdc_item = next(i for i in rv_cdc.json["items"] if i["registrationNumber"] == "H466CDC001")
    assert cdc_item["updatedDate"] == "2026-12-16T07:05:24.123456Z"

    # Targeted lookup returns the same effective updatedDate watermark.
    rv_tgt = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["H466CDC001"]},
        headers=auth_header_read_only,
    )
    assert_status(rv_tgt, HTTPStatus.OK)
    assert rv_tgt.json["items"][0]["updatedDate"] == "2026-12-16T07:05:24.123456Z"


def test_query_address_update_with_null_registration_json_advances_cdc(
    client, session, monkeypatch, auth_header_export_pii, integration_account_id
):
    """update_host_unit_address with registration_json=None and unchanged jurisdiction still advances CDC."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466ADDR01",
    )
    reg = session.get(Registration, seeded["registration_id"])
    old_ts = datetime(2025, 2, 1, 0, 0, 0)
    reg.registration_json = None
    session.commit()
    session.execute(
        text("UPDATE registrations SET updated_date = :old WHERE id = :id"),
        {"old": old_ts, "id": reg.id},
    )
    session.execute(
        text("DELETE FROM registrations_history WHERE id = :id AND changed > :old"),
        {"old": old_ts, "id": reg.id},
    )
    session.execute(
        text("DELETE FROM rental_properties_history WHERE registration_id = :id AND changed > :old"),
        {"old": old_ts, "id": reg.id},
    )
    session.commit()

    user = User(username="addr-cdc-tester")
    session.add(user)
    session.flush()
    reg = session.get(Registration, seeded["registration_id"])
    monkeypatch.setattr(
        RegistrationService,
        "_update_jurisdiction_for_address",
        staticmethod(lambda _reg: None),
    )
    RegistrationService.update_host_unit_address(
        reg,
        {"streetName": "999 Updated Way", "jurisdiction": reg.rental_property.jurisdiction},
        user,
    )
    assert reg.updated_date > old_ts

    rv = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-01-01T00:00:00Z", "limit": 500},
        headers=auth_header_export_pii,
    )
    assert_status(rv, HTTPStatus.OK)
    item = next(i for i in rv.json["items"] if i["registrationNumber"] == "H466ADDR01")
    assert item["unitAddress"]["streetName"] == "999 Updated Way"


def test_query_offset_updated_since_and_cross_offset_cursor_parity(
    client, session, auth_header_export_pii, integration_account_id
):
    """Equivalent -07:00 and Z updatedSince timestamps share scopeHash and match naive UTC storage."""
    s1 = seed_serializable_host_registration(
        session, account_id=integration_account_id, registration_number="H466OFF001"
    )
    s2 = seed_serializable_host_registration(
        session, account_id=integration_account_id, registration_number="H466OFF002"
    )
    s3 = seed_serializable_host_registration(
        session, account_id=integration_account_id, registration_number="H466OFF003"
    )
    session.commit()

    ts1 = datetime(2026, 9, 20, 11, 59, 59)
    ts2 = datetime(2026, 9, 20, 12, 0, 0)
    ts3 = datetime(2026, 9, 20, 13, 0, 0)
    for sid, ts in ((s1["registration_id"], ts1), (s2["registration_id"], ts2), (s3["registration_id"], ts3)):
        session.execute(text("UPDATE registrations SET updated_date = :ts WHERE id = :id"), {"ts": ts, "id": sid})
        session.execute(text("DELETE FROM registrations_history WHERE id = :id"), {"id": sid})
        session.execute(text("DELETE FROM rental_properties_history WHERE registration_id = :id"), {"id": sid})
    session.commit()

    # 2026-09-20T05:00:00-07:00 == 2026-09-20T12:00:00Z -> excludes H466OFF001, includes H466OFF002 & H466OFF003
    rv1 = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-09-20T05:00:00-07:00", "limit": 1},
        headers=auth_header_export_pii,
    )
    assert_status(rv1, HTTPStatus.OK)
    assert rv1.json["items"][0]["registrationNumber"] == "H466OFF002"
    assert rv1.json["items"][0]["updatedDate"] == "2026-09-20T12:00:00Z"
    assert rv1.json["nextCursor"] is not None

    # Resume page 2 using the equivalent Z representation -> same scopeHash!
    rv2 = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-09-20T12:00:00Z", "limit": 1, "cursor": rv1.json["nextCursor"]},
        headers=auth_header_export_pii,
    )
    assert_status(rv2, HTTPStatus.OK)
    assert rv2.json["items"][0]["registrationNumber"] == "H466OFF003"


def test_query_input_hardening_auth_order_and_sanitized_500(
    client, jwt, monkeypatch, auth_header_read_only, auth_header_export_pii
):
    """Auth precedes schema check; null regNums rejected for read-only; no users row on 403; empty/500 safe."""
    no_scope_headers = create_header(
        jwt,
        roles=[],
        username="no-scope-client",
        sub="no-scope-reg-query-sub",
        idp_userid="no-scope-reg-query-idp",
        additional_claims={"scope": ""},
    )
    assert_status(
        client.post("/registrations:query", json={"limit": 0, "unknown": 1}, headers=no_scope_headers),
        HTTPStatus.FORBIDDEN,
    )
    assert User.query.filter_by(sub="no-scope-reg-query-sub").first() is None

    ro_fresh_headers = create_header(
        jwt,
        roles=[],
        username="ro-fresh-client",
        sub="ro-fresh-reg-query-sub",
        idp_userid="ro-fresh-reg-query-idp",
        additional_claims={"scope": READ_SCOPE},
    )
    assert_status(
        client.post("/registrations:query", json={"registrationNumbers": None}, headers=ro_fresh_headers),
        HTTPStatus.FORBIDDEN,
    )
    assert_status(
        client.post("/registrations:query", json={"limit": 0, "unknown": 1}, headers=ro_fresh_headers),
        HTTPStatus.FORBIDDEN,
    )
    assert User.query.filter_by(sub="ro-fresh-reg-query-sub").first() is None
    assert_status(
        client.post("/registrations:query", json={"registrationNumbers": None}, headers=auth_header_read_only),
        HTTPStatus.FORBIDDEN,
    )

    for bad_body in ({"updatedSince": ""}, {"cursor": ""}, {"limit": True}, []):
        assert_status(client.post("/registrations:query", json=bad_body, headers=auth_header_export_pii), 400)

    bad_semantic_headers = create_header(
        jwt,
        roles=[],
        username="bad-semantic-reg-user",
        sub="bad-semantic-reg-query-sub",
        idp_userid="bad-semantic-reg-query-idp",
        additional_claims={"scope": f"{READ_SCOPE} {EXPORT_SCOPE}"},
    )
    for bad_semantic in ({"updatedSince": ""}, {"cursor": "bad.cursor"}):
        assert_status(
            client.post("/registrations:query", json=bad_semantic, headers=bad_semantic_headers),
            HTTPStatus.BAD_REQUEST,
        )
        assert User.query.filter_by(sub="bad-semantic-reg-query-sub").first() is None
    assert_status(
        client.post(
            "/registrations:query",
            data="{bad-json",
            content_type="application/json",
            headers=auth_header_export_pii,
        ),
        HTTPStatus.BAD_REQUEST,
    )

    monkeypatch.setattr(
        RegistrationService,
        "execute_query",
        classmethod(lambda _cls, **_kwargs: (_ for _ in ()).throw(RuntimeError("secret-pg-leak"))),
    )
    rv_500 = client.post("/registrations:query", json={}, headers=auth_header_export_pii)
    assert_status(rv_500, HTTPStatus.INTERNAL_SERVER_ERROR)
    assert rv_500.json.get("message") == "An internal error occurred while querying registrations."
    assert "secret-pg-leak" not in rv_500.get_data(as_text=True)


def test_query_cdc_tracks_platform_and_strata_hotel_history_updates(
    client, session, auth_header_export_pii, auth_header_read_only, integration_account_id
):
    """Direct edits to Platform or StrataHotel advance CDC via platforms_history and strata_hotels_history."""
    versioned_session(session)
    plat_reg = seed_platform_registration(session, account_id=integration_account_id, registration_number="PL466CDC01")
    strata_reg = seed_strata_hotel_registration(
        session, account_id=integration_account_id, registration_number="ST466CDC01"
    )
    session.commit()

    old_ts = datetime(2025, 1, 1, 0, 0, 0)
    plat_id = plat_reg.platform_registration.platform_id
    strata_id = strata_reg.strata_hotel_registration.strata_hotel_id
    for reg_id in (plat_reg.id, strata_reg.id):
        session.execute(
            text("UPDATE registrations SET updated_date = :old WHERE id = :id"), {"old": old_ts, "id": reg_id}
        )
        session.execute(text("DELETE FROM registrations_history WHERE id = :id"), {"id": reg_id})
        session.execute(text("DELETE FROM platform_registration_history WHERE registration_id = :id"), {"id": reg_id})
        session.execute(
            text("DELETE FROM strata_hotel_registration_history WHERE registration_id = :id"), {"id": reg_id}
        )
    session.execute(text("DELETE FROM platforms_history WHERE id = :id"), {"id": plat_id})
    session.execute(text("DELETE FROM strata_hotels_history WHERE id = :id"), {"id": strata_id})
    session.commit()

    # Exercise ORM sql_versioning on both Platform and StrataHotel without touching Registration.
    plat_reg = session.get(Registration, plat_reg.id)
    strata_reg = session.get(Registration, strata_reg.id)
    plat_reg.platform_registration.platform.legal_name = "Updated Platform Corp."
    plat_reg.platform_registration.platform.save()
    strata_reg.strata_hotel_registration.strata_hotel.category = StrataHotelCategory.FULL_SERVICE
    strata_reg.strata_hotel_registration.strata_hotel.save()

    rv_cdc = client.post(
        "/registrations:query",
        json={"updatedSince": "2026-01-01T00:00:00Z", "limit": 500},
        headers=auth_header_export_pii,
    )
    assert_status(rv_cdc, HTTPStatus.OK)
    by_num = {item["registrationNumber"]: item for item in rv_cdc.json["items"]}
    assert by_num["PL466CDC01"]["businessDetails"]["legalName"] == "Updated Platform Corp."
    assert by_num["PL466CDC01"]["updatedDate"] >= "2026-01-01T00:00:00Z"
    assert by_num["ST466CDC01"]["strataHotelDetails"]["category"] == "FULL_SERVICE"
    assert by_num["ST466CDC01"]["updatedDate"] >= "2026-01-01T00:00:00Z"

    rv_tgt = client.post(
        "/registrations:query",
        json={"registrationNumbers": ["PL466CDC01", "ST466CDC01"]},
        headers=auth_header_read_only,
    )
    assert_status(rv_tgt, HTTPStatus.OK)
    tgt_by_num = {item["registrationNumber"]: item for item in rv_tgt.json["items"]}
    assert tgt_by_num["PL466CDC01"]["updatedDate"] == by_num["PL466CDC01"]["updatedDate"]
    assert tgt_by_num["ST466CDC01"]["updatedDate"] == by_num["ST466CDC01"]["updatedDate"]


def test_query_address_update_rolls_back_atomically_on_failure(session, monkeypatch, integration_account_id):
    """Unexpected failure during update_host_unit_address leaves no partial address commit without updated_date bump."""
    seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466ATM001",
    )
    user = User(username="atomic-addr-tester")
    session.add(user)
    session.commit()

    reg = session.get(Registration, seeded["registration_id"])
    orig_street = reg.rental_property.address.street_address
    orig_updated = reg.updated_date

    monkeypatch.setattr(
        RegistrationService,
        "_update_jurisdiction_for_address",
        staticmethod(lambda _reg: (_ for _ in ()).throw(RuntimeError("unexpected-geocode-crash"))),
    )
    with pytest.raises(RuntimeError, match="unexpected-geocode-crash"):
        RegistrationService.update_host_unit_address(reg, {"streetName": "Partial Commit St"}, user)
    session.rollback()

    reloaded = session.get(Registration, seeded["registration_id"])
    assert reloaded.rental_property.address.street_address == orig_street
    assert reloaded.updated_date == orig_updated


def test_query_consistent_snapshot_under_interleaved_update(
    app, db_engine, jwt, monkeypatch, integration_account_id
):  # pylint: disable=too-many-locals,too-many-statements
    """Targeted lookup and CDC query read models and watermarks from one PostgreSQL REPEATABLE READ snapshot."""
    t1 = datetime(2026, 9, 1, 10, 0, 0)
    t2 = datetime(2026, 9, 1, 12, 0, 0)
    t3 = datetime(2026, 9, 1, 14, 0, 0)
    t4 = datetime(2026, 9, 1, 16, 0, 0)
    t5 = datetime(2026, 9, 1, 18, 0, 0)
    sub = "snapshot-interleave-sub"

    reg_id = rental_id = pc_id = contact_id = unit_addr_id = mail_addr_id = owner_id = None
    with app.app_context():
        db.session.remove()
        try:
            seeded = seed_serializable_host_registration(
                db.session,
                account_id=integration_account_id,
                registration_number="H466SNAP01",
            )
            reg_id = seeded["registration_id"]
            rental_id = seeded["rental_property_id"]
            owner_id = seeded["user_id"]
            rental = db.session.get(RentalProperty, rental_id)
            unit_addr_id = rental.address_id
            pc = db.session.query(PropertyContact).filter_by(property_id=rental_id).first()
            pc_id = pc.id
            contact_id = pc.contact_id
            mail_addr_id = db.session.get(Contact, contact_id).address_id
            db.session.commit()

            with db_engine.begin() as conn:
                conn.execute(
                    text("UPDATE addresses SET street_address = '100 Old Snapshot St' WHERE id = :id"),
                    {"id": unit_addr_id},
                )
                conn.execute(
                    text("UPDATE registrations SET updated_date = :ts WHERE id = :id"),
                    {"ts": t1, "id": reg_id},
                )
                conn.execute(text("DELETE FROM registrations_history WHERE id = :id"), {"id": reg_id})
                conn.execute(
                    text("DELETE FROM rental_properties_history WHERE registration_id = :id"),
                    {"id": reg_id},
                )
            db.session.remove()

            headers = create_header(
                jwt,
                roles=[],
                username="snapshot-interleave-user",
                sub=sub,
                idp_userid="snapshot-interleave-idp",
                additional_claims={"scope": f"{READ_SCOPE} {EXPORT_SCOPE} {PII_SCOPE}"},
            )
            test_client = app.test_client()

            # 1) Interleave concurrent commit T2 between _get_effective_updated_dates / _build_eager_loaded_query.
            orig_get_dates = RegistrationService._get_effective_updated_dates  # pylint: disable=protected-access
            targeted_state = {"committed": False}

            def interleaved_get_dates(*args, **kwargs):
                if not targeted_state["committed"]:
                    targeted_state["committed"] = True
                    with db_engine.begin() as conn:
                        conn.execute(
                            text("UPDATE addresses SET street_address = '200 Concurrent New St' WHERE id = :id"),
                            {"id": unit_addr_id},
                        )
                        conn.execute(
                            text("UPDATE registrations SET updated_date = :ts WHERE id = :id"),
                            {"ts": t2, "id": reg_id},
                        )
                return orig_get_dates(*args, **kwargs)

            with monkeypatch.context() as mp:
                mp.setattr(
                    RegistrationService,
                    "_get_effective_updated_dates",
                    staticmethod(interleaved_get_dates),
                )
                rv_tgt_1 = test_client.post(
                    "/registrations:query",
                    json={"registrationNumbers": ["H466SNAP01"]},
                    headers=headers,
                )
            assert_status(rv_tgt_1, HTTPStatus.OK)
            assert targeted_state["committed"] is True
            assert rv_tgt_1.json["items"][0]["unitAddress"]["streetName"] == "100 Old Snapshot St"
            assert rv_tgt_1.json["items"][0]["updatedDate"] == "2026-09-01T10:00:00Z"

            # Ensure UserService.get_or_create_user_by_jwt wrote cleanly after READ ONLY snapshot ended.
            assert db.session.query(User).filter_by(sub=sub).first() is not None
            db.session.remove()

            rv_tgt_2 = test_client.post(
                "/registrations:query",
                json={"registrationNumbers": ["H466SNAP01"]},
                headers=headers,
            )
            assert_status(rv_tgt_2, HTTPStatus.OK)
            assert rv_tgt_2.json["items"][0]["unitAddress"]["streetName"] == "200 Concurrent New St"
            assert rv_tgt_2.json["items"][0]["updatedDate"] == "2026-09-01T12:00:00Z"
            db.session.remove()

            # 2) Interleave concurrent commit T3 between CDC max_changed query and ORM eager load.
            orig_eager = RegistrationService._build_eager_loaded_query  # pylint: disable=protected-access
            cdc_state = {"committed": False}

            def interleaved_eager(*args, **kwargs):
                if not cdc_state["committed"]:
                    cdc_state["committed"] = True
                    with db_engine.begin() as conn:
                        conn.execute(
                            text("UPDATE addresses SET street_address = '300 Concurrent CDC St' WHERE id = :id"),
                            {"id": unit_addr_id},
                        )
                        conn.execute(
                            text("UPDATE registrations SET updated_date = :ts WHERE id = :id"),
                            {"ts": t3, "id": reg_id},
                        )
                return orig_eager(*args, **kwargs)

            with monkeypatch.context() as mp:
                mp.setattr(RegistrationService, "_build_eager_loaded_query", staticmethod(interleaved_eager))
                rv_cdc_1 = test_client.post(
                    "/registrations:query",
                    json={"updatedSince": "2026-09-01T11:00:00Z", "limit": 500},
                    headers=headers,
                )
            assert_status(rv_cdc_1, HTTPStatus.OK)
            assert cdc_state["committed"] is True
            item_1 = next(i for i in rv_cdc_1.json["items"] if i["registrationNumber"] == "H466SNAP01")
            assert item_1["unitAddress"]["streetName"] == "200 Concurrent New St"
            assert item_1["updatedDate"] == "2026-09-01T12:00:00Z"
            db.session.remove()

            rv_cdc_2 = test_client.post(
                "/registrations:query",
                json={"updatedSince": "2026-09-01T13:00:00Z", "limit": 500},
                headers=headers,
            )
            assert_status(rv_cdc_2, HTTPStatus.OK)
            item_2 = next(i for i in rv_cdc_2.json["items"] if i["registrationNumber"] == "H466SNAP01")
            assert item_2["unitAddress"]["streetName"] == "300 Concurrent CDC St"
            assert item_2["updatedDate"] == "2026-09-01T14:00:00Z"
            db.session.remove()

            # 3) Active READ COMMITTED transaction on db.session with stale identity-map state must NOT skip snapshot.
            stale_reg = db.session.get(Registration, reg_id)
            assert db.session().in_transaction() is True
            assert stale_reg.rental_property.address.street_address == "300 Concurrent CDC St"

            with db_engine.begin() as conn:
                conn.execute(
                    text("UPDATE addresses SET street_address = '400 Active Tx Concurrent St' WHERE id = :id"),
                    {"id": unit_addr_id},
                )
                conn.execute(
                    text("UPDATE registrations SET updated_date = :ts WHERE id = :id"),
                    {"ts": t4, "id": reg_id},
                )

            mid_state = {"committed": False}

            def interleaved_mid_snapshot(*args, **kwargs):
                if not mid_state["committed"]:
                    mid_state["committed"] = True
                    with db_engine.begin() as conn:
                        conn.execute(
                            text("UPDATE addresses SET street_address = '500 Mid-Snapshot St' WHERE id = :id"),
                            {"id": unit_addr_id},
                        )
                        conn.execute(
                            text("UPDATE registrations SET updated_date = :ts WHERE id = :id"),
                            {"ts": t5, "id": reg_id},
                        )
                return orig_eager(*args, **kwargs)

            with monkeypatch.context() as mp:
                mp.setattr(
                    RegistrationService,
                    "_build_eager_loaded_query",
                    staticmethod(interleaved_mid_snapshot),
                )
                res_active_tx = RegistrationService.execute_query(
                    {"registrationNumbers": ["H466SNAP01"]},
                    can_export=True,
                    can_read_pii=True,
                )

            assert mid_state["committed"] is True
            assert res_active_tx["items"][0]["unitAddress"]["streetName"] == "400 Active Tx Concurrent St"
            assert res_active_tx["items"][0]["updatedDate"] == "2026-09-01T16:00:00Z"
            assert stale_reg.rental_property.address.street_address == "300 Concurrent CDC St"
            db.session.remove()

            snap_cm = RegistrationService._repeatable_read_snapshot  # pylint: disable=protected-access

            # 4) Pre-bound READ COMMITTED Connection transaction must fail loudly without flushing dirty ORM state.
            dirty_username = "unflushed-dirty-snap-user"
            with db_engine.connect() as raw_conn:
                with raw_conn.begin():
                    for mode_kwargs in ({}, {"join_transaction_mode": "create_savepoint"}):
                        raw_sess = Session(bind=raw_conn, **mode_kwargs)
                        raw_sess.add(User(username=dirty_username))
                        with monkeypatch.context() as mp:
                            mp.setattr(db, "session", raw_sess)
                            with pytest.raises(RuntimeError, match="Cannot establish REPEATABLE READ snapshot"):
                                with snap_cm():
                                    pass
                        assert (
                            raw_conn.execute(
                                text("SELECT COUNT(*) FROM users WHERE username = :u"), {"u": dirty_username}
                            ).scalar()
                            == 0
                        )
                        raw_sess.rollback()
                        raw_sess.close()

            # 4b) Idle Connection in AUTOCOMMIT mode must stay uncommitted in AUTOCOMMIT after snapshot exits.
            with db_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as idle_conn:
                idle_sess = Session(bind=idle_conn)
                with monkeypatch.context() as mp:
                    mp.setattr(db, "session", idle_sess)
                    with snap_cm() as snap_sess:
                        assert snap_sess.execute(text("SHOW transaction_isolation")).scalar() == "repeatable read"
                        assert snap_sess.execute(text("SHOW transaction_read_only")).scalar() == "on"
                idle_sess.close()
                assert idle_conn.in_transaction() is False
                assert idle_conn.get_execution_options().get("isolation_level") == "AUTOCOMMIT"

            # 5) Production pg8000 + pool_pre_ping=True reused connection must enter REPEATABLE READ READ ONLY,
            # recover cleanly on SQL/READ ONLY errors, and reset pool characteristics afterward.
            ping_engine = create_engine(db_engine.url, pool_pre_ping=True, pool_size=1, max_overflow=0)
            try:
                with ping_engine.connect() as warm_conn:
                    warm_conn.execute(text("SELECT 1"))

                ping_sess = Session(bind=ping_engine)
                with monkeypatch.context() as mp:
                    mp.setattr(db, "session", ping_sess)
                    with snap_cm() as snap_sess:
                        assert snap_sess.execute(text("SHOW transaction_isolation")).scalar() == "repeatable read"
                        assert snap_sess.execute(text("SHOW transaction_read_only")).scalar() == "on"

                    with pytest.raises(SQLAlchemyError):
                        with snap_cm() as snap_sess:
                            snap_sess.execute(text("UPDATE users SET username = 'nope' WHERE id = -1"))

                    with pytest.raises(SQLAlchemyError):
                        with snap_cm() as snap_sess:
                            snap_sess.execute(text("SELECT 1 / 0"))

                    res_ping_1 = RegistrationService.execute_query(
                        {"registrationNumbers": ["H466SNAP01"]},
                        can_export=True,
                        can_read_pii=True,
                    )
                    res_ping_2 = RegistrationService.execute_query(
                        {"registrationNumbers": ["H466SNAP01"]},
                        can_export=True,
                        can_read_pii=True,
                    )
                ping_sess.close()
                assert res_ping_1["items"][0]["unitAddress"]["streetName"] == "500 Mid-Snapshot St"
                assert res_ping_2["items"][0]["unitAddress"]["streetName"] == "500 Mid-Snapshot St"

                with ping_engine.connect() as verify_conn:
                    assert verify_conn.execute(text("SHOW transaction_isolation")).scalar() == "read committed"
                    assert verify_conn.execute(text("SHOW transaction_read_only")).scalar() == "off"
            finally:
                ping_engine.dispose()
        finally:
            db.session.remove()
            with db_engine.begin() as conn:
                if pc_id is not None:
                    conn.execute(text("DELETE FROM property_contacts WHERE id = :id"), {"id": pc_id})
                if rental_id is not None:
                    conn.execute(text("DELETE FROM rental_properties WHERE id = :id"), {"id": rental_id})
                if reg_id is not None:
                    conn.execute(
                        text("DELETE FROM rental_properties_history WHERE registration_id = :id"), {"id": reg_id}
                    )
                    conn.execute(text("DELETE FROM registrations_history WHERE id = :id"), {"id": reg_id})
                    conn.execute(text("DELETE FROM registrations WHERE id = :id"), {"id": reg_id})
                if contact_id is not None:
                    conn.execute(text("DELETE FROM contacts WHERE id = :id"), {"id": contact_id})
                for aid in (unit_addr_id, mail_addr_id):
                    if aid is not None:
                        conn.execute(text("DELETE FROM addresses WHERE id = :id"), {"id": aid})
                if owner_id is not None:
                    conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": owner_id})
                conn.execute(text("DELETE FROM users WHERE sub = :sub"), {"sub": sub})


def test_query_cdc_and_lookup_indexes_exist_in_postgres(session):
    """All 9 CDC history, mapping FK, registration_number, and user idp_userid indexes exist and are valid."""
    expected = (
        "ix_rental_properties_history_reg_id_changed",
        "ix_platform_registration_history_reg_id_changed",
        "ix_strata_hotel_registration_history_reg_id_changed",
        "ix_platforms_history_changed",
        "ix_strata_hotels_history_changed",
        "ix_platform_registration_platform_id",
        "ix_strata_hotel_registration_strata_hotel_id",
        "ix_registrations_registration_number",
        "ix_users_idp_userid",
    )
    rows = session.execute(
        text("""
            SELECT c.relname, i.indisvalid, i.indisunique
            FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            WHERE c.relname = ANY(:names)
            """),
        {"names": list(expected)},
    ).fetchall()
    by_name = {name: (is_valid, is_unique) for name, is_valid, is_unique in rows}
    assert set(by_name.keys()) == set(expected)
    for name in expected:
        is_valid, is_unique = by_name[name]
        assert is_valid is True, f"Index {name} is not valid"
        assert is_unique is (name == "ix_registrations_registration_number")


def test_query_cdc_excludes_hard_deleted_registrations_without_empty_pages(
    client, session, auth_header_export_pii, integration_account_id
):
    """Hard-deleted registrations with recent history rows never yield empty pages or shrink limit=1 pages."""
    t_live = datetime(2026, 10, 1, 10, 0, 0)
    t_ghost_1 = datetime(2026, 10, 1, 9, 0, 0)
    t_ghost_2 = datetime(2026, 10, 1, 11, 0, 0)

    seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466LIVE01",
    )
    session.execute(
        text("UPDATE registrations SET updated_date = :ts WHERE registration_number = 'H466LIVE01'"),
        {"ts": t_live},
    )
    # Seed orphaned history rows matching sql_versioning / raw-SQL hard deletes before and after live watermark.
    session.execute(
        text("""
            INSERT INTO registrations_history
                (id, version, changed, registration_number, registration_type, status, sbc_account_id, user_id,
                 start_date, expiry_date, updated_date)
            SELECT 9988771, 1, :t1, 'H466GONE01', 'HOST', 'ACTIVE', 1, id, :t1, :t1, :t1
            FROM users LIMIT 1
            """),
        {"t1": t_ghost_1},
    )
    session.execute(
        text("""
            INSERT INTO registrations_history
                (id, version, changed, registration_number, registration_type, status, sbc_account_id, user_id,
                 start_date, expiry_date, updated_date)
            SELECT 9988772, 1, :t2, 'H466GONE02', 'HOST', 'ACTIVE', 1, id, :t2, :t2, :t2
            FROM users LIMIT 1
            """),
        {"t2": t_ghost_2},
    )
    session.flush()

    collected = []
    cursor = None
    for _ in range(10):
        body = {"updatedSince": "2026-10-01T08:00:00Z", "limit": 1}
        if cursor is not None:
            body["cursor"] = cursor
        rv = client.post("/registrations:query", json=body, headers=auth_header_export_pii)
        assert_status(rv, HTTPStatus.OK)
        if rv.json["nextCursor"] is not None:
            assert len(rv.json["items"]) == 1, "CDC page with nextCursor must never be short/empty"
        collected.extend(item["registrationNumber"] for item in rv.json["items"])
        cursor = rv.json["nextCursor"]
        if cursor is None:
            break

    assert "H466LIVE01" in collected
    assert "H466GONE01" not in collected
    assert "H466GONE02" not in collected
