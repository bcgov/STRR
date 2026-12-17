"""Add the date of the registration-level examiner decision (REGBACKLOG-502).

The Review Renew queue counted any registration-level decider as a review of every later renewal, so a decision made
before a renewal was submitted (last year's review, or the approval of the original application) hid that renewal from
examiners. registrations.decision_date records when decider_id was last set, so the queue can tell whether the decision
came after the renewal.

The upgrade adds decision_date to registrations and registrations_history, then backfills it on every registration
with a decider, as the later of:
- when decider_id last changed to its current value: the changed time of the version it replaced, from
  registrations_history
- the latest examiner decision event on the registration by the same user, which also catches a later decision by the
  same examiner, where decider_id didn't change

Registrations_history rows are left empty, and the backfill doesn't add versions. A registration whose decision date
can't be found keeps it empty, and the queue treats it as not reviewed. The upgrade prints how many it set and how many
it couldn't.

The downgrade drops the columns.

Revision ID: fd53c0a1506c
Revises: f83e152d66ce
Create Date: 2026-12-15 10:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "fd53c0a1506c"
down_revision = "f83e152d66ce"
branch_labels = None
depends_on = None

TICKET = "REGBACKLOG-502"

# Events logged where decider_id is set: approval of an application, and changes to the registration's status
DECISION_EVENTS = (
    "REGISTRATION_CREATED",
    "REGISTRATION_RENEWED",
    "REGISTRATION_APPROVED",
    "REGISTRATION_REINSTATED",
    "REGISTRATION_EXPIRED",
    "NON_COMPLIANCE_SUSPENDED",
    "REGISTRATION_CANCELLED",
)

# registrations_history.changed is stored in UTC without a time zone
BACKFILL_SQL = """
WITH versions AS (
    SELECT id, version, decider_id, changed FROM registrations_history
    UNION ALL
    SELECT id, version, decider_id, NULL FROM registrations
),
transitions AS (
    SELECT
        id,
        decider_id,
        LAG(decider_id) OVER w AS previous_decider_id,
        LAG(changed) OVER w AS set_at
    FROM versions
    WINDOW w AS (PARTITION BY id ORDER BY version)
),
from_history AS (
    SELECT t.id, MAX(t.set_at) AT TIME ZONE 'UTC' AS decided_at
    FROM transitions t
    JOIN registrations r ON r.id = t.id
    WHERE t.decider_id = r.decider_id
      AND t.previous_decider_id IS DISTINCT FROM t.decider_id
      AND t.set_at IS NOT NULL
    GROUP BY t.id
),
from_events AS (
    SELECT e.registration_id AS id, MAX(e.created_date) AS decided_at
    FROM events e
    JOIN registrations r ON r.id = e.registration_id AND e.user_id = r.decider_id
    WHERE e.event_name::text IN :decision_events
    GROUP BY e.registration_id
),
decisions AS (
    SELECT r.id, GREATEST(h.decided_at, e.decided_at) AS decided_at
    FROM registrations r
    LEFT JOIN from_history h ON h.id = r.id
    LEFT JOIN from_events e ON e.id = r.id
    WHERE r.decider_id IS NOT NULL
)
UPDATE registrations r
SET decision_date = d.decided_at
FROM decisions d
WHERE r.id = d.id AND d.decided_at IS NOT NULL
"""


def backfill_decision_dates(conn) -> tuple[int, int]:
    """Set decision_date on every registration with a decider; return how many were set, and how many weren't."""
    backfill = sa.text(BACKFILL_SQL).bindparams(sa.bindparam("decision_events", expanding=True))
    updated = conn.execute(backfill, {"decision_events": list(DECISION_EVENTS)}).rowcount
    undated = conn.execute(
        sa.text("SELECT COUNT(*) FROM registrations WHERE decider_id IS NOT NULL AND decision_date IS NULL")
    ).scalar()
    return updated, undated


def upgrade():
    """Add decision_date to registrations and registrations_history, and backfill it from the history and events."""
    with op.batch_alter_table("registrations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("decision_date", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("registrations_history", schema=None) as batch_op:
        batch_op.add_column(sa.Column("decision_date", sa.DateTime(timezone=True), nullable=True))

    updated, undated = backfill_decision_dates(op.get_bind())
    print(
        f"{TICKET}: set decision_date on {updated} registrations with a decider; "
        f"{undated} with a decider have no decision date found",
        flush=True,
    )


def downgrade():
    """Drop decision_date from registrations_history and registrations."""
    with op.batch_alter_table("registrations_history", schema=None) as batch_op:
        batch_op.drop_column("decision_date")

    with op.batch_alter_table("registrations", schema=None) as batch_op:
        batch_op.drop_column("decision_date")

    print(f"{TICKET}: dropped decision_date", flush=True)
