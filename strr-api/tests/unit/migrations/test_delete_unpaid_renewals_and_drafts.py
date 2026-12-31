"""Tests for the REGBACKLOG-511 and REGBACKLOG-518 migration that deletes unpaid renewals and orphaned drafts."""

import importlib.util
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from strr_api.enums.enum import RegistrationStatus
from strr_api.models import Application, Events, db
from tests.integration.application_seed import host_renewal_application_json
from tests.unit.resources.conftest import (  # noqa: F401  pylint: disable=unused-import
    make_registration,
    make_renewal,
    renewal_headers,
)

API_ROOT = Path(__file__).parents[3]
MIGRATION = API_ROOT / "migrations" / "versions" / "20261222_1600_delete_unpaid_renewals_and_drafts.py"
HOST_REGISTRATION = API_ROOT / "tests" / "mocks" / "json" / "host_registration.json"

EXPORTED_AT = datetime.now(timezone.utc) + timedelta(hours=1)
AFTER_EXPORT = EXPORTED_AT + timedelta(minutes=1)
PAYMENT_DUE = Application.Status.PAYMENT_DUE
DRAFT = Application.Status.DRAFT


@pytest.fixture(scope="module")
def migration():
    """Load the migration module from its file."""
    spec = importlib.util.spec_from_file_location("delete_unpaid_renewals_and_drafts", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def renewal(session, make_registration, make_renewal):  # noqa: F811  pylint: disable=redefined-outer-name
    """Return a function that saves a renewal as listed: unpaid with a submitted event, or a draft."""

    def _make(status=PAYMENT_DUE, registration=None):
        if registration is None:
            registration = make_registration(-30)
            registration.status = RegistrationStatus.EXPIRED
            registration.save()
        application = make_renewal(registration, status)
        if status == PAYMENT_DUE:
            application.invoice_id = 100 + application.id
            application.payment_status_code = "CREATED"
            application.save()
            add_event(application)
        return application

    return _make


@pytest.fixture
def run(session, migration, monkeypatch, capsys):
    """Return a function that runs the upgrade as in Production on the given renewals, and returns what it printed."""

    def _run(unpaid, drafts):
        monkeypatch.setattr(migration, "running_in_production", lambda: True)
        monkeypatch.setattr(migration.op, "get_bind", session.connection, raising=False)
        monkeypatch.setattr(migration, "EXPORTED_AT", EXPORTED_AT.isoformat())
        monkeypatch.setattr(migration, "UNPAID_RENEWALS", unpaid)
        monkeypatch.setattr(migration, "ORPHANED_DRAFTS", drafts)
        migration.upgrade()
        session.expire_all()
        return capsys.readouterr().out

    return _run


def add_event(application, **values):
    """Save an event on the application."""
    Events(
        event_type=Events.EventType.APPLICATION,
        event_name=Events.EventName.APPLICATION_SUBMITTED,
        application_id=application.id,
        **values,
    ).save()


def listed(session, application):
    """Return the application as the export lists it."""
    statement = text(
        "SELECT id, application_number, md5(application_json::text), invoice_id FROM application WHERE id = :id"
    )
    row = tuple(session.execute(statement, {"id": application.id}).one())
    return row[:3] if application.status == DRAFT else row


def exists(session, application_id):
    """Return True if the application is still in the database."""
    return session.execute(text("SELECT 1 FROM application WHERE id = :id"), {"id": application_id}).scalar() == 1


def test_deletes_unpaid_renewal_and_draft_with_their_rows(session, run, renewal, make_renewal):  # noqa: F811
    """The listed renewals and their events go; a renewal that isn't listed stays, and is reported."""
    unpaid = renewal()
    draft = renewal(DRAFT, unpaid.registration)
    other = make_renewal(unpaid.registration, Application.Status.DECLINED)
    ids = [unpaid.id, draft.id]

    out = run([listed(session, unpaid)], [listed(session, draft)])

    assert not any(exists(session, renewal_id) for renewal_id in ids)
    assert (
        session.execute(text("SELECT count(*) FROM events WHERE application_id = ANY(:ids)"), {"ids": ids}).scalar()
        == 0
    )
    assert exists(session, other.id)
    assert "deleted 1 of 1 unpaid renewals and 1 of 1 drafts" in out
    assert "'events': 1" in out
    assert "kept 0 listed renewals for follow-up: none" in out
    assert f"1 other renewals left on their registrations: {other.id}/{other.application_number} (DECLINED, on H" in out


@pytest.mark.parametrize(
    "payment_status, banking_invoice, deleted",
    [
        ("CREATED", False, True),
        ("DELETED", False, True),
        ("SETTLEMENT_SCHED", True, True),
        ("SETTLEMENT_SCHED", False, False),
        ("COMPLETED", False, False),
        (None, False, False),
    ],
)
def test_deletes_only_unpaid_invoice_statuses(
    session, migration, run, renewal, payment_status, banking_invoice, deleted
):
    """A renewal whose invoice may be paid is kept; SETTLEMENT_SCHED is accepted for the one cancelled invoice."""
    unpaid, draft = renewal(), renewal(DRAFT)
    unpaid.payment_status_code = payment_status
    if banking_invoice:
        unpaid.invoice_id = migration.CANCELLED_BANKING_INVOICE
    unpaid.save()
    unpaid_id = unpaid.id

    run([listed(session, unpaid)], [listed(session, draft)])

    assert exists(session, unpaid_id) is not deleted


def pay(application):
    application.status = Application.Status.PAID
    application.save()


def renew_registration(application):
    application.registration.status = RegistrationStatus.ACTIVE
    application.registration.save()


def edit_details(application):
    application.application_json = {**application.application_json, "edited": True}
    application.save()


def save_again(application):
    application.application_date = AFTER_EXPORT
    application.save()


def add_later_event(application):
    add_event(application, created_date=AFTER_EXPORT)


def change_invoice(application):
    application.invoice_id = 1
    application.save()


def add_interaction_history(application):
    """Add only a history row, dated before the export: the export had none, so any is unexpected."""
    db.session.execute(
        text(
            "INSERT INTO interactions_history (id, interaction_uuid, channel, status, application_id, version) "
            "VALUES (1, 'history-only', 'EMAIL', 'SENT', :id, 1)"
        ),
        {"id": application.id},
    )
    db.session.commit()


@pytest.mark.parametrize(
    "status, change, reason",
    [
        (PAYMENT_DUE, pay, "(PAID, CREATED, registration EXPIRED)"),
        (PAYMENT_DUE, renew_registration, "(PAYMENT_DUE, CREATED, registration ACTIVE)"),
        (PAYMENT_DUE, edit_details, "changed since export"),
        (PAYMENT_DUE, save_again, "changed since export"),
        (PAYMENT_DUE, add_later_event, "changed since export"),
        (PAYMENT_DUE, change_invoice, "changed since export"),
        (PAYMENT_DUE, add_interaction_history, "changed since export"),
        (DRAFT, edit_details, "changed since export"),
        (DRAFT, change_invoice, "changed since export"),
        (DRAFT, pay, "(PAID, None, registration EXPIRED)"),
    ],
)
def test_keeps_renewals_changed_since_the_export(session, run, renewal, status, change, reason):
    """A listed renewal that no longer qualifies, or was changed after the export, is kept and reported."""
    changed, unpaid, draft = renewal(status), renewal(), renewal(DRAFT)
    lists = {PAYMENT_DUE: [listed(session, unpaid)], DRAFT: [listed(session, draft)]}
    lists[status].append(listed(session, changed))
    change(changed)

    out = run(lists[PAYMENT_DUE], lists[DRAFT])

    assert exists(session, changed.id)
    assert "kept 1 listed renewals for follow-up" in out
    assert f"{changed.id}/{changed.application_number}" in out and reason in out


def test_keeps_renewal_listed_with_another_number(session, run, renewal):
    """A listed id whose application number doesn't match is reported as not found, and nothing is deleted for it."""
    unpaid, draft = renewal(), renewal(DRAFT)
    renewal_id, _, *rest = listed(session, unpaid)

    out = run([(renewal_id, "00000000000000", *rest)], [listed(session, draft)])

    assert exists(session, renewal_id)
    assert f"kept 1 listed renewals for follow-up: {renewal_id} (not found)" in out


def wait_until_blocked(connection, pid):
    """Wait until the database session with this process id is waiting for a lock."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if connection.execute(text("SELECT cardinality(pg_blocking_pids(:pid))"), {"pid": pid}).scalar():
            return
        time.sleep(0.05)
    pytest.fail("the migration didn't wait for the lock")


def test_keeps_renewal_with_an_event_committed_while_waiting_for_the_lock(session, migration, renewal, monkeypatch):
    """An event another transaction commits while the migration waits for its lock is seen, so its renewal is kept."""
    engine = db.engine
    with Session(engine) as committed, engine.connect() as other, engine.connect() as migrating:
        with monkeypatch.context() as patch:
            patch.setattr(db, "session", committed)  # other connections only see committed rows
            application = renewal()
        renewal_id, registration = application.id, application.registration
        registration_id, user_id = registration.id, registration.user_id
        unpaid = [listed(committed, application)]
        committed.rollback()
        try:
            other.execute(
                text(
                    "INSERT INTO events (event_type, event_name, application_id, created_date) "
                    "SELECT event_type, event_name, application_id, :at FROM events WHERE application_id = :id"
                ),
                {"at": AFTER_EXPORT, "id": renewal_id},
            )
            pid = migrating.execute(text("SELECT pg_backend_pid()")).scalar()
            with ThreadPoolExecutor(1) as pool:
                check = pool.submit(migration.check_listed, migrating, unpaid, [], EXPORTED_AT.isoformat())
                try:
                    wait_until_blocked(committed, pid)
                finally:
                    other.commit()
                to_delete, kept = check.result(timeout=10)
        finally:
            migrating.rollback()
            committed.rollback()
            for statement, row_id in (
                ("DELETE FROM events WHERE application_id = :id", renewal_id),
                ("DELETE FROM application WHERE id = :id", renewal_id),
                ("DELETE FROM registrations WHERE id = :id", registration_id),
                ("DELETE FROM users WHERE id = :id", user_id),
            ):
                committed.execute(text(statement), {"id": row_id})
            committed.commit()

    assert not to_delete
    assert len(kept) == 1 and "changed since export" in kept[0]


def test_outside_production_nothing_is_deleted(session, migration, renewal, monkeypatch, capsys):
    """Outside Production, the migration says it was skipped, even with its lists filled in."""
    unpaid = renewal()
    monkeypatch.setattr(migration, "UNPAID_RENEWALS", [listed(session, unpaid)])

    migration.upgrade()

    assert exists(session, unpaid.id)
    assert "not Production, so nothing deleted" in capsys.readouterr().out


def test_fails_in_production_with_an_empty_list(session, run, renewal):
    """In Production, an empty list stops the migration rather than letting it count as run."""
    unpaid = renewal()

    with pytest.raises(RuntimeError, match="a list is empty"):
        run([listed(session, unpaid)], [])

    assert exists(session, unpaid.id)


def test_host_can_start_a_new_renewal_afterwards(session, client, run, renewal, renewal_headers):  # noqa: F811
    """The unpaid renewal blocks a new one with 409; after the migration, the to-do offers Renew and it's accepted."""
    unpaid = renewal()
    draft = renewal(DRAFT, unpaid.registration)
    registration_id = unpaid.registration_id
    base_json = json.loads(HOST_REGISTRATION.read_text(encoding="utf-8"))
    payload = host_renewal_application_json(registration_id, base_json=base_json)
    headers = {**renewal_headers, "isDraft": True}

    refused = client.post("/applications", json=payload, headers=headers)
    run([listed(session, unpaid)], [listed(session, draft)])
    todos = client.get(f"/registrations/{registration_id}/todos", headers=renewal_headers)
    accepted = client.post("/applications", json=payload, headers=headers)

    assert (refused.status_code, refused.json["errorCode"]) == (HTTPStatus.CONFLICT, "RENEWAL_ALREADY_IN_PROGRESS")
    assert [todo["task"]["type"] for todo in todos.json["todos"]] == ["REGISTRATION_RENEWAL"]
    assert accepted.status_code == HTTPStatus.OK
