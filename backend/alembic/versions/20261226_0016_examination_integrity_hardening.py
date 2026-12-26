"""Harden examination seating reassignment, candidate-exam active uniqueness,
and database-enforced audit pairing for published result corrections.

Revision ID: 20261226_0016
Revises: 20261226_0015
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261226_0016"
down_revision: str | Sequence[str] | None = "20261226_0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Fail-closed preflight verification before altering seating/candidate schema.
    #    FORCE ROW LEVEL SECURITY applies to campusos_migrator too, so open temporary
    #    scoped permissive policies for campusos_migrator and iterate per tenant with
    #    app.current_tenant_id set, then drop them immediately afterward.
    for tbl in ("examination_seating", "examination_candidates"):
        op.execute(
            f"""
            CREATE POLICY migration_0016_tmp_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO campusos_migrator
              USING (true)
              WITH CHECK (true);
            """
        )

    op.execute(
        """
        DO $$
        DECLARE
          t_id UUID;
          dup_count INTEGER;
          mismatch_count INTEGER;
        BEGIN
          FOR t_id IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', t_id::text, true);

            SELECT COUNT(*) INTO dup_count
            FROM (
              SELECT tenant_id, examination_id, candidate_id
              FROM examination_seating
              WHERE status = 'assigned'
              GROUP BY tenant_id, examination_id, candidate_id
              HAVING COUNT(*) > 1
            ) d;

            IF dup_count > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_PREFLIGHT_FAILED: % candidate(s) in tenant % hold multiple active '
                'seating assignments within the same examination; resolve before upgrading.',
                dup_count, t_id;
            END IF;

            SELECT COUNT(*) INTO mismatch_count
            FROM examination_seating es
            JOIN examination_candidates ec
              ON ec.tenant_id = es.tenant_id
             AND ec.examination_id = es.examination_id
             AND ec.id = es.candidate_id
            WHERE es.status = 'assigned'
              AND ec.examination_session_id IS DISTINCT FROM es.examination_session_id;

            IF mismatch_count > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_PREFLIGHT_FAILED: % active seating row(s) in tenant % disagree with '
                'examination_candidates.examination_session_id.',
                mismatch_count, t_id;
            END IF;
          END LOOP;
          PERFORM set_config('app.current_tenant_id', '', true);
        END
        $$;
        """
    )

    for tbl in ("examination_candidates", "examination_seating"):
        op.execute(f"DROP POLICY IF EXISTS migration_0016_tmp_{tbl} ON {tbl};")

    # 2. Replace session-pinned candidate seating FK with exam-scoped candidate FK so
    #    cancelled historical seating rows do not block reassignment to another session,
    #    while preserving tenant, examination, room, and session integrity.
    op.drop_constraint("fk_exam_seat_tenant_cand_sess", "examination_seating", type_="foreignkey")
    op.create_foreign_key(
        "fk_exam_seat_tenant_exam_cand",
        "examination_seating",
        "examination_candidates",
        ["tenant_id", "examination_id", "candidate_id"],
        ["tenant_id", "examination_id", "id"],
        ondelete="RESTRICT",
    )

    # 3. Replace session-scoped active candidate uniqueness with examination-scoped
    #    active candidate uniqueness (one active seat per candidate across the exam).
    op.drop_index("uq_exam_seating_active_cand", table_name="examination_seating")
    op.create_index(
        "uq_exam_seating_active_exam_cand",
        "examination_seating",
        ["tenant_id", "examination_id", "candidate_id"],
        unique=True,
        postgresql_where=sa.text("status = 'assigned'"),
    )

    # 4. Drop redundant examination_candidates.examination_session_id pointer and its anchors.
    op.drop_constraint("uq_exam_cand_tenant_exam_sess_id", "examination_candidates", type_="unique")
    op.drop_constraint(
        "fk_exam_cand_tenant_exam_session", "examination_candidates", type_="foreignkey"
    )
    op.drop_column("examination_candidates", "examination_session_id")

    # 5. Enforce database-level audit-event pairing for published result corrections
    #    via a DEFERRABLE INITIALLY DEFERRED constraint trigger. Because the update and
    #    audit event insertion occur inside the same transaction (in either order),
    #    deferring verification to commit enforces both atomicity and complete pairing.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_published_exam_result_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_matching_audit BOOLEAN;
        BEGIN
          IF NOT OLD.is_published THEN
            RETURN NEW;
          END IF;

          IF NEW.last_corrected_at IS NULL
             OR NEW.last_corrected_at IS NOT DISTINCT FROM OLD.last_corrected_at
             OR NEW.last_corrected_by_user_id IS NULL
             OR NEW.last_correction_reason IS NULL
             OR char_length(btrim(NEW.last_correction_reason)) < 5 THEN
            RAISE EXCEPTION
              'EXAM_RESULT_PUBLISHED_IMMUTABLE: correction metadata required';
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM examination_audit_events ev
            WHERE ev.tenant_id = NEW.tenant_id
              AND ev.examination_id = NEW.examination_id
              AND ev.result_id = NEW.id
              AND ev.actor_user_id IS NOT NULL
              AND ev.actor_user_id = NEW.last_corrected_by_user_id
              AND ev.action = 'result_corrected_post_publication'
              AND ev.reason IS NOT NULL
              AND btrim(ev.reason) = btrim(NEW.last_correction_reason)
              AND age(ev.xmin) <= 0
              AND jsonb_typeof(ev.previous_value_json) = 'object'
              AND jsonb_typeof(ev.new_value_json) = 'object'
              AND ev.previous_value_json IS DISTINCT FROM ev.new_value_json
              AND (ev.previous_value_json ->> 'total_marks_obtained') ~ '^-?[0-9]+(\\.[0-9]+)?$'
              AND (ev.new_value_json ->> 'total_marks_obtained') ~ '^-?[0-9]+(\\.[0-9]+)?$'
              AND (ev.previous_value_json ->> 'total_marks_obtained')::numeric
                    = OLD.total_marks_obtained
              AND (ev.new_value_json ->> 'total_marks_obtained')::numeric
                    = NEW.total_marks_obtained
              AND (
                NOT (ev.previous_value_json ? 'result_status')
                OR (ev.previous_value_json ->> 'result_status') = OLD.result_status
              )
              AND (
                NOT (ev.new_value_json ? 'result_status')
                OR (ev.new_value_json ->> 'result_status') = NEW.result_status
              )
          ) INTO has_matching_audit;

          IF NOT COALESCE(has_matching_audit, FALSE) THEN
            RAISE EXCEPTION
              'EXAM_RESULT_AUDIT_REQUIRED: published result correction requires a matching '
              'result_corrected_post_publication audit event in the same transaction';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_published_exam_result_audit
          AFTER UPDATE ON examination_results
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          WHEN (OLD.is_published)
          EXECUTE FUNCTION campusos_verify_published_exam_result_audit();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_published_exam_result_audit ON examination_results;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_published_exam_result_audit();")

    for tbl in ("examination_seating", "examination_candidates"):
        op.execute(
            f"""
            CREATE POLICY migration_0016_tmp_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO campusos_migrator
              USING (true)
              WITH CHECK (true);
            """
        )

    op.execute(
        """
        DO $$
        DECLARE
          t_id UUID;
          multi_sess_count INTEGER;
        BEGIN
          FOR t_id IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', t_id::text, true);

            SELECT COUNT(*) INTO multi_sess_count
            FROM (
              SELECT tenant_id, examination_id, candidate_id
              FROM examination_seating
              GROUP BY tenant_id, examination_id, candidate_id
              HAVING COUNT(DISTINCT examination_session_id) > 1
            ) m;

            IF multi_sess_count > 0 THEN
              RAISE EXCEPTION
                'MIGRATION_DOWNGRADE_BLOCKED: % candidate(s) in tenant % have historical '
                'seating rows across multiple examination sessions; refusing to discard history.',
                multi_sess_count, t_id;
            END IF;
          END LOOP;
          PERFORM set_config('app.current_tenant_id', '', true);
        END
        $$;
        """
    )

    op.add_column(
        "examination_candidates",
        sa.Column("examination_session_id", sa.UUID(), nullable=True),
    )
    op.execute(
        """
        DO $$
        DECLARE
          t_id UUID;
        BEGIN
          FOR t_id IN SELECT id FROM tenants LOOP
            PERFORM set_config('app.current_tenant_id', t_id::text, true);

            UPDATE examination_candidates ec
            SET examination_session_id = src.examination_session_id
            FROM (
              SELECT DISTINCT ON (tenant_id, examination_id, candidate_id)
                tenant_id,
                examination_id,
                candidate_id,
                examination_session_id
              FROM examination_seating
              ORDER BY
                tenant_id,
                examination_id,
                candidate_id,
                (status = 'assigned') DESC,
                assigned_at DESC,
                id DESC
            ) src
            WHERE ec.tenant_id = src.tenant_id
              AND ec.examination_id = src.examination_id
              AND ec.id = src.candidate_id;
          END LOOP;
          PERFORM set_config('app.current_tenant_id', '', true);
        END
        $$;
        """
    )

    for tbl in ("examination_candidates", "examination_seating"):
        op.execute(f"DROP POLICY IF EXISTS migration_0016_tmp_{tbl} ON {tbl};")

    op.create_foreign_key(
        "fk_exam_cand_tenant_exam_session",
        "examination_candidates",
        "examination_sessions",
        ["tenant_id", "examination_id", "examination_session_id"],
        ["tenant_id", "examination_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_exam_cand_tenant_exam_sess_id",
        "examination_candidates",
        ["tenant_id", "examination_id", "examination_session_id", "id"],
    )

    op.drop_index("uq_exam_seating_active_exam_cand", table_name="examination_seating")
    op.create_index(
        "uq_exam_seating_active_cand",
        "examination_seating",
        ["tenant_id", "examination_session_id", "candidate_id"],
        unique=True,
        postgresql_where=sa.text("status = 'assigned'"),
    )

    op.drop_constraint("fk_exam_seat_tenant_exam_cand", "examination_seating", type_="foreignkey")
    op.create_foreign_key(
        "fk_exam_seat_tenant_cand_sess",
        "examination_seating",
        "examination_candidates",
        ["tenant_id", "examination_id", "examination_session_id", "candidate_id"],
        ["tenant_id", "examination_id", "examination_session_id", "id"],
        ondelete="RESTRICT",
    )
