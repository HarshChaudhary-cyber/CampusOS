"""Enforce complete published examination result audit snapshots and xid8 transaction identity.

Revision ID: 20261226_0017
Revises: 20261226_0016
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261226_0017"
down_revision: str | Sequence[str] | None = "20261226_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Add transaction-identity column (`xid8`) without rewriting existing historical
    #    audit rows: add nullable column first, then attach `DEFAULT pg_current_xact_id()`
    #    for subsequent inserts only. Historical pre-0017 rows remain `created_txid IS NULL`
    #    so they can never satisfy `ev.created_txid = pg_current_xact_id()`.
    op.execute("ALTER TABLE examination_audit_events ADD COLUMN created_txid xid8 NULL;")
    op.execute(
        "ALTER TABLE examination_audit_events "
        "ALTER COLUMN created_txid SET DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_exam_audit_tenant_result_txid",
        "examination_audit_events",
        ["tenant_id", "result_id", "created_txid"],
        postgresql_where=sa.text("result_id IS NOT NULL"),
    )

    # 2. Enforce `created_txid := pg_current_xact_id()` on every INSERT via trigger so
    #    callers (including direct SQL as `campusos_app`) cannot omit or forge `created_txid`.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_exam_audit_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_exam_audit_created_txid
          BEFORE INSERT ON examination_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_exam_audit_created_txid();
        """
    )

    # 3. Safe JSONB parsing helpers (never raise uncontrolled conversion/overflow errors).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_jsonb_to_numeric(val JSONB)
        RETURNS NUMERIC AS $$
        DECLARE
          vtype TEXT;
          raw_txt TEXT;
        BEGIN
          IF val IS NULL THEN
            RETURN NULL;
          END IF;
          vtype := jsonb_typeof(val);
          IF vtype = 'string' THEN
            raw_txt := val #>> '{}';
          ELSIF vtype = 'number' THEN
            raw_txt := val::text;
          ELSE
            RETURN NULL;
          END IF;

          IF raw_txt !~ '^[+-]?[0-9]{1,10}(\\.[0-9]{1,4})?$' THEN
            RETURN NULL;
          END IF;

          RETURN raw_txt::numeric;
        EXCEPTION
          WHEN OTHERS THEN
            RETURN NULL;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_jsonb_matches_grade(
          snapshot JSONB,
          expected_grade TEXT
        )
        RETURNS BOOLEAN AS $$
        DECLARE
          g_val JSONB;
          g_type TEXT;
        BEGIN
          IF snapshot IS NULL OR jsonb_typeof(snapshot) <> 'object' THEN
            RETURN FALSE;
          END IF;
          IF NOT (snapshot ? 'grade') THEN
            RETURN FALSE;
          END IF;
          g_val := snapshot -> 'grade';
          g_type := jsonb_typeof(g_val);
          IF expected_grade IS NULL THEN
            RETURN g_type = 'null';
          END IF;
          IF g_type <> 'string' THEN
            RETURN FALSE;
          END IF;
          RETURN (g_val #>> '{}') = expected_grade;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    # 4. Harden BEFORE UPDATE published-result trigger so immutable governance/workflow
    #    columns (`max_marks`, `approval_status`, `calculated_*`, `approved_*`, `published_*`)
    #    cannot be altered after publication even during a post-publication correction.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_published_exam_result_overwrite()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'EXAM_RESULT_DELETE_FORBIDDEN: examination results cannot be deleted';
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.examination_id IS DISTINCT FROM NEW.examination_id
             OR OLD.candidate_id IS DISTINCT FROM NEW.candidate_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id THEN
            RAISE EXCEPTION
              'EXAM_RESULT_KEY_IMMUTABLE: result identity keys cannot be modified';
          END IF;

          IF OLD.is_published THEN
            IF NOT NEW.is_published THEN
              RAISE EXCEPTION
                'EXAM_RESULT_UNPUBLISH_FORBIDDEN: published results cannot be unpublished';
            END IF;
            IF NEW.max_marks IS DISTINCT FROM OLD.max_marks
               OR NEW.approval_status IS DISTINCT FROM OLD.approval_status
               OR NEW.calculated_at IS DISTINCT FROM OLD.calculated_at
               OR NEW.calculated_by_user_id IS DISTINCT FROM OLD.calculated_by_user_id
               OR NEW.approved_at IS DISTINCT FROM OLD.approved_at
               OR NEW.approved_by_user_id IS DISTINCT FROM OLD.approved_by_user_id
               OR NEW.published_at IS DISTINCT FROM OLD.published_at
               OR NEW.published_by_user_id IS DISTINCT FROM OLD.published_by_user_id THEN
              RAISE EXCEPTION
                'EXAM_RESULT_PUBLISHED_IMMUTABLE: non-correction result metadata is immutable';
            END IF;
            IF NEW.last_corrected_at IS NULL
               OR NEW.last_corrected_at IS NOT DISTINCT FROM OLD.last_corrected_at
               OR NEW.last_corrected_by_user_id IS NULL
               OR NEW.last_correction_reason IS NULL
               OR char_length(btrim(NEW.last_correction_reason)) < 5 THEN
              RAISE EXCEPTION
                'EXAM_RESULT_PUBLISHED_IMMUTABLE: correction metadata required';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 5. Replace deferred constraint trigger function with complete snapshot verification
    #    (total_marks_obtained, percentage, grade including SQL NULL vs JSON null, and
    #    result_status in both previous_value_json and new_value_json) AND robust xid8
    #    same-transaction proof (`ev.created_txid = pg_current_xact_id()`).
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
              AND ev.created_txid IS NOT NULL
              AND ev.created_txid = pg_current_xact_id()
              AND jsonb_typeof(ev.previous_value_json) = 'object'
              AND jsonb_typeof(ev.new_value_json) = 'object'
              AND ev.previous_value_json IS DISTINCT FROM ev.new_value_json
              AND (ev.previous_value_json ? 'total_marks_obtained')
              AND (ev.new_value_json ? 'total_marks_obtained')
              AND campusos_jsonb_to_numeric(ev.previous_value_json -> 'total_marks_obtained')
                    = OLD.total_marks_obtained
              AND campusos_jsonb_to_numeric(ev.new_value_json -> 'total_marks_obtained')
                    = NEW.total_marks_obtained
              AND (ev.previous_value_json ? 'percentage')
              AND (ev.new_value_json ? 'percentage')
              AND campusos_jsonb_to_numeric(ev.previous_value_json -> 'percentage')
                    = OLD.percentage
              AND campusos_jsonb_to_numeric(ev.new_value_json -> 'percentage')
                    = NEW.percentage
              AND campusos_jsonb_matches_grade(ev.previous_value_json, OLD.grade)
              AND campusos_jsonb_matches_grade(ev.new_value_json, NEW.grade)
              AND (ev.previous_value_json ? 'result_status')
              AND (ev.new_value_json ? 'result_status')
              AND jsonb_typeof(ev.previous_value_json -> 'result_status') = 'string'
              AND jsonb_typeof(ev.new_value_json -> 'result_status') = 'string'
              AND (ev.previous_value_json ->> 'result_status') = OLD.result_status
              AND (ev.new_value_json ->> 'result_status') = NEW.result_status
          ) INTO has_matching_audit;

          IF NOT COALESCE(has_matching_audit, FALSE) THEN
            RAISE EXCEPTION
              'EXAM_RESULT_AUDIT_REQUIRED: published result correction requires a matching '
              'result_corrected_post_publication audit event with complete before/after '
              'snapshots in the same transaction';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    # Restore 20261226_0016 audit-pairing trigger function and 0015 published overwrite trigger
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
        CREATE OR REPLACE FUNCTION campusos_prevent_published_exam_result_overwrite()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'EXAM_RESULT_DELETE_FORBIDDEN: examination results cannot be deleted';
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.examination_id IS DISTINCT FROM NEW.examination_id
             OR OLD.candidate_id IS DISTINCT FROM NEW.candidate_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id THEN
            RAISE EXCEPTION
              'EXAM_RESULT_KEY_IMMUTABLE: result identity keys cannot be modified';
          END IF;

          IF OLD.is_published THEN
            IF NOT NEW.is_published THEN
              RAISE EXCEPTION
                'EXAM_RESULT_UNPUBLISH_FORBIDDEN: published results cannot be unpublished';
            END IF;
            IF NEW.last_corrected_at IS NULL
               OR NEW.last_corrected_at IS NOT DISTINCT FROM OLD.last_corrected_at
               OR NEW.last_corrected_by_user_id IS NULL
               OR NEW.last_correction_reason IS NULL
               OR char_length(btrim(NEW.last_correction_reason)) < 5 THEN
              RAISE EXCEPTION
                'EXAM_RESULT_PUBLISHED_IMMUTABLE: correction metadata required';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute("DROP FUNCTION IF EXISTS campusos_jsonb_matches_grade(JSONB, TEXT);")
    op.execute("DROP FUNCTION IF EXISTS campusos_jsonb_to_numeric(JSONB);")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_set_exam_audit_created_txid ON examination_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_set_exam_audit_created_txid();")

    op.drop_index("ix_exam_audit_tenant_result_txid", table_name="examination_audit_events")
    op.drop_column("examination_audit_events", "created_txid")
