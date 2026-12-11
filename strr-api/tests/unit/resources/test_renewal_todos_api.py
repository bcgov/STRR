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
        (Application.Status.PAID, 0, False),  # in progress, submitted as the window opened
        (Application.Status.PAID, -1, False),  # in progress, submitted before this window: a new one would get 409
        (Application.Status.ADDITIONAL_INFO_REQUESTED, -30 * 86400, False),
        (Application.Status.NOC_PENDING, -1, False),
        (Application.Status.FULL_REVIEW_APPROVED, 86400, False),  # approved, submitted in this window
        (Application.Status.AUTO_APPROVED, 0, False),
        (Application.Status.PROVISIONAL_REVIEW, 0, False),  # approved provisionally, in this window
        (Application.Status.FULL_REVIEW_APPROVED, -1, True),  # approved, submitted before this window
        (Application.Status.PROVISIONALLY_APPROVED, -1, True),
        (Application.Status.PROVISIONAL_REVIEW, -1, True),  # approved provisionally, before this window
        (Application.Status.PROVISIONAL_REVIEW_NOC_PENDING, -1, True),
        (Application.Status.PROVISIONAL_REVIEW_NOC_EXPIRED, -1, True),
        (Application.Status.DECLINED, 86400, True),  # declined: the host can renew again
        (Application.Status.PROVISIONALLY_DECLINED, 86400, True),
    ],
)
def test_todos_renew_hidden_while_in_progress_or_approved_in_this_window(
    client, renewal_headers, make_registration, make_renewal, status, seconds_after_window_start, renew_offered
):
    registration = make_registration(20)
    renewal = make_renewal(registration, status)
    window_start = RenewalWindow.for_registration(registration).start_utc
    renewal.application_date = window_start + timedelta(seconds=seconds_after_window_start)
    renewal.save()

    rv = client.get(f"/registrations/{registration.id}/todos", headers=renewal_headers)

    assert rv.json["todos"] == ([{"task": {"type": "REGISTRATION_RENEWAL"}}] if renew_offered else [])
