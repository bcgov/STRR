# Copyright © 2024 Province of British Columbia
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
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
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
"""Tests for registration service methods."""

# pylint: disable=redefined-outer-name,protected-access

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest

from strr_api.enums.enum import PropertyType, RegistrationStatus
from strr_api.exceptions import ValidationException
from strr_api.models import (
    Address,
    Contact,
    Events,
    PropertyContact,
    PropertyManager,
    Registration,
    RentalProperty,
    User,
)
from strr_api.responses.RegistrationSerializer import RegistrationSerializer
from strr_api.services import RegistrationService


@pytest.fixture
def host_registration(session):
    """Create a HOST registration with a full RentalProperty + primary Contact for testing."""
    user = User(username="testuser", firstname="Test", lastname="User")
    session.add(user)
    session.flush()

    contact = Contact(firstname="John", lastname="Doe", email="old@example.com")
    session.add(contact)
    session.flush()

    unit_address = Address(
        country="CA",
        street_address="1 Test St",
        city="Victoria",
        province="BC",
        postal_code="V8V1A1",
        street_number="1",
    )
    session.add(unit_address)
    session.flush()

    registration = Registration(
        registration_type=Registration.RegistrationType.HOST,
        registration_number="TST-12345",
        sbc_account_id=12345,
        status=RegistrationStatus.ACTIVE,
        user_id=user.id,
        start_date=datetime.now(timezone.utc),
        expiry_date=datetime.now(timezone.utc),
        registration_json={
            "primaryContact": {
                "firstName": "John",
                "lastName": "Doe",
                "emailAddress": "old@example.com",
            }
        },
    )
    session.add(registration)
    session.flush()

    rental = RentalProperty(
        registration_id=registration.id,
        address_id=unit_address.id,
        property_type=PropertyType.SINGLE_FAMILY_HOME,
        ownership_type=RentalProperty.OwnershipType.OWN,
    )
    session.add(rental)
    session.flush()

    pc = PropertyContact(
        property_id=rental.id,
        contact_id=contact.id,
        is_primary=True,
        contact_type=PropertyContact.ContactType.INDIVIDUAL,
    )
    session.add(pc)
    session.flush()

    return {"registration": registration, "user": user, "contact": contact}


def test_update_registration_host_email(session, host_registration):
    """Test updating email for HOST registration type — updates registration_json AND Contact record."""
    registration = host_registration["registration"]
    user = host_registration["user"]
    contact = host_registration["contact"]
    original_updated_date = registration.updated_date

    update_data = {"primaryContact": {"emailAddress": "new@example.com"}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    # registration_json is updated
    assert updated_reg.registration_json["primaryContact"]["emailAddress"] == "new@example.com"

    # Contact DB record is also updated
    session.refresh(contact)
    assert contact.email == "new@example.com"

    # updated_date is changed
    assert updated_reg.updated_date > original_updated_date

    # Check event was created
    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 1
    event = events[0]
    assert event.event_name == Events.EventName.REGISTRATION_UPDATED
    assert event.user_id == user.id
    assert event.visible_to_applicant is True

    # Check event details structure
    details = json.loads(event.details)
    assert "changes" in details
    assert len(details["changes"]) == 1
    change = details["changes"][0]
    assert change["field"] == "primaryContact.emailAddress"
    assert change["oldValue"] == "old@example.com"
    assert change["newValue"] == "new@example.com"


def test_update_registration_secondary_contact_email(session, host_registration):
    """Test updating secondaryContact.emailAddress updates registration_json, Contact DB record, and audit event."""
    registration = host_registration["registration"]
    user = host_registration["user"]

    secondary_contact = Contact(firstname="Jane", lastname="Cohost", email="old-cohost@example.com")
    session.add(secondary_contact)
    session.flush()

    sec_pc = PropertyContact(
        property_id=registration.rental_property.id,
        contact_id=secondary_contact.id,
        is_primary=False,
        contact_type=PropertyContact.ContactType.INDIVIDUAL,
    )
    session.add(sec_pc)
    registration.registration_json["secondaryContact"] = {"emailAddress": "old-cohost@example.com"}
    session.flush()

    update_data = {"secondaryContact": {"emailAddress": "new-cohost@example.com"}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    assert updated_reg.registration_json["secondaryContact"]["emailAddress"] == "new-cohost@example.com"
    session.refresh(secondary_contact)
    assert secondary_contact.email == "new-cohost@example.com"

    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 1
    details = json.loads(events[0].details)
    change = details["changes"][0]
    assert change["field"] == "secondaryContact.emailAddress"
    assert change["oldValue"] == "old-cohost@example.com"
    assert change["newValue"] == "new-cohost@example.com"


def test_update_registration_property_manager_individual_email(session, host_registration):
    """Test updating propertyManager.contact.emailAddress updates registration_json, Contact DB record, and event."""
    registration = host_registration["registration"]
    user = host_registration["user"]

    pm_contact = Contact(firstname="Alex", lastname="Manager", email="old-pm@example.com")
    session.add(pm_contact)
    session.flush()

    pm = PropertyManager(
        property_manager_type=PropertyManager.PropertyManagerType.INDIVIDUAL,
        primary_contact_id=pm_contact.id,
    )
    session.add(pm)
    session.flush()

    registration.rental_property.property_manager_id = pm.id
    registration.registration_json["propertyManager"] = {"contact": {"emailAddress": "old-pm@example.com"}}
    session.flush()

    update_data = {"propertyManager": {"contact": {"emailAddress": "new-pm@example.com"}}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    assert updated_reg.registration_json["propertyManager"]["contact"]["emailAddress"] == "new-pm@example.com"
    session.refresh(pm_contact)
    assert pm_contact.email == "new-pm@example.com"

    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 1
    details = json.loads(events[0].details)
    change = details["changes"][0]
    assert change["field"] == "propertyManager.contact.emailAddress"
    assert change["oldValue"] == "old-pm@example.com"
    assert change["newValue"] == "new-pm@example.com"


def test_update_registration_property_manager_business_email(session, host_registration):
    """Test updating propertyManager.business.primaryContact.emailAddress."""
    registration = host_registration["registration"]
    user = host_registration["user"]

    pm_contact = Contact(firstname="Biz", lastname="Manager", email="old-biz-pm@example.com")
    session.add(pm_contact)
    session.flush()

    pm = PropertyManager(
        property_manager_type=PropertyManager.PropertyManagerType.BUSINESS,
        business_legal_name="PM Corp",
        primary_contact_id=pm_contact.id,
    )
    session.add(pm)
    session.flush()

    registration.rental_property.property_manager_id = pm.id
    registration.registration_json["propertyManager"] = {
        "business": {"primaryContact": {"emailAddress": "old-biz-pm@example.com"}}
    }
    session.flush()

    update_data = {"propertyManager": {"business": {"primaryContact": {"emailAddress": "new-biz-pm@example.com"}}}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    assert (
        updated_reg.registration_json["propertyManager"]["business"]["primaryContact"]["emailAddress"]
        == "new-biz-pm@example.com"
    )
    session.refresh(pm_contact)
    assert pm_contact.email == "new-biz-pm@example.com"

    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 1
    details = json.loads(events[0].details)
    change = details["changes"][0]
    assert change["field"] == "propertyManager.business.primaryContact.emailAddress"
    assert change["oldValue"] == "old-biz-pm@example.com"
    assert change["newValue"] == "new-biz-pm@example.com"


def test_update_registration_no_change_no_event(session, host_registration):
    """Test that no event is created when email value doesn't change."""
    registration = host_registration["registration"]
    user = host_registration["user"]

    # Update with same email
    update_data = {"primaryContact": {"emailAddress": "old@example.com"}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    # Email should still be the same
    assert updated_reg.registration_json["primaryContact"]["emailAddress"] == "old@example.com"

    # No event should be created
    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 0


def test_update_registration_empty_registration_json(session):
    """Test updating email when registration_json is empty or None."""
    user = User(username="emptyuser", firstname="Empty", lastname="User")
    session.add(user)
    session.flush()

    registration = Registration(
        registration_type=Registration.RegistrationType.HOST,
        registration_number="TST-EMPTY",
        sbc_account_id=99999,
        status=RegistrationStatus.ACTIVE,
        user_id=user.id,
        start_date=datetime.now(timezone.utc),
        expiry_date=datetime.now(timezone.utc),
        registration_json=None,
    )
    session.add(registration)
    session.flush()

    update_data = {"primaryContact": {"emailAddress": "new@example.com"}}
    updated_reg = RegistrationService.update_registration(registration, update_data, user)

    # Should create the structure
    assert updated_reg.registration_json is not None
    assert updated_reg.registration_json["primaryContact"]["emailAddress"] == "new@example.com"

    # Event should track old value as None
    events = Events.fetch_registration_events(registration.id, applicant_visible_events_only=False)
    assert len(events) == 1
    details = json.loads(events[0].details)
    change = details["changes"][0]
    assert change["oldValue"] is None
    assert change["newValue"] == "new@example.com"


def test_update_host_unit_address_syncs_registration_json(session, host_registration):
    """Test updating host unit address also syncs registration_json and registration_tsv."""
    registration = host_registration["registration"]
    user = host_registration["user"]
    registration.registration_json = {
        **registration.registration_json,
        "unitAddress": {"streetNumber": "123", "streetName": "Old St", "city": "Victoria"},
        "unitDetails": {"jurisdiction": "City of Victoria"},
        "jurisdiction": "City of Victoria",
    }
    session.flush()

    updated = RegistrationService.update_host_unit_address(
        registration,
        {
            "streetNumber": "999",
            "streetName": "New Oak Ave",
            "city": "Kelowna",
            "province": "BC",
            "postalCode": "V1Y 1A1",
            "jurisdiction": "City of Kelowna",
        },
        user,
    )
    session.flush()

    assert updated.registration_json["unitAddress"]["streetNumber"] == "999"
    assert updated.registration_json["unitAddress"]["streetName"] == "New Oak Ave"
    assert updated.registration_json["unitAddress"]["city"] == "Kelowna"
    assert updated.registration_json["jurisdiction"] == "City of Kelowna"
    assert updated.registration_json["unitDetails"]["jurisdiction"] == "City of Kelowna"
    # Verify full-text search vector (generated from registration_json) matches the new address
    matched = Registration.query.filter(Registration.registration_tsv.match("Oak")).all()
    assert any(r.id == registration.id for r in matched)


def test_create_host_registration_with_cohost_address(session):
    """Test creating host registration with co-host (secondaryContact) having a unique mailing address."""
    payload = {
        "registration": {
            "registrationType": "HOST",
            "primaryContact": {
                "contactType": "INDIVIDUAL",
                "firstName": "Primary",
                "lastName": "Host",
                "emailAddress": "primary@example.com",
                "mailingAddress": {
                    "country": "CA",
                    "address": "100 Primary St",
                    "addressLineTwo": "",
                    "city": "Vancouver",
                    "province": "BC",
                    "postalCode": "V6B 1A1",
                },
            },
            "secondaryContact": {
                "contactType": "INDIVIDUAL",
                "firstName": "Secondary",
                "lastName": "Cohost",
                "emailAddress": "cohost@example.com",
                "mailingAddress": {
                    "country": "CA",
                    "address": "200 Cohost Ave",
                    "addressLineTwo": "Suite 5",
                    "city": "Victoria",
                    "province": "BC",
                    "postalCode": "V8V 2B2",
                },
            },
            "unitAddress": {
                "nickname": "Rental Property",
                "country": "CA",
                "unitNumber": "",
                "streetNumber": "300",
                "streetName": "Rental St",
                "city": "Victoria",
                "province": "BC",
                "postalCode": "V8V 3C3",
            },
            "unitDetails": {
                "parcelIdentifier": "000-111-222",
                "businessLicense": "12345",
                "propertyType": "SINGLE_FAMILY_HOME",
                "ownershipType": "OWN",
                "rentalUnitSetupOption": "WHOLE_PRINCIPAL_RESIDENCE",
                "hostResidence": "SAME_UNIT",
                "isUnitOnPrincipalResidenceProperty": True,
                "numberOfRoomsForRent": 1,
            },
            "listingDetails": [{"url": "https://www.airbnb.ca/rooms/12345"}],
        }
    }

    rental_property = RegistrationService._create_host_registration(payload)
    assert len(rental_property.contacts) == 2

    primary_pc = next(c for c in rental_property.contacts if c.is_primary)
    secondary_pc = next(c for c in rental_property.contacts if not c.is_primary)

    assert primary_pc.contact.address.street_address == "100 Primary St"
    assert primary_pc.contact.address.city == "Vancouver"

    assert secondary_pc.contact.address.street_address == "200 Cohost Ave"
    assert secondary_pc.contact.address.street_address_additional == "Suite 5"
    assert secondary_pc.contact.address.city == "Victoria"
    assert secondary_pc.contact.address.postal_code == "V8V 2B2"


def test_registration_query_cursor_lifecycle_and_tampering(app):
    """Test cursor generation, validation, tampering, and scope matching in RegistrationService."""
    with app.app_context():
        scope_hash = RegistrationService.compute_scope_hash(
            updated_since=datetime(2026, 9, 1, tzinfo=timezone.utc),
            registration_numbers=None,
        )
        position = {"changed": "2026-09-07T18:42:11.203000Z", "registrationId": 4821}
        cursor = RegistrationService.generate_cursor(position, scope_hash)
        assert cursor is not None
        assert "." in cursor

        # Decode valid cursor
        decoded = RegistrationService.decode_and_validate_cursor(cursor, scope_hash)
        assert decoded["registrationId"] == 4821
        assert decoded["changed"] == "2026-09-07T18:42:11.203000Z"

        # Tampered signature
        tampered = cursor[:-4] + "abcd"
        with pytest.raises(ValidationException, match="Invalid cursor signature or tampered token"):
            RegistrationService.decode_and_validate_cursor(tampered, scope_hash)

        # Mismatched scope hash
        other_scope = RegistrationService.compute_scope_hash(
            updated_since=datetime(2026, 9, 2, tzinfo=timezone.utc),
            registration_numbers=None,
        )
        with pytest.raises(ValidationException, match="Cursor filter scope does not match"):
            RegistrationService.decode_and_validate_cursor(cursor, other_scope)

        # Malformed cursor
        with pytest.raises(ValidationException, match="Invalid cursor format"):
            RegistrationService.decode_and_validate_cursor("not-a-valid-cursor", scope_hash)


def test_registration_query_execute_query_validations(app):
    """Test parameter validations on RegistrationService.execute_query."""
    with app.app_context():
        # Invalid limit
        with pytest.raises(ValidationException, match="Page limit must be an integer"):
            RegistrationService.execute_query({"limit": 0}, can_export=True)
        with pytest.raises(ValidationException, match="Page limit must be an integer"):
            RegistrationService.execute_query({"limit": 501}, can_export=True)

        # Missing export capability for broad sync
        with pytest.raises(ValidationException, match="Full synchronization feed requires"):
            RegistrationService.execute_query({}, can_export=False)

        # Missing read capability for targeted lookup
        with pytest.raises(ValidationException, match="Targeted registration lookup requires"):
            RegistrationService.execute_query({"registrationNumbers": ["REG-123"]}, can_read=False)


def test_registration_query_execute_query_targeted_lookup(app, session, host_registration):
    """Test targeted lookup execution through RegistrationService.execute_query."""
    with app.app_context():
        reg = host_registration["registration"]
        payload = {
            "registrationNumbers": [
                reg.registration_number,
                "NOT-EXIST-999",
                "INV!@",
            ]
        }
        res = RegistrationService.execute_query(payload, can_read=True)
        assert "items" in res
        assert len(res["items"]) == 1
        assert res["items"][0]["registrationNumber"] == reg.registration_number

        assert "errors" in res
        error_codes = {e["code"] for e in res["errors"]}
        assert "NOT_FOUND" in error_codes
        assert "INVALID_REGISTRATION_NUMBER" in error_codes


def test_registration_query_execute_query_cdc(app, session, host_registration):
    """Test CDC query execution through RegistrationService.execute_query."""
    with app.app_context():
        reg = host_registration["registration"]
        res = RegistrationService.execute_query({}, can_export=True)
        assert "items" in res
        assert any(item["registrationNumber"] == reg.registration_number for item in res["items"])


def test_registration_query_cdc_subquery_pushes_down_min_changed(app):
    """Every UNION ALL branch of the CDC subquery must filter on min_changed when provided."""
    with app.app_context():
        min_changed = datetime(2025, 1, 1, tzinfo=timezone.utc)
        unfiltered = str(RegistrationService._build_cdc_changes_subquery().element.compile())
        filtered = str(RegistrationService._build_cdc_changes_subquery(min_changed=min_changed).element.compile())

        assert unfiltered.count(">= :") == 0
        assert "platforms_history" in filtered
        assert "strata_hotels_history" in filtered
        branches = filtered.count("UNION ALL") + 1
        assert branches == 7
        assert filtered.count(">= :") == branches


def test_registration_query_execute_query_cdc_updated_since(app, session, host_registration):
    """CDC updatedSince keeps recent registrations and excludes everything when the cutoff is in the future."""
    with app.app_context():
        reg = host_registration["registration"]
        past = RegistrationService.execute_query({"updatedSince": "2000-01-01T00:00:00Z"}, can_export=True)
        assert any(item["registrationNumber"] == reg.registration_number for item in past["items"])

        future = RegistrationService.execute_query({"updatedSince": "2999-01-01T00:00:00Z"}, can_export=True)
        assert future["items"] == []


def test_parse_timestamp_utc_normalization_and_validation(app):
    """Equivalent instants normalize to identical UTC datetimes and scopeHashes; partial dates reject."""
    with app.app_context():
        dt_z = RegistrationService.parse_timestamp("2026-09-01T12:00:00Z")
        dt_offset = RegistrationService.parse_timestamp("2026-09-01T05:00:00-07:00")
        assert dt_z == dt_offset == datetime(2026, 9, 1, 12, 0, 0, tzinfo=timezone.utc)
        assert RegistrationService.compute_scope_hash(dt_z, None) == RegistrationService.compute_scope_hash(
            dt_offset, None
        )

        # Nanoseconds floor cleanly to microsecond precision without error.
        dt_nano = RegistrationService.parse_timestamp("2026-09-01T12:00:00.123456789Z")
        assert dt_nano == datetime(2026, 9, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)

        for bad_ts in ("", "   ", "2026", "2026-09", 12345):
            with pytest.raises(ValidationException, match="Invalid timestamp format"):
                RegistrationService.parse_timestamp(bad_ts)


def test_registration_query_rejects_bool_limit_empty_strings_and_bad_cursor(app):
    """Service rejects boolean limits, empty updatedSince/cursor strings, and invalid CDC cursor positions."""
    with app.app_context():
        with pytest.raises(ValidationException, match="Page limit must be an integer"):
            RegistrationService.execute_query({"limit": True}, can_export=True)
        with pytest.raises(ValidationException, match="Invalid timestamp format"):
            RegistrationService.execute_query({"updatedSince": ""}, can_export=True)
        with pytest.raises(ValidationException, match="Invalid cursor"):
            RegistrationService.execute_query({"cursor": ""}, can_export=True)

        scope_hash = RegistrationService.compute_scope_hash(None, None)
        bad_cursor_missing_id = RegistrationService.generate_cursor({"changed": "2026-01-01T00:00:00Z"}, scope_hash)
        bad_cursor = RegistrationService.generate_cursor(
            {"changed": "2026-01-01T00:00:00Z", "registrationId": True}, scope_hash
        )
        for cursor in (bad_cursor_missing_id, bad_cursor):
            with pytest.raises(ValidationException, match="Invalid cursor position payload"):
                RegistrationService.execute_query({"cursor": cursor}, can_export=True)

        # Missing or empty expiresAt must not bypass cursor TTL validation.
        for bad_exp in (None, ""):
            raw_payload = json.dumps(
                (
                    {
                        "version": 1,
                        "position": {"changed": "2026-01-01T00:00:00Z", "registrationId": 1},
                        "scopeHash": scope_hash,
                    }
                    if bad_exp is None
                    else {
                        "version": 1,
                        "position": {"changed": "2026-01-01T00:00:00Z", "registrationId": 1},
                        "scopeHash": scope_hash,
                        "expiresAt": bad_exp,
                    }
                ),
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            b64_p = base64.urlsafe_b64encode(raw_payload).decode("ascii").rstrip("=")
            no_exp_cursor = (
                f"{b64_p}.{RegistrationService._sign_cursor_payload(b64_p)}"  # pylint: disable=protected-access
            )
            with pytest.raises(ValidationException, match="Invalid cursor expiry timestamp"):
                RegistrationService.decode_and_validate_cursor(no_exp_cursor, scope_hash)

        # Targeted lookup cursor offset must be a non-bool non-negative integer, and scopeHash preserves order.
        nums_a = ["BC26010101", "BC26010102"]
        nums_b = ["BC26010102", "BC26010101"]
        hash_a = RegistrationService.compute_scope_hash(None, nums_a)
        hash_b = RegistrationService.compute_scope_hash(None, nums_b)
        assert hash_a != hash_b
        assert hash_a == RegistrationService.compute_scope_hash(None, ["  BC26010101 ", "BC26010102"])

        for bad_offset in ("bad", -1, True, None):
            pos = {"offset": bad_offset} if bad_offset is not None else {}
            bad_tgt_cursor = RegistrationService.generate_cursor(pos, hash_a)
            with pytest.raises(ValidationException, match="Invalid cursor position payload"):
                RegistrationService.execute_query(
                    {"registrationNumbers": nums_a, "cursor": bad_tgt_cursor},
                    can_read=True,
                )


def test_registration_serializer_to_iso_z_normalizes_offsets():
    """to_iso_z converts non-UTC offsets to UTC Z and marks naive UTC datetimes with Z."""
    pdt = timezone(timedelta(hours=-7))
    assert RegistrationSerializer.to_iso_z(datetime(2026, 9, 1, 5, 0, 0, tzinfo=pdt)) == "2026-09-01T12:00:00Z"
    assert RegistrationSerializer.to_iso_z(datetime(2026, 9, 1, 12, 0, 0)) == "2026-09-01T12:00:00Z"
    assert RegistrationSerializer.to_iso_z(None) is None
