"""Delete early unpaid renewals (REGBACKLOG-495).

Deletes 169 renewals that were submitted before their registration's renewal window opened and never paid
(status PAYMENT_DUE, invoice CREATED), and the rows that reference them. Their invoices are cancelled in the pay
system before this migration runs, and the renewals and every row referencing them are exported to CSV first.

The renewals were listed from Production, and the migration only runs there: in any other database it prints that
it was skipped and changes nothing. Production is recognised by the Cloud SQL instance that the migration job
connects to, in CLOUDSQL_INSTANCE_CONNECTION_NAME (IAM connector) or DATABASE_UNIX_SOCKET (older setup).

A renewal is only deleted if its id and application number both match a listed renewal, and it is still an unpaid
renewal (PAYMENT_DUE, invoice CREATED or DELETED), it was submitted before its registration's renewal window opened,
and it hasn't changed since the export. DELETED is the invoice's status once it's cancelled in the pay system: STRR
records it only if something reads the invoice again, for example the host opening the renewal, which refreshes its
payment details. That refresh doesn't change application_date or add an event, so it doesn't count as a change. A
renewal has changed if it was saved again (application_date) or a row referencing it was added (an event, examiner
note, interaction, LTSA record, notice of consideration or auto-approval record): edits such as an examiner's unit
address change or a document upload don't touch application_date, but each one adds an event. Because such an edit
is saved before its event, a renewal has also changed if its application_json no longer matches the export (its MD5
is listed with it), so an edit made just before the migration runs is caught even if its event isn't saved yet. The
window check doesn't depend on when the migration runs, so a renewal whose window has opened since the export is
still deleted. Any listed renewal that doesn't qualify, for example because it was paid in the meantime, is kept,
and its id and status are printed for follow-up. Deleting interactions also deletes their recipients (ON DELETE
CASCADE).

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

# (id, application number, md5 of application_json as exported) of each listed renewal
# fmt: off
EARLY_RENEWALS = (
    (43743, "94587854391555", "b2ffd36c37ade38b3c3f96a63746c66b"),
    (43754, "39996902917638", "471989e5d983193fba6e7e5034b5c8ea"),
    (43973, "40581388732054", "d20d53620479a83e8652769a8371c98a"),
    (44029, "53429411172867", "b8054a3f094c8b18bf20101e445fa5f1"),
    (44102, "39670574599959", "c47519c922374ed489432dce3a6d4527"),
    (44144, "24090777143857", "aa8f4e16e15a478ed0bbb4a0327de0d9"),
    (44195, "46478442782624", "ae3626a9b7cf3bdba55f97405e6264fe"),
    (44249, "87262112313762", "9f023d93ba644c6690c42a8509a7903d"),
    (44618, "24525629102229", "d7bf35745c6b52f89876c3ec4cc1a28e"),
    (44689, "25121254324458", "d932d7af0e8ef9e045533d4862f726aa"),
    (44740, "13132555529120", "bd6e8f3cbb245db768f900c15ce027c9"),
    (44787, "96290247133401", "1587705359f72bd301479a121224db71"),
    (45127, "74388738771734", "dd7e2fe6d99dfa2b326f6bb601aef680"),
    (45707, "65700785822113", "f6ada3739a09eb3a5f729db093e9f42f"),
    (45912, "89201181542146", "c6e29dc62516d5bd063f1562a7d74e75"),
    (46454, "66534792099722", "02daf80ade6dfe20caddd1bf50050ef8"),
    (46518, "36931927254225", "f3dad913af7c83c277bd79a6b1b8426a"),
    (47229, "07017559643252", "7ef57aa89c2c32da0fb8f9d02172622e"),
    (47448, "51693447421075", "0e81cf000ed5f5123f2fc1cbc923c8bb"),
    (47605, "37949154475222", "00dc2d705d5d9c95506beb603480957c"),
    (47660, "23958186667828", "5baa77c4f2fa70262f0784f9ae36e766"),
    (47809, "20578695953624", "565f3b881872fbeacfb83cbbf22ee7d3"),
    (47856, "75198431517133", "ab10405e9f5606ef7de504f94f2a7109"),
    (48215, "84403649167710", "7a477eb5bf5652c0ed4bac9b65685b8e"),
    (48464, "12864650001145", "e66eb595398fac035240d8dd3acb6f29"),
    (48543, "97166308261658", "3fff7e3653832657da49095ed24a2c92"),
    (49253, "04821984344546", "b43cf286b839d7e82031b786546b14ca"),
    (49358, "63786107766271", "9d523acb394f439f1de49ebf9441bccf"),
    (49427, "57513079936561", "e006f1f5159a4ec44cd4d28333929ad7"),
    (49675, "14946129975495", "7a1938a1abbb112881c74607c8b33a66"),
    (49831, "11128421723054", "ad59e88fe64c497480dbfad492c73b48"),
    (49921, "82597638846702", "b938efee37d2ac5ca00d9d57868f6227"),
    (51028, "62588554104580", "c621e7e658215a68068a340bad34086f"),
    (51198, "40762776878306", "8086d3386a6191dd06bd3ecf30e40c9b"),
    (51209, "69276792029096", "329de004b33f72bcf62a4c1eb7dd2e5a"),
    (51224, "03112241423462", "17a874b7c89ff6840400a1baa45327e6"),
    (51247, "41653004531732", "e602d24568bc4f9c551818fb4a7c8c71"),
    (51316, "73276953977067", "b67327e57aca70bc28024f6aa22ff135"),
    (51337, "06503427789096", "f2006ba0ba48f888a3619215b8cbe8e8"),
    (51754, "29981561121403", "6eee24f4b61c55892281fcb66122690a"),
    (51888, "33106047750281", "badeb8c886fde57c5ff9ab9de4e95879"),
    (52028, "04268219693987", "c7201585ba558c406c084c8675ea6730"),
    (52088, "52427798307321", "665af788a4f18b502286ff743a5b7854"),
    (52181, "38753653252356", "b7054004f1992fddbe89773773b9a855"),
    (52246, "77228040703912", "6aba0c88a9f43f4250f0c6edf017a299"),
    (52558, "02072144008695", "69d089d50867a17a688e28b9f5890a91"),
    (52654, "83876070679042", "8e81815f696f72d47ab47480c9df77d3"),
    (52933, "62729080031074", "df7e02d3ff8bbc33f4a84a84e5e8a2fd"),
    (53076, "46644498432418", "1327acf6386495d1d3004ae820faad5d"),
    (53166, "67427491543265", "2c482f9af152981c0837886e6406bc33"),
    (53243, "69559180119581", "49e6f5f59b3a94b6b35070baf3744f2d"),
    (53527, "67047324903049", "b6a1da6cd7018f9a333612d9f478541f"),
    (53576, "73939374368567", "b4b71961e42466363df3a4379a45063a"),
    (54638, "89710105206149", "510a945944e4b70ff90ba93d56dc79b6"),
    (54965, "58096125636201", "62003e2091d43afa51648c06660d3242"),
    (55364, "51420369833302", "5dcab82a84ec44373cb5f04ebb35139f"),
    (55434, "81714139637731", "c2a68091183b8e46232143bcfb642072"),
    (55685, "99877541741878", "fa4e893218e743f9327d6089df13d097"),
    (55783, "75859175446065", "f739bfd0a6bcfcaa301132a2a1dd36f0"),
    (56275, "54206234214939", "239ecf19adcea98b2e56ddf68ef3fa0b"),
    (56338, "04639476768578", "b1c5c94c9e37262521fb22cef473f385"),
    (56449, "58987876148551", "845bd5d64736dcb9a5cedc7b5b6b1a86"),
    (56568, "85307086242424", "3830fd4b26a691947bf53eddbf2a9332"),
    (56917, "82890905224527", "34d221540145c4d8657a620b409b67a0"),
    (56929, "52421070945417", "fcd1e6d66bc6e80c0af835c8a4c11a4d"),
    (57035, "84150658490977", "9d5e60be835a4d9ff6016bf0689f1859"),
    (57145, "98837218965474", "80497837b2c42bed1e3b2dc58c0359e6"),
    (57361, "36511044893262", "bdb2ff07022713dba3c2e18ab326a5de"),
    (57693, "87998272495263", "077073e233be360ef5abb298f729fe61"),
    (57735, "19478989040494", "79b0b7ea144bf48398b225370187e39e"),
    (58106, "07059969277838", "7597606070d5b328a4a31a4997e68395"),
    (58380, "80042315255145", "09424b9c302905f98281784fc243a0aa"),
    (58532, "01946502863612", "f8bfbc748dab25b2ae25f5a2d9897ef9"),
    (58605, "99307198099944", "64d4fa28df3a1a19fee3fbc6adf25d87"),
    (58618, "09325620401854", "9f671e2c0bb7205c568c10bde080c887"),
    (58624, "03569468464325", "cb1a8fa718001f00e090d76fc70ad0b1"),
    (58814, "03989063737906", "348691b12307a9468022b1fe49be3673"),
    (59026, "57583049685414", "96dc82f2ca895698ac06906619e82242"),
    (59102, "89973758010074", "896f37856d030c77c1b0884b0a5f5524"),
    (59306, "30537593229275", "c5ea5bdd87e568a8d2dc05ae2480cb40"),
    (59484, "29829807264012", "d62d820b1726179277333828ad3cc952"),
    (59722, "98203835839182", "05b0147fea213a6fc21042ea132d179d"),
    (59877, "29955140695890", "34ce4c31674075eb2ae1d169fde65946"),
    (59880, "32315279124684", "012ba39a08bc0d34e3ce2a86b7b130bb"),
    (59950, "32310993210223", "c1a77d6b3da7d6d3034a56ae0147b060"),
    (60231, "63819934381410", "0f1618e3064c82021d96015ee1805767"),
    (60844, "39746421782697", "a7071d4ec2653b18740a2721218e75d1"),
    (60971, "25131725522383", "78bd9499cb97269c7d16a305e4848708"),
    (61038, "49615959746945", "9a3dc451dce4534077cea324f5824576"),
    (61470, "97752945152689", "d13edf2e29a6eb29cb03e2221ce30fe0"),
    (62031, "54077321872284", "7bde4f7095259d193805d5f2c85b50b9"),
    (62102, "24785318424724", "261f080ec41a467c091723d4a4c552c7"),
    (62260, "44497184251769", "ef88e22d79afb09844d05077034b1af1"),
    (62264, "32325067454994", "aeb7d5e3e84eed323c0c53f90a43f4b8"),
    (62319, "83619793539741", "d98b74a7b6990e2a6742257d3106f903"),
    (62401, "66874860133520", "02b0c91296378cce5fb7676f4fafdffe"),
    (62493, "08573383577628", "78060fcebeeaf43a9cace38d314733a9"),
    (62530, "40352587709790", "c7551af9beb4e3051eaa8759ec8fa729"),
    (62571, "86940794831397", "18bf6c1950ae9a5fd4d2efb2de2b3e7e"),
    (62627, "56666650474614", "b483e9d342974c897a9c2d11d4478f18"),
    (62891, "89528252573469", "45fd0d90531a5253d39f5cf5a8327a54"),
    (62897, "21240610750226", "be3a25773d67377030c5408299782c53"),
    (63033, "78233276866457", "ee9c682dc9736acebd00d5b421c17741"),
    (63169, "25255715892356", "9d86c1a0375fd4570f2b0f475d9059b6"),
    (63223, "47762403920466", "e3310523abe39e6ef20b286973166b70"),
    (63851, "25395589890159", "f4367c84b45748827cecd972b2a8f87b"),
    (64312, "78405232210946", "21387e8618c6b0519e6fba44885a2621"),
    (64328, "55857830322930", "be020d4a30aba80a64d33972dd4f52b8"),
    (64408, "55253976500929", "79361b54f662227fad6ecb679fe5961b"),
    (64831, "16055726877228", "cdbd1d40dcf5302554dd2d9a1e853160"),
    (65021, "55002967197562", "c0f2d00117be0779f18cf8e7f5c21d3e"),
    (65559, "39177525910908", "0a7b89fc0e38b4224b83b41c46815749"),
    (65623, "28283573975766", "b5b27067cc977d99d01b7bb07941933d"),
    (65736, "40185657908521", "79e300a7ec3603b7f999cb8e6bc4b277"),
    (65985, "77259136139029", "6142ea9ed18441197383b21b0a3dc60d"),
    (66424, "46017391779367", "146699f2a8f55a40cb779c65e06e8d31"),
    (66574, "71897611120780", "2980b354b9113d7848385cf2024108c6"),
    (66633, "20576302797980", "b370361d086189238bb3561c4ccfc382"),
    (66845, "74098039023309", "b44931dba2d5183c05e73428b40760e2"),
    (66927, "08968747585366", "0b281e29a08749fbca1c3b81b6c41f86"),
    (67282, "11732996649661", "c9438cfde36f20421f0da0f867d4ff7e"),
    (67294, "93843624361291", "961c0f5ed3ffd8a11c5211b708ef7e53"),
    (67549, "18423362403840", "e018f7d9e22944a44db5ee2c070d2ed8"),
    (67590, "64342680464428", "251c468e90bbafcba2f1cc68d6e1e1dd"),
    (68029, "74639313868083", "3f32a1225f53f62e7fddd75dc9d064a2"),
    (68319, "51166876088382", "eb523d8c3e7273e07d8b853146b5fcd6"),
    (68583, "84965204683867", "83dee4910236a2670a97f44434ae56c0"),
    (68875, "03442310301070", "56c99d3a5493ba7262b330fc1633f664"),
    (69112, "07554017212989", "103ab42542a732c2e34b55bfdaed2eef"),
    (69647, "36311201012591", "6778917f66631b3d37766f2ce3210c51"),
    (69769, "18288963271824", "6287573d78efbba009e8607417780fff"),
    (70598, "81279767685641", "ca08053a0ccf5a8e1d000e020f43b3e2"),
    (70910, "69036740863526", "688398adc1beac90f39df182346612a2"),
    (71436, "51958911323173", "82c8c76a0787aa0dcdd78f3143c67c4f"),
    (71574, "39142916150225", "c0588423498b7631f034e07b58308df5"),
    (71587, "01892861680271", "dd360869cd6101eb266870b9a2f7a31c"),
    (71746, "06382563858065", "a83b3cd56452834c9c51042ba675327a"),
    (72086, "37774175752772", "367db487bcedf73896491e4cb6ee7b91"),
    (72215, "18339573554691", "f3adfd222c45e8279917031a9084a17a"),
    (72335, "31336852188093", "8a43b8730e488aae9536ca63ba635c3c"),
    (72753, "26397495364992", "8a3c008771ab83eafb66a23438c1673b"),
    (72762, "63049353841361", "ba5b269ca89040cfc8e4b4902cc96c7d"),
    (72863, "57786346403933", "507d3221cf58b1d696a01af5a8739f8a"),
    (73206, "15179266634609", "26f8b3fd564168837ec034015ef793f4"),
    (73712, "60434519272582", "73a0e90c1a0c7c5d9acd5689ebc6e2eb"),
    (73745, "73856029456057", "d4884df884e17d207a55b145ff85035f"),
    (73844, "60360330298501", "ae38b3b38f47abfc6db24294f97da538"),
    (73917, "84073719357119", "54880ca8cd3cf615c182c0b60e3860ae"),
    (74053, "36900367291534", "adec8bed6d70b36040eca4fad995a4dd"),
    (74104, "55785062060758", "5bcd074f3346a7901d0788a70c0f705f"),
    (75041, "25170563588849", "e6ab67bc6a2a2289fbd7abdc061af8e1"),
    (75472, "02092826230143", "12a81e189691c16b2bc1654e4faee111"),
    (75860, "05536051235415", "d3851ed2b1bf184bb8b02dde699a44d1"),
    (76058, "15819159104796", "56f5e5369903577fea25bd970a9cdc47"),
    (76105, "81448280828099", "fab4beab1c65c4f91165cbf649b4804d"),
    (76509, "10279784511423", "d4ce832c25af61b6bf2a282976f69ff5"),
    (76579, "95760310394524", "c100971c518b9dd4e6f6f26f5115b526"),
    (77328, "17614979151308", "f9a79595e25c8732457a8c45aa22bf08"),
    (77440, "69371555562726", "d5e450997ee70c57bd389f99ae78f647"),
    (77701, "40376829580992", "0a68c9b63d9fdebc7dcdc693fb3c39a6"),
    (77816, "02331544548879", "7047e061b03a12b4f18665e7f7f726a8"),
    (77818, "76866702901589", "caf85c364be265b015a7c55a1b367872"),
    (78596, "14248436753550", "ae28374d718b3cce25a8d0324547f3d1"),
    (78737, "68437185751222", "d5a9fb6adaf0bd73901b236d96b2f304"),
    (78856, "80726757102981", "e7bac442a994ab85aead170eb7f36dcb"),
    (78867, "84841464770289", "768dc3dc880f472fa9a5d4d9df98c968"),
    (78996, "77367250898647", "08db76d201d48c7db148bd869a083f46"),
    (80985, "00170537423931", "c59cbbe7b28902ad26ac8863d41204a1"),
    (81182, "02416856586917", "cd91d3bac5903129744bd3d397256bf0"),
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
       OR md5(a.application_json::text) <> listed.json_md5
       AS changed
FROM unnest(CAST(:ids AS integer[]), CAST(:numbers AS text[]), CAST(:hashes AS text[]))
     AS listed(id, application_number, json_md5)
JOIN application a USING (id, application_number)
JOIN registrations r ON r.id = a.registration_id
FOR UPDATE OF a
"""


def find_renewals(connection, renewals, exported_at) -> tuple[list[int], list[str]]:
    """Lock the listed renewals; return the ids of those to delete, and a description of each one to keep."""
    params = {
        "ids": [renewal_id for renewal_id, _, _ in renewals],
        "numbers": [number for _, number, _ in renewals],
        "hashes": [json_md5 for _, _, json_md5 in renewals],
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
    missing = {renewal_id for renewal_id, _, _ in renewals} - {row.id for row in found}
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
