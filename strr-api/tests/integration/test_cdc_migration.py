# Copyright © 2026 Province of British Columbia
#
# Licensed under the BSD 3 Clause License, (the "License");
# you may not use this file except in compliance with the License.
# The template for the license can be found here
#    https://opensource.org/license/bsd-3-clause/
#
# Redistribution and use in source and binary forms, with or without modification,
# are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# 3. Neither the name of the copyright holder nor the names of its contributors
#    may be used to endorse or promote products derived from this software
#    without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS “AS IS”
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
# THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.
"""Integration tests for Alembic migration c4d5e6f7a8b9 swap, recovery, and offline SQL."""

import io
from contextlib import redirect_stdout

import pytest
from alembic import command as alembic_cmd
from sqlalchemy import text

from strr_api.models import User, db


def _get_reg_num_index_state(conn):
    """Return (indisvalid, indisunique) for ix_registrations_registration_number or None."""
    row = conn.execute(text("""
            SELECT i.indisvalid, i.indisunique
            FROM pg_index i
            JOIN pg_class c ON c.oid = i.indexrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = ANY(current_schemas(false))
              AND c.relname = 'ix_registrations_registration_number'
            """)).fetchone()
    return (bool(row[0]), bool(row[1])) if row is not None else None


def _list_leftover_temp_indexes(conn):
    """Return any __new or __old temporary indexes still present in visible schemas."""
    return conn.execute(text("""
            SELECT c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = ANY(current_schemas(false))
              AND (c.relname LIKE '%__new' OR c.relname LIKE '%__old')
            """)).fetchall()


def _seed_non_unique_with_duplicates(conn) -> int:
    """Replace unique index with non-unique copy, seed duplicate rows, and reset Alembic version."""
    uid = conn.execute(text("""
            INSERT INTO users (username, sub, iss, idp_userid)
            VALUES ('mig-dup-user', 'mig-dup-sub', 'mig-dup-iss', 'mig-dup-idp')
            RETURNING id
            """)).scalar()
    conn.execute(text("DROP INDEX ix_registrations_registration_number"))
    conn.execute(text("CREATE INDEX ix_registrations_registration_number ON registrations (registration_number)"))
    conn.execute(
        text("""
            INSERT INTO registrations
                (registration_number, registration_type, status, sbc_account_id, updated_date, user_id,
                 start_date, expiry_date, version)
            VALUES
                ('MIG-DUP-01', 'HOST', 'ACTIVE', 998001, NOW(), :uid, NOW(), NOW(), 1),
                ('MIG-DUP-01', 'HOST', 'ACTIVE', 998002, NOW(), :uid, NOW(), NOW(), 1)
            """),
        {"uid": uid},
    )
    conn.execute(text("UPDATE alembic_version SET version_num = 'f83e152d66ce'"))
    return uid


def _restore_head_migration(db_engine, migrate_cfg, temp_user_id: int | None) -> None:
    """Clean temporary rows/indexes and restore Alembic head with a valid unique index."""
    db.session.remove()
    with db_engine.begin() as conn:
        conn.execute(text("DELETE FROM registrations WHERE registration_number = 'MIG-DUP-01'"))
        if temp_user_id is not None:
            conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": temp_user_id})
        else:
            conn.execute(text("DELETE FROM users WHERE sub = 'mig-dup-sub'"))
        for suffix in ("__new", "__old"):
            conn.execute(text(f"DROP INDEX IF EXISTS ix_registrations_registration_number{suffix}"))
    alembic_cmd.upgrade(migrate_cfg, "head")
    with db_engine.connect() as conn:
        if _get_reg_num_index_state(conn) != (True, True):
            with db_engine.begin() as fix_conn:
                fix_conn.execute(text("DROP INDEX IF EXISTS ix_registrations_registration_number"))
                fix_conn.execute(text("UPDATE alembic_version SET version_num = 'f83e152d66ce'"))
            alembic_cmd.upgrade(migrate_cfg, "head")
    assert User.query.filter_by(sub="mig-dup-sub").first() is None
    db.session.remove()


def test_cdc_migration_offline_sql_generation(app):
    """Verify offline (--sql) upgrade and downgrade emit concurrent DDL without querying pg_index."""
    with app.app_context():
        db.session.remove()
        migrate_cfg = app.extensions["migrate"].migrate.get_config()
        sql_buf = io.StringIO()
        with redirect_stdout(sql_buf):
            alembic_cmd.upgrade(migrate_cfg, "f83e152d66ce:c4d5e6f7a8b9", sql=True)
            alembic_cmd.downgrade(migrate_cfg, "c4d5e6f7a8b9:f83e152d66ce", sql=True)
        sql_out = sql_buf.getvalue()
        assert "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS ix_registrations_registration_number" in sql_out
        assert "DROP INDEX CONCURRENTLY IF EXISTS ix_registrations_registration_number" in sql_out


def test_cdc_migration_swap_recovery_duplicate_guard_and_roundtrip(app, db_engine):
    """Verify invalid rebuild, duplicate pre-check, __new/__old swap & recovery, and downgrade round-trip."""
    temp_user_id = None
    with app.app_context():
        db.session.remove()
        migrate_cfg = app.extensions["migrate"].migrate.get_config()
        try:
            # 1) Invalid leftover index recovers cleanly on re-upgrade.
            with db_engine.begin() as conn:
                conn.execute(text("""
                        UPDATE pg_index SET indisvalid = false
                        WHERE indexrelid = 'ix_registrations_registration_number'::regclass
                        """))
                conn.execute(text("UPDATE alembic_version SET version_num = 'f83e152d66ce'"))
            alembic_cmd.upgrade(migrate_cfg, "head")
            with db_engine.connect() as conn:
                assert _get_reg_num_index_state(conn) == (True, True)

            # 2) Valid non-unique index + duplicate registration_number raises and keeps live index intact.
            with db_engine.begin() as conn:
                temp_user_id = _seed_non_unique_with_duplicates(conn)
            with pytest.raises(RuntimeError, match="Cannot create unique index ix_registrations_registration_number"):
                alembic_cmd.upgrade(migrate_cfg, "head")

            # 3) Non-unique live index + invalid leftover __new rebuilds __new, swaps, and removes __old/__new.
            with db_engine.begin() as conn:
                assert _get_reg_num_index_state(conn) == (True, False)
                conn.execute(text("DELETE FROM registrations WHERE registration_number = 'MIG-DUP-01'"))
                conn.execute(
                    text(
                        "CREATE INDEX ix_registrations_registration_number__new ON registrations (registration_number)"
                    )
                )
                conn.execute(text("""
                        UPDATE pg_index SET indisvalid = false
                        WHERE indexrelid = 'ix_registrations_registration_number__new'::regclass
                        """))
            alembic_cmd.upgrade(migrate_cfg, "head")

            # 4) Interrupted mid-swap recovery (__old non-unique + valid unique __new).
            with db_engine.begin() as conn:
                assert _get_reg_num_index_state(conn) == (True, True)
                conn.execute(
                    text(
                        "ALTER INDEX ix_registrations_registration_number "
                        "RENAME TO ix_registrations_registration_number__new"
                    )
                )
                conn.execute(
                    text(
                        "CREATE INDEX ix_registrations_registration_number__old ON registrations (registration_number)"
                    )
                )
                conn.execute(text("UPDATE alembic_version SET version_num = 'f83e152d66ce'"))
            alembic_cmd.upgrade(migrate_cfg, "head")

            # 5) Clean downgrade -> upgrade round-trip and assert no __new/__old leftovers remain.
            alembic_cmd.downgrade(migrate_cfg, "f83e152d66ce")
            alembic_cmd.upgrade(migrate_cfg, "head")
            with db_engine.connect() as conn:
                assert _get_reg_num_index_state(conn) == (True, True)
                assert not _list_leftover_temp_indexes(conn)
        finally:
            _restore_head_migration(db_engine, migrate_cfg, temp_user_id)
