"""Delete unpaid renewals on expired registrations, and orphaned renewal drafts (REGBACKLOG-511, REGBACKLOG-518).

Deletes two lists of renewals, and the rows that reference them:

- UNPAID_RENEWALS (REGBACKLOG-511): renewals on expired registrations that were submitted and never paid. The API counts
  them as in progress, so their hosts can't start a new renewal. Their invoices are cancelled in the pay system before
  this migration runs, so none can be paid once its renewal is gone.
- ORPHANED_DRAFTS (REGBACKLOG-518): the drafts left on those same registrations, and the drafts on cancelled
  registrations. They're deleted together with the unpaid renewals, which hide them today: otherwise those hosts would
  be offered an old draft instead of a new renewal.

The renewals were listed from Production, and the migration only runs there: in any other database it prints that it
was skipped and changes nothing. Production is recognised by the Cloud SQL instance that the migration job connects to,
in CLOUDSQL_INSTANCE_CONNECTION_NAME (IAM connector) or DATABASE_UNIX_SOCKET (older setup). In Production it fails if
the lists haven't been filled in, because a migration that did nothing would still count as run.

The renewals and every row referencing them are exported to CSV first. A listed renewal is only deleted if its id and
application number both match, it still qualifies, and it hasn't changed since the export:

- An unpaid renewal qualifies if it's still PAYMENT_DUE on an EXPIRED registration, and its invoice is CREATED or
  DELETED. DELETED is a cancelled invoice's status, which STRR records only if something reads the invoice again, for
  example the host opening the renewal. SETTLEMENT_SCHED is accepted only for CANCELLED_BANKING_INVOICE.
- A draft qualifies if it's still a DRAFT.
- A renewal has changed if it was saved again (application_date), if a row referencing it was added, if its
  application_json no longer matches the MD5 listed with it, or if its invoice isn't the one listed (none for a draft).
  Any interaction history counts as added, because the export had none.

Any listed renewal that doesn't pass is kept and printed for follow-up. Any other renewal left on a registration that
had one deleted is printed too, as it may still block the host or be offered to them. Deleting interactions also deletes
their recipients (ON DELETE CASCADE).

The listed renewals are locked (FOR UPDATE) first, then checked in a second statement. The lock may have to wait for
another transaction, and only a new statement sees everything that transaction committed, such as an event. Once
locked, a renewal can't be changed, and no row referencing it can be added, until the migration is done.

Revision ID: 8c41d7e2b9f6
Revises: fd53c0a1506c
Create Date: 2026-12-22 16:00:00.000000

"""

import os

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "8c41d7e2b9f6"
down_revision = "fd53c0a1506c"
branch_labels = None
depends_on = None

TICKET = "REGBACKLOG-511/REGBACKLOG-518"

PRODUCTION_INSTANCE = "bcrbk9-prod:northamerica-northeast1:strr-db-prod"

# An online banking invoice the pay system cancelled on 2026-11-09, unpaid, which STRR still shows as SETTLEMENT_SCHED
CANCELLED_BANKING_INVOICE = 10319256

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

# When the renewals and the rows referencing them were exported, and (id, application number, md5 of application_json,
# and invoice id for an unpaid renewal) of each one. Both lists and the time come from the export.
# fmt: off
EXPORTED_AT = "2026-12-22 22:41:54.715173+00"
UNPAID_RENEWALS = (
    (43637, "07363832921132", "ca1dd898c9b7003347445174cef8b7af", 9960751),
    (43816, "03598306015054", "e20b2281fea7358e6c437a8f4843e2ea", 9979355),
    (44620, "69375833883351", "64303fa02be433ec11e3d1bd68bc1b7f", 10018191),
    (44685, "73048298733914", "26e99c762806d509e5502d85c50e6a31", 10249367),
    (44893, "16987932888786", "9a507af7c9b2e4620ca1b48ec1448787", 10026310),
    (46368, "30041890481343", "14c1732f77d1413b3bbccfc3a81af008", 10079973),
    (46815, "08054549219679", "c4b3a25434b0d478f9b30b93946b2cdf", 10096992),
    (49096, "42530500599749", "24b7297a6ba3705b8d43af05c19f908b", 10403082),
    (50538, "49098883204453", "49c8004202685227781cdafdafe20c0d", 10231407),
    (50908, "21167079662137", "4cb26804e6da9b3b241cec428d442db6", 10240382),
    (51243, "81791147336126", "41c6af726fb899d74b622710e5875ba1", 10248093),
    (51424, "47105698638473", "28a8dce6f9d8ee5c15680f9d10eab059", 10252224),
    (52020, "00682159403128", "ae725106942e4e49f998069e555cebfb", 10306069),
    (52630, "23545576417058", "12d5c30a8425d5d04378138d20e6c37b", 10289254),
    (53225, "16205478522731", "718f1d677bd84b894b2794efbe817d0d", 10319256),
    (53313, "01085651065018", "ffdd5fe98d578d0ff960d94817ec125f", 10299282),
    (53460, "60378745006982", "46cc44f524e1f39fb014c428f427c3d9", 10300384),
    (53998, "67934410708359", "453d15be5da3bbd84677e4248e08b82e", 10311906),
    (54032, "12824159847032", "e75cde4e392039f34756ed7de0fc71a6", 10313179),
    (54777, "71757863761582", "c738a01f4540c5fd3046e4bc88aa3e83", 10329168),
    (56077, "30382257281486", "c88a5b14942b3a1a0114508ab5f2ea24", 10619455),
    (56193, "18155148247199", "150a0b707ca99cd59464ebb5be7934dd", 10357857),
    (56310, "78123548096381", "3da695127b2b02245537a72c7b86c24d", 10360785),
    (57568, "81165062711891", "4e845657319f692b65faea2612467936", 10403008),
    (58109, "52872159238006", "1bdbeec49352ed18e545a496ff705bd2", 10406635),
    (58429, "96380343517630", "fb97ff593b499dafd6c65675c3e78d59", 10408535),
    (58874, "78143456131310", "cf03a721899858130dcd561cd93c5d2c", 10483184),
    (59344, "38175489372807", "a5768388eb8d0e4b47710d75cf440b56", 10464201),
    (59556, "49298049713281", "f929bc1fd5d9044bd6de4b0fb433748c", 10429754),
    (59728, "02553931334844", "6a799290b669e0e11545522a0adfcf6c", 10434235),
    (60013, "55602369772479", "6b26bb9131150a86f2180b1608a6fd15", 10650818),
    (60055, "26018143987050", "105d955c6c8537d2ed8da6e0a82f669e", 10535667),
    (60075, "54188826199031", "157762dbc94086b1d6a3341d1b62ff7e", 10441318),
    (60414, "72738392102684", "e7256d5e726f68070a423a0ebbd8fae1", 10511177),
    (60796, "45079959055361", "d0b2592e3963cfdd752a908388a00de3", 10462356),
    (60839, "45017958225804", "e0d08ed1157b431f9b6c9c786656179d", 10462895),
    (61579, "11440846185651", "aee2e5b12a92ddaa8861134a540901f8", 10473670),
    (62101, "84145627568511", "8f7f9f1b5bacf7f828bf9cdfaa96a939", 10518436),
    (62442, "36512656756052", "23ce2efe620bc680e0e6c6334e4312e3", 10497584),
    (62523, "65342038115028", "639b91a51455fea0ecd5c32d574a248f", 10499322),
    (62671, "57571943436364", "edcc8b61b96330c1d6c8f6da4fa73cbf", 10502462),
    (63503, "59960379400275", "1bc1cc6e79e2d78a228606798766a6af", 10531662),
    (63627, "31950237472895", "e009be3c91300d8820bd9039daa65ceb", 10524758),
    (63796, "91251728640877", "62777c12613c8f32d6d8beb40b5e77af", 10525875),
    (63798, "87463394134911", "b0fcabeb475f224202a25be6fac18a3b", 10525877),
    (63972, "87367399737897", "f9b8e33aa0d7de0722804e86ea5a742d", 10530997),
    (64454, "94293024533886", "8b5a27c20715c42c3872a7f647390638", 10547666),
    (64842, "41189519562500", "2fc611f56919f1296ab107d6284116cb", 10559224),
    (64901, "72786301129053", "7ac91c58a093c96dfac3a4e77384a318", 10560015),
    (64999, "31671905957653", "d4ffe01927a986b04168b57fde283ed8", 10564350),
    (65592, "44963601521320", "f1e1c89dc7f2c28d6301ebdc54209e24", 10582074),
    (65658, "98688437948192", "b14084151aa52e51a45b30d12ee939d4", 10582863),
    (66071, "13848415057529", "42d3866c53ff76205c088f4c99b667f8", 10591621),
    (66366, "42667319929403", "d5f67784e1e09fe8266048f2a13fb7c2", 10603937),
    (67188, "72807098610679", "1e4d3e7f53324bd64d091006d9035f89", 10624866),
    (67195, "38875770764269", "bd9dc646254556e70ec3b8767a0eff8a", 10702209),
    (67956, "56866184873846", "fbe1fe549feaada2d8f2fd82c2954658", 10640437),
    (68098, "41100797873105", "aae92ea2e0b00761853cd84d7332abd2", 10669538),
    (69514, "18502223113893", "161da83e8af1661c810ab911450607c1", 10676443),
    (70207, "73681644481484", "25bcc925143db324ac1987ce10e253ca", 10692960),
    (70676, "94327085739446", "c18ef79dd3439a9369db840454fa1253", 10703413),
    (72960, "94105514505813", "319162e55a3574921a82e97b0cde031f", 10750008),
    (73021, "56451571291937", "3b3bded9cc5643f3d8541003ce31a36d", 10750096),
    (73043, "72799486468439", "f5f487f3c1cd457eff7d2ed7f67e4dfb", 10750126),
    (73322, "78691986614334", "624bf4deb4a98a06aa8db4fe1cb1bfd9", 10750634),
    (73778, "90997353954976", "230f639cdb73bf058e9795890f51ce84", 10759653),
    (74184, "19614855156369", "b057dc73a389372e20e86c2fa2f32457", 10770466),
    (74291, "16384619580286", "60ce4caa9bf7e118386054ae59027968", 10773525),
    (74446, "94607282418694", "cf6a6c0ba55602461ab65037248ed1d5", 10775692),
    (75155, "95192584592789", "c064b7d4a83af86b32eca03ba9b5e2f3", 10807079),
    (75704, "34836652588011", "a2fcd2a7afcfc058f6e5aa2e16a7cac0", 10825241),
    (76565, "68021499643342", "e90779fb792c4a3927c326a694cfa2fa", 10870310),
    (76699, "66083456633299", "e8b3c4a6ad59c0928f4a51971d563b7b", 10873050),
    (76720, "05957651332197", "06f8d8bf3ff8cfd9d7c2aa6fc8dfe92a", 10874484),
    (76752, "01818438736489", "8884f55e02ce26f3fe3d8f39e8acefab", 10876895),
    (77196, "14215249179637", "d2bf80bfc191145ebd887fe3ef0a6b9d", 10898856),
    (77633, "00463512233262", "551e59f4361948816288203c27660e36", 10925165),
    (78484, "75394771861894", "ee6308c07e0ba40111185cd4252f4e7d", 10970838),
    (78615, "41385875401526", "a327298e56483bb009f38253ab81f845", 10977737),
    (79331, "33623639026306", "e8541f6e739d1199af0204d67ff192df", 11026363),
    (79337, "61782040795505", "884cda74866aa8a7859a31b91074cb15", 11014654),
    (79743, "24685414572831", "bbd5d0218c7ef27d31facdb2bbb31f41", 11037413),
    (79954, "87810852211709", "0dcafce8219a8e03899131108e94a4a4", 11050570),
    (79996, "83017562177633", "1858dba88a9a13a2de7979c83e0f3c15", 11051499),
    (80066, "51654011249869", "344eaca57d94b64246f505cecdce7703", 11056047),
    (80125, "38668785472559", "afd36fe3b619a0cf8afbef8245a98386", 11060793),
    (80272, "87729573729251", "d14c817a9afdb4be970db8948f9939e7", 11074272),
    (80595, "51331596314687", "f066ef0e7a6402a8035397ed22504088", 11097618),
    (80633, "10728404052609", "7f26b87409c3cde349c58b8c7b16bc54", 11098955),
    (80818, "07975862567954", "3d4d379f2d9cd7b5fc8193befb321a52", 11106588),
    (80858, "16774976747085", "7d5d157a6406b7748c4b82c7d3ac06e2", 11109209),
    (80876, "96946703412299", "c80c3b86d8498ec7e27926b0fb4a17b2", 11123402),
    (81099, "19939853077651", "5cf0a64d24e275bac0491748e4a24b76", 11256720),
    (81689, "45232013497569", "244f91dc1ca39056ec2b00c94c97a3f2", 11164491),
    (82471, "96166497218021", "8b97a81a8c0de35651112fbd1eca56f0", 11219151),
    (82547, "12858613270328", "22986d7665dd40ffda333e76dce613a2", 11222544),
    (83000, "60573793392282", "653b3bb426eeffc3472d1708a7c0c2cc", 11276313),
    (83720, "19116569967833", "d433dfbf5f97501c3a7b69db6292be2f", 11356236),
    (84176, "42375823572327", "ff2e87840a2e20eb1498177ce6fbfcdd", 11422250),
    (84737, "25524428031331", "8d1224f903f6185cba72e66ef6bb474f", 11507458),
    (85514, "47659395867374", "b31dfe3b263ebf28a77e8f465e730e32", 11673203),
    (85772, "52442258173577", "386289cadcdcb90307c2083c78fac523", 11730125),
    (85832, "63947955818105", "0b1470dff0369826e866ecf7e6f4b492", 11881576),
    (85865, "99041258500579", "1dd9928e44652dd1058250b6d0694737", 11754109),
    (86826, "37419316002068", "e2dc096b7e52b8f8ea7062779fc42f2e", 11986431),
    (87690, "09823467846212", "3c3282b2fe6a7ad5e048f2bc5083ce12", 12216764),
    (88042, "66831129611253", "851b7d7432b7e31ce9c607741131dcbe", 12289035),
    (88535, "96086636217868", "b1b5dc6439211348fb639c97de8c634a", 12417112),
    (89394, "25386559290192", "5068bee5f935e9af9b7ce489bc4ca20e", 12620213),
)
ORPHANED_DRAFTS = (
    (44616, "78870413351021", "85033ad1b2783b9e446e4b6e1e507a4b"),
    (51423, "45959560344579", "28a8dce6f9d8ee5c15680f9d10eab059"),
    (53459, "57603055657679", "46cc44f524e1f39fb014c428f427c3d9"),
    (53997, "11802793978211", "453d15be5da3bbd84677e4248e08b82e"),
    (56189, "52491085232788", "150a0b707ca99cd59464ebb5be7934dd"),
    (56308, "25395263437001", "3da695127b2b02245537a72c7b86c24d"),
    (58428, "68608138240362", "fb97ff593b499dafd6c65675c3e78d59"),
    (59553, "23012366121307", "3017b0711982ac18acebcf3da1c64e84"),
    (60070, "12781481691141", "7495814f7910271f2ad1ee825db2a721"),
    (62441, "42004028895722", "db7f167f68b9efdba3d6715f225e5995"),
    (62521, "12201688557870", "639b91a51455fea0ecd5c32d574a248f"),
    (63794, "13937144791218", "cc3a90d93de4bae0a88f5650ab650e05"),
    (63955, "41342612814460", "3604653a4fc63be035e5295b71e93470"),
    (64452, "04190076050396", "8b5a27c20715c42c3872a7f647390638"),
    (66066, "82596015923431", "42d3866c53ff76205c088f4c99b667f8"),
    (67955, "47264345987180", "6a1fe691a3e0738b22547d44c42e5981"),
    (69311, "18085545803262", "66e1db0c8296eb1417def398d24b6bee"),
    (69737, "37762294983009", "8c616e4a89325ec9e54cb00b736d3dbf"),
    (69877, "20517947689710", "f15081ff09482f78f2f9f3571627d153"),
    (70668, "33260954731188", "e5928c38ea3584aeb8411e141ec7e334"),
    (72902, "93639170702297", "7415a799c094e63ebf1eec4b37ca293f"),
    (73309, "82181799330824", "082ddfaf00960e8110e37a651bc0c871"),
    (74179, "06186897079007", "b1e5074f779bb9aefb3040e44aea6051"),
    (74286, "82134514336910", "62fc22cbd7da0faffbcd4333fa0042d1"),
    (74444, "98408836309708", "cf6a6c0ba55602461ab65037248ed1d5"),
    (75151, "77047041024423", "746bf0ada1b0bf1f1285eb4e2ae7ae82"),
    (76697, "43935489436236", "e8b3c4a6ad59c0928f4a51971d563b7b"),
    (77631, "09151098631552", "551e59f4361948816288203c27660e36"),
    (78474, "01020661922134", "ee6308c07e0ba40111185cd4252f4e7d"),
    (78610, "41565783060422", "c40f0014baf134a09ee12b1b97d68ffc"),
    (79330, "42741502788284", "5a97c82b8032aa81bb4e1f995883d0d6"),
    (79742, "70071678134945", "d9b986fbcada0bde3f6b1a26e0633ad8"),
    (80119, "22970533621655", "afd36fe3b619a0cf8afbef8245a98386"),
    (80271, "11674986422143", "d14c817a9afdb4be970db8948f9939e7"),
    (80596, "98724447051598", "0ff18099ad3ed7cf4f00c11d85a30644"),
    (80632, "81842181738993", "7f26b87409c3cde349c58b8c7b16bc54"),
    (80816, "13907417630926", "3d4d379f2d9cd7b5fc8193befb321a52"),
    (80853, "06687283951329", "7d5d157a6406b7748c4b82c7d3ac06e2"),
    (81672, "52453083654838", "51291f465abe573bed90fa7fb79e4467"),
    (84303, "81288280010069", "9dd1f4cfb5bc2505e74d0b7d1d560e06"),
)
# fmt: on

LOCK_LISTED = """
SELECT id FROM application WHERE id = ANY(CAST(:ids AS integer[])) ORDER BY id FOR UPDATE
"""

CHECK_LISTED = """
SELECT a.id, a.application_number, a.registration_id, a.status, a.payment_status_code, r.status AS registration_status,
       COALESCE(
           a.type = 'renewal'
           AND a.status = listed.status
           AND (listed.status = 'DRAFT'
                OR (r.status = 'EXPIRED'
                    AND (a.payment_status_code IN ('CREATED', 'DELETED')
                         OR (a.payment_status_code = 'SETTLEMENT_SCHED' AND a.invoice_id = :banking_invoice)))),
           FALSE
       ) AS qualifies,
       a.application_date > cutoff.at
       OR md5(a.application_json::text) <> listed.json_md5
       OR a.invoice_id IS DISTINCT FROM listed.invoice_id
       OR EXISTS (SELECT 1 FROM events c WHERE c.application_id = a.id AND c.created_date > cutoff.at)
       OR EXISTS (SELECT 1 FROM examiner_notes c WHERE c.application_id = a.id AND c.created_at > cutoff.at)
       OR EXISTS (SELECT 1 FROM interactions c WHERE c.application_id = a.id AND c.created_at > cutoff.at)
       OR EXISTS (SELECT 1 FROM interactions_history c WHERE c.application_id = a.id)
       OR EXISTS (SELECT 1 FROM notice_of_consideration c
                  WHERE c.application_id = a.id AND c.creation_date > cutoff.at)
       -- ltsa and auto_approval_records store UTC without a time zone
       OR EXISTS (SELECT 1 FROM ltsa c
                  WHERE c.application_id = a.id AND c.creation_date > cutoff.at AT TIME ZONE 'UTC')
       OR EXISTS (SELECT 1 FROM auto_approval_records c
                  WHERE c.application_id = a.id AND c.creation_date > cutoff.at AT TIME ZONE 'UTC')
       AS changed
FROM unnest(CAST(:ids AS integer[]), CAST(:numbers AS text[]), CAST(:hashes AS text[]), CAST(:invoices AS integer[]),
            CAST(:statuses AS text[])) AS listed(id, application_number, json_md5, invoice_id, status)
JOIN application a USING (id, application_number)
JOIN registrations r ON r.id = a.registration_id
CROSS JOIN (SELECT CAST(:exported_at AS timestamptz) AS at) cutoff
ORDER BY a.id
"""

LEFTOVERS = """
SELECT a.id, a.application_number, a.status, r.registration_number
FROM application a
JOIN registrations r ON r.id = a.registration_id
WHERE a.type = 'renewal' AND a.registration_id = ANY(CAST(:registration_ids AS integer[]))
ORDER BY a.id
"""


def check_listed(connection, unpaid, drafts, exported_at):
    """Lock the listed renewals; return the rows to delete, and a description of each listed renewal to keep."""
    listed = [(*renewal, "PAYMENT_DUE") for renewal in unpaid] + [(*draft, None, "DRAFT") for draft in drafts]
    ids = [row[0] for row in listed]
    # Separate statements, so the check sees what was committed while waiting for the lock
    connection.execute(sa.text(LOCK_LISTED), {"ids": ids})
    found = connection.execute(
        sa.text(CHECK_LISTED),
        {
            "ids": ids,
            "numbers": [row[1] for row in listed],
            "hashes": [row[2] for row in listed],
            "invoices": [row[3] for row in listed],
            "statuses": [row[4] for row in listed],
            "exported_at": exported_at,
            "banking_invoice": CANCELLED_BANKING_INVOICE,
        },
    ).all()
    to_delete, kept = [], []
    for row in found:
        if row.qualifies and not row.changed:
            to_delete.append(row)
        else:
            reason = ", changed since export" if row.changed else ""
            kept.append(
                f"{row.id}/{row.application_number} ({row.status}, {row.payment_status_code}, "
                f"registration {row.registration_status}{reason})"
            )
    missing = {row[0] for row in listed} - {row.id for row in found}
    kept += [f"{renewal_id} (not found)" for renewal_id in sorted(missing)]
    return to_delete, kept


def delete_with_children(connection, ids: list[int]) -> dict[str, int]:
    """Delete the given applications and their child rows; return the number of rows deleted per table."""
    params = {"ids": ids}
    counts = {
        table: connection.execute(
            sa.text(f"DELETE FROM {table} WHERE application_id = ANY(CAST(:ids AS integer[]))"), params
        ).rowcount
        for table in CHILD_TABLES
    }
    counts["application"] = connection.execute(
        sa.text("DELETE FROM application WHERE id = ANY(CAST(:ids AS integer[]))"), params
    ).rowcount
    return counts


def find_leftovers(connection, deleted) -> list[str]:
    """Describe every renewal still on a registration that had one deleted."""
    rows = connection.execute(
        sa.text(LEFTOVERS), {"registration_ids": sorted({row.registration_id for row in deleted})}
    ).all()
    return [f"{row.id}/{row.application_number} ({row.status}, on {row.registration_number})" for row in rows]


def running_in_production() -> bool:
    """Return True if the migration job is connected to the Production Cloud SQL instance."""
    connector = os.getenv("CLOUDSQL_INSTANCE_CONNECTION_NAME", "").strip()
    socket_path = os.getenv("DATABASE_UNIX_SOCKET", "").rstrip("/")
    return connector == PRODUCTION_INSTANCE or socket_path.endswith(f"/cloudsql/{PRODUCTION_INSTANCE}")


def report(message: str) -> None:
    """Print the outcome: the migration job's logs only show stdout, not logging."""
    print(f"{TICKET}: {message}", flush=True)


def upgrade():
    if not running_in_production():
        report("not Production, so nothing deleted")
        return
    if not (EXPORTED_AT and UNPAID_RENEWALS and ORPHANED_DRAFTS):
        raise RuntimeError(f"{TICKET}: the export time or a list is empty; fill them in from the export")
    connection = op.get_bind()
    to_delete, kept = check_listed(connection, UNPAID_RENEWALS, ORPHANED_DRAFTS, EXPORTED_AT)
    counts = delete_with_children(connection, [row.id for row in to_delete])
    drafts = sum(row.status == "DRAFT" for row in to_delete)
    report(
        f"deleted {len(to_delete) - drafts} of {len(UNPAID_RENEWALS)} unpaid renewals and "
        f"{drafts} of {len(ORPHANED_DRAFTS)} drafts; rows deleted: {counts}"
    )
    report(f"kept {len(kept)} listed renewals for follow-up: {', '.join(kept) or 'none'}")
    leftovers = find_leftovers(connection, to_delete)
    report(f"{len(leftovers)} other renewals left on their registrations: {', '.join(leftovers) or 'none'}")


def downgrade():
    # The deleted rows are in the CSV export made before this migration; restore them from there if needed.
    pass
