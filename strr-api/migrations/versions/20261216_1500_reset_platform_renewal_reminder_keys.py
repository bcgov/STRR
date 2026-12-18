"""Let two platforms get a 40-day renewal reminder for their corrected expiry date (REGBACKLOG-524).

The REGBACKLOG-512 migration moved the expiry dates of late renewals on 2026-12-15. Two platforms had already been sent
their 40-day renewal reminder for the old date, and their expiry moved by more than a month:

- PL322379234: reminded 2026-12-12 for 2027-01-21, now expires 2027-03-09
- PL728364950: reminded 2026-12-14 for 2027-01-23, now expires 2027-03-03

The renewal reminders job sends a reminder only if the registration has no interaction with that reminder's key, such
as 2027:RENEWAL_REMINDER:40, and the year in the key is the expiry year. Both expiry dates are still in 2027, so the
job would treat the 40-day reminder for the new date as sent and skip it. This migration renames the key of those two
reminders to 2027:RENEWAL_REMINDER:40:OLD-EXPIRY, so the job sends the reminder 40 days before the new date: on
2027-01-22 for PL728364950 and on 2027-01-28 for PL322379234. The interactions themselves, and their delivery
history, are kept.

The other 16 registrations REGBACKLOG-512 moved after their 40-day reminder, 15 hosts and PL137150240, are left alone:
their expiry moved by 1 to 4 days, and their new 40-day date (2026-12-14 to 2026-12-19) is before this migration can
reach Production.

The migration only runs in Production: in any other database it prints that it was skipped and changes nothing.
Production is recognised by the Cloud SQL instance that the migration job connects to, in
CLOUDSQL_INSTANCE_CONNECTION_NAME (IAM connector) or DATABASE_UNIX_SOCKET (older setup).

An interaction is only changed if its id, registration id, registration number and key all match the listed ones; any
listed interaction that doesn't is printed for follow-up. Each change is recorded the way the models' versioning
records it: the current row is copied to interactions_history with its version and the time of the change, and the
interaction's version goes up by one. The downgrade puts the old key back on interactions that still have the new one.

Revision ID: ae9d3a119503
Revises: f83e152d66ce
Create Date: 2026-12-16 15:00:00.000000

"""

import os

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "ae9d3a119503"
down_revision = "f83e152d66ce"
branch_labels = None
depends_on = None

TICKET = "REGBACKLOG-524"

PRODUCTION_INSTANCE = "bcrbk9-prod:northamerica-northeast1:strr-db-prod"

OLD_KEY = "2027:RENEWAL_REMINDER:40"
NEW_KEY = "2027:RENEWAL_REMINDER:40:OLD-EXPIRY"

# (interaction id, registration id, registration number) of each 40-day reminder sent for the old expiry date,
# listed from Production on 2026-12-16
REMINDERS = (
    (31676, 49, "PL322379234"),
    (31835, 147, "PL728364950"),
)

# Columns copied to interactions_history before a change, as the models' versioning does
HISTORY_COLUMNS = (
    "id, interaction_uuid, idempotency_key, channel, status, body_content, notify_reference, provider_reference, "
    "meta_data, created_at, user_id, customer_id, application_id, registration_id, version"
)

LISTED = """
SELECT i.id
FROM interactions i
JOIN registrations r ON r.id = i.registration_id
JOIN unnest(CAST(:ids AS integer[]), CAST(:registration_ids AS integer[]), CAST(:numbers AS text[]))
    AS listed(id, registration_id, registration_number)
    ON listed.id = i.id AND listed.registration_id = i.registration_id
    AND listed.registration_number = r.registration_number
WHERE i.idempotency_key = :from_key
FOR UPDATE OF i
"""

COPY_TO_HISTORY = f"""
INSERT INTO interactions_history ({HISTORY_COLUMNS}, changed)
SELECT {HISTORY_COLUMNS}, now()
FROM interactions
WHERE id = ANY(CAST(:ids AS integer[]))
"""

SET_KEY = """
UPDATE interactions
SET idempotency_key = :to_key, version = version + 1
WHERE id = ANY(CAST(:ids AS integer[]))
"""


def change_keys(connection, reminders, from_key: str, to_key: str) -> tuple[int, list[str]]:
    """Change the key of each listed interaction that still has from_key to to_key, recording it in its history.

    Returns the number changed, and a description of each listed interaction that was kept as it is.
    """
    params = {
        "ids": [reminder[0] for reminder in reminders],
        "registration_ids": [reminder[1] for reminder in reminders],
        "numbers": [reminder[2] for reminder in reminders],
        "from_key": from_key,
    }
    ids = connection.execute(sa.text(LISTED), params).scalars().all()
    if ids:
        connection.execute(sa.text(COPY_TO_HISTORY), {"ids": ids})
        connection.execute(sa.text(SET_KEY), {"ids": ids, "to_key": to_key})
    kept = [f"{reminder[0]}/{reminder[2]}" for reminder in reminders if reminder[0] not in ids]
    return len(ids), kept


def running_in_production() -> bool:
    """Return True if the migration job is connected to the Production Cloud SQL instance."""
    connector = os.getenv("CLOUDSQL_INSTANCE_CONNECTION_NAME", "").strip()
    socket_path = os.getenv("DATABASE_UNIX_SOCKET", "").rstrip("/")
    return connector == PRODUCTION_INSTANCE or socket_path.endswith(f"/cloudsql/{PRODUCTION_INSTANCE}")


def run(direction: str, from_key: str, to_key: str) -> None:
    """Change the listed reminders' keys in Production, and print the outcome.

    The migration job's logs only show stdout, not logging.
    """
    if not running_in_production():
        print(f"{TICKET} {direction}: not Production, so no reminder keys changed", flush=True)
        return
    changed, kept = change_keys(op.get_bind(), REMINDERS, from_key, to_key)
    print(f"{TICKET} {direction}: changed the key of {changed} of {len(REMINDERS)} reminders to {to_key}", flush=True)
    if kept:
        print(f"{TICKET} {direction}: kept {len(kept)} reminders for follow-up: {', '.join(kept)}", flush=True)


def upgrade():
    run("upgrade", OLD_KEY, NEW_KEY)


def downgrade():
    run("downgrade", NEW_KEY, OLD_KEY)
