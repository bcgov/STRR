"""Tests for the REGBACKLOG-524 migration that resets the 40-day reminder key of two platforms."""

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from strr_api.enums.enum import ChannelType, InteractionStatus
from strr_api.models import CustomerInteraction
from tests.unit.resources.conftest import make_registration  # noqa: F401  pylint: disable=unused-import

MIGRATION = (
    Path(__file__).parents[3] / "migrations" / "versions" / "20261216_1500_reset_platform_renewal_reminder_keys.py"
)


@pytest.fixture(scope="module")
def migration():
    """Load the migration module from its file."""
    spec = importlib.util.spec_from_file_location("reset_platform_renewal_reminder_keys", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def reminder(session, migration, make_registration):  # noqa: F811  pylint: disable=redefined-outer-name
    """Return a function that saves a delivered 40-day reminder with the given key, and its listing."""

    def _make(key=migration.OLD_KEY):
        registration = make_registration(70, "PLATFORM")
        interaction = CustomerInteraction(
            channel=ChannelType.EMAIL,
            status=InteractionStatus.DELIVERED,
            idempotency_key=key,
            registration_id=registration.id,
        )
        interaction.save()
        return interaction, (interaction.id, registration.id, registration.registration_number)

    return _make


def state(session, interaction):
    """Return the interaction's (key, version) and its history's (version, key) rows."""
    session.refresh(interaction)
    history = session.execute(
        text("SELECT version, idempotency_key FROM interactions_history WHERE id = :id ORDER BY version"),
        {"id": interaction.id},
    ).all()
    return (interaction.idempotency_key, interaction.version), history


def test_upgrade_then_downgrade(session, migration, reminder, monkeypatch, capsys):
    """In Production, only listed reminders with the old key are renamed, and the downgrade puts the key back."""
    renamed, renamed_listing = reminder()
    other_key, other_key_listing = reminder("2027:RENEWAL_REMINDER:14")
    wrong_number, wrong_number_listing = reminder()
    monkeypatch.setattr(
        migration,
        "REMINDERS",
        (renamed_listing, other_key_listing, (wrong_number.id, wrong_number_listing[1], "PL000000000")),
    )
    monkeypatch.setattr(migration, "running_in_production", lambda: True)
    monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)
    (_, version), history = state(session, renamed)

    migration.upgrade()

    assert state(session, renamed) == ((migration.NEW_KEY, version + 1), [*history, (version, migration.OLD_KEY)])
    assert state(session, other_key)[0][0] == "2027:RENEWAL_REMINDER:14"
    assert state(session, wrong_number)[0][0] == migration.OLD_KEY

    migration.downgrade()

    assert state(session, renamed)[0] == (migration.OLD_KEY, version + 2)
    out = capsys.readouterr().out
    assert f"upgrade: changed the key of 1 of 3 reminders to {migration.NEW_KEY}" in out
    assert (
        f"kept 2 reminders for follow-up: {other_key.id}/{other_key_listing[2]}, {wrong_number.id}/PL000000000" in out
    )
    assert f"downgrade: changed the key of 1 of 3 reminders to {migration.OLD_KEY}" in out


def test_skipped_outside_production(session, migration, reminder, monkeypatch, capsys):
    """Outside Production, the upgrade and downgrade change nothing, and say so."""
    interaction, listing = reminder()
    monkeypatch.setattr(migration, "REMINDERS", (listing,))
    before = state(session, interaction)

    migration.upgrade()
    migration.downgrade()

    assert state(session, interaction) == before
    assert capsys.readouterr().out.count("not Production, so no reminder keys changed") == 2
