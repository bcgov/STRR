"""Correct the expiry dates of late renewals made under the old rule (REGBACKLOG-512).

A registration renewed after it expired should expire a year after the renewal: the day it was renewed (UTC) plus 365
days, at 23:59:59, as RegistrationService.compute_renewal_expiry_date does. That rule was merged on 2026-02-24 but only
reached Production on 2026-03-25. Before then, 403 late renewals instead got a year added to the old expiry date,
which kept the original anniversary and shortened their registration by 1 to 47 days.

This migration moves the expiry date of 386 of them to the date the current rule gives. The other 17 are left alone:
12 are cancelled, and 5 have been extended again since, so they already expire later. The list was taken from
Production's registrations_history: each is a renewal of an expired registration where the expiry moved by exactly one
year, and the date the rule gives is computed from when that change was saved (changed).

The migration only runs in Production: in any other database it prints that it was skipped and changes nothing.
Production is recognised by the Cloud SQL instance that the migration job connects to, in
CLOUDSQL_INSTANCE_CONNECTION_NAME (IAM connector) or DATABASE_UNIX_SOCKET (older setup).

A registration is only changed if its id and registration number match a listed one, it isn't cancelled, and its expiry
date is still the one listed, so one that has been renewed or edited since the list was made is kept as it is. Any
listed registration that doesn't qualify is printed for follow-up. The listed registrations are locked (FOR UPDATE)
while they're checked and changed. Each change is recorded the way the models' versioning records it: the current row
is copied to registrations_history with its version and the time of the change, and the registration's version goes
up by one.

The upgrade records each registration it changes in the regbacklog_512_expiry_corrections table, which it creates in
every database, with the version it left the registration at. The downgrade puts the old-rule date back only on those,
and only if they're still at that version with the corrected date, so a registration corrected by hand, or changed
since, is kept as it is and printed. The downgrade then drops the table. Outside Production, the downgrade only drops
the table if it's empty: if it records any corrections, it stops with an error and changes nothing, so the record
isn't lost.

Revision ID: 8e163473c042
Revises: 3b5f3dc887bd
Create Date: 2026-12-14 18:30:00.000000

"""

import os
from datetime import date, datetime, time

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "8e163473c042"
down_revision = "3b5f3dc887bd"
branch_labels = None
depends_on = None

TICKET = "REGBACKLOG-512"

PRODUCTION_INSTANCE = "bcrbk9-prod:northamerica-northeast1:strr-db-prod"

# Expiry dates are stored as this time (UTC) on the expiry day
EXPIRY_TIME = time(23, 59, 59)

# Columns copied to registrations_history before a change, as the models' versioning does
HISTORY_COLUMNS = (
    "id, registration_type, registration_number, sbc_account_id, status, start_date, expiry_date, updated_date, "
    "user_id, created, modified, created_by_id, modified_by_id, version, cancelled_date, is_set_aside, noc_status, "
    "reviewer_id, decider_id, provisional_extension_applied, registration_json, registration_tsv"
)

# (registration id, registration number, expiry date under the old rule, expiry date under the current rule),
# listed from Production on 2026-12-14
# fmt: off
LATE_RENEWALS = (
    (49, "PL322379234", "2027-01-21", "2027-03-09"),
    (65, "H522433948", "2027-01-22", "2027-01-23"),
    (70, "H324378813", "2027-01-22", "2027-01-24"),
    (71, "H997050359", "2027-01-22", "2027-01-24"),
    (82, "H550506025", "2027-01-22", "2027-01-24"),
    (89, "H590960117", "2027-01-22", "2027-01-23"),
    (121, "H990789285", "2027-01-22", "2027-01-26"),
    (142, "H226698498", "2027-01-23", "2027-01-27"),
    (145, "H542128527", "2027-01-23", "2027-01-27"),
    (147, "PL728364950", "2027-01-23", "2027-03-03"),
    (152, "H242041353", "2027-01-23", "2027-01-26"),
    (155, "H510652085", "2027-01-23", "2027-01-27"),
    (158, "H141115325", "2027-01-23", "2027-01-26"),
    (160, "H174047053", "2027-01-23", "2027-01-26"),
    (162, "H560726867", "2027-01-23", "2027-01-27"),
    (171, "H643414153", "2027-01-23", "2027-01-27"),
    (172, "H366426618", "2027-01-23", "2027-01-26"),
    (177, "PL137150240", "2027-01-24", "2027-01-28"),
    (185, "H942381605", "2027-01-26", "2027-01-27"),
    (207, "H175426986", "2027-01-27", "2027-01-29"),
    (213, "H085495320", "2027-01-27", "2027-01-28"),
    (218, "H287136889", "2027-01-28", "2027-01-30"),
    (219, "H462444269", "2027-01-28", "2027-01-30"),
    (231, "H124515453", "2027-01-28", "2027-02-02"),
    (239, "H341930584", "2027-01-28", "2027-02-18"),
    (240, "H552660660", "2027-01-28", "2027-01-29"),
    (252, "H116568813", "2027-01-29", "2027-01-31"),
    (262, "H756252203", "2027-01-29", "2027-02-02"),
    (263, "H105818841", "2027-01-29", "2027-02-02"),
    (274, "H982728717", "2027-01-29", "2027-01-30"),
    (301, "H032707187", "2027-01-31", "2027-02-02"),
    (311, "H166216570", "2027-02-02", "2027-02-03"),
    (316, "H766984842", "2027-02-02", "2027-02-03"),
    (372, "H676303775", "2027-02-05", "2027-02-06"),
    (392, "H121906146", "2027-02-06", "2027-03-11"),
    (452, "H745969936", "2027-02-10", "2027-02-13"),
    (495, "H220942466", "2027-02-11", "2027-02-13"),
    (505, "PL964469326", "2027-02-12", "2027-02-18"),
    (520, "H819229403", "2027-02-12", "2027-03-17"),
    (529, "H706197976", "2027-02-13", "2027-02-16"),
    (535, "H715419427", "2027-02-13", "2027-02-16"),
    (539, "H972686152", "2027-02-13", "2027-02-16"),
    (545, "H353220483", "2027-02-17", "2027-02-18"),
    (599, "H080977267", "2027-02-18", "2027-02-19"),
    (616, "H987919385", "2027-02-18", "2027-02-19"),
    (626, "H644504538", "2027-02-18", "2027-02-19"),
    (658, "H505122928", "2027-02-19", "2027-02-20"),
    (863, "H735424144", "2027-02-20", "2027-02-23"),
    (870, "H576745187", "2027-02-20", "2027-02-23"),
    (909, "H127977472", "2027-02-20", "2027-02-25"),
    (993, "H168818403", "2027-02-20", "2027-03-16"),
    (1005, "H819906237", "2027-02-20", "2027-02-23"),
    (1013, "H619532103", "2027-02-20", "2027-02-21"),
    (1040, "H853584458", "2027-02-20", "2027-02-23"),
    (1046, "H942173702", "2027-02-20", "2027-02-23"),
    (1076, "H748006567", "2027-02-20", "2027-02-23"),
    (1213, "H830219316", "2027-02-20", "2027-02-23"),
    (1219, "H320678148", "2027-02-20", "2027-02-23"),
    (1249, "H107854515", "2027-02-20", "2027-02-23"),
    (1291, "H982896819", "2027-02-20", "2027-02-24"),
    (1321, "H695519141", "2027-02-20", "2027-02-23"),
    (1356, "PM521509203", "2027-02-20", "2027-02-23"),
    (1361, "H906240842", "2027-02-20", "2027-02-24"),
    (1370, "H280818531", "2027-02-20", "2027-02-23"),
    (1399, "H413850288", "2027-02-20", "2027-02-23"),
    (1410, "H551825020", "2027-02-20", "2027-03-03"),
    (1477, "PM476891520", "2027-02-20", "2027-02-23"),
    (1484, "H294241505", "2027-02-20", "2027-02-24"),
    (1500, "H142520198", "2027-02-20", "2027-02-25"),
    (1532, "H143867658", "2027-02-20", "2027-02-23"),
    (1563, "H969616010", "2027-02-20", "2027-02-26"),
    (1567, "H583198355", "2027-02-20", "2027-02-23"),
    (1599, "H895321285", "2027-02-20", "2027-02-23"),
    (1611, "H615207897", "2027-02-20", "2027-02-23"),
    (1622, "H637077845", "2027-02-20", "2027-02-23"),
    (1657, "H505516507", "2027-02-20", "2027-02-23"),
    (1663, "H785533819", "2027-02-20", "2027-02-23"),
    (1762, "H526252096", "2027-02-20", "2027-02-23"),
    (1765, "H589953573", "2027-02-20", "2027-03-04"),
    (1772, "H261046292", "2027-02-20", "2027-02-23"),
    (1831, "H859148087", "2027-02-20", "2027-02-24"),
    (1850, "H158375995", "2027-02-20", "2027-03-04"),
    (1865, "H763804602", "2027-02-20", "2027-02-23"),
    (1895, "H467096431", "2027-02-20", "2027-02-24"),
    (1902, "H473524413", "2027-02-20", "2027-02-23"),
    (1925, "H612859606", "2027-02-20", "2027-02-24"),
    (1926, "H830573123", "2027-02-20", "2027-03-06"),
    (1937, "H696224702", "2027-02-20", "2027-02-23"),
    (1980, "H429894332", "2027-02-20", "2027-02-23"),
    (1983, "H513254284", "2027-02-20", "2027-02-24"),
    (2010, "H164443236", "2027-02-20", "2027-02-23"),
    (2025, "PM507804601", "2027-02-20", "2027-02-23"),
    (2030, "H970209469", "2027-02-20", "2027-02-23"),
    (2054, "PM316204802", "2027-02-20", "2027-02-23"),
    (2066, "PM150317861", "2027-02-20", "2027-02-23"),
    (2156, "H490444923", "2027-02-20", "2027-02-23"),
    (2169, "H616829638", "2027-02-20", "2027-02-23"),
    (2189, "H752241040", "2027-02-21", "2027-02-23"),
    (2190, "H761085877", "2027-02-21", "2027-02-23"),
    (2191, "H521641589", "2027-02-21", "2027-02-23"),
    (2210, "H843753342", "2027-02-21", "2027-02-24"),
    (2236, "H379296120", "2027-02-21", "2027-02-23"),
    (2256, "H027181835", "2027-02-21", "2027-02-23"),
    (2296, "H262709222", "2027-02-21", "2027-02-24"),
    (2319, "H310653995", "2027-02-21", "2027-02-23"),
    (2350, "H348943056", "2027-02-21", "2027-02-23"),
    (2492, "H544642005", "2027-02-23", "2027-03-19"),
    (2521, "H610557412", "2027-02-23", "2027-03-02"),
    (2523, "H305350540", "2027-02-23", "2027-03-02"),
    (2528, "H998632570", "2027-02-23", "2027-03-02"),
    (2549, "H619313168", "2027-02-23", "2027-02-25"),
    (2557, "H019761629", "2027-02-23", "2027-02-25"),
    (2648, "H543925641", "2027-02-23", "2027-02-25"),
    (2668, "H886573533", "2027-02-23", "2027-02-24"),
    (2771, "H168267130", "2027-02-23", "2027-02-24"),
    (2867, "H362402537", "2027-02-24", "2027-02-25"),
    (2877, "H061521096", "2027-02-24", "2027-02-26"),
    (2882, "H850481808", "2027-02-24", "2027-02-26"),
    (2894, "H188629840", "2027-02-24", "2027-03-17"),
    (2936, "H121854977", "2027-02-24", "2027-03-04"),
    (2998, "H530402814", "2027-02-24", "2027-02-26"),
    (3003, "PM078646880", "2027-02-24", "2027-02-27"),
    (3032, "H660032887", "2027-02-24", "2027-02-25"),
    (3049, "H858721345", "2027-02-24", "2027-03-09"),
    (3142, "H998271629", "2027-02-24", "2027-02-26"),
    (3179, "H858113454", "2027-02-25", "2027-03-09"),
    (3189, "H633163727", "2027-02-25", "2027-02-27"),
    (3208, "H975882456", "2027-02-25", "2027-02-26"),
    (3246, "H925860704", "2027-02-25", "2027-02-27"),
    (3284, "H362948364", "2027-02-25", "2027-02-26"),
    (3322, "H760214774", "2027-02-25", "2027-03-03"),
    (3424, "H947334557", "2027-02-25", "2027-02-26"),
    (3497, "H275110640", "2027-02-25", "2027-02-26"),
    (3509, "H391308303", "2027-02-25", "2027-02-27"),
    (3511, "H177304238", "2027-02-25", "2027-02-26"),
    (3553, "H187180412", "2027-02-25", "2027-02-27"),
    (3617, "H456502217", "2027-02-25", "2027-02-26"),
    (3643, "H129938847", "2027-02-25", "2027-02-26"),
    (3693, "H914442998", "2027-02-26", "2027-02-27"),
    (3731, "H330222907", "2027-02-26", "2027-02-27"),
    (3751, "H750217399", "2027-02-26", "2027-02-27"),
    (3767, "H085355621", "2027-02-26", "2027-03-04"),
    (3784, "H222564986", "2027-02-26", "2027-02-27"),
    (3793, "H151606866", "2027-02-26", "2027-03-02"),
    (3823, "PM389438426", "2027-02-26", "2027-02-27"),
    (3830, "H472674631", "2027-02-26", "2027-02-27"),
    (3848, "H423590302", "2027-02-26", "2027-02-27"),
    (3858, "H411977272", "2027-02-26", "2027-02-27"),
    (3903, "H880649073", "2027-02-26", "2027-03-03"),
    (3938, "H922526863", "2027-02-26", "2027-03-02"),
    (4151, "H928499145", "2027-02-26", "2027-03-02"),
    (4162, "H703192098", "2027-02-26", "2027-02-27"),
    (4212, "PM537708003", "2027-02-27", "2027-03-04"),
    (4254, "PM701281778", "2027-02-27", "2027-03-02"),
    (4257, "H782265084", "2027-02-27", "2027-03-23"),
    (4261, "H893468845", "2027-02-27", "2027-03-03"),
    (4263, "H566284043", "2027-02-27", "2027-03-03"),
    (4332, "H654456783", "2027-02-27", "2027-03-02"),
    (4357, "H345351744", "2027-02-27", "2027-03-03"),
    (4373, "H421598618", "2027-02-27", "2027-03-02"),
    (4383, "H902792030", "2027-02-27", "2027-03-09"),
    (4393, "PM970029328", "2027-02-27", "2027-03-02"),
    (4430, "PM510079465", "2027-02-27", "2027-03-02"),
    (4463, "H049508181", "2027-02-27", "2027-03-16"),
    (4518, "H794574649", "2027-02-27", "2027-02-28"),
    (4572, "PM283108647", "2027-02-27", "2027-03-02"),
    (4622, "H637849892", "2027-02-27", "2027-03-02"),
    (4660, "H285189519", "2027-02-27", "2027-03-02"),
    (4679, "PM703631563", "2027-02-27", "2027-03-02"),
    (4695, "H918549784", "2027-02-27", "2027-03-02"),
    (4726, "PM612240969", "2027-02-27", "2027-03-02"),
    (4757, "PM156829712", "2027-02-27", "2027-03-02"),
    (4758, "H756725797", "2027-02-27", "2027-03-02"),
    (4782, "H868524821", "2027-02-27", "2027-03-02"),
    (4805, "PM424460429", "2027-02-27", "2027-03-02"),
    (4817, "H778224336", "2027-02-27", "2027-03-02"),
    (4835, "H989193829", "2027-02-27", "2027-03-03"),
    (4836, "H851156279", "2027-02-27", "2027-03-02"),
    (4841, "H067065024", "2027-02-27", "2027-03-03"),
    (4844, "H322485017", "2027-02-27", "2027-03-02"),
    (4859, "PM389587905", "2027-02-27", "2027-03-02"),
    (4880, "H297585523", "2027-02-27", "2027-03-11"),
    (4900, "H355678845", "2027-02-27", "2027-02-28"),
    (4902, "H884308684", "2027-02-27", "2027-03-02"),
    (4910, "H002687822", "2027-02-28", "2027-03-05"),
    (5012, "H876340807", "2027-02-28", "2027-03-02"),
    (5014, "H646775869", "2027-02-28", "2027-03-02"),
    (5044, "H160905467", "2027-02-28", "2027-03-02"),
    (5051, "H282005133", "2027-03-02", "2027-03-06"),
    (5052, "H151580270", "2027-03-02", "2027-03-04"),
    (5053, "H724112947", "2027-03-02", "2027-03-06"),
    (5054, "H692517387", "2027-03-02", "2027-03-06"),
    (5056, "H457642113", "2027-03-02", "2027-03-03"),
    (5062, "H770534869", "2027-03-02", "2027-03-03"),
    (5089, "H948374214", "2027-03-02", "2027-03-05"),
    (5095, "H200514644", "2027-03-02", "2027-03-04"),
    (5103, "H402845126", "2027-03-02", "2027-03-04"),
    (5117, "H938288803", "2027-03-02", "2027-03-03"),
    (5121, "H110148633", "2027-03-02", "2027-03-04"),
    (5130, "H895167688", "2027-03-02", "2027-03-04"),
    (5143, "H087403361", "2027-03-02", "2027-03-04"),
    (5147, "H449588547", "2027-03-02", "2027-03-03"),
    (5152, "H112086038", "2027-03-02", "2027-03-06"),
    (5171, "PM834472098", "2027-03-02", "2027-03-03"),
    (5211, "H124496466", "2027-03-02", "2027-03-04"),
    (5272, "H772877354", "2027-03-02", "2027-03-05"),
    (5273, "H049755372", "2027-03-02", "2027-03-03"),
    (5296, "H962169679", "2027-03-02", "2027-03-09"),
    (5303, "H992887932", "2027-03-02", "2027-03-03"),
    (5320, "PM894596268", "2027-03-02", "2027-03-09"),
    (5321, "H018721145", "2027-03-02", "2027-03-03"),
    (5327, "H271141813", "2027-03-02", "2027-03-09"),
    (5355, "H006219649", "2027-03-03", "2027-03-04"),
    (5361, "H055891341", "2027-03-03", "2027-03-04"),
    (5373, "H383887635", "2027-03-03", "2027-03-20"),
    (5447, "H701744264", "2027-03-04", "2027-03-06"),
    (5448, "H049685457", "2027-03-04", "2027-03-06"),
    (5449, "H514709959", "2027-03-04", "2027-03-06"),
    (5493, "H462485317", "2027-03-04", "2027-03-05"),
    (5503, "H970152008", "2027-03-04", "2027-03-20"),
    (5516, "H940645718", "2027-03-04", "2027-03-18"),
    (5560, "H738317812", "2027-03-04", "2027-03-05"),
    (5569, "H271001404", "2027-03-04", "2027-03-06"),
    (5571, "H191160998", "2027-03-04", "2027-03-05"),
    (5587, "H011893209", "2027-03-04", "2027-03-05"),
    (5651, "PL073599576", "2027-03-05", "2027-03-23"),
    (5652, "H280677369", "2027-03-05", "2027-03-09"),
    (5656, "H467326722", "2027-03-05", "2027-03-09"),
    (5690, "H505765555", "2027-03-05", "2027-03-11"),
    (5715, "H652595000", "2027-03-05", "2027-03-07"),
    (5725, "H492140484", "2027-03-05", "2027-03-06"),
    (5726, "H338875810", "2027-03-05", "2027-03-09"),
    (5802, "H219258565", "2027-03-06", "2027-03-09"),
    (5825, "PM267008032", "2027-03-06", "2027-03-09"),
    (5832, "H149287223", "2027-03-06", "2027-03-09"),
    (5833, "H517503084", "2027-03-06", "2027-03-09"),
    (5836, "H787927659", "2027-03-06", "2027-03-09"),
    (5838, "H165126183", "2027-03-06", "2027-03-09"),
    (5839, "H487209945", "2027-03-06", "2027-03-09"),
    (5841, "H884860340", "2027-03-06", "2027-03-09"),
    (5843, "H451503740", "2027-03-06", "2027-03-09"),
    (5859, "PM152144413", "2027-03-06", "2027-03-10"),
    (5945, "H046573194", "2027-03-09", "2027-03-19"),
    (5988, "H588449953", "2027-03-09", "2027-03-12"),
    (6010, "H208790662", "2027-03-09", "2027-03-16"),
    (6031, "PM571411239", "2027-03-09", "2027-03-10"),
    (6049, "H621196286", "2027-03-10", "2027-03-11"),
    (6069, "H660596143", "2027-03-10", "2027-03-12"),
    (6103, "H121279364", "2027-03-10", "2027-03-11"),
    (6130, "H012105331", "2027-03-10", "2027-03-11"),
    (6132, "H784608023", "2027-03-10", "2027-03-13"),
    (6158, "H485231805", "2027-03-10", "2027-03-11"),
    (6197, "H167615677", "2027-03-10", "2027-03-13"),
    (6207, "H771069918", "2027-03-10", "2027-03-11"),
    (6215, "H375650274", "2027-03-10", "2027-03-11"),
    (6220, "H849612185", "2027-03-10", "2027-03-11"),
    (6236, "H653607794", "2027-03-10", "2027-03-11"),
    (6329, "H462781984", "2027-03-11", "2027-03-12"),
    (6337, "H970075002", "2027-03-11", "2027-03-13"),
    (6373, "H559151019", "2027-03-11", "2027-03-13"),
    (6387, "H344044357", "2027-03-11", "2027-03-12"),
    (6455, "H964983764", "2027-03-11", "2027-03-13"),
    (6461, "H959098699", "2027-03-11", "2027-03-12"),
    (6510, "PM577816099", "2027-03-11", "2027-03-12"),
    (6513, "H808518048", "2027-03-11", "2027-03-12"),
    (6540, "H742865903", "2027-03-11", "2027-03-12"),
    (6541, "H384520148", "2027-03-11", "2027-03-12"),
    (6543, "H945420882", "2027-03-11", "2027-03-12"),
    (6580, "H017533201", "2027-03-11", "2027-03-19"),
    (6595, "H356707437", "2027-03-12", "2027-03-16"),
    (6597, "H413455022", "2027-03-12", "2027-03-16"),
    (6612, "H059319005", "2027-03-12", "2027-03-13"),
    (6641, "H006557694", "2027-03-12", "2027-03-13"),
    (6655, "H390562382", "2027-03-12", "2027-03-16"),
    (6680, "H971030409", "2027-03-12", "2027-03-13"),
    (6688, "H440318037", "2027-03-12", "2027-03-19"),
    (6714, "H589787455", "2027-03-12", "2027-03-13"),
    (6726, "H810509102", "2027-03-12", "2027-03-14"),
    (6759, "H516630161", "2027-03-12", "2027-03-13"),
    (6765, "H959670113", "2027-03-12", "2027-03-16"),
    (6849, "H726546223", "2027-03-12", "2027-03-13"),
    (6869, "H786633296", "2027-03-13", "2027-03-16"),
    (6879, "H921145864", "2027-03-13", "2027-03-16"),
    (6897, "H512415213", "2027-03-13", "2027-03-16"),
    (6912, "H340199118", "2027-03-13", "2027-03-16"),
    (6927, "H576789838", "2027-03-13", "2027-03-16"),
    (6948, "H569183519", "2027-03-13", "2027-03-16"),
    (6981, "H085141060", "2027-03-13", "2027-03-16"),
    (7005, "H317934018", "2027-03-13", "2027-03-18"),
    (7009, "H496867011", "2027-03-13", "2027-03-16"),
    (7052, "H774294874", "2027-03-13", "2027-03-16"),
    (7054, "H203284447", "2027-03-13", "2027-03-16"),
    (7069, "H968438043", "2027-03-13", "2027-03-18"),
    (7083, "H737374473", "2027-03-13", "2027-03-17"),
    (7086, "H509847674", "2027-03-13", "2027-03-16"),
    (7121, "H094618769", "2027-03-14", "2027-03-17"),
    (7179, "H057338568", "2027-03-16", "2027-03-18"),
    (7187, "H631907360", "2027-03-16", "2027-03-18"),
    (7215, "H905417163", "2027-03-16", "2027-03-17"),
    (7249, "H224632610", "2027-03-16", "2027-03-18"),
    (7263, "H890855316", "2027-03-16", "2027-03-17"),
    (7275, "H753427585", "2027-03-16", "2027-03-19"),
    (7280, "H631543830", "2027-03-16", "2027-03-17"),
    (7292, "H586874781", "2027-03-16", "2027-03-18"),
    (7299, "H410398665", "2027-03-16", "2027-03-18"),
    (7301, "H527235121", "2027-03-16", "2027-03-19"),
    (7308, "H761078014", "2027-03-16", "2027-03-17"),
    (7335, "H943173525", "2027-03-16", "2027-03-17"),
    (7353, "H231913713", "2027-03-16", "2027-03-19"),
    (7384, "H955993943", "2027-03-16", "2027-03-17"),
    (7418, "H036929306", "2027-03-16", "2027-03-19"),
    (7423, "H916659000", "2027-03-17", "2027-03-18"),
    (7431, "H399926532", "2027-03-17", "2027-03-19"),
    (7451, "H625897613", "2027-03-17", "2027-03-19"),
    (7498, "H160281476", "2027-03-17", "2027-03-20"),
    (7556, "H000315770", "2027-03-17", "2027-03-23"),
    (7613, "H907644091", "2027-03-17", "2027-03-23"),
    (7633, "H324440850", "2027-03-17", "2027-03-19"),
    (7634, "H566076977", "2027-03-17", "2027-03-20"),
    (7643, "H006256556", "2027-03-17", "2027-03-19"),
    (7644, "H416540012", "2027-03-17", "2027-03-25"),
    (7651, "H263203488", "2027-03-17", "2027-03-19"),
    (7652, "H000298423", "2027-03-17", "2027-03-20"),
    (7685, "H674285214", "2027-03-18", "2027-03-19"),
    (7691, "H043892027", "2027-03-18", "2027-03-23"),
    (7712, "H639293085", "2027-03-18", "2027-03-19"),
    (7727, "H874225798", "2027-03-18", "2027-03-19"),
    (7748, "H299953215", "2027-03-18", "2027-03-20"),
    (7844, "H613474987", "2027-03-18", "2027-03-19"),
    (7845, "H498252702", "2027-03-18", "2027-03-21"),
    (7853, "H380199034", "2027-03-18", "2027-03-20"),
    (7855, "H136902674", "2027-03-18", "2027-03-19"),
    (7868, "H550866752", "2027-03-18", "2027-03-20"),
    (7883, "H074336610", "2027-03-18", "2027-03-24"),
    (7911, "PM431650927", "2027-03-19", "2027-03-23"),
    (7972, "H582948104", "2027-03-19", "2027-03-23"),
    (7985, "H279231608", "2027-03-19", "2027-03-20"),
    (7986, "H806797483", "2027-03-19", "2027-03-20"),
    (7994, "H256799884", "2027-03-19", "2027-03-25"),
    (7996, "H791119416", "2027-03-19", "2027-03-20"),
    (7997, "H921284342", "2027-03-19", "2027-03-20"),
    (8029, "H082663766", "2027-03-19", "2027-03-20"),
    (8040, "H911563482", "2027-03-19", "2027-03-23"),
    (8055, "PM629794515", "2027-03-19", "2027-03-23"),
    (8060, "H369589517", "2027-03-19", "2027-03-20"),
    (8091, "H926850548", "2027-03-19", "2027-03-20"),
    (8094, "H060056015", "2027-03-19", "2027-03-20"),
    (8100, "H676011171", "2027-03-19", "2027-03-20"),
    (8119, "H260101487", "2027-03-19", "2027-03-23"),
    (8132, "H878516393", "2027-03-19", "2027-03-20"),
    (8155, "H806251558", "2027-03-19", "2027-03-20"),
    (8173, "H693728441", "2027-03-19", "2027-03-21"),
    (8174, "H695901361", "2027-03-19", "2027-03-21"),
    (8179, "H170964934", "2027-03-19", "2027-03-23"),
    (8193, "H944798149", "2027-03-19", "2027-03-20"),
    (8205, "H213860405", "2027-03-20", "2027-03-23"),
    (8259, "H798019884", "2027-03-20", "2027-03-23"),
    (8285, "H839667718", "2027-03-20", "2027-03-23"),
    (8286, "H934762450", "2027-03-20", "2027-03-23"),
    (8291, "H669286475", "2027-03-20", "2027-03-23"),
    (8358, "H005333586", "2027-03-20", "2027-03-23"),
    (8385, "H987300287", "2027-03-20", "2027-03-23"),
    (8411, "H467126759", "2027-03-20", "2027-03-23"),
    (8472, "H642324299", "2027-03-23", "2027-03-24"),
    (8473, "H878873921", "2027-03-23", "2027-03-24"),
    (8478, "H190463636", "2027-03-23", "2027-03-25"),
    (8510, "H366713504", "2027-03-23", "2027-03-24"),
    (8515, "H259046323", "2027-03-23", "2027-03-24"),
    (8555, "H236784365", "2027-03-23", "2027-03-25"),
    (8603, "H874100852", "2027-03-23", "2027-03-24"),
    (8605, "H063056776", "2027-03-23", "2027-03-25"),
    (8610, "H268698010", "2027-03-23", "2027-03-24"),
    (8617, "H364138705", "2027-03-23", "2027-03-24"),
    (8619, "H576703234", "2027-03-23", "2027-03-24"),
    (8627, "H009775580", "2027-03-23", "2027-03-25"),
    (8652, "H852744055", "2027-03-23", "2027-03-25"),
    (8679, "H166410174", "2027-03-23", "2027-03-25"),
    (8718, "H882054938", "2027-03-23", "2027-03-24"),
    (8788, "H468608678", "2027-03-23", "2027-03-25"),
    (8815, "H327511648", "2027-03-23", "2027-03-25"),
    (8862, "H024298052", "2027-03-23", "2027-03-24"),
    (8892, "H813023351", "2027-03-23", "2027-03-25"),
    (8956, "H666070439", "2027-03-24", "2027-03-25"),
    (8992, "PM554083595", "2027-03-24", "2027-03-25"),
    (9228, "H378335039", "2027-03-24", "2027-03-25"),
    (9287, "H214433234", "2027-03-24", "2027-03-25"),
)
# fmt: on

# The upgrade records each registration it changes here, and the downgrade puts back only those. migrations/env.py
# keeps autogenerate from proposing to drop it, as no model defines it.
CORRECTIONS_TABLE = "regbacklog_512_expiry_corrections"

CREATE_CORRECTIONS_TABLE = f"""
CREATE TABLE {CORRECTIONS_TABLE} (
    registration_id integer PRIMARY KEY REFERENCES registrations (id),
    old_expiry_date timestamp without time zone NOT NULL,
    new_expiry_date timestamp without time zone NOT NULL,
    version integer NOT NULL,
    corrected_at timestamp without time zone NOT NULL
)
"""

LISTED = """
SELECT r.id, r.registration_number, r.status, r.expiry_date, listed.new_expiry_date,
       r.status <> 'CANCELLED' AND r.expiry_date = listed.old_expiry_date AS qualifies
FROM unnest(CAST(:ids AS integer[]), CAST(:numbers AS text[]),
            CAST(:old_expiry_dates AS timestamp[]), CAST(:new_expiry_dates AS timestamp[]))
     AS listed(id, registration_number, old_expiry_date, new_expiry_date)
JOIN registrations r USING (id, registration_number)
FOR UPDATE OF r
"""

CORRECTED = f"""
SELECT r.id, r.registration_number, r.status, r.expiry_date, c.old_expiry_date AS new_expiry_date,
       r.version = c.version AND r.expiry_date = c.new_expiry_date AS qualifies
FROM {CORRECTIONS_TABLE} c
JOIN registrations r ON r.id = c.registration_id
FOR UPDATE OF r
"""

COPY_TO_HISTORY = f"""
INSERT INTO registrations_history ({HISTORY_COLUMNS}, changed)
SELECT {HISTORY_COLUMNS}, now() AT TIME ZONE 'UTC'
FROM registrations
WHERE id = ANY(CAST(:ids AS integer[]))
"""

SET_EXPIRY = """
UPDATE registrations r
SET expiry_date = moved.expiry_date,
    version = r.version + 1,
    modified = now() AT TIME ZONE 'UTC',
    modified_by_id = NULL
FROM unnest(CAST(:ids AS integer[]), CAST(:expiry_dates AS timestamp[])) AS moved(id, expiry_date)
WHERE r.id = moved.id
"""

RECORD_CORRECTIONS = f"""
INSERT INTO {CORRECTIONS_TABLE} (registration_id, old_expiry_date, new_expiry_date, version, corrected_at)
SELECT r.id, moved.old_expiry_date, r.expiry_date, r.version, now() AT TIME ZONE 'UTC'
FROM unnest(CAST(:ids AS integer[]), CAST(:old_expiry_dates AS timestamp[])) AS moved(id, old_expiry_date)
JOIN registrations r ON r.id = moved.id
"""


def expiry_datetime(day: str) -> datetime:
    """Return the stored expiry time on the given day (YYYY-MM-DD)."""
    return datetime.combine(date.fromisoformat(day), EXPIRY_TIME)


def set_expiry_dates(connection, rows) -> None:
    """Set each row's registration to the row's new_expiry_date, recording the change in registrations_history."""
    ids = [row.id for row in rows]
    connection.execute(sa.text(COPY_TO_HISTORY), {"ids": ids})
    connection.execute(sa.text(SET_EXPIRY), {"ids": ids, "expiry_dates": [row.new_expiry_date for row in rows]})


def split(found) -> tuple[list, list[str]]:
    """Return the rows that qualify, and a description of each one that doesn't."""
    kept = [
        f"{row.id}/{row.registration_number} ({row.status}, expires {row.expiry_date})"
        for row in found
        if not row.qualifies
    ]
    return [row for row in found if row.qualifies], kept


def correct_expiry_dates(connection, corrections) -> tuple[int, list[str]]:
    """Move each listed registration still on its old-rule expiry to its corrected one, and record each change.

    corrections holds (id, registration number, old-rule expiry date, corrected expiry date). Returns the number
    changed, and a description of each listed registration that was kept as it is.
    """
    params = {
        "ids": [correction[0] for correction in corrections],
        "numbers": [correction[1] for correction in corrections],
        "old_expiry_dates": [expiry_datetime(correction[2]) for correction in corrections],
        "new_expiry_dates": [expiry_datetime(correction[3]) for correction in corrections],
    }
    found = connection.execute(sa.text(LISTED), params).all()
    to_change, kept = split(found)
    missing = {correction[0] for correction in corrections} - {row.id for row in found}
    kept += [f"{registration_id} (not found)" for registration_id in sorted(missing)]
    if to_change:
        set_expiry_dates(connection, to_change)
        record = {"ids": [row.id for row in to_change], "old_expiry_dates": [row.expiry_date for row in to_change]}
        connection.execute(sa.text(RECORD_CORRECTIONS), record)
    return len(to_change), kept


def undo_corrections(connection) -> tuple[int, int, list[str]]:
    """Put back the old-rule expiry of each recorded registration that hasn't changed since it was corrected.

    Returns the number put back, the number recorded, and a description of each recorded registration kept as it is.
    """
    found = connection.execute(sa.text(CORRECTED)).all()
    to_change, kept = split(found)
    if to_change:
        set_expiry_dates(connection, to_change)
    return len(to_change), len(found), kept


def running_in_production() -> bool:
    """Return True if the migration job is connected to the Production Cloud SQL instance."""
    connector = os.getenv("CLOUDSQL_INSTANCE_CONNECTION_NAME", "").strip()
    socket_path = os.getenv("DATABASE_UNIX_SOCKET", "").rstrip("/")
    return connector == PRODUCTION_INSTANCE or socket_path.endswith(f"/cloudsql/{PRODUCTION_INSTANCE}")


def report(direction: str, changed: int, total: int, kept: list[str]) -> None:
    """Print the outcome: the migration job's logs only show stdout, not logging."""
    print(f"{TICKET} {direction}: changed the expiry date of {changed} of {total} registrations", flush=True)
    if kept:
        print(f"{TICKET} {direction}: kept {len(kept)} registrations for follow-up: {', '.join(kept)}", flush=True)


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text(CREATE_CORRECTIONS_TABLE))
    if not running_in_production():
        print(f"{TICKET} upgrade: not Production, so no expiry dates changed", flush=True)
        return
    changed, kept = correct_expiry_dates(connection, LATE_RENEWALS)
    report("upgrade", changed, len(LATE_RENEWALS), kept)


def downgrade():
    # Put back the old-rule expiry dates of the registrations the upgrade changed, unless they've changed since
    connection = op.get_bind()
    if running_in_production():
        changed, recorded, kept = undo_corrections(connection)
        report("downgrade", changed, recorded, kept)
    else:
        recorded = connection.execute(sa.text(f"SELECT count(*) FROM {CORRECTIONS_TABLE}")).scalar()
        if recorded:
            # Dropping the table would lose the record of corrections that this run can't undo
            raise RuntimeError(
                f"{TICKET} downgrade: {CORRECTIONS_TABLE} records {recorded} corrections, but this isn't recognised as "
                "Production, so they can't be undone here. Nothing was changed. Run the downgrade in the Production "
                "migration job."
            )
        print(f"{TICKET} downgrade: not Production, so no expiry dates changed", flush=True)
    connection.execute(sa.text(f"DROP TABLE {CORRECTIONS_TABLE}"))
