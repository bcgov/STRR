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
    """Return a function that saves a registration expiring on the given day, and its listed correction."""

    def _make(expiry_day=OLD_RULE, status=RegistrationStatus.ACTIVE):
        registration = make_registration(30)
        set_expiry(registration, expiry_day)
        registration.status = status
        registration.save()
        correction = (registration.id, registration.registration_number, OLD_RULE.isoformat(), CURRENT_RULE.isoformat())
        return registration, correction

    return _make


@pytest.fixture
def in_production(session, migration, monkeypatch):
    """Run the migration's upgrade and downgrade as in Production, on the test session's connection."""
    monkeypatch.setattr(migration, "running_in_production", lambda: True)
    monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)


def set_expiry(registration, day):
    """Set the registration's expiry to the stored time on the given day."""
    registration.expiry_date = datetime.combine(day, datetime.min.time()).replace(hour=23, minute=59, second=59)


def history_rows(session, registration_id):
    """Return (version, expiry_date) of each history row of the registration."""
    statement = text("SELECT version, expiry_date FROM registrations_history WHERE id = :id ORDER BY version")
    return session.execute(statement, {"id": registration_id}).all()


def test_corrects_expiry_and_records_it(session, migration, late_renewal):
    """A listed registration still on its old-rule expiry is corrected, kept in its history and recorded."""
    registration, correction = late_renewal()
    version = registration.version
    history_before = history_rows(session, registration.id)

    changed, kept = migration.correct_expiry_dates(session.connection(), [correction])

    session.refresh(registration)
    assert (changed, kept) == (1, [])
    assert registration.expiry_date == datetime(2027, 3, 9, 23, 59, 59)
    assert registration.version == version + 1
    assert registration.modified_by_id is None
    assert history_rows(session, registration.id) == [*history_before, (version, datetime(2027, 1, 21, 23, 59, 59))]
    recorded = session.execute(
        text(f"SELECT old_expiry_date, new_expiry_date, version FROM {migration.CORRECTIONS_TABLE}")
    ).all()
    assert recorded == [(datetime(2027, 1, 21, 23, 59, 59), datetime(2027, 3, 9, 23, 59, 59), version + 1)]


@pytest.mark.parametrize(
    "expiry_day, status, reason",
    [
        (date(2028, 1, 21), RegistrationStatus.ACTIVE, "ACTIVE, expires 2028-01-21 23:59:59"),
        (OLD_RULE, RegistrationStatus.CANCELLED, "CANCELLED, expires 2027-01-21 23:59:59"),
    ],
)
def test_keeps_changed_and_cancelled_registrations(session, migration, late_renewal, expiry_day, status, reason):
    """A listed registration whose expiry changed since the list was made, or that is cancelled, is kept."""
    registration, correction = late_renewal(expiry_day, status)
    version = registration.version

    changed, kept = migration.correct_expiry_dates(
        session.connection(), [correction, (-1, "H000000000", *correction[2:])]
    )

    session.refresh(registration)
    assert changed == 0
    assert kept == [f"{registration.id}/{registration.registration_number} ({reason})", "-1 (not found)"]
    assert (registration.expiry_date.date(), registration.version) == (expiry_day, version)


def test_downgrade_only_puts_back_what_upgrade_changed(
    session, migration, late_renewal, in_production, monkeypatch, capsys
):  # pylint: disable=unused-argument
    """The downgrade puts back only the upgrade's own corrections that haven't changed since."""
    corrected, corrected_listing = late_renewal()
    by_hand, by_hand_listing = late_renewal()
    set_expiry(by_hand, CURRENT_RULE)  # the same correction, made by hand before the migration
    by_hand.save()
    edited, edited_listing = late_renewal()
    monkeypatch.setattr(migration, "LATE_RENEWALS", (corrected_listing, by_hand_listing, edited_listing))
    migration.downgrade()  # the test database is already migrated, so drop the table for upgrade to create it

    migration.upgrade()
    # changed after the upgrade corrected it; the app's versioning adds 1 to version, which the test session doesn't
    session.execute(
        text("UPDATE registrations SET status = 'SUSPENDED', version = version + 1 WHERE id = :id"), {"id": edited.id}
    )
    by_hand_version = by_hand.version
    migration.downgrade()

    for registration in (corrected, by_hand, edited):
        session.refresh(registration)
    assert corrected.expiry_date.date() == OLD_RULE
    assert (by_hand.expiry_date.date(), by_hand.version) == (CURRENT_RULE, by_hand_version)
    assert edited.expiry_date.date() == CURRENT_RULE
    out = capsys.readouterr().out
    assert "upgrade: changed the expiry date of 2 of 3 registrations" in out
    assert "downgrade: changed the expiry date of 1 of 2 registrations" in out
    assert f"kept 1 registrations for follow-up: {edited.id}/{edited.registration_number} (SUSPENDED" in out
    assert migration.CORRECTIONS_TABLE not in session.execute(text("SELECT tablename FROM pg_tables")).scalars().all()


def test_skipped_outside_production(session, migration, late_renewal, monkeypatch, capsys):
    """Outside Production, downgrade and upgrade only drop and create the table, and say so."""
    registration, correction = late_renewal()
    monkeypatch.setattr(migration, "LATE_RENEWALS", (correction,))
    monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)

    migration.downgrade()
    migration.upgrade()

    session.refresh(registration)
    assert registration.expiry_date.date() == OLD_RULE
    assert capsys.readouterr().out.count("not Production, so no expiry dates changed") == 2
    assert session.execute(text(f"SELECT count(*) FROM {migration.CORRECTIONS_TABLE}")).scalar() == 0


def test_downgrade_outside_production_keeps_recorded_corrections(session, migration, late_renewal, monkeypatch):
    """Outside Production, the downgrade refuses to drop a table that records corrections, and changes nothing."""
    registration, correction = late_renewal()
    migration.correct_expiry_dates(session.connection(), [correction])
    monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)

    with pytest.raises(RuntimeError, match="records 1 corrections, but this isn't recognised as Production"):
        migration.downgrade()

    session.refresh(registration)
    assert registration.expiry_date.date() == CURRENT_RULE
    assert session.execute(text(f"SELECT count(*) FROM {migration.CORRECTIONS_TABLE}")).scalar() == 1
