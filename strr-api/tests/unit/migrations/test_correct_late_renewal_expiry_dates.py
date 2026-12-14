"""Tests for the REGBACKLOG-512 migration that corrects the expiry dates of late renewals."""

import importlib.util
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

from strr_api.enums.enum import RegistrationStatus
from tests.unit.resources.conftest import make_registration  # noqa: F401  pylint: disable=unused-import

MIGRATION = Path(__file__).parents[3] / "migrations" / "versions" / "20261214_1830_correct_late_renewal_expiry_dates.py"

OLD_RULE = date(2027, 1, 21)
CURRENT_RULE = date(2027, 3, 9)


@pytest.fixture(scope="module")
def migration():
    """Load the migration module from its file."""
    spec = importlib.util.spec_from_file_location("correct_late_renewal_expiry_dates", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def late_renewal(session, make_registration):  # noqa: F811  pylint: disable=redefined-outer-name
    """Return a function that saves a registration expiring on the given day, and its listed move."""

    def _make(expiry_day=OLD_RULE, status=RegistrationStatus.ACTIVE):
        registration = make_registration(30)
        registration.expiry_date = datetime.combine(expiry_day, datetime.min.time()).replace(
            hour=23, minute=59, second=59
        )
        registration.status = status
        registration.save()
        move = (registration.id, registration.registration_number, OLD_RULE.isoformat(), CURRENT_RULE.isoformat())
        return registration, move

    return _make


def history_rows(session, registration_id):
    """Return (version, expiry_date) of each history row of the registration."""
    statement = text("SELECT version, expiry_date FROM registrations_history WHERE id = :id ORDER BY version")
    return session.execute(statement, {"id": registration_id}).all()


def test_moves_expiry_and_records_history(session, migration, late_renewal):
    """A listed registration still on its old-rule expiry is moved, and its old row is kept in its history."""
    registration, move = late_renewal()
    version = registration.version
    history_before = history_rows(session, registration.id)

    moved, kept = migration.move_expiry_dates(session.connection(), [move])

    session.refresh(registration)
    assert (moved, kept) == (1, [])
    assert registration.expiry_date == datetime(2027, 3, 9, 23, 59, 59)
    assert registration.version == version + 1
    assert registration.modified_by_id is None
    assert history_rows(session, registration.id) == [*history_before, (version, datetime(2027, 1, 21, 23, 59, 59))]


@pytest.mark.parametrize(
    "expiry_day, status, reason",
    [
        (date(2028, 1, 21), RegistrationStatus.ACTIVE, "ACTIVE, expires 2028-01-21 23:59:59"),
        (OLD_RULE, RegistrationStatus.CANCELLED, "CANCELLED, expires 2027-01-21 23:59:59"),
    ],
)
def test_keeps_changed_and_cancelled_registrations(session, migration, late_renewal, expiry_day, status, reason):
    """A listed registration whose expiry changed since the list was made, or that is cancelled, is kept."""
    registration, move = late_renewal(expiry_day, status)
    version = registration.version

    moved, kept = migration.move_expiry_dates(session.connection(), [move, (-1, "H000000000", *move[2:])])

    session.refresh(registration)
    assert moved == 0
    assert kept == [f"{registration.id}/{registration.registration_number} ({reason})", "-1 (not found)"]
    assert (registration.expiry_date.date(), registration.version) == (expiry_day, version)


def test_downgrade_only_moves_back_what_upgrade_changed(session, migration, late_renewal, monkeypatch, capsys):
    """Upgrade then downgrade, in Production, puts back only the expiry dates the upgrade changed."""
    changed, changed_move = late_renewal()
    already_correct, already_correct_move = late_renewal(CURRENT_RULE)
    version = already_correct.version
    monkeypatch.setattr(migration, "LATE_RENEWALS", (changed_move, already_correct_move))
    monkeypatch.setattr(migration, "running_in_production", lambda: True)
    monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)

    migration.upgrade()
    migration.downgrade()

    session.refresh(changed)
    session.refresh(already_correct)
    assert changed.expiry_date == datetime(2027, 1, 21, 23, 59, 59)
    assert [expiry.date() for _, expiry in history_rows(session, changed.id)][-2:] == [OLD_RULE, CURRENT_RULE]
    assert (already_correct.expiry_date.date(), already_correct.version) == (CURRENT_RULE, version)
    assert "downgrade: changed the expiry date of 1 of 2 listed registrations" in capsys.readouterr().out


def test_skipped_outside_production(session, migration, late_renewal, monkeypatch, capsys):
    """Outside Production the migration changes nothing and says so."""
    registration, move = late_renewal()
    monkeypatch.setattr(migration, "LATE_RENEWALS", (move,))

    migration.upgrade()

    session.refresh(registration)
    assert registration.expiry_date.date() == OLD_RULE
    assert "not Production, so no expiry dates changed" in capsys.readouterr().out
