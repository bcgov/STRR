"""Creating and submitting renewals outside the renewal window."""

import json
import os
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch

import pytest

from strr_api.enums.enum import ApplicationType, ErrorMessage
from strr_api.models import Application
from tests.integration.application_seed import host_renewal_application_json
from tests.shared_test_constants import MOCK_INVOICE_RESPONSE

MOCKS = os.path.join(os.path.dirname(os.path.realpath(__file__)), "../../mocks/json")
HOST_REGISTRATION = os.path.join(MOCKS, "host_registration.json")


@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_new_renewal_draft_is_refused_before_window(mock_invoice, client, renewal_headers, make_registration):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    registration = make_registration(200)
    payload = host_renewal_application_json(registration.id, base_json=base_json)

    rv = client.post("/applications", json=payload, headers={**renewal_headers, "isDraft": True})

    assert rv.status_code == HTTPStatus.BAD_REQUEST
    assert rv.json["errorCode"] == "RENEWAL_WINDOW_NOT_OPEN"
    mock_invoice.assert_not_called()
    assert Application.query.filter_by(registration_id=registration.id).count() == 0


@pytest.mark.parametrize("days_to_expiry", [200, -(3 * 365 + 60)])  # before the window opens; after it closes
@pytest.mark.parametrize("method", ["post", "put"])
def test_regular_draft_cannot_become_renewal_outside_window(
    client, renewal_headers, make_registration, days_to_expiry, method
):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    draft_headers = {**renewal_headers, "isDraft": True}
    rv = client.post("/applications", json=base_json, headers=draft_headers)
    assert rv.status_code == HTTPStatus.OK
    number = rv.json["header"]["applicationNumber"]
    registration = make_registration(days_to_expiry)
    payload = host_renewal_application_json(registration.id, base_json=base_json)

    rv = getattr(client, method)(f"/applications/{number}", json=payload, headers=draft_headers)

    assert rv.status_code == HTTPStatus.BAD_REQUEST
    assert rv.json["message"] == ErrorMessage.REGISTRATION_ID_MISMATCH.value
    application = Application.find_by_application_number(number)
    assert application.type == ApplicationType.REGISTRATION.value
    assert application.registration_id is None


@pytest.mark.parametrize(
    "expiry_shift_days, error_code",
    [
        (180, "RENEWAL_WINDOW_NOT_OPEN"),  # the window is now in the future
        (-(3 * 365 + 60), "RENEWAL_WINDOW_CLOSED"),  # the window has now closed
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_existing_draft_outside_window_can_be_saved_but_not_submitted(
    mock_invoice, client, renewal_headers, make_registration, expiry_shift_days, error_code
):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    registration = make_registration(20)  # window open: the draft can be created
    payload = host_renewal_application_json(registration.id, base_json=base_json)
    rv = client.post("/applications", json=payload, headers={**renewal_headers, "isDraft": True})
    assert rv.status_code == HTTPStatus.OK
    number = rv.json["header"]["applicationNumber"]

    registration.expiry_date = registration.expiry_date + timedelta(days=expiry_shift_days)
    registration.save()
    saved = client.put(f"/applications/{number}", json=payload, headers={**renewal_headers, "isDraft": True})
    assert saved.status_code == HTTPStatus.OK

    before = Application.find_by_application_number(number).application_date
    rv = client.put(f"/applications/{number}", json=payload, headers=renewal_headers)

    assert rv.status_code == HTTPStatus.BAD_REQUEST
    assert rv.json["errorCode"] == error_code
    mock_invoice.assert_not_called()
    application = Application.find_by_application_number(number)
    assert application.status == Application.Status.DRAFT
    assert application.application_date == before

    registration.expiry_date = registration.expiry_date - timedelta(days=expiry_shift_days)
    registration.save()
    rv = client.put(f"/applications/{number}", json=payload, headers=renewal_headers)
    assert rv.status_code == HTTPStatus.OK
    mock_invoice.assert_called_once()


@pytest.mark.parametrize(
    "registration_type, mock_file, days_to_expiry, is_open",
    [
        ("HOST", "host_registration.json", 50, False),
        ("PLATFORM", "platform_registration.json", 50, False),
        ("STRATA_HOTEL", "strata_hotel_registration.json", 70, False),
        ("HOST", "host_registration.json", 30, True),
        ("PLATFORM", "platform_registration.json", 30, True),
        ("STRATA_HOTEL", "strata_hotel_registration.json", 50, True),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_submit_without_draft_is_accepted_only_in_window(
    mock_invoice, client, renewal_headers, make_registration, registration_type, mock_file, days_to_expiry, is_open
):
    with open(os.path.join(MOCKS, mock_file)) as f:
        base_json = json.load(f)
    registration = make_registration(days_to_expiry, registration_type)
    payload = host_renewal_application_json(registration.id, base_json=base_json)

    rv = client.post("/applications", json=payload, headers=renewal_headers)

    assert rv.status_code == (HTTPStatus.OK if is_open else HTTPStatus.BAD_REQUEST)
    if not is_open:
        assert rv.json["errorCode"] == "RENEWAL_WINDOW_NOT_OPEN"
    assert mock_invoice.call_count == int(is_open)
    assert Application.query.filter_by(registration_id=registration.id).count() == int(is_open)


@pytest.mark.parametrize(
    "days_to_expiry, is_draft, accepted",
    [
        (-(3 * 365 + 10), False, False),  # window closed: submit refused
        (-(3 * 365 + 10), True, False),  # window closed: a new draft is refused too
        (-(3 * 365 - 10), False, True),  # window still open
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_renewal_is_refused_after_window_closes(
    mock_invoice, client, renewal_headers, make_registration, days_to_expiry, is_draft, accepted
):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    registration = make_registration(days_to_expiry)
    payload = host_renewal_application_json(registration.id, base_json=base_json)
    request_headers = {**renewal_headers, "isDraft": True} if is_draft else renewal_headers

    rv = client.post("/applications", json=payload, headers=request_headers)

    assert rv.status_code == (HTTPStatus.OK if accepted else HTTPStatus.BAD_REQUEST)
    if not accepted:
        assert rv.json["errorCode"] == "RENEWAL_WINDOW_CLOSED"
        assert Application.query.filter_by(registration_id=registration.id).count() == 0
    assert mock_invoice.call_count == int(accepted and not is_draft)


@pytest.mark.parametrize(
    "status, conflict",
    [
        (Application.Status.DRAFT, True),
        (Application.Status.PAID, True),
        (Application.Status.FULL_REVIEW, True),
        (Application.Status.NOC_PENDING, True),
        (Application.Status.PROVISIONAL_REVIEW, False),  # approved provisionally: the registration was extended
        (Application.Status.PROVISIONAL_REVIEW_NOC_PENDING, False),
        (Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED, False),
        (Application.Status.AUTO_APPROVED, False),
        (Application.Status.DECLINED, False),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_new_renewal_is_refused_only_while_one_is_in_progress(
    mock_invoice, client, renewal_headers, make_registration, make_renewal, status, conflict
):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    registration = make_registration(20)
    make_renewal(registration, status)  # eg the previous cycle's renewal
    payload = host_renewal_application_json(registration.id, base_json=base_json)

    rv = client.post("/applications", json=payload, headers={**renewal_headers, "isDraft": True})

    assert rv.status_code == (HTTPStatus.CONFLICT if conflict else HTTPStatus.OK)
    if conflict:
        assert rv.json["errorCode"] == "RENEWAL_ALREADY_IN_PROGRESS"
    assert Application.query.filter_by(registration_id=registration.id).count() == (1 if conflict else 2)


@pytest.mark.parametrize(
    "other_status, conflict",
    [
        (None, False),  # no other renewal: the draft isn't its own conflict
        (Application.Status.DRAFT, True),
        (Application.Status.PAYMENT_DUE, True),
        (Application.Status.PAID, True),
        (Application.Status.PROVISIONAL_REVIEW, False),
        (Application.Status.DECLINED, False),
    ],
)
@patch("strr_api.services.strr_pay.create_invoice", return_value=MOCK_INVOICE_RESPONSE)
def test_draft_is_submitted_only_while_no_other_renewal_is_in_progress(
    mock_invoice, client, renewal_headers, make_registration, make_renewal, other_status, conflict
):
    with open(HOST_REGISTRATION) as f:
        base_json = json.load(f)
    registration = make_registration(20)
    payload = host_renewal_application_json(registration.id, base_json=base_json)
    draft_headers = {**renewal_headers, "isDraft": True}
    rv = client.post("/applications", json=payload, headers=draft_headers)
    assert rv.status_code == HTTPStatus.OK
    number = rv.json["header"]["applicationNumber"]
    if other_status:
        make_renewal(registration, other_status)  # eg a renewal started before the check existed

    # Saving the draft is never refused; submitting it is, while another renewal is in progress
    assert client.put(f"/applications/{number}", json=payload, headers=draft_headers).status_code == HTTPStatus.OK
    rv = client.put(f"/applications/{number}", json=payload, headers=renewal_headers)

    assert rv.status_code == (HTTPStatus.CONFLICT if conflict else HTTPStatus.OK)
    if conflict:
        assert rv.json["errorCode"] == "RENEWAL_ALREADY_IN_PROGRESS"
        assert Application.find_by_application_number(number).status == Application.Status.DRAFT
    assert mock_invoice.call_count == int(not conflict)
