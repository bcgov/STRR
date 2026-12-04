"""Renewal to-dos in /todos, before and inside the renewal window."""

from datetime import timedelta

import pytest

from strr_api.models import Application
from strr_api.utils.renewal_window import RenewalWindow


@pytest.mark.parametrize("status", [Application.Status.DRAFT, Application.Status.PAYMENT_DUE])
def test_todos_before_window_have_no_renewal(client, renewal_headers, make_registration, make_renewal, status):
    registration = make_registration(200)
    make_renewal(registration, status)

    rv = client.get(f"/registrations/{registration.id}/todos", headers=renewal_headers)

    assert rv.json["todos"] == []
    assert rv.json["renewalWindow"] == {
        "startDate": RenewalWindow.for_registration(registration).start_date.isoformat(),
        "hasStarted": False,
    }


def test_todos_window_is_open(client, renewal_headers, make_registration):
    registration = make_registration(20)

    rv = client.get(f"/registrations/{registration.id}/todos", headers=renewal_headers)

    assert rv.json["todos"] == [{"task": {"type": "REGISTRATION_RENEWAL"}}]
    assert rv.json["renewalWindow"]["hasStarted"] is True


@pytest.mark.parametrize(
    "status, seconds_after_window_start, renew_offered",
    [
        (Application.Status.PAID, 0, False),  # submitted as the window opened
        (Application.Status.FULL_REVIEW_APPROVED, 86400, False),  # submitted in this window
        (Application.Status.PAID, -1, True),  # submitted before this window, eg for the previous one
        (Application.Status.DECLINED, 86400, True),  # declined: the host can renew again
        (Application.Status.PROVISIONALLY_DECLINED, 86400, True),
    ],
)
def test_todos_renew_hidden_only_after_a_submission_in_this_window(
    client, renewal_headers, make_registration, make_renewal, status, seconds_after_window_start, renew_offered
):
    registration = make_registration(20)
    renewal = make_renewal(registration, status)
    window_start = RenewalWindow.for_registration(registration).start_utc
    renewal.application_date = window_start + timedelta(seconds=seconds_after_window_start)
    renewal.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=renewal_headers)

    assert rv.json["todos"] == ([{"task": {"type": "REGISTRATION_RENEWAL"}}] if renew_offered else [])
