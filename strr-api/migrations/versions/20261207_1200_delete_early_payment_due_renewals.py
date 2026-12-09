"""Delete early unpaid renewals (REGBACKLOG-495).

Deletes 169 renewals that were submitted before their registration's renewal window opened and never paid
(status PAYMENT_DUE, invoice CREATED), and the rows that reference them. Their invoices are cancelled in the pay
system before this migration runs, and the renewals and every row referencing them are exported to CSV first.

The renewals were listed from Production, and the migration only runs there: in any other database it prints that
it was skipped and changes nothing. Production is recognised by the Cloud SQL instance that the migration job
connects to, in CLOUDSQL_INSTANCE_CONNECTION_NAME (IAM connector) or DATABASE_UNIX_SOCKET (older setup).

A renewal is only deleted if its id and application number both match a listed renewal, and it is still an unpaid
renewal (PAYMENT_DUE, invoice CREATED or DELETED), it was submitted before its registration's renewal window opened, and
it hasn't changed since the export. DELETED is the invoice's status once it's cancelled in the pay system: STRR records
it only if something reads the invoice again, for example the host opening the renewal, which refreshes its payment
details. That refresh doesn't change application_date or add an event, so it doesn't count as a change. A renewal has
changed if it was saved again (application_date) or a row referencing it was added (an event, examiner note,
interaction, LTSA record, notice of consideration or auto-approval record): edits such as an examiner's unit address
change or a document upload don't touch application_date, but each one adds an event. The window check doesn't depend on
when the migration runs, so a renewal whose window has opened since the export is still deleted. Any listed renewal that
doesn't qualify, for example because it was paid in the meantime, is kept, and its id and status are printed for
follow-up. Deleting interactions also deletes their recipients (ON DELETE CASCADE).

The listed renewals are locked (FOR UPDATE) when they're checked, so a payment can't be recorded between the check
and the delete: the pay listener waits for the migration to finish, and then finds the renewal deleted.

Revision ID: 3b5f3dc887bd
Revises: e72d041c55bd
Create Date: 2026-12-07 12:00:00.000000

"""

import os

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "3b5f3dc887bd"
down_revision = "e72d041c55bd"
branch_labels = None
depends_on = None

TICKET = "REGBACKLOG-495"

# When the renewals and their related rows were exported (export_495.sh)
EXPORTED_AT = "2026-12-07 18:56:49.926514+00"

PRODUCTION_INSTANCE = "bcrbk9-prod:northamerica-northeast1:strr-db-prod"

# Child tables keyed by application_id, deleted before the renewals themselves
CHILD_TABLES = (
    "events",
    "interactions_history",
    "interactions",
    "examiner_notes",
    "ltsa",
    "notice_of_consideration",
    "auto_approval_records",
)

# (id, application number) of each listed renewal
# fmt: off
EARLY_RENEWALS = (
    (43743, "94587854391555"), (43754, "39996902917638"), (43973, "40581388732054"), (44029, "53429411172867"),
    (44102, "39670574599959"), (44144, "24090777143857"), (44195, "46478442782624"), (44249, "87262112313762"),
    (44618, "24525629102229"), (44689, "25121254324458"), (44740, "13132555529120"), (44787, "96290247133401"),
    (45127, "74388738771734"), (45707, "65700785822113"), (45912, "89201181542146"), (46454, "66534792099722"),
    (46518, "36931927254225"), (47229, "07017559643252"), (47448, "51693447421075"), (47605, "37949154475222"),
    (47660, "23958186667828"), (47809, "20578695953624"), (47856, "75198431517133"), (48215, "84403649167710"),
    (48464, "12864650001145"), (48543, "97166308261658"), (49253, "04821984344546"), (49358, "63786107766271"),
    (49427, "57513079936561"), (49675, "14946129975495"), (49831, "11128421723054"), (49921, "82597638846702"),
    (51028, "62588554104580"), (51198, "40762776878306"), (51209, "69276792029096"), (51224, "03112241423462"),
    (51247, "41653004531732"), (51316, "73276953977067"), (51337, "06503427789096"), (51754, "29981561121403"),
    (51888, "33106047750281"), (52028, "04268219693987"), (52088, "52427798307321"), (52181, "38753653252356"),
    (52246, "77228040703912"), (52558, "02072144008695"), (52654, "83876070679042"), (52933, "62729080031074"),
    (53076, "46644498432418"), (53166, "67427491543265"), (53243, "69559180119581"), (53527, "67047324903049"),
    (53576, "73939374368567"), (54638, "89710105206149"), (54965, "58096125636201"), (55364, "51420369833302"),
    (55434, "81714139637731"), (55685, "99877541741878"), (55783, "75859175446065"), (56275, "54206234214939"),
    (56338, "04639476768578"), (56449, "58987876148551"), (56568, "85307086242424"), (56917, "82890905224527"),
    (56929, "52421070945417"), (57035, "84150658490977"), (57145, "98837218965474"), (57361, "36511044893262"),
    (57693, "87998272495263"), (57735, "19478989040494"), (58106, "07059969277838"), (58380, "80042315255145"),
    (58532, "01946502863612"), (58605, "99307198099944"), (58618, "09325620401854"), (58624, "03569468464325"),
    (58814, "03989063737906"), (59026, "57583049685414"), (59102, "89973758010074"), (59306, "30537593229275"),
    (59484, "29829807264012"), (59722, "98203835839182"), (59877, "29955140695890"), (59880, "32315279124684"),
    (59950, "32310993210223"), (60231, "63819934381410"), (60844, "39746421782697"), (60971, "25131725522383"),
    (61038, "49615959746945"), (61470, "97752945152689"), (62031, "54077321872284"), (62102, "24785318424724"),
    (62260, "44497184251769"), (62264, "32325067454994"), (62319, "83619793539741"), (62401, "66874860133520"),
    (62493, "08573383577628"), (62530, "40352587709790"), (62571, "86940794831397"), (62627, "56666650474614"),
    (62891, "89528252573469"), (62897, "21240610750226"), (63033, "78233276866457"), (63169, "25255715892356"),
    (63223, "47762403920466"), (63851, "25395589890159"), (64312, "78405232210946"), (64328, "55857830322930"),
    (64408, "55253976500929"), (64831, "16055726877228"), (65021, "55002967197562"), (65559, "39177525910908"),
    (65623, "28283573975766"), (65736, "40185657908521"), (65985, "77259136139029"), (66424, "46017391779367"),
    (66574, "71897611120780"), (66633, "20576302797980"), (66845, "74098039023309"), (66927, "08968747585366"),
    (67282, "11732996649661"), (67294, "93843624361291"), (67549, "18423362403840"), (67590, "64342680464428"),
    (68029, "74639313868083"), (68319, "51166876088382"), (68583, "84965204683867"), (68875, "03442310301070"),
    (69112, "07554017212989"), (69647, "36311201012591"), (69769, "18288963271824"), (70598, "81279767685641"),
    (70910, "69036740863526"), (71436, "51958911323173"), (71574, "39142916150225"), (71587, "01892861680271"),
    (71746, "06382563858065"), (72086, "37774175752772"), (72215, "18339573554691"), (72335, "31336852188093"),
    (72753, "26397495364992"), (72762, "63049353841361"), (72863, "57786346403933"), (73206, "15179266634609"),
    (73712, "60434519272582"), (73745, "73856029456057"), (73844, "60360330298501"), (73917, "84073719357119"),
    (74053, "36900367291534"), (74104, "55785062060758"), (75041, "25170563588849"), (75472, "02092826230143"),
    (75860, "05536051235415"), (76058, "15819159104796"), (76105, "81448280828099"), (76509, "10279784511423"),
    (76579, "95760310394524"), (77328, "17614979151308"), (77440, "69371555562726"), (77701, "40376829580992"),
    (77816, "02331544548879"), (77818, "76866702901589"), (78596, "14248436753550"), (78737, "68437185751222"),
    (78856, "80726757102981"), (78867, "84841464770289"), (78996, "77367250898647"), (80985, "00170537423931"),
    (81182, "02416856586917"),
)
# fmt: on

LISTED = """
SELECT a.id, a.application_number, a.status, a.payment_status_code,
       a.type = 'renewal'
       AND a.status = 'PAYMENT_DUE'
       AND a.payment_status_code IN ('CREATED', 'DELETED')
       AND a.application_date < (
           ((r.expiry_date AT TIME ZONE 'UTC' AT TIME ZONE 'America/Vancouver')::date
            - CASE WHEN r.registration_type = 'STRATA_HOTEL' THEN 60 ELSE 40 END
           )::timestamp AT TIME ZONE 'America/Vancouver'
       ) AS qualifies,
       a.application_date > CAST(:exported_at AS timestamptz)
       OR EXISTS (SELECT 1 FROM events e
                  WHERE e.application_id = a.id AND e.created_date > CAST(:exported_at AS timestamptz))
       OR EXISTS (SELECT 1 FROM examiner_notes n
                  WHERE n.application_id = a.id AND n.created_at > CAST(:exported_at AS timestamptz))
       OR EXISTS (SELECT 1 FROM interactions i
                  WHERE i.application_id = a.id AND i.created_at > CAST(:exported_at AS timestamptz))
       OR EXISTS (SELECT 1 FROM notice_of_consideration c
                  WHERE c.application_id = a.id AND c.creation_date > CAST(:exported_at AS timestamptz))
       -- ltsa and auto_approval_records store UTC without a time zone
       OR EXISTS (SELECT 1 FROM ltsa l
                  WHERE l.application_id = a.id
                    AND l.creation_date > CAST(:exported_at AS timestamptz) AT TIME ZONE 'UTC')
       OR EXISTS (SELECT 1 FROM auto_approval_records aa
                  WHERE aa.application_id = a.id
                    AND aa.creation_date > CAST(:exported_at AS timestamptz) AT TIME ZONE 'UTC')
       AS changed
FROM unnest(CAST(:ids AS integer[]), CAST(:numbers AS text[])) AS listed(id, application_number)
JOIN application a USING (id, application_number)
JOIN registrations r ON r.id = a.registration_id
FOR UPDATE OF a
"""


def find_renewals(connection, renewals, exported_at) -> tuple[list[int], list[str]]:
    """Lock the listed renewals; return the ids of those to delete, and a description of each one to keep."""
    params = {
        "ids": [renewal_id for renewal_id, _ in renewals],
        "numbers": [number for _, number in renewals],
        "exported_at": exported_at,
    }
    found = connection.execute(sa.text(LISTED), params).all()
    to_delete = [row.id for row in found if row.qualifies and not row.changed]
    kept = [
        f"{row.id}/{row.application_number} ({row.status}, {row.payment_status_code}"
        f"{', changed since export' if row.changed else ''})"
        for row in found
        if not row.qualifies or row.changed
    ]
    missing = {renewal_id for renewal_id, _ in renewals} - {row.id for row in found}
    kept += [f"{renewal_id} (not found)" for renewal_id in sorted(missing)]
    return to_delete, kept


def delete_renewals(connection, ids: list[int]) -> dict[str, int]:
    """Delete the given renewals and their child rows; return the number of rows deleted per table."""
    counts = {}
    for table in (*CHILD_TABLES, "application"):
        column = "id" if table == "application" else "application_id"
        statement = sa.text(f"DELETE FROM {table} WHERE {column} = ANY(CAST(:ids AS integer[]))")
        counts[table] = connection.execute(statement, {"ids": ids}).rowcount
    return counts


def running_in_production() -> bool:
    """Return True if the migration job is connected to the Production Cloud SQL instance."""
    connector = os.getenv("CLOUDSQL_INSTANCE_CONNECTION_NAME", "").strip()
    socket_path = os.getenv("DATABASE_UNIX_SOCKET", "").rstrip("/")
    return connector == PRODUCTION_INSTANCE or socket_path.endswith(f"/cloudsql/{PRODUCTION_INSTANCE}")


def upgrade():
    # print, not logging: the migration job's logs only show stdout
    if not running_in_production():
        print(f"{TICKET}: not Production, so nothing deleted", flush=True)
        return
    if not EXPORTED_AT:
        print(f"{TICKET}: no export time set, so nothing deleted", flush=True)
        return
    connection = op.get_bind()
    to_delete, kept = find_renewals(connection, EARLY_RENEWALS, EXPORTED_AT)
    counts = delete_renewals(connection, to_delete) if to_delete else {}
    print(
        f"{TICKET}: deleted {counts.get('application', 0)} of {len(EARLY_RENEWALS)} listed renewals; "
        f"child rows deleted: { {table: n for table, n in counts.items() if table != 'application'} }",
        flush=True,
    )
    if kept:
        print(f"{TICKET}: kept {len(kept)} listed renewals for follow-up: {', '.join(kept)}", flush=True)


def downgrade():
    # The deleted rows are in the CSV export made before this migration; restore them from there if needed.
    pass
