# Copyright © 2026 Province of British Columbia
#
# Licensed under the BSD 3 Clause License, (the "License");
# you may not use this file except in compliance with the License.
# The template for the license can be found here
#    https://opensource.org/license/bsd-3-clause/
#
# Redistribution and use in source and binary forms, with or without modification,
# are permitted provided that the following conditions are met:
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
"""Unit and integration tests for POST /applications:query (REGBACKLOG-466)."""

# pylint: disable=redefined-outer-name,import-error

from datetime import datetime, timezone
from http import HTTPStatus

import pytest
from sqlalchemy import text

from strr_api.enums.enum import OAuthScope, RegistrationStatus, RegistrationType
from strr_api.models import Application, Registration, User, db
from strr_api.services.application_service import ApplicationService
from tests.unit.utils.auth_helpers import create_header

READ_SCOPE = OAuthScope.REGISTRATIONS_READ.value
EXPORT_SCOPE = OAuthScope.REGISTRATIONS_EXPORT.value


def _utc_as_server_naive(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    """Return a naive server-local datetime corresponding to the given UTC instant."""
    return ApplicationService._to_server_naive(  # pylint: disable=protected-access
        datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    )


@pytest.fixture
def app_query_seed(session):
    """Seed linked, unlinked, and draft applications with deterministic UTC-aligned timestamps."""
    user = User(
        username="app_query_user",
        firstname="App",
        lastname="Tester",
        sub="app-query-sub-1",
        iss="test-iss",
        idp_userid="app-query-idp-1",
    )
    db.session.add(user)
    db.session.flush()

    reg = Registration(
        registration_type=RegistrationType.HOST.value,
        registration_number="H555000111",
        sbc_account_id=1,
        status=RegistrationStatus.ACTIVE,
        start_date=datetime(2026, 1, 10, tzinfo=timezone.utc),
        expiry_date=datetime(2027, 1, 10, tzinfo=timezone.utc),
        updated_date=datetime(2026, 9, 1, tzinfo=timezone.utc),
        user_id=user.id,
    )
    db.session.add(reg)
    db.session.flush()

    app_1 = Application(
        application_number="10000000000001",
        type="registration",
        status=Application.Status.AUTO_APPROVED,
        registration_id=reg.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 1, 10, 10, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 1, 10, 0, 0),
        application_json={
            "registration": {
                "unitDetails": {
                    "propertyType": "CONDO_OR_APT",
                    "ownershipType": "OWN",
                    "rentalUnitSpaceType": "ENTIRE_HOME",
                    "hostResidence": "SAME_UNIT",
                    "isUnitOnPrincipalResidenceProperty": True,
                    "numberOfRoomsForRent": 2,
                    "internalUiStep": 3,
                    "secretNotes": "strip-me",
                }
            }
        },
        submitter_id=user.id,
    )
    app_2 = Application(
        application_number="10000000000002",
        type="renewal",
        status=Application.Status.FULL_REVIEW_APPROVED,
        registration_id=reg.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 5, 12, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 5, 12, 0, 0),
        application_json={
            "registration": {
                "unitDetails": {
                    "propertyType": "CONDO_OR_APT",
                    "ownershipType": "RENT",
                }
            }
        },
        submitter_id=user.id,
    )
    app_unlinked = Application(
        application_number="10000000000003",
        type="registration",
        status=Application.Status.FULL_REVIEW,
        registration_id=None,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 6, 14, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 6, 14, 0, 0),
        application_json={
            "registration": {
                "unitDetails": {
                    "propertyType": "SINGLE_FAMILY_HOME",
                }
            }
        },
        submitter_id=user.id,
    )
    app_draft_unlinked = Application(
        application_number="10000000000004",
        type="registration",
        status=Application.Status.DRAFT,
        registration_id=None,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 6, 15, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 6, 15, 0, 0),
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
        submitter_id=user.id,
    )
    app_draft_linked = Application(
        application_number="10000000000005",
        type="renewal",
        status=Application.Status.DRAFT,
        registration_id=reg.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 6, 16, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 6, 16, 0, 0),
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
        submitter_id=user.id,
    )
    db.session.add_all([app_1, app_2, app_unlinked, app_draft_unlinked, app_draft_linked])
    db.session.commit()
    return reg


def test_application_query_requires_export_scope(client, jwt, app_query_seed):
    """Callers without strr.registrations:export receive 403 Forbidden before payload validation."""
    headers = create_header(
        jwt,
        roles=[],
        username="read-only-client",
        additional_claims={"scope": READ_SCOPE},
    )
    rv = client.post("/v1/applications:query", json={}, headers=headers)
    assert rv.status_code == HTTPStatus.FORBIDDEN

    # Auth check must precede schema validation so malformed bodies still get 403, not 400.
    rv_invalid = client.post(
        "/v1/applications:query",
        json={"limit": 0, "unknownField": True},
        headers=headers,
    )
    assert rv_invalid.status_code == HTTPStatus.FORBIDDEN


def test_application_query_default_has_registration_filter(client, jwt, app_query_seed):
    """Default hasRegistration=true filters out unlinked and DRAFT applications and projects typed unitDetails."""
    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    rv = client.post("/v1/applications:query", json={"limit": 500}, headers=headers)
    assert rv.status_code == HTTPStatus.OK
    by_num = {i["applicationNumber"]: i for i in rv.json["items"]}
    assert "10000000000001" in by_num
    assert "10000000000002" in by_num
    assert "10000000000003" not in by_num
    assert "10000000000004" not in by_num
    assert "10000000000005" not in by_num

    item1 = by_num["10000000000001"]
    assert item1["registrationId"] == app_query_seed.id
    assert item1["registrationNumber"] == "H555000111"
    assert item1["applicationType"] == "registration"
    assert item1["status"] == "AUTO_APPROVED"
    assert item1["updatedDate"] == "2026-09-01T10:00:00Z"

    # Typed allowlist projection strips unlisted keys and emits all 15 contract keys.
    assert set(item1["unitDetails"].keys()) == set(ApplicationService.APPLICATION_UNIT_DETAIL_FIELDS)
    assert item1["unitDetails"]["ownershipType"] == "OWN"
    assert item1["unitDetails"]["propertyType"] == "CONDO_OR_APT"
    assert item1["unitDetails"]["numberOfRoomsForRent"] == 2
    assert item1["unitDetails"]["parcelIdentifier"] is None
    assert "internalUiStep" not in item1["unitDetails"]
    assert "secretNotes" not in item1["unitDetails"]


def test_application_query_has_registration_false_includes_submitted_unlinked_and_excludes_drafts(
    client, jwt, app_query_seed
):
    """Setting hasRegistration=false includes submitted unlinked applications while still excluding DRAFTs."""
    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    rv = client.post("/v1/applications:query", json={"hasRegistration": False, "limit": 500}, headers=headers)
    assert rv.status_code == HTTPStatus.OK
    by_num = {i["applicationNumber"]: i for i in rv.json["items"]}
    assert "10000000000001" in by_num
    assert "10000000000002" in by_num
    assert "10000000000003" in by_num
    assert "10000000000004" not in by_num
    assert "10000000000005" not in by_num
    assert by_num["10000000000003"]["registrationId"] is None
    assert by_num["10000000000003"]["registrationNumber"] is None


def test_application_query_unit_details_non_dict_or_missing_returns_none(client, jwt, app_query_seed):
    """Non-dict or absent unitDetails in application_json projects to None without failing."""
    user = User.query.filter_by(username="app_query_user").first()
    app_missing = Application(
        application_number="10000000000006",
        type="registration",
        status=Application.Status.AUTO_APPROVED,
        registration_id=app_query_seed.id,
        registration_type=Registration.RegistrationType.PLATFORM,
        application_date=datetime(2026, 9, 7, 10, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 7, 10, 0, 0),
        application_json={"registration": {"registrationType": "PLATFORM"}},
        submitter_id=user.id,
    )
    app_malformed = Application(
        application_number="10000000000007",
        type="registration",
        status=Application.Status.AUTO_APPROVED,
        registration_id=app_query_seed.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 7, 11, 0, 0, tzinfo=timezone.utc),
        modified=_utc_as_server_naive(2026, 9, 7, 11, 0, 0),
        application_json={"registration": {"unitDetails": "unexpected-string"}},
        submitter_id=user.id,
    )
    db.session.add_all([app_missing, app_malformed])
    db.session.commit()

    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    rv = client.post(
        "/v1/applications:query",
        json={"updatedSince": "2026-09-07T00:00:00Z", "limit": 50},
        headers=headers,
    )
    assert rv.status_code == HTTPStatus.OK
    by_num = {i["applicationNumber"]: i for i in rv.json["items"]}
    assert by_num["10000000000006"]["unitDetails"] is None
    assert by_num["10000000000007"]["unitDetails"] is None


def test_application_query_cursor_pagination_and_updated_since(client, jwt, app_query_seed):
    """Keyset cursor pagination and timezone-offset updatedSince CDC filtering return deterministic pages."""
    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    expected_nums = ["10000000000001", "10000000000002", "10000000000003"]
    collected: list[str] = []
    first_cursor = None
    cursor = None
    for _ in range(20):
        body = {"hasRegistration": False, "updatedSince": "2026-09-01T00:00:00Z", "limit": 2}
        if cursor:
            body["cursor"] = cursor
        rv = client.post("/v1/applications:query", json=body, headers=headers)
        assert rv.status_code == HTTPStatus.OK
        collected.extend(i["applicationNumber"] for i in rv.json["items"])
        cursor = rv.json["nextCursor"]
        if first_cursor is None:
            first_cursor = cursor
        if cursor is None:
            break

    assert first_cursor is not None
    assert cursor is None
    # Assert relative ordering of this test's own seeded records without assuming an empty DB.
    assert [n for n in collected if n in expected_nums] == expected_nums

    # Scope mismatch rejected
    rv_mismatch = client.post(
        "/v1/applications:query",
        json={
            "hasRegistration": True,
            "updatedSince": "2026-09-01T00:00:00Z",
            "limit": 2,
            "cursor": first_cursor,
        },
        headers=headers,
    )
    assert rv_mismatch.status_code == HTTPStatus.BAD_REQUEST

    # Non-UTC offset updatedSince: 2026-09-05T05:00:00-07:00 == 2026-09-05T12:00:00Z (exact match on app_2)
    rv_since_exact = client.post(
        "/v1/applications:query",
        json={"updatedSince": "2026-09-05T05:00:00-07:00"},
        headers=headers,
    )
    assert rv_since_exact.status_code == HTTPStatus.OK
    exact_by_num = {i["applicationNumber"]: i for i in rv_since_exact.json["items"]}
    assert "10000000000002" in exact_by_num
    assert exact_by_num["10000000000002"]["updatedDate"] == "2026-09-05T12:00:00Z"
    assert "10000000000001" not in exact_by_num

    # One second after app_2 excludes app_2 while still including app_3 when hasRegistration=False
    rv_since_after = client.post(
        "/v1/applications:query",
        json={"hasRegistration": False, "updatedSince": "2026-09-05T05:00:01-07:00"},
        headers=headers,
    )
    assert rv_since_after.status_code == HTTPStatus.OK
    after_nums = [i["applicationNumber"] for i in rv_since_after.json["items"]]
    assert "10000000000002" not in after_nums
    assert "10000000000003" in after_nums


def test_application_query_null_modified_falls_back_to_created_and_paginates(client, jwt, app_query_seed):
    """Rows with NULL modified paginate via COALESCE(modified, created); rows with both NULL are skipped."""
    user = User.query.filter_by(username="app_query_user").first()
    app_null_mod = Application(
        application_number="10000000000011",
        type="registration",
        status=Application.Status.AUTO_APPROVED,
        registration_id=app_query_seed.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 10, 8, 0, 0, tzinfo=timezone.utc),
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
        submitter_id=user.id,
    )
    app_after = Application(
        application_number="10000000000012",
        type="renewal",
        status=Application.Status.FULL_REVIEW_APPROVED,
        registration_id=app_query_seed.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 10, 9, 0, 0, tzinfo=timezone.utc),
        application_json={"registration": {"unitDetails": {"propertyType": "SINGLE_FAMILY_HOME"}}},
        submitter_id=user.id,
    )
    app_null_both = Application(
        application_number="10000000000013",
        type="registration",
        status=Application.Status.AUTO_APPROVED,
        registration_id=app_query_seed.id,
        registration_type=Registration.RegistrationType.HOST,
        application_date=datetime(2026, 9, 10, 10, 0, 0, tzinfo=timezone.utc),
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
        submitter_id=user.id,
    )
    db.session.add_all([app_null_mod, app_after, app_null_both])
    db.session.flush()

    # Bypass ORM onupdate to reproduce real legacy DB rows with NULL modified / created.
    db.session.execute(
        text("UPDATE application SET modified = NULL, created = :ts WHERE id = :id"),
        {"ts": _utc_as_server_naive(2026, 9, 10, 8, 0, 0), "id": app_null_mod.id},
    )
    db.session.execute(
        text("UPDATE application SET modified = :ts WHERE id = :id"),
        {"ts": _utc_as_server_naive(2026, 9, 10, 9, 0, 0), "id": app_after.id},
    )
    db.session.execute(
        text("UPDATE application SET modified = NULL, created = NULL WHERE id = :id"),
        {"id": app_null_both.id},
    )
    db.session.commit()

    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    collected: list[dict] = []
    cursor = None
    for _ in range(20):
        body = {"updatedSince": "2026-09-10T00:00:00Z", "limit": 1}
        if cursor:
            body["cursor"] = cursor
        rv = client.post("/v1/applications:query", json=body, headers=headers)
        assert rv.status_code == HTTPStatus.OK
        collected.extend(rv.json["items"])
        cursor = rv.json["nextCursor"]
        if cursor is None:
            break

    assert cursor is None
    by_num = {i["applicationNumber"]: i for i in collected}
    nums = [i["applicationNumber"] for i in collected if i["applicationNumber"] in ("10000000000011", "10000000000012")]
    assert nums == ["10000000000011", "10000000000012"]
    assert by_num["10000000000011"]["updatedDate"] == "2026-09-10T08:00:00Z"
    assert "10000000000013" not in by_num


def test_application_query_validation_errors(client, jwt, app_query_seed):
    """Invalid limit, unknown fields, empty strings, malformed/non-object JSON, and invalid cursor return 400."""
    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    assert (
        client.post("/v1/applications:query", json={"limit": 501}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert (
        client.post("/v1/applications:query", json={"unknownField": 1}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert (
        client.post("/v1/applications:query", json={"cursor": "bad.cursor"}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert (
        client.post("/v1/applications:query", json={"cursor": ""}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert (
        client.post("/v1/applications:query", json={"updatedSince": "not-a-date"}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert (
        client.post("/v1/applications:query", json={"updatedSince": ""}, headers=headers).status_code
        == HTTPStatus.BAD_REQUEST
    )
    assert client.post("/v1/applications:query", json=[], headers=headers).status_code == HTTPStatus.BAD_REQUEST
    assert (
        client.post(
            "/v1/applications:query",
            data="{invalid-json",
            content_type="application/json",
            headers=headers,
        ).status_code
        == HTTPStatus.BAD_REQUEST
    )

    # Explicit nulls and completely empty body are valid and fall back to defaults.
    rv_nulls = client.post(
        "/v1/applications:query",
        json={"hasRegistration": None, "updatedSince": None, "cursor": None, "limit": None},
        headers=headers,
    )
    assert rv_nulls.status_code == HTTPStatus.OK
    rv_empty = client.post("/v1/applications:query", headers=headers)
    assert rv_empty.status_code == HTTPStatus.OK


def test_application_query_internal_error_sanitized(client, jwt, monkeypatch, app_query_seed):
    """Unhandled exceptions return a generic 500 without leaking raw exception details."""
    headers = create_header(
        jwt,
        roles=[],
        username="export-client",
        additional_claims={"scope": EXPORT_SCOPE},
    )

    def _boom(_payload):
        raise RuntimeError("secret-db-host:5432 connection detail")

    monkeypatch.setattr(ApplicationService, "execute_query", classmethod(lambda _cls, payload: _boom(payload)))

    rv = client.post("/v1/applications:query", json={}, headers=headers)
    assert rv.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    assert rv.json.get("message") == "An internal error occurred while querying applications."
    assert "secret-db-host" not in rv.get_data(as_text=True)
    assert not rv.json.get("errors")
