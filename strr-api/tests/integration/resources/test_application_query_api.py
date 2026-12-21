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
"""Integration tests for machine-to-machine /applications:query endpoint (REGBACKLOG-466)."""

# pylint: disable=redefined-outer-name

import base64
import hashlib
import json
from datetime import datetime
from http import HTTPStatus

import pytest
from sqlalchemy import func, text
from sqlalchemy.orm import joinedload

from strr_api.enums.enum import ApplicationType, OAuthScope
from strr_api.models import Application, User
from strr_api.services.application_service import ApplicationService
from strr_api.services.registration_service import RegistrationService
from tests.integration.application_seed import seed_listable_application
from tests.integration.helpers import assert_json_keys, assert_status
from tests.integration.registration_seed import seed_serializable_host_registration
from tests.unit.utils.auth_helpers import create_header

READ_SCOPE = OAuthScope.REGISTRATIONS_READ.value
EXPORT_SCOPE = OAuthScope.REGISTRATIONS_EXPORT.value

ALL_APPLICATION_QUERY_ROUTES = (
    "/applications:query",
    "/applications/:query",
    "/applications/query",
    "/v1/applications:query",
    "/v1/applications/:query",
    "/v1/applications/query",
)

ROUTE_METHOD_CASES = [
    (idx, route, method)
    for idx, (route, method) in enumerate((r, m) for r in ALL_APPLICATION_QUERY_ROUTES for m in ("POST", "QUERY"))
]


def _utc_naive(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> datetime:
    """Return a naive UTC datetime matching BaseModel.modified/created."""
    return datetime(year, month, day, hour, minute, second)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def auth_header_export(jwt):
    """Header for caller with strr.registrations:export scope."""
    return create_header(
        jwt,
        roles=[],
        username="m2m-app-export-service",
        additional_claims={"scope": EXPORT_SCOPE},
    )


@pytest.fixture
def auth_header_read_only(jwt):
    """Header for caller with strr.registrations:read scope only."""
    return create_header(
        jwt,
        roles=[],
        username="m2m-data-portal-service",
        additional_claims={"scope": READ_SCOPE},
    )


def _seed_submitter(session, username: str = "app-query-submitter") -> User:
    user = User(username=username)
    session.add(user)
    session.flush()
    return user


# ---------------------------------------------------------------------------
# 1. Authentication & Scope Authorization
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ALL_APPLICATION_QUERY_ROUTES)
def test_app_query_unauthenticated_returns_401(client, path):
    """Calling application query routes without Authorization returns 401 Unauthorized."""
    rv = client.post(path, json={})
    assert_status(rv, HTTPStatus.UNAUTHORIZED)


def test_app_query_forbidden_without_export_scope(client, auth_header_read_only):
    """Caller with only strr.registrations:read is rejected with 403 Forbidden."""
    rv = client.post("/applications:query", json={}, headers=auth_header_read_only)
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:export" in rv.json.get("message", "")


def test_app_query_unauthorized_invalid_payload_returns_403_not_400(client, auth_header_read_only):
    """Authorization check precedes JSON schema validation so unauthorized invalid requests get 403."""
    rv = client.post(
        "/applications:query",
        json={"limit": 0, "unknownField": "should-not-trigger-400"},
        headers=auth_header_read_only,
    )
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:export" in rv.json.get("message", "")


def test_app_query_unauthorized_does_not_create_user_row(client, jwt):
    """Callers rejected with 403 or semantic 400 validation errors must not create rows in users."""
    unauth_headers = create_header(
        jwt,
        roles=[],
        username="unauth-app-query-user",
        sub="unauth-app-query-sub",
        idp_userid="unauth-app-query-idp",
        additional_claims={"scope": READ_SCOPE},
    )
    rv = client.post("/applications:query", json={}, headers=unauth_headers)
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert User.query.filter_by(sub="unauth-app-query-sub").first() is None

    bad_semantic_headers = create_header(
        jwt,
        roles=[],
        username="bad-semantic-app-query-user",
        sub="bad-semantic-app-query-sub",
        idp_userid="bad-semantic-app-query-idp",
        additional_claims={"scope": EXPORT_SCOPE},
    )
    for bad_semantic in ({"updatedSince": ""}, {"cursor": "bad.cursor"}):
        rv_bad = client.post("/applications:query", json=bad_semantic, headers=bad_semantic_headers)
        assert_status(rv_bad, HTTPStatus.BAD_REQUEST)
        assert User.query.filter_by(sub="bad-semantic-app-query-sub").first() is None


def test_app_query_roles_alone_without_scope_rejected_403(client, jwt):
    """Keycloak roles without OAuth2 export scope are rejected with 403 Forbidden."""
    headers = create_header(
        jwt,
        roles=["strr_examiner", "staff"],
        username="staff-examiner",
    )
    rv = client.post("/applications:query", json={}, headers=headers)
    assert_status(rv, HTTPStatus.FORBIDDEN)
    assert "strr.registrations:export" in rv.json.get("message", "")


def test_app_query_internal_error_does_not_leak_exception(client, monkeypatch, auth_header_export):
    """Unhandled exceptions return a sanitized 500 without leaking raw exception text."""
    monkeypatch.setattr(
        ApplicationService,
        "execute_query",
        classmethod(lambda _cls, _payload: (_ for _ in ()).throw(RuntimeError("internal-pg-dsn-leak"))),
    )
    rv = client.post("/applications:query", json={}, headers=auth_header_export)
    assert_status(rv, HTTPStatus.INTERNAL_SERVER_ERROR)
    assert rv.json.get("message") == "An internal error occurred while querying applications."
    assert "internal-pg-dsn-leak" not in rv.get_data(as_text=True)
    assert not rv.json.get("errors")


# ---------------------------------------------------------------------------
# 2. Filtering (hasRegistration, DRAFT exclusion) & Snapshot Projection
# ---------------------------------------------------------------------------


def test_app_query_has_registration_filter_and_draft_exclusion(
    client, session, auth_header_export, integration_account_id
):
    """Default hasRegistration=True returns only linked apps; DRAFTs are excluded for both filter modes."""
    submitter = _seed_submitter(session)
    reg_seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466200001",
    )

    linked = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg_seeded["registration_id"],
        application_number="APP466LNK01",
        status=Application.Status.AUTO_APPROVED.value,
        application_json={"registration": {"unitDetails": {"propertyType": "SINGLE_FAMILY_HOME"}}},
    )
    session.get(Application, linked["application_id"]).type = ApplicationType.RENEWAL.value

    unlinked = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=None,
        application_number="APP466UNLNK01",
        status=Application.Status.PAYMENT_DUE.value,
        application_json={"unitDetails": {"propertyType": "CONDO_OR_APT", "extraKey": "drop-me"}},
    )
    seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=None,
        application_number="APP466DRFT01",
        status=Application.Status.DRAFT.value,
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
    )
    seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg_seeded["registration_id"],
        application_number="APP466DRFTLNK",
        status=Application.Status.DRAFT.value,
        application_json={"registration": {"unitDetails": {"propertyType": "CONDO_OR_APT"}}},
    )
    session.commit()

    # Default (hasRegistration omitted -> True): only linked non-DRAFT apps returned
    rv_default = client.post("/applications:query", json={}, headers=auth_header_export)
    assert_status(rv_default, HTTPStatus.OK)
    data_default = assert_json_keys(rv_default, "items", "nextCursor")
    default_by_num = {item["applicationNumber"]: item for item in data_default["items"]}
    assert "APP466LNK01" in default_by_num
    assert "APP466UNLNK01" not in default_by_num
    assert "APP466DRFT01" not in default_by_num
    assert "APP466DRFTLNK" not in default_by_num

    linked_item = default_by_num["APP466LNK01"]
    assert linked_item["registrationId"] == reg_seeded["registration_id"]
    assert linked_item["registrationNumber"] == "H466200001"
    assert linked_item["applicationType"] == ApplicationType.RENEWAL.value
    assert linked_item["status"] == Application.Status.AUTO_APPROVED.value
    assert linked_item["applicationDate"].endswith("Z")
    assert linked_item["updatedDate"].endswith("Z")

    # hasRegistration=False: linked + submitted unlinked returned; DRAFTs still excluded
    rv_all = client.post(
        "/applications:query",
        json={"hasRegistration": False},
        headers=auth_header_export,
    )
    assert_status(rv_all, HTTPStatus.OK)
    data_all = assert_json_keys(rv_all, "items", "nextCursor")
    all_by_num = {item["applicationNumber"]: item for item in data_all["items"]}
    assert "APP466LNK01" in all_by_num
    assert "APP466UNLNK01" in all_by_num
    assert "APP466DRFT01" not in all_by_num
    assert "APP466DRFTLNK" not in all_by_num

    unlinked_item = all_by_num["APP466UNLNK01"]
    assert unlinked_item["applicationNumber"] == unlinked["application_number"]
    assert unlinked_item["registrationId"] is None
    assert unlinked_item["registrationNumber"] is None
    assert unlinked_item["unitDetails"]["propertyType"] == "CONDO_OR_APT"
    assert "extraKey" not in unlinked_item["unitDetails"]


def test_app_query_unit_details_allowlist_projection(client, session, auth_header_export, integration_account_id):
    """unitDetails projects the fixed 15-field allowlist, strips unlisted keys, and returns None when absent."""
    submitter = _seed_submitter(session, username="app-unit-proj-submitter")
    reg_seeded = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466200002",
    )
    linked_json = {
        "registration": {
            "unitDetails": {
                "propertyType": "SINGLE_FAMILY_HOME",
                "ownershipType": "OWN",
                "rentalUnitSpaceType": "ENTIRE_HOME",
                "hostResidence": "SAME_UNIT",
                "isUnitOnPrincipalResidenceProperty": True,
                "numberOfRoomsForRent": 2,
                "numberOfBedrooms": 3,
                "maxNumberOfGuests": 6,
                "internalNotes": "must-be-stripped",
            }
        }
    }
    seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg_seeded["registration_id"],
        application_number="APP466PROJ01",
        status=Application.Status.AUTO_APPROVED.value,
        application_json=linked_json,
    )
    seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg_seeded["registration_id"],
        application_number="APP466NOUNIT1",
        status=Application.Status.AUTO_APPROVED.value,
        application_json={"registration": {"registrationType": "PLATFORM"}},
    )
    session.commit()

    rv = client.post("/applications:query", json={}, headers=auth_header_export)
    assert_status(rv, HTTPStatus.OK)
    by_num = {item["applicationNumber"]: item for item in rv.json["items"]}

    unit_details = by_num["APP466PROJ01"]["unitDetails"]
    assert set(unit_details.keys()) == set(ApplicationService.APPLICATION_UNIT_DETAIL_FIELDS)
    assert unit_details["propertyType"] == "SINGLE_FAMILY_HOME"
    assert unit_details["ownershipType"] == "OWN"
    assert unit_details["rentalUnitSpaceType"] == "ENTIRE_HOME"
    assert unit_details["hostResidence"] == "SAME_UNIT"
    assert unit_details["isUnitOnPrincipalResidenceProperty"] is True
    assert unit_details["numberOfRoomsForRent"] == 2
    assert unit_details["parcelIdentifier"] is None
    assert "numberOfBedrooms" not in unit_details
    assert "maxNumberOfGuests" not in unit_details
    assert "internalNotes" not in unit_details
    assert by_num["APP466NOUNIT1"]["unitDetails"] is None


# ---------------------------------------------------------------------------
# 3. Request Validation (400 Bad Request)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("invalid_limit", [0, -1, 501, "invalid", True])
def test_app_query_limit_validation(client, auth_header_export, invalid_limit):
    """Limits outside 1..500 or non-integers are rejected with 400 Bad Request."""
    rv = client.post("/applications:query", json={"limit": invalid_limit}, headers=auth_header_export)
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_app_query_unknown_properties_rejected(client, auth_header_export):
    """Payload with properties outside application_query schema is rejected with 400."""
    rv = client.post(
        "/applications:query",
        json={"limit": 10, "unknownField": "nope"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_app_query_invalid_timestamp_rejected(client, auth_header_export):
    """Invalid updatedSince timestamp is rejected with 400 Bad Request."""
    rv = client.post(
        "/applications:query",
        json={"updatedSince": "not-a-datetime"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_app_query_invalid_has_registration_type_rejected(client, auth_header_export):
    """Non-boolean hasRegistration is rejected by schema validation with 400 Bad Request."""
    rv = client.post(
        "/applications:query",
        json={"hasRegistration": "yes"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


@pytest.mark.parametrize(
    "payload",
    [
        {"updatedSince": ""},
        {"cursor": ""},
        [],
    ],
)
def test_app_query_empty_string_and_non_object_payloads_rejected(client, auth_header_export, payload):
    """Empty string filter/cursor and non-object JSON payloads return 400 rather than silently defaulting."""
    rv = client.post("/applications:query", json=payload, headers=auth_header_export)
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_app_query_malformed_json_rejected_and_explicit_nulls_accepted(client, auth_header_export):
    """Malformed JSON returns 400; explicit nulls and empty body succeed with default filters."""
    rv_bad = client.post(
        "/applications:query",
        data="{not-json",
        content_type="application/json",
        headers=auth_header_export,
    )
    assert_status(rv_bad, HTTPStatus.BAD_REQUEST)

    rv_nulls = client.post(
        "/applications:query",
        json={"hasRegistration": None, "updatedSince": None, "cursor": None, "limit": None},
        headers=auth_header_export,
    )
    assert_status(rv_nulls, HTTPStatus.OK)
    assert_json_keys(rv_nulls, "items", "nextCursor")

    rv_empty = client.post("/applications:query", headers=auth_header_export)
    assert_status(rv_empty, HTTPStatus.OK)
    assert_json_keys(rv_empty, "items", "nextCursor")


# ---------------------------------------------------------------------------
# 4. CDC Timestamp Filtering & Keyset Pagination
# ---------------------------------------------------------------------------


def test_app_query_updated_since_filters_records(client, session, auth_header_export, integration_account_id):
    """Applications modified before updatedSince are excluded; >= updatedSince are included."""
    submitter = _seed_submitter(session, username="app-cdc-submitter")
    reg = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466300001",
    )

    old_seed = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-OLD-01",
        status=Application.Status.AUTO_APPROVED.value,
    )
    new_seed = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-NEW-01",
        status=Application.Status.AUTO_APPROVED.value,
    )
    session.get(Application, old_seed["application_id"]).modified = _utc_naive(2026, 1, 10, 12, 0, 0)
    session.get(Application, new_seed["application_id"]).modified = _utc_naive(2026, 8, 10, 12, 0, 0)
    session.commit()

    rv = client.post(
        "/applications:query",
        json={"updatedSince": "2026-06-01T00:00:00Z"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items", "nextCursor")
    returned = [item["applicationNumber"] for item in data["items"]]
    assert "APP-466-NEW-01" in returned
    assert "APP-466-OLD-01" not in returned


def test_app_query_updated_since_handles_non_utc_offset(client, session, auth_header_export, integration_account_id):
    """Timezone-offset updatedSince timestamps normalize accurately to naive UTC."""
    submitter = _seed_submitter(session, username="app-tz-submitter")
    reg = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466350001",
    )
    earlier = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-TZ-01",
        status=Application.Status.AUTO_APPROVED.value,
    )
    later = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-TZ-02",
        status=Application.Status.AUTO_APPROVED.value,
    )
    session.get(Application, earlier["application_id"]).modified = _utc_naive(2026, 8, 10, 12, 0, 0)
    session.get(Application, later["application_id"]).modified = _utc_naive(2026, 8, 10, 12, 0, 5)
    session.commit()

    # 2026-08-10T05:00:01-07:00 == 2026-08-10T12:00:01Z (between TZ-01 and TZ-02)
    rv = client.post(
        "/applications:query",
        json={"updatedSince": "2026-08-10T05:00:01-07:00"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.OK)
    by_num = {item["applicationNumber"]: item for item in rv.json["items"]}
    assert "APP-466-TZ-01" not in by_num
    assert "APP-466-TZ-02" in by_num
    assert by_num["APP-466-TZ-02"]["updatedDate"] == "2026-08-10T12:00:05Z"

    # Cross-offset cursor parity: page 1 with -07:00 resumes cleanly with equivalent Z updatedSince.
    rv1 = client.post(
        "/applications:query",
        json={"updatedSince": "2026-08-10T05:00:00-07:00", "limit": 1},
        headers=auth_header_export,
    )
    assert_status(rv1, HTTPStatus.OK)
    assert rv1.json["nextCursor"] is not None
    rv2 = client.post(
        "/applications:query",
        json={"updatedSince": "2026-08-10T12:00:00Z", "limit": 1, "cursor": rv1.json["nextCursor"]},
        headers=auth_header_export,
    )
    assert_status(rv2, HTTPStatus.OK)
    assert rv2.json["items"][0]["applicationNumber"] == "APP-466-TZ-02"

    # Naive DB timestamp during Pacific DST fall-back (01:30 on 2026-11-01) formats unambiguously as UTC.
    assert (
        ApplicationService._to_iso_z(datetime(2026, 11, 1, 1, 30, 0))  # pylint: disable=protected-access
        == "2026-11-01T01:30:00Z"
    )


def test_app_query_null_modified_pagination_and_null_both_skipped(
    client, session, auth_header_export, integration_account_id
):
    """Rows with NULL modified paginate cleanly via COALESCE(modified, created); NULL-both rows are skipped."""
    submitter = _seed_submitter(session, username="app-nullmod-submitter")
    reg = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466360001",
    )
    null_mod = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-NULLM1",
        status=Application.Status.AUTO_APPROVED.value,
    )
    later = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-NULLM2",
        status=Application.Status.AUTO_APPROVED.value,
    )
    null_both = seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number="APP-466-NULLB1",
        status=Application.Status.AUTO_APPROVED.value,
    )
    session.flush()

    session.execute(
        text("UPDATE application SET modified = NULL, created = :ts WHERE id = :id"),
        {"ts": _utc_naive(2026, 9, 10, 8, 0, 0), "id": null_mod["application_id"]},
    )
    session.execute(
        text("UPDATE application SET modified = :ts WHERE id = :id"),
        {"ts": _utc_naive(2026, 9, 10, 9, 0, 0), "id": later["application_id"]},
    )
    session.execute(
        text("UPDATE application SET modified = NULL, created = NULL WHERE id = :id"),
        {"id": null_both["application_id"]},
    )
    session.commit()

    collected: list[dict] = []
    cursor = None
    for _ in range(15):
        body: dict = {"limit": 1, "updatedSince": "2026-09-10T00:00:00Z"}
        if cursor:
            body["cursor"] = cursor
        rv = client.post("/applications:query", json=body, headers=auth_header_export)
        assert_status(rv, HTTPStatus.OK)
        page = assert_json_keys(rv, "items", "nextCursor")
        collected.extend(page["items"])
        cursor = page["nextCursor"]
        if cursor is None:
            break

    assert cursor is None
    by_num = {item["applicationNumber"]: item for item in collected}
    ordered = [
        i["applicationNumber"] for i in collected if i["applicationNumber"] in ("APP-466-NULLM1", "APP-466-NULLM2")
    ]
    assert ordered == ["APP-466-NULLM1", "APP-466-NULLM2"]
    assert by_num["APP-466-NULLM1"]["updatedDate"] == "2026-09-10T08:00:00Z"
    assert "APP-466-NULLB1" not in by_num


def test_app_query_keyset_indexes_exist_in_postgres(session):
    """Both partial composite keyset indexes exist and are valid in PostgreSQL."""
    rows = session.execute(text("""
            SELECT c.relname, i.indisvalid, pg_get_indexdef(i.indexrelid)
            FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            WHERE c.relname IN (
                'ix_application_query_linked_modified_id',
                'ix_application_query_submitted_modified_id'
            )
            ORDER BY c.relname
            """)).fetchall()

    by_name = {name: (is_valid, idx_def) for name, is_valid, idx_def in rows}
    assert set(by_name.keys()) == {
        "ix_application_query_linked_modified_id",
        "ix_application_query_submitted_modified_id",
    }
    for name, (is_valid, idx_def) in by_name.items():
        assert is_valid is True, f"Index {name} is not valid"
        assert "COALESCE(modified, created)" in idx_def
        assert "DRAFT" in idx_def
    assert "registration_id IS NOT NULL" in by_name["ix_application_query_linked_modified_id"][1]

    # Verify real query shape (func.coalesce + joinedload) pushes ROW(...) > (...) into the partial keyset index.
    sort_ts = func.coalesce(Application.modified, Application.created)
    with session.begin_nested():
        session.execute(text("SET LOCAL enable_seqscan = off"))
        cursor_query = ApplicationService._apply_query_cursor(  # pylint: disable=protected-access
            Application.query.options(joinedload(Application.registration)).filter(
                Application.status != Application.Status.DRAFT.value,
                sort_ts.isnot(None),
                Application.registration_id.isnot(None),
                sort_ts >= datetime(2026, 1, 1),
            ),
            sort_ts,
            {"modified": "2026-06-01T00:00:00Z", "applicationId": 42},
        ).order_by(sort_ts.asc(), Application.id.asc())
        compiled = cursor_query.limit(51).statement.compile(
            dialect=session.bind.dialect,
            compile_kwargs={"literal_binds": True},
        )
        plan_lines = [r[0] for r in session.execute(text(f"EXPLAIN (COSTS OFF) {compiled}")).fetchall()]
    plan_text = "\n".join(plan_lines)
    assert "ix_application_query_linked_modified_id" in plan_text
    assert "ROW(COALESCE(modified, created), id) >" in plan_text


def test_app_query_keyset_pagination_tiebreaker_and_exhaustion(
    client, session, auth_header_export, integration_account_id
):
    """Keyset pagination orders by (COALESCE(modified, created) ASC, id ASC) and exhausts cleanly."""
    submitter = _seed_submitter(session, username="app-page-submitter")
    reg = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number="H466400001",
    )
    tie_ts = _utc_naive(2026, 9, 1, 8, 0, 0)
    later_ts = _utc_naive(2026, 9, 1, 9, 0, 0)

    expected_order = ["APP-466-PAGE-1", "APP-466-PAGE-2", "APP-466-PAGE-3"]
    for idx, app_num in enumerate(expected_order):
        seeded = seed_listable_application(
            session,
            account_id=integration_account_id,
            submitter_user_id=submitter.id,
            registration_id=reg["registration_id"],
            application_number=app_num,
            status=Application.Status.AUTO_APPROVED.value,
        )
        session.get(Application, seeded["application_id"]).modified = tie_ts if idx < 2 else later_ts
    session.commit()

    collected: list[str] = []
    cursor = None
    for _ in range(10):
        body: dict = {"limit": 1, "updatedSince": "2026-09-01T00:00:00Z"}
        if cursor:
            body["cursor"] = cursor
        rv = client.post("/applications:query", json=body, headers=auth_header_export)
        assert_status(rv, HTTPStatus.OK)
        page = assert_json_keys(rv, "items", "nextCursor")
        collected.extend(item["applicationNumber"] for item in page["items"])
        cursor = page["nextCursor"]
        if cursor is None:
            break

    assert cursor is None
    filtered = [num for num in collected if num in expected_order]
    assert filtered == expected_order


def test_app_query_tampered_cursor_rejected(client, auth_header_export):
    """Tampered cursor signature is rejected with 400 Bad Request."""
    rv = client.post(
        "/applications:query",
        json={"cursor": "eyJ2IjoxfQ.badSignature"},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)


def test_app_query_cursor_scope_mismatch_rejected(client, app, auth_header_export):
    """Cursor generated for hasRegistration=True cannot be reused with hasRegistration=False."""
    with app.app_context():
        scope_hash = hashlib.sha256(b"app_query:reg=True|ts=").hexdigest()[:16]
        cursor = RegistrationService.generate_cursor(
            position={"modified": "2026-01-01T00:00:00Z", "applicationId": 1},
            scope_hash=scope_hash,
        )

    rv = client.post(
        "/applications:query",
        json={"hasRegistration": False, "cursor": cursor},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)
    assert "scope does not match" in rv.json.get("message", "")


def test_app_query_expired_cursor_rejected(client, app, auth_header_export):
    """Expired application query cursor is rejected with 400 Bad Request."""
    with app.app_context():
        scope_hash = hashlib.sha256(b"app_query:reg=True|ts=").hexdigest()[:16]
        payload = {
            "version": 1,
            "position": {"modified": "2026-01-01T00:00:00Z", "applicationId": 1},
            "scopeHash": scope_hash,
            "expiresAt": "2020-01-01T00:00:00Z",
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        expired_cursor = f"{b64}.{RegistrationService._sign_cursor_payload(b64)}"  # pylint: disable=protected-access

    rv = client.post(
        "/applications:query",
        json={"cursor": expired_cursor},
        headers=auth_header_export,
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)
    assert "expired" in rv.json.get("message", "").lower()


# ---------------------------------------------------------------------------
# 5. Route & HTTP Method Interchangeability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("case_idx", "route", "method"), ROUTE_METHOD_CASES)
def test_app_query_routes_and_methods_interchangeable(
    client, session, auth_header_export, integration_account_id, case_idx, route, method
):
    """Verify all 6 colon, slash, and /v1/ routes support both POST and QUERY identically."""
    submitter = _seed_submitter(session, username=f"app-route-{case_idx}")
    reg = seed_serializable_host_registration(
        session,
        account_id=integration_account_id,
        registration_number=f"H466{case_idx:06d}",
    )
    seed_listable_application(
        session,
        account_id=integration_account_id,
        submitter_user_id=submitter.id,
        registration_id=reg["registration_id"],
        application_number=f"APP466RT{case_idx:06d}",
        status=Application.Status.AUTO_APPROVED.value,
    )
    session.commit()

    rv = client.open(route, method=method, json={"limit": 5}, headers=auth_header_export)
    assert_status(rv, HTTPStatus.OK)
    data = assert_json_keys(rv, "items", "nextCursor")
    assert len(data["items"]) >= 1
