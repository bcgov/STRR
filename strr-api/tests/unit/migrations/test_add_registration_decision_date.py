"""Tests for the REGBACKLOG-502 migration that backfills the date of the registration-level examiner decision."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from strr_api.models import Events, User
from tests.unit.resources.conftest import make_registration  # noqa: F401  pylint: disable=unused-import

MIGRATION = Path(__file__).parents[3] / "migrations" / "versions" / "20261215_1000_add_registration_decision_date.py"

# When the decider was set, as registrations_history records it (UTC, without a time zone)
DECIDER_SET_AT = datetime(2026, 3, 1, 12, 0, 0)


@pytest.fixture(scope="module")
def migration():
    """Load the migration module from its file."""
    spec = importlib.util.spec_from_file_location("add_registration_decision_date", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def decided_registration(session, make_registration):  # noqa: F811  pylint: disable=redefined-outer-name
    """Return a registration whose decider was set at DECIDER_SET_AT, with no decision date.

    Its first version, with no decider, is in registrations_history, replaced at DECIDER_SET_AT.
    """
    registration = make_registration(30)
    columns = ", ".join(
        session.execute(
            text(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'registrations' "
                "AND column_name IN (SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'registrations_history') AND is_generated = 'NEVER'"
            )
        ).scalars()
    )
    session.execute(
        text(
            f"INSERT INTO registrations_history ({columns}, changed) SELECT {columns}, :changed FROM registrations "
            "WHERE id = :id"
        ),
        {"changed": DECIDER_SET_AT, "id": registration.id},
    )
    session.execute(
        text(
            "UPDATE registrations SET version = version + 1, decider_id = user_id, decision_date = NULL WHERE id = :id"
        ),
        {"id": registration.id},
    )
    session.refresh(registration)
    return registration


def other_user():
    """Save and return a user who isn't the registration's decider."""
    user = User(username="otherExaminer", iss="test", sub="otherExaminer", idp_userid="otherExaminer")
    user.save()
    return user


# A later event on the registration, as (event name, whether it's by the decider, days after the decider was set),
# and whether the backfill takes its time rather than the history's
@pytest.mark.parametrize(
    "event_name, by_decider, days_after, uses_event",
    [
        (None, True, 0, False),
        # The same examiner decided again, so decider_id didn't change
        (Events.EventName.REGISTRATION_APPROVED, True, 30, True),
        (Events.EventName.REGISTRATION_CANCELLED, True, 30, True),
        # An earlier decision event is older than the history
        (Events.EventName.REGISTRATION_APPROVED, True, -30, False),
        # A decision by someone else, or an event that isn't a decision, doesn't count
        (Events.EventName.REGISTRATION_APPROVED, False, 30, False),
        (Events.EventName.NOC_SENT, True, 30, False),
    ],
)
def test_backfills_the_latest_decision(
    session, migration, decided_registration, event_name, by_decider, days_after, uses_event
):  # pylint: disable=redefined-outer-name
    """The decision date is the later of when decider_id was set and the decider's latest decision event."""
    event_time = DECIDER_SET_AT.replace(tzinfo=timezone.utc) + timedelta(days=days_after)
    if event_name:
        Events(
            event_type=Events.EventType.REGISTRATION,
            event_name=event_name,
            registration_id=decided_registration.id,
            user_id=decided_registration.decider_id if by_decider else other_user().id,
            created_date=event_time,
        ).save()

    updated, undated = migration.backfill_decision_dates(session.connection())

    session.refresh(decided_registration)
    assert (updated, undated) == (1, 0)
    assert decided_registration.decision_date == (
        event_time if uses_event else DECIDER_SET_AT.replace(tzinfo=timezone.utc)
    )


def test_leaves_registrations_without_a_decider(
    session, migration, make_registration
):  # noqa: F811  pylint: disable=redefined-outer-name
    """A registration with no decider keeps an empty decision date."""
    registration = make_registration(30)

    updated, undated = migration.backfill_decision_dates(session.connection())

    session.refresh(registration)
    assert (updated, undated) == (0, 0)
    assert registration.decision_date is None
