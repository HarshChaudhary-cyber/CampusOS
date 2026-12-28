"""Complete student services status reason provenance and audit snapshot integrity.

Revision ID: 20261228_0032
Revises: 20261228_0031
Create Date: 2026-12-28 17:10:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0032"
down_revision: str | None = "20261228_0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Safe null-aware JSONB text matcher rejecting missing keys and wrong JSON types.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_ssvc_jsonb_matches_opt_text(
          snapshot JSONB,
          key_name TEXT,
          expected_val TEXT
        )
        RETURNS BOOLEAN AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
        BEGIN
          IF snapshot IS NULL OR jsonb_typeof(snapshot) <> 'object' THEN
            RETURN FALSE;
          END IF;
          IF NOT (snapshot ? key_name) THEN
            RETURN FALSE;
          END IF;
          field_val := snapshot -> key_name;
          field_type := jsonb_typeof(field_val);
          IF expected_val IS NULL THEN
            RETURN field_type = 'null';
          END IF;
          IF field_type <> 'string' THEN
            RETURN FALSE;
          END IF;
          RETURN (field_val #>> '{}') = expected_val;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    # 2. Strict deferred status-history trigger with zero NULL-reason bypass on INSERT or UPDATE.
    #    Creation preserves create_my_request() ('Submitted by student' when request reasons
    #    start NULL, or exact matching non-blank values if explicitly populated).
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_history()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          has_hist BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
          END IF;

          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;

          SELECT EXISTS (
            SELECT 1
            FROM student_service_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.request_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.to_status = NEW.status
              AND h.actor_user_id IS NOT NULL
              AND h.actor_user_id = expected_actor
              AND (
                (
                  TG_OP = 'INSERT'
                  AND h.from_status IS NULL
                  AND (
                    (
                      NEW.status_reason IS NULL
                      AND NEW.public_status_reason IS NULL
                      AND h.reason = 'Submitted by student'
                      AND h.public_reason = 'Submitted by student'
                    )
                    OR (
                      (NEW.status_reason IS NOT NULL OR NEW.public_status_reason IS NOT NULL)
                      AND h.reason IS NOT DISTINCT FROM NEW.status_reason
                      AND h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason
                      AND h.reason IS NOT NULL
                      AND char_length(btrim(h.reason)) >= 3
                    )
                  )
                )
                OR (
                  TG_OP = 'UPDATE'
                  AND h.from_status = OLD.status
                  AND h.reason IS NOT DISTINCT FROM NEW.status_reason
                  AND h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason
                )
              )
              AND (
                TG_OP = 'INSERT'
                OR NEW.status NOT IN ('withdrawn', 'cancelled')
                OR (h.reason IS NOT NULL AND char_length(btrim(h.reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NEW.status <> 'withdrawn'
                OR (h.public_reason IS NOT NULL AND char_length(btrim(h.public_reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (OLD.status = 'resolved' AND NEW.status = 'in_progress')
                OR (h.reason IS NOT NULL AND char_length(btrim(h.reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (
                  NEW.updated_by_user_id = NEW.requester_user_id
                  AND OLD.status = 'waiting_for_student'
                  AND NEW.status = 'in_progress'
                )
                OR (
                  h.reason IS NOT NULL
                  AND char_length(btrim(h.reason)) >= 3
                  AND h.public_reason IS NOT NULL
                  AND char_length(btrim(h.public_reason)) >= 3
                )
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (
                  NEW.updated_by_user_id = NEW.requester_user_id
                  AND OLD.status = 'resolved'
                  AND NEW.status = 'in_progress'
                )
                OR (
                  h.public_reason IS NOT NULL
                  AND char_length(btrim(h.public_reason)) >= 3
                )
              )
          ) INTO has_hist;

          IF NOT COALESCE(has_hist, FALSE) THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_HISTORY_REQUIRED: transition requires matching same-tx history';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 3. Complete audit reason + full OLD/NEW JSONB snapshot verification trigger.
    #    Requires status, priority, status_reason, and public_status_reason keys in snapshots
    #    with strict JSONB type and null-aware matching.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_create_audit BOOLEAN;
          has_status_audit BOOLEAN;
          has_assign_pair BOOLEAN;
          expected_action TEXT;
          expected_event_type TEXT;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = 'request_submitted'
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.created_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND (
                  e.reason
                  IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)
                )
                AND (
                  e.previous_value_json IS NULL
                  OR jsonb_typeof(e.previous_value_json) = 'null'
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'request_number', NEW.request_number
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'status', NEW.status
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'priority', NEW.priority
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'status_reason', NEW.status_reason
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'public_status_reason', NEW.public_status_reason
                )
            ) INTO has_create_audit;

            IF NOT COALESCE(has_create_audit, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: request creation requires matching same-tx audit';
            END IF;
            RETURN NEW;
          END IF;

          IF OLD.status IS DISTINCT FROM NEW.status
             OR OLD.priority IS DISTINCT FROM NEW.priority THEN
            IF OLD.status IS DISTINCT FROM NEW.status THEN
              IF NEW.updated_by_user_id = NEW.requester_user_id THEN
                IF NEW.status = 'withdrawn' THEN
                  expected_action := 'request_withdrawn';
                ELSIF OLD.status = 'waiting_for_student' AND NEW.status = 'in_progress' THEN
                  expected_action := 'request_student_replied';
                ELSIF OLD.status = 'resolved' AND NEW.status = 'in_progress' THEN
                  expected_action := 'request_reopened_by_student';
                ELSE
                  expected_action := 'request_' || NEW.status;
                END IF;
              ELSE
                expected_action := 'request_' || NEW.status;
              END IF;
            ELSE
              expected_action := 'request_' || NEW.status;
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = expected_action
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.updated_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.previous_value_json, 'status', OLD.status
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.previous_value_json, 'priority', OLD.priority
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.previous_value_json, 'status_reason', OLD.status_reason
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.previous_value_json, 'public_status_reason', OLD.public_status_reason
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'status', NEW.status
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'priority', NEW.priority
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'status_reason', NEW.status_reason
                )
                AND campusos_ssvc_jsonb_matches_opt_text(
                  e.new_value_json, 'public_status_reason', NEW.public_status_reason
                )
                AND (
                  OLD.status IS DISTINCT FROM NEW.status
                  OR e.reason IS NULL
                  OR char_length(btrim(e.reason)) >= 3
                )
                AND (
                  OLD.status IS NOT DISTINCT FROM NEW.status
                  OR (
                    e.reason
                    IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)
                  )
                )
                AND (
                  expected_action NOT IN (
                    'request_withdrawn',
                    'request_student_replied',
                    'request_reopened_by_student'
                  )
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.public_status_reason
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
                AND (
                  expected_action <> 'request_cancelled'
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
                AND (
                  NOT (
                    expected_action = 'request_in_progress'
                    AND OLD.status = 'resolved'
                  )
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
            ) INTO has_status_audit;

            IF NOT COALESCE(has_status_audit, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: '
                'status or priority change requires matching same-tx audit snapshot and reason';
            END IF;
          END IF;

          IF OLD.assigned_to_user_id IS DISTINCT FROM NEW.assigned_to_user_id
             OR OLD.department_id IS DISTINCT FROM NEW.department_id THEN
            IF NEW.assigned_to_user_id IS NULL AND NEW.department_id IS NULL THEN
              expected_event_type := 'unassigned';
            ELSIF OLD.assigned_to_user_id IS NULL AND OLD.department_id IS NULL THEN
              expected_event_type := 'assigned';
            ELSIF NEW.assigned_to_user_id IS NULL
                  AND OLD.assigned_to_user_id IS NOT NULL
                  AND NEW.department_id IS NOT DISTINCT FROM OLD.department_id THEN
              expected_event_type := 'unassigned';
            ELSIF OLD.assigned_to_user_id IS NULL
                  AND NEW.assigned_to_user_id IS NOT NULL
                  AND NEW.department_id IS NOT DISTINCT FROM OLD.department_id THEN
              expected_event_type := 'assigned';
            ELSE
              expected_event_type := 'reassigned';
            END IF;

            IF NOT EXISTS (
              SELECT 1
              FROM student_service_assignments a
              WHERE a.tenant_id = NEW.tenant_id
                AND a.request_id = NEW.id
                AND a.created_txid IS NOT NULL
                AND a.created_txid = pg_current_xact_id()
                AND a.event_type = expected_event_type
                AND a.from_department_id IS NOT DISTINCT FROM OLD.department_id
                AND a.to_department_id IS NOT DISTINCT FROM NEW.department_id
                AND a.from_assignee_user_id IS NOT DISTINCT FROM OLD.assigned_to_user_id
                AND a.to_assignee_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
                AND a.actor_user_id IS NOT NULL
                AND a.actor_user_id = NEW.updated_by_user_id
                AND a.reason IS NOT NULL
                AND char_length(btrim(a.reason)) >= 3
            ) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED: '
                'assignment or department change requires matching same-tx log';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              JOIN student_service_assignments a
                ON a.tenant_id = e.tenant_id
               AND a.request_id = e.entity_id
               AND a.created_txid IS NOT NULL
               AND a.created_txid = pg_current_xact_id()
               AND a.event_type = expected_event_type
               AND a.from_department_id IS NOT DISTINCT FROM OLD.department_id
               AND a.to_department_id IS NOT DISTINCT FROM NEW.department_id
               AND a.from_assignee_user_id IS NOT DISTINCT FROM OLD.assigned_to_user_id
               AND a.to_assignee_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
               AND a.actor_user_id IS NOT NULL
               AND a.actor_user_id = NEW.updated_by_user_id
               AND a.reason = e.reason
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = 'request_' || expected_event_type
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.updated_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.previous_value_json, 'department_id', OLD.department_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.previous_value_json, 'assigned_to_user_id', OLD.assigned_to_user_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.new_value_json, 'department_id', NEW.department_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.new_value_json, 'assigned_to_user_id', NEW.assigned_to_user_id
                )
                AND e.reason IS NOT NULL
                AND char_length(btrim(e.reason)) >= 3
            ) INTO has_assign_pair;

            IF NOT COALESCE(has_assign_pair, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: '
                'assignment or department change requires matching same-tx audit snapshot';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    # Restore exact 20261228_0031 deferred trigger functions and drop helper added in 0032.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_history()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          has_hist BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND OLD.status IS NOT DISTINCT FROM NEW.status THEN
            RETURN NEW;
          END IF;

          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;

          SELECT EXISTS (
            SELECT 1
            FROM student_service_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.request_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.to_status = NEW.status
              AND h.actor_user_id IS NOT NULL
              AND h.actor_user_id = expected_actor
              AND (
                (
                  TG_OP = 'INSERT'
                  AND h.from_status IS NULL
                  AND h.reason IS NOT NULL
                  AND char_length(btrim(h.reason)) >= 3
                  AND (NEW.status_reason IS NULL OR h.reason IS NOT DISTINCT FROM NEW.status_reason)
                  AND (
                    NEW.public_status_reason IS NULL
                    OR h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason
                  )
                )
                OR (
                  TG_OP = 'UPDATE'
                  AND h.from_status = OLD.status
                  AND h.reason IS NOT DISTINCT FROM NEW.status_reason
                  AND h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason
                )
              )
              AND (
                TG_OP = 'INSERT'
                OR NEW.status NOT IN ('withdrawn', 'cancelled')
                OR (h.reason IS NOT NULL AND char_length(btrim(h.reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (NEW.status = 'withdrawn')
                OR (h.public_reason IS NOT NULL AND char_length(btrim(h.public_reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (OLD.status = 'resolved' AND NEW.status = 'in_progress')
                OR (h.reason IS NOT NULL AND char_length(btrim(h.reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (
                  NEW.updated_by_user_id = NEW.requester_user_id
                  AND OLD.status = 'waiting_for_student'
                  AND NEW.status = 'in_progress'
                )
                OR (
                  h.reason IS NOT NULL
                  AND char_length(btrim(h.reason)) >= 3
                  AND h.public_reason IS NOT NULL
                  AND char_length(btrim(h.public_reason)) >= 3
                )
              )
              AND (
                TG_OP = 'INSERT'
                OR NOT (
                  NEW.updated_by_user_id = NEW.requester_user_id
                  AND OLD.status = 'resolved'
                  AND NEW.status = 'in_progress'
                )
                OR (
                  h.public_reason IS NOT NULL
                  AND char_length(btrim(h.public_reason)) >= 3
                )
              )
          ) INTO has_hist;

          IF NOT COALESCE(has_hist, FALSE) THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_HISTORY_REQUIRED: transition requires matching same-tx history';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_ssvc_request_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_create_audit BOOLEAN;
          has_status_audit BOOLEAN;
          has_assign_pair BOOLEAN;
          expected_action TEXT;
          expected_event_type TEXT;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = 'request_submitted'
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.created_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND (
                  e.reason
                  IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)
                )
                AND (
                  e.previous_value_json IS NULL
                  OR jsonb_typeof(e.previous_value_json) = 'null'
                )
                AND e.new_value_json IS NOT NULL
                AND jsonb_typeof(e.new_value_json) = 'object'
                AND jsonb_typeof(e.new_value_json -> 'status') = 'string'
                AND (e.new_value_json ->> 'status') = NEW.status
                AND jsonb_typeof(e.new_value_json -> 'request_number') = 'string'
                AND (e.new_value_json ->> 'request_number') = NEW.request_number
                AND jsonb_typeof(e.new_value_json -> 'priority') = 'string'
                AND (e.new_value_json ->> 'priority') = NEW.priority
            ) INTO has_create_audit;

            IF NOT COALESCE(has_create_audit, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: request creation requires matching same-tx audit';
            END IF;
            RETURN NEW;
          END IF;

          IF OLD.status IS DISTINCT FROM NEW.status
             OR OLD.priority IS DISTINCT FROM NEW.priority THEN
            IF OLD.status IS DISTINCT FROM NEW.status THEN
              IF NEW.updated_by_user_id = NEW.requester_user_id THEN
                IF NEW.status = 'withdrawn' THEN
                  expected_action := 'request_withdrawn';
                ELSIF OLD.status = 'waiting_for_student' AND NEW.status = 'in_progress' THEN
                  expected_action := 'request_student_replied';
                ELSIF OLD.status = 'resolved' AND NEW.status = 'in_progress' THEN
                  expected_action := 'request_reopened_by_student';
                ELSE
                  expected_action := 'request_' || NEW.status;
                END IF;
              ELSE
                expected_action := 'request_' || NEW.status;
              END IF;
            ELSE
              expected_action := 'request_' || NEW.status;
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = expected_action
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.updated_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND e.previous_value_json IS NOT NULL
                AND jsonb_typeof(e.previous_value_json) = 'object'
                AND jsonb_typeof(e.previous_value_json -> 'status') = 'string'
                AND (e.previous_value_json ->> 'status') = OLD.status
                AND e.new_value_json IS NOT NULL
                AND jsonb_typeof(e.new_value_json) = 'object'
                AND jsonb_typeof(e.new_value_json -> 'status') = 'string'
                AND (e.new_value_json ->> 'status') = NEW.status
                AND (
                  OLD.priority IS NOT DISTINCT FROM NEW.priority
                  OR (
                    jsonb_typeof(e.previous_value_json -> 'priority') = 'string'
                    AND (e.previous_value_json ->> 'priority') = OLD.priority
                    AND jsonb_typeof(e.new_value_json -> 'priority') = 'string'
                    AND (e.new_value_json ->> 'priority') = NEW.priority
                  )
                )
                AND (
                  NOT (e.new_value_json ? 'priority')
                  OR (
                    jsonb_typeof(e.new_value_json -> 'priority') = 'string'
                    AND (e.new_value_json ->> 'priority') = NEW.priority
                  )
                )
                AND (
                  NOT (e.new_value_json ? 'public_status_reason')
                  OR (
                    CASE
                      WHEN NEW.public_status_reason IS NULL THEN
                        jsonb_typeof(e.new_value_json -> 'public_status_reason') = 'null'
                      ELSE
                        jsonb_typeof(e.new_value_json -> 'public_status_reason') = 'string'
                        AND (e.new_value_json ->> 'public_status_reason') = NEW.public_status_reason
                    END
                  )
                )
                AND (
                  OLD.status IS NOT DISTINCT FROM NEW.status
                  OR (
                    e.reason
                    IS NOT DISTINCT FROM COALESCE(NEW.status_reason, NEW.public_status_reason)
                  )
                )
                AND (
                  expected_action NOT IN (
                    'request_withdrawn',
                    'request_student_replied',
                    'request_reopened_by_student'
                  )
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.public_status_reason
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
                AND (
                  expected_action <> 'request_cancelled'
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
                AND (
                  NOT (
                    expected_action = 'request_in_progress'
                    AND OLD.status = 'resolved'
                  )
                  OR (
                    e.reason IS NOT NULL
                    AND char_length(btrim(e.reason)) >= 3
                    AND e.reason IS NOT DISTINCT FROM NEW.status_reason
                  )
                )
            ) INTO has_status_audit;

            IF NOT COALESCE(has_status_audit, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: '
                'status or priority change requires matching same-tx audit snapshot and reason';
            END IF;
          END IF;

          IF OLD.assigned_to_user_id IS DISTINCT FROM NEW.assigned_to_user_id
             OR OLD.department_id IS DISTINCT FROM NEW.department_id THEN
            IF NEW.assigned_to_user_id IS NULL AND NEW.department_id IS NULL THEN
              expected_event_type := 'unassigned';
            ELSIF OLD.assigned_to_user_id IS NULL AND OLD.department_id IS NULL THEN
              expected_event_type := 'assigned';
            ELSIF NEW.assigned_to_user_id IS NULL
                  AND OLD.assigned_to_user_id IS NOT NULL
                  AND NEW.department_id IS NOT DISTINCT FROM OLD.department_id THEN
              expected_event_type := 'unassigned';
            ELSIF OLD.assigned_to_user_id IS NULL
                  AND NEW.assigned_to_user_id IS NOT NULL
                  AND NEW.department_id IS NOT DISTINCT FROM OLD.department_id THEN
              expected_event_type := 'assigned';
            ELSE
              expected_event_type := 'reassigned';
            END IF;

            IF NOT EXISTS (
              SELECT 1
              FROM student_service_assignments a
              WHERE a.tenant_id = NEW.tenant_id
                AND a.request_id = NEW.id
                AND a.created_txid IS NOT NULL
                AND a.created_txid = pg_current_xact_id()
                AND a.event_type = expected_event_type
                AND a.from_department_id IS NOT DISTINCT FROM OLD.department_id
                AND a.to_department_id IS NOT DISTINCT FROM NEW.department_id
                AND a.from_assignee_user_id IS NOT DISTINCT FROM OLD.assigned_to_user_id
                AND a.to_assignee_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
                AND a.actor_user_id IS NOT NULL
                AND a.actor_user_id = NEW.updated_by_user_id
                AND a.reason IS NOT NULL
                AND char_length(btrim(a.reason)) >= 3
            ) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED: '
                'assignment or department change requires matching same-tx log';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
              JOIN student_service_assignments a
                ON a.tenant_id = e.tenant_id
               AND a.request_id = e.entity_id
               AND a.created_txid IS NOT NULL
               AND a.created_txid = pg_current_xact_id()
               AND a.event_type = expected_event_type
               AND a.from_department_id IS NOT DISTINCT FROM OLD.department_id
               AND a.to_department_id IS NOT DISTINCT FROM NEW.department_id
               AND a.from_assignee_user_id IS NOT DISTINCT FROM OLD.assigned_to_user_id
               AND a.to_assignee_user_id IS NOT DISTINCT FROM NEW.assigned_to_user_id
               AND a.actor_user_id IS NOT NULL
               AND a.actor_user_id = NEW.updated_by_user_id
               AND a.reason = e.reason
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'request'
                AND e.entity_id = NEW.id
                AND e.action = 'request_' || expected_event_type
                AND e.actor_user_id IS NOT NULL
                AND e.actor_user_id = NEW.updated_by_user_id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.previous_value_json, 'department_id', OLD.department_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.previous_value_json, 'assigned_to_user_id', OLD.assigned_to_user_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.new_value_json, 'department_id', NEW.department_id
                )
                AND campusos_ssvc_jsonb_matches_uuid(
                  e.new_value_json, 'assigned_to_user_id', NEW.assigned_to_user_id
                )
                AND e.reason IS NOT NULL
                AND char_length(btrim(e.reason)) >= 3
            ) INTO has_assign_pair;

            IF NOT COALESCE(has_assign_pair, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: '
                'assignment or department change requires matching same-tx audit snapshot';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute("DROP FUNCTION IF EXISTS campusos_ssvc_jsonb_matches_opt_text(JSONB, TEXT, TEXT);")
