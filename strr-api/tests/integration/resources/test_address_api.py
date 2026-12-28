"""Integration tests for ``/address`` and ``/v1/address`` endpoints."""

from http import HTTPStatus
from unittest.mock import patch

import pytest

from tests.integration.helpers import assert_status, assert_unauthenticated_returns_401_for_protected_prefix


def test_address_routes_require_auth_without_bearer(client, app):
    assert_unauthenticated_returns_401_for_protected_prefix(client, app, "/address")


def test_v1_address_routes_require_auth_without_bearer(client, app):
    assert_unauthenticated_returns_401_for_protected_prefix(client, app, "/v1/address")


@patch("strr_api.resources.str_address_requirements.ApprovalService.getSTRDataForAddress", return_value={"ok": True})
def test_post_address_requirements_ok(mock_str, client, headers_public_user):
    body = {
        "address": {
            "unitNumber": "1",
            "streetNumber": "123",
            "streetName": "Main St",
            "city": "Victoria",
            "province": "BC",
            "postalCode": "V8V1A1",
        }
    }
    rv = client.post("/address/requirements", json=body, headers=headers_public_user(account_id=None))
    assert rv.status_code == HTTPStatus.OK


@patch("strr_api.resources.str_address_requirements.ApprovalService.getSTRDataForAddress", return_value={"ok": True})
def test_post_v1_address_requirements_ok(mock_str, client, headers_public_user):
    body = {
        "address": {
            "unitNumber": "",
            "streetNumber": "500",
            "streetName": "Permit Rd",
            "city": "Victoria",
            "province": "BC",
            "postalCode": "V8V2B2",
        }
    }
    rv = client.post("/v1/address/requirements", json=body, headers=headers_public_user(account_id=None))
    assert_status(rv, HTTPStatus.OK)


@pytest.mark.parametrize("path", ["/address/requirements", "/v1/address/requirements"])
@patch("strr_api.resources.str_address_requirements.ApprovalService.getSTRDataForAddress")
def test_address_requirements_returns_string_as_json(mock_str, client, headers_public_user, path):
    street = "<b>Main St</b>"
    mock_str.return_value = street
    body = {"address": {"streetNumber": "123", "streetName": street, "city": "Victoria", "province": "BC"}}

    rv = client.post(path, json=body, headers=headers_public_user(account_id=None))

    assert_status(rv, HTTPStatus.OK)
    assert rv.mimetype == "application/json"
    assert rv.get_json() == street
    mock_str.assert_called_once()


def test_post_v1_address_requirements_invalid_body_bad_request(client, headers_public_user):
    rv = client.post(
        "/v1/address/requirements",
        json={"address": {}},
        headers=headers_public_user(account_id=None),
    )
    assert_status(rv, HTTPStatus.BAD_REQUEST)
