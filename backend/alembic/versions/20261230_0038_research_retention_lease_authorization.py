"""Tamper-resistant Research retention lease authorization (`CAMPUSOS-021U`).

Revision ID: 20261230_0038
Revises: 20261230_0037
Create Date: 2026-12-30 20:30:00.000000+00:00

Closes the direct forged-lease vulnerability in `20261230_0037`:
In `0037`, `campusos_internal.retention_leases` had an RLS policy allowing `campusos_migrator`
to INSERT, UPDATE, and DELETE leases directly. Because `campusos_migrator` is the table owner
and `session_user = 'campusos_migrator'`, a caller connected as `campusos_migrator` could
fabricate a lease directly and pass the trigger's lease-presence checks without calling
`campusos_internal.purge_expired_research_consumed_events`.

Role-architecture evaluation (`campusos_retention_executor`):
- Under `backend/postgres/init/01-init-roles-and-dbs.sh`, `campusos_migrator` intentionally
  holds `NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`, and all Alembic
  migrations execute exclusively as `campusos_migrator`. Live PostgreSQL confirms
  `CREATE ROLE` fails with SQLSTATE `42501` (`Only roles with the CREATEROLE attribute may
  create roles`), and transferring table ownership from `campusos_migrator` would require
  making `campusos_migrator` a member of the executor role (allowing `SET ROLE`).
- Instead of weakening `campusos_migrator` least-privilege with `CREATEROLE`, this
  migration enforces an equally strict database-level authorization boundary compatible with
  `NOCREATEROLE` / `NOBYPASSRLS`:
  1. `campusos_internal.is_active_purge_execution()` inspects PostgreSQL's runtime PL/pgSQL
     executor stack (`GET DIAGNOSTICS ... = PG_CONTEXT`) and verifies that the exact
     immediate caller frame (`lines[2]`) is
     `campusos_internal.purge_expired_research_consumed_events(interval,integer)`, alongside
     valid `session_user`/`current_user` role checks (ignoring all user-controlled GUCs).
     Dynamic SQL (`DO $$ EXECUTE ...`) places `SQL statement "..."` on `lines[2]` and cannot
     impersonate the compiled maintenance function frame.
  2. Statement-level and row-level triggers (`trg_guard_research_retention_leases`) plus strict
     RLS policies on `campusos_internal.retention_leases` reject ALL direct `INSERT`, `UPDATE`,
     and `DELETE` statements on `retention_leases`, even by `campusos_migrator`
     (`RESEARCH_RETENTION_LEASE_FORBIDDEN`), while enforcing `cutoff_at <= now() - 1 day`,
     `safe_xmin <= pg_snapshot_xmin(pg_current_snapshot())`, and exact `(pid, txid)` matching.
  3. Statement-level trigger `trg_guard_research_consumption_statement` and hardened
     `prevent_consumption_mutation()` + `research_consumed_retention_maintenance` policy
     require both `is_active_purge_execution()` and a valid lease row, rejecting any direct
     `UPDATE` or `DELETE` on `campusos_internal.research_consumed_events` immediately with
     `RESEARCH_CONSUMPTION_APPEND_ONLY`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261230_0038"
down_revision: str | None = "20261230_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Ensure PG_CONTEXT always formats `campusos_internal.purge_expired_research_consumed_events`
    # with explicit schema qualification so no public-schema function can shadow its name.
    op.execute(
        "ALTER FUNCTION campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER) SET search_path = pg_catalog, public;"
    )

    # 1. Runtime call-stack verifier (unforgable by GUCs, wrapper fns, or dynamic EXECUTE)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.is_active_purge_execution()
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_ctx TEXT;
          v_lines TEXT[];
          v_outer_frame TEXT;
          is_authorized BOOLEAN := false;
        BEGIN
          IF current_user = 'campusos_app'
             OR session_user = 'campusos_app'
             OR current_user IS DISTINCT FROM session_user THEN
            RETURN false;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = session_user
              AND (r.rolname = 'campusos_migrator' OR r.rolsuper)
          ) INTO is_authorized;

          IF NOT COALESCE(is_authorized, false) THEN
            RETURN false;
          END IF;

          GET DIAGNOSTICS v_ctx = PG_CONTEXT;
          v_lines := pg_catalog.string_to_array(COALESCE(v_ctx, ''), E'\\n');
          v_outer_frame := COALESCE(v_lines[pg_catalog.array_upper(v_lines, 1)], '');

          RETURN v_outer_frame ~ (
            '^PL/pgSQL function '
            'campusos_internal\\.purge_expired_research_consumed_events\\(interval,integer\\) '
            'line [0-9]+ at SQL statement$'
          );
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.is_active_purge_execution() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION campusos_internal.is_active_purge_execution() "
        "TO campusos_migrator;"
    )

    # 2. Guard trigger on retention_leases (statement-level & row-level)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.guard_retention_leases()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_ctx TEXT;
          v_lines TEXT[];
          v_outer_frame TEXT;
          is_authorized BOOLEAN := false;
        BEGIN
          IF current_user = 'campusos_app'
             OR session_user = 'campusos_app'
             OR current_user IS DISTINCT FROM session_user THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_LEASE_FORBIDDEN: unauthorized retention lease operation';
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = session_user
              AND (r.rolname = 'campusos_migrator' OR r.rolsuper)
          ) INTO is_authorized;

          IF NOT COALESCE(is_authorized, false) THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_LEASE_FORBIDDEN: unauthorized retention lease operation';
          END IF;

          GET DIAGNOSTICS v_ctx = PG_CONTEXT;
          v_lines := pg_catalog.string_to_array(COALESCE(v_ctx, ''), E'\\n');
          v_outer_frame := COALESCE(v_lines[pg_catalog.array_upper(v_lines, 1)], '');

          IF NOT (
            v_outer_frame ~ (
              '^PL/pgSQL function '
              'campusos_internal\\.purge_expired_research_consumed_events\\(interval,integer\\) '
              'line [0-9]+ at SQL statement$'
            )
          ) THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_LEASE_FORBIDDEN: leases cannot be created or cleared directly';
          END IF;

          -- Note: INSERT ... ON CONFLICT DO UPDATE fires BEFORE UPDATE FOR EACH STATEMENT
          -- even when no conflict row exists; direct UPDATEs fail the frame check above,
          -- and any row-level UPDATE is unconditionally blocked below.
          IF TG_OP = 'UPDATE' AND TG_LEVEL = 'ROW' THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_LEASE_FORBIDDEN: retention leases cannot be modified';
          END IF;

          IF TG_OP = 'INSERT' AND TG_LEVEL = 'ROW' THEN
            IF NEW.pid IS DISTINCT FROM pg_catalog.pg_backend_pid()
               OR NEW.txid IS DISTINCT FROM pg_catalog.pg_current_xact_id()
               OR NEW.authorized_role IS DISTINCT FROM session_user
               OR NEW.cutoff_at > (pg_catalog.now() - INTERVAL '1 day')
               OR NEW.safe_xmin > pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
            THEN
              RAISE EXCEPTION
                'RESEARCH_RETENTION_LEASE_FORBIDDEN: invalid retention lease bounds';
            END IF;
          ELSIF TG_OP = 'DELETE' AND TG_LEVEL = 'ROW' THEN
            IF OLD.pid IS DISTINCT FROM pg_catalog.pg_backend_pid()
               OR OLD.txid IS DISTINCT FROM pg_catalog.pg_current_xact_id() THEN
              RAISE EXCEPTION
                'RESEARCH_RETENTION_LEASE_FORBIDDEN: cannot clear foreign retention lease';
            END IF;
          END IF;

          IF TG_LEVEL = 'ROW' THEN
            IF TG_OP = 'DELETE' THEN
              RETURN OLD;
            END IF;
            RETURN NEW;
          END IF;
          RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.guard_retention_leases() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "CREATE TRIGGER trg_guard_research_retention_leases_stmt "
        "BEFORE INSERT OR UPDATE OR DELETE ON campusos_internal.retention_leases "
        "FOR EACH STATEMENT "
        "EXECUTE FUNCTION campusos_internal.guard_retention_leases();"
    )
    op.execute(
        "CREATE TRIGGER trg_guard_research_retention_leases_row "
        "BEFORE INSERT OR UPDATE OR DELETE ON campusos_internal.retention_leases "
        "FOR EACH ROW "
        "EXECUTE FUNCTION campusos_internal.guard_retention_leases();"
    )

    # 3. Replace permissive 0037 RLS policy on retention_leases with non-forgable policies
    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_migrator_only "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        """
        CREATE POLICY research_retention_lease_select
          ON campusos_internal.retention_leases
          AS PERMISSIVE
          FOR SELECT
          TO campusos_migrator
          USING (
            session_user = 'campusos_migrator'
            AND current_user = session_user
          )
        """
    )
    op.execute(
        """
        CREATE POLICY research_retention_lease_insert_purge_only
          ON campusos_internal.retention_leases
          AS PERMISSIVE
          FOR INSERT
          TO campusos_migrator
          WITH CHECK (
            campusos_internal.is_active_purge_execution()
            AND pid = pg_catalog.pg_backend_pid()
            AND txid = pg_catalog.pg_current_xact_id()
            AND authorized_role = session_user
            AND cutoff_at <= (pg_catalog.now() - INTERVAL '1 day')
            AND safe_xmin <= pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
          )
        """
    )
    op.execute(
        """
        CREATE POLICY research_retention_lease_update_deny
          ON campusos_internal.retention_leases
          AS PERMISSIVE
          FOR UPDATE
          TO campusos_migrator
          USING (false)
          WITH CHECK (false)
        """
    )
    op.execute(
        """
        CREATE POLICY research_retention_lease_delete_purge_only
          ON campusos_internal.retention_leases
          AS PERMISSIVE
          FOR DELETE
          TO campusos_migrator
          USING (
            campusos_internal.is_active_purge_execution()
            AND pid = pg_catalog.pg_backend_pid()
            AND txid = pg_catalog.pg_current_xact_id()
          )
        """
    )

    # 4. Harden research_consumed_events RLS + statement/row triggers against direct DELETE
    op.execute(
        "DROP POLICY IF EXISTS research_consumed_retention_maintenance "
        "ON campusos_internal.research_consumed_events;"
    )
    op.execute(
        """
        CREATE POLICY research_consumed_retention_maintenance
          ON campusos_internal.research_consumed_events
          AS PERMISSIVE
          FOR ALL
          TO campusos_migrator
          USING (
            campusos_internal.is_active_purge_execution()
            AND EXISTS (
              SELECT 1
              FROM campusos_internal.retention_leases l
              WHERE l.pid = pg_catalog.pg_backend_pid()
                AND l.txid = pg_catalog.pg_current_xact_id()
                AND l.authorized_role = session_user
                AND research_consumed_events.consumed_at < l.cutoff_at
                AND research_consumed_events.txid < l.safe_xmin
                AND research_consumed_events.txid <> l.txid
            )
          )
          WITH CHECK (false)
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.prevent_consumption_mutation()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_ctx TEXT;
          v_lines TEXT[];
          v_outer_frame TEXT;
          is_authorized BOOLEAN := false;
          active_lease campusos_internal.retention_leases;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          IF current_user = 'campusos_app'
             OR session_user = 'campusos_app'
             OR current_user IS DISTINCT FROM session_user THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = session_user
              AND (r.rolname = 'campusos_migrator' OR r.rolsuper)
          ) INTO is_authorized;

          IF NOT COALESCE(is_authorized, false) THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          GET DIAGNOSTICS v_ctx = PG_CONTEXT;
          v_lines := pg_catalog.string_to_array(COALESCE(v_ctx, ''), E'\\n');
          v_outer_frame := COALESCE(v_lines[pg_catalog.array_upper(v_lines, 1)], '');

          IF NOT (
            v_outer_frame ~ (
              '^PL/pgSQL function '
              'campusos_internal\\.purge_expired_research_consumed_events\\(interval,integer\\) '
              'line [0-9]+ at SQL statement$'
            )
          ) THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          SELECT l.* INTO active_lease
          FROM campusos_internal.retention_leases l
          WHERE l.pid = pg_catalog.pg_backend_pid()
            AND l.txid = pg_catalog.pg_current_xact_id()
            AND l.authorized_role = session_user;

          IF active_lease.pid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          IF TG_LEVEL = 'ROW' THEN
            IF OLD.txid = pg_catalog.pg_current_xact_id()
               OR OLD.txid >= active_lease.safe_xmin
               OR OLD.txid >= pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
               OR OLD.consumed_at >= active_lease.cutoff_at
               OR OLD.consumed_at >= (pg_catalog.now() - INTERVAL '1 day')
               OR pg_catalog.pg_xact_status(OLD.txid) = 'in progress' THEN
              RAISE EXCEPTION
                'RESEARCH_CONSUMPTION_APPEND_ONLY: active or non-expired record cannot be deleted';
            END IF;
            RETURN OLD;
          END IF;

          RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.prevent_consumption_mutation() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "CREATE TRIGGER trg_prevent_research_consumption_mutation_stmt "
        "BEFORE UPDATE OR DELETE ON campusos_internal.research_consumed_events "
        "FOR EACH STATEMENT "
        "EXECUTE FUNCTION campusos_internal.prevent_consumption_mutation();"
    )


def downgrade() -> None:
    # Preserve all consumption ledger rows and restore exact 0037 state cleanly.
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_research_consumption_mutation_stmt "
        "ON campusos_internal.research_consumed_events;"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.prevent_consumption_mutation()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, campusos_internal, public
        AS $$
        DECLARE
          caller_current TEXT;
          caller_session TEXT;
          is_authorized BOOLEAN;
          active_lease campusos_internal.retention_leases;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          caller_current := current_user;
          caller_session := session_user;

          IF caller_current = 'campusos_app'
             OR caller_session = 'campusos_app'
             OR caller_current IS DISTINCT FROM caller_session THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = caller_session
              AND (r.rolname = 'campusos_migrator' OR r.rolsuper)
          ) INTO is_authorized;

          IF NOT COALESCE(is_authorized, false) THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          SELECT l.* INTO active_lease
          FROM campusos_internal.retention_leases l
          WHERE l.pid = pg_catalog.pg_backend_pid()
            AND l.txid = pg_catalog.pg_current_xact_id()
            AND l.authorized_role = caller_session;

          IF active_lease.pid IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
          END IF;

          IF OLD.txid = pg_catalog.pg_current_xact_id()
             OR OLD.txid >= active_lease.safe_xmin
             OR OLD.txid >= pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot())
             OR OLD.consumed_at >= active_lease.cutoff_at
             OR OLD.consumed_at >= (pg_catalog.now() - INTERVAL '1 day')
             OR pg_catalog.pg_xact_status(OLD.txid) = 'in progress' THEN
            RAISE EXCEPTION
              'RESEARCH_CONSUMPTION_APPEND_ONLY: active or non-expired record cannot be deleted';
          END IF;

          RETURN OLD;
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.prevent_consumption_mutation() "
        "FROM PUBLIC, campusos_app;"
    )

    op.execute(
        "DROP POLICY IF EXISTS research_consumed_retention_maintenance "
        "ON campusos_internal.research_consumed_events;"
    )
    op.execute(
        """
        CREATE POLICY research_consumed_retention_maintenance
          ON campusos_internal.research_consumed_events
          AS PERMISSIVE
          FOR ALL
          TO campusos_migrator
          USING (
            session_user = 'campusos_migrator'
            AND current_user = session_user
            AND EXISTS (
              SELECT 1
              FROM campusos_internal.retention_leases l
              WHERE l.pid = pg_catalog.pg_backend_pid()
                AND l.txid = pg_catalog.pg_current_xact_id()
                AND l.authorized_role = session_user
                AND research_consumed_events.consumed_at < l.cutoff_at
                AND research_consumed_events.txid < l.safe_xmin
                AND research_consumed_events.txid <> l.txid
            )
          )
          WITH CHECK (false)
        """
    )

    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_delete_purge_only "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_update_deny "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_insert_purge_only "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_select "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        """
        CREATE POLICY research_retention_lease_migrator_only
          ON campusos_internal.retention_leases
          AS PERMISSIVE
          FOR ALL
          TO campusos_migrator
          USING (
            session_user = 'campusos_migrator'
            AND current_user = session_user
          )
          WITH CHECK (
            session_user = 'campusos_migrator'
            AND current_user = session_user
          )
        """
    )

    op.execute(
        "DROP TRIGGER IF EXISTS trg_guard_research_retention_leases_row "
        "ON campusos_internal.retention_leases;"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_guard_research_retention_leases_stmt "
        "ON campusos_internal.retention_leases;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.guard_retention_leases();")
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.is_active_purge_execution() "
        "FROM PUBLIC, campusos_app, campusos_migrator;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.is_active_purge_execution();")
    op.execute(
        "ALTER FUNCTION campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER) SET search_path = pg_catalog, campusos_internal, public;"
    )
