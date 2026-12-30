"""Restricted retention and batched cleanup for Research consumption ledger (`CAMPUSOS-021T`).

Revision ID: 20261230_0037
Revises: 20261228_0036
Create Date: 2026-12-30 19:00:00.000000+00:00

Implements an explicit, operator-triggered retention policy (default 30 days, minimum
safety floor 1 day) for `campusos_internal.research_consumed_events` without weakening
event-consumption integrity, FORCE RLS, least-privilege grants, or append-only guarantees.

Authorization & security model:
- `campusos_internal` schema, `research_consumed_events`, `retention_leases`, and
  `purge_expired_research_consumed_events(INTERVAL, INTEGER)` remain owned by
  `campusos_migrator` (`NOBYPASSRLS`) with ZERO grants to `PUBLIC` or `campusos_app`.
- `campusos_internal.purge_expired_research_consumed_events` is `SECURITY INVOKER`
  (never `SECURITY DEFINER`), verifies both `current_user` and `session_user` directly
  from PostgreSQL role metadata (`campusos_migrator` or `rolsuper`), rejects `campusos_app`,
  rejects nested role switches (`current_user IS DISTINCT FROM session_user`), and ignores
  all custom user-controlled GUCs.
- Ordinary direct `UPDATE` and `DELETE` remain blocked by
  `trg_prevent_research_consumption_mutation` (`RESEARCH_CONSUMPTION_APPEND_ONLY`) even for
  `campusos_migrator`. Only the restricted maintenance function records a short-lived
  transaction-scoped row in `campusos_internal.retention_leases` (`pid`, `txid`,
  `cutoff_at`, `safe_xmin`) and removes it immediately after the bounded
  `FOR UPDATE SKIP LOCKED` batch delete.
- Both the `DELETE` predicate and the append-only trigger enforce
  `txid < pg_snapshot_xmin(pg_current_snapshot())`, `txid <> pg_current_xact_id()`, and
  `pg_xact_status(txid) IS DISTINCT FROM 'in progress'`, guaranteeing active or in-flight
  transactions are never modified or blocked.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261230_0037"
down_revision: str | None = "20261228_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Retention index for efficient bounded chronological purges
    op.execute(
        "CREATE INDEX ix_res_cons_consumed_at_txid "
        "ON campusos_internal.research_consumed_events (consumed_at, txid);"
    )

    # 2. Private maintenance lease ledger (unreadable/unwritable by PUBLIC & campusos_app)
    op.execute(
        """
        CREATE TABLE campusos_internal.retention_leases (
          pid INTEGER NOT NULL,
          txid xid8 NOT NULL,
          authorized_role NAME NOT NULL,
          cutoff_at TIMESTAMPTZ NOT NULL,
          safe_xmin xid8 NOT NULL,
          granted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT pk_research_retention_leases PRIMARY KEY (pid, txid)
        )
        """
    )
    op.execute("REVOKE ALL ON TABLE campusos_internal.retention_leases FROM PUBLIC, campusos_app;")
    op.execute("ALTER TABLE campusos_internal.retention_leases ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE campusos_internal.retention_leases FORCE ROW LEVEL SECURITY;")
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

    # 3. Scoped RLS visibility strictly during active authorized retention cleanup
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

    # 4. Harden BEFORE UPDATE OR DELETE trigger: UPDATE always blocked; DELETE permitted only
    #    for expired committed rows below active snapshot xmin under a valid maintenance lease.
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

    # 5. Restricted batched retention purge function (SECURITY INVOKER, zero GUC trust)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.purge_expired_research_consumed_events(
          p_retention INTERVAL DEFAULT INTERVAL '30 days',
          p_batch_size INTEGER DEFAULT 1000
        )
        RETURNS INTEGER
        LANGUAGE plpgsql
        SECURITY INVOKER
        SET search_path = pg_catalog, campusos_internal, public
        AS $$
        DECLARE
          caller_current TEXT;
          caller_session TEXT;
          is_authorized BOOLEAN;
          v_cutoff TIMESTAMPTZ;
          v_safe_xmin xid8;
          v_pid INTEGER;
          v_txid xid8;
          v_deleted INTEGER := 0;
        BEGIN
          caller_current := current_user;
          caller_session := session_user;

          IF caller_current = 'campusos_app' OR caller_session = 'campusos_app' THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_FORBIDDEN: application role cannot purge consumption ledger';
          END IF;

          IF caller_current IS DISTINCT FROM caller_session THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_FORBIDDEN: cleanup cannot execute under role switch';
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = caller_session
              AND (r.rolname = 'campusos_migrator' OR r.rolsuper)
          ) INTO is_authorized;

          IF NOT COALESCE(is_authorized, false) THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_FORBIDDEN: role % cannot purge consumption ledger',
              caller_session;
          END IF;

          IF p_retention IS NULL OR p_retention < INTERVAL '1 day' THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_INVALID: retention interval must be at least 1 day';
          END IF;

          IF p_batch_size IS NULL OR p_batch_size < 1 OR p_batch_size > 50000 THEN
            RAISE EXCEPTION
              'RESEARCH_RETENTION_INVALID: batch_size must be between 1 and 50000';
          END IF;

          PERFORM pg_catalog.pg_advisory_xact_lock(
            pg_catalog.hashtext('campusos_internal.research_consumed_events.retention')
          );

          v_cutoff := pg_catalog.now() - p_retention;
          v_safe_xmin := pg_catalog.pg_snapshot_xmin(pg_catalog.pg_current_snapshot());
          v_pid := pg_catalog.pg_backend_pid();
          v_txid := pg_catalog.pg_current_xact_id();

          INSERT INTO campusos_internal.retention_leases (
            pid, txid, authorized_role, cutoff_at, safe_xmin
          )
          VALUES (v_pid, v_txid, caller_session, v_cutoff, v_safe_xmin)
          ON CONFLICT (pid, txid) DO UPDATE
            SET authorized_role = EXCLUDED.authorized_role,
                cutoff_at = LEAST(
                  campusos_internal.retention_leases.cutoff_at, EXCLUDED.cutoff_at
                ),
                safe_xmin = LEAST(
                  campusos_internal.retention_leases.safe_xmin, EXCLUDED.safe_xmin
                );

          BEGIN
            WITH doomed AS (
              SELECT e.txid, e.event_kind, e.event_id
              FROM campusos_internal.research_consumed_events e
              WHERE e.consumed_at < v_cutoff
                AND e.txid <> v_txid
                AND e.txid < v_safe_xmin
                AND pg_catalog.pg_xact_status(e.txid) IS DISTINCT FROM 'in progress'
              ORDER BY e.consumed_at ASC, e.txid ASC, e.event_kind ASC, e.event_id ASC
              LIMIT p_batch_size
              FOR UPDATE OF e SKIP LOCKED
            ),
            deleted AS (
              DELETE FROM campusos_internal.research_consumed_events target
              USING doomed d
              WHERE target.txid = d.txid
                AND target.event_kind = d.event_kind
                AND target.event_id = d.event_id
              RETURNING 1
            )
            SELECT pg_catalog.count(*)::integer INTO v_deleted FROM deleted;
          EXCEPTION WHEN OTHERS THEN
            DELETE FROM campusos_internal.retention_leases
            WHERE pid = v_pid AND txid = v_txid;
            RAISE;
          END;

          DELETE FROM campusos_internal.retention_leases
          WHERE pid = v_pid AND txid = v_txid;

          RETURN COALESCE(v_deleted, 0);
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER) FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER) TO campusos_migrator;"
    )


def downgrade() -> None:
    # Preserve every existing row in campusos_internal.research_consumed_events and restore
    # unconditional 0036 append-only mutation protection cleanly.
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER) FROM PUBLIC, campusos_app, campusos_migrator;"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS campusos_internal.purge_expired_research_consumed_events("
        "INTERVAL, INTEGER);"
    )
    op.execute(
        "DROP POLICY IF EXISTS research_consumed_retention_maintenance "
        "ON campusos_internal.research_consumed_events;"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.prevent_consumption_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'RESEARCH_CONSUMPTION_APPEND_ONLY: consumption records cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.prevent_consumption_mutation() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "DROP POLICY IF EXISTS research_retention_lease_migrator_only "
        "ON campusos_internal.retention_leases;"
    )
    op.execute("DROP TABLE IF EXISTS campusos_internal.retention_leases;")
    op.execute("DROP INDEX IF EXISTS campusos_internal.ix_res_cons_consumed_at_txid;")
