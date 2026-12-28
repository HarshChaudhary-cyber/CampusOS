"""Harden cross-department reassignment scope and status audit reason integrity.

Revision ID: 20261228_0031
Revises: 20261228_0030
Create Date: 2026-12-28 13:15:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0031"
down_revision: str | None = "20261228_0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Replace BEFORE INSERT/UPDATE/DELETE trigger function:
    #    - Explicit source & target authorization for cross-department reassignments
    #      (separate active department-scoped role assignments may prove source and target,
    #      without ever combining permission from one binding with scope from another).
    #    - Central <-> department moves remain strictly INSTITUTION-scoped.
    #    - Standalone reason tampering without status change is rejected.
    #    - Required reason invariants enforced for withdrawn, cancelled, reopen, and reply.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_ssvc_request_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          cat_status TEXT;
          stu_user_id UUID;
          session_uid UUID;
          actor_uid UUID;
          actor_mem_id UUID;
          actor_mra_id UUID;
          source_assign_mra_id UUID;
          target_assign_mra_id UUID;
          staff_manage_mra_id UUID;
          student_upd_mra_id UUID;
          assignee_mem_id UUID;
          assignee_mra_id UUID;
          lock_rec RECORD;
          status_changed BOOLEAN := FALSE;
          dept_changed BOOLEAN := FALSE;
          assignee_changed BOOLEAN := FALSE;
          prio_changed BOOLEAN := FALSE;
          reason_changed BOOLEAN := FALSE;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'STUDENT_SERVICE_DELETE_PROHIBITED: requests cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'submitted' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: new requests must start in submitted';
            END IF;
            IF NEW.assigned_to_user_id IS NOT NULL
               OR NEW.assigned_at IS NOT NULL
               OR NEW.assigned_by_user_id IS NOT NULL
               OR NEW.resolved_at IS NOT NULL
               OR NEW.resolved_by_user_id IS NOT NULL
               OR NEW.closed_at IS NOT NULL
               OR NEW.closed_by_user_id IS NOT NULL
               OR NEW.withdrawn_at IS NOT NULL
               OR NEW.cancelled_at IS NOT NULL
               OR NEW.reopen_count <> 0
               OR NEW.last_reopened_at IS NOT NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: initial request cannot pre-assign or close';
            END IF;
            IF NEW.created_by_user_id IS NULL
               OR NEW.updated_by_user_id IS NULL
               OR NEW.created_by_user_id IS DISTINCT FROM NEW.requester_user_id
               OR NEW.updated_by_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_REQUIRED: '
                'created_by and updated_by must match requester_user_id on create';
            END IF;
            IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_MISMATCH: actor does not match session identity';
            END IF;
            IF (NEW.status_reason IS NOT NULL AND char_length(btrim(NEW.status_reason)) = 0)
               OR (
                 NEW.public_status_reason IS NOT NULL
                 AND char_length(btrim(NEW.public_status_reason)) = 0
               ) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: status reason cannot be blank';
            END IF;

            SELECT c.status INTO cat_status
            FROM student_service_categories c
            WHERE c.tenant_id = NEW.tenant_id AND c.id = NEW.category_id
            FOR SHARE;

            IF cat_status IS NULL OR cat_status <> 'active' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_CATEGORY_INACTIVE: selected category is inactive or missing';
            END IF;

            SELECT s.user_id INTO stu_user_id
            FROM students s
            WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
            FOR SHARE;

            IF stu_user_id IS NULL OR stu_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STUDENT_MISMATCH: request owner does not match linked student';
            END IF;

            SELECT im.id INTO actor_mem_id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND im.user_id = NEW.requester_user_id
              AND im.status = 'active'
              AND (im.starts_at IS NULL OR im.starts_at <= now())
              AND (im.ends_at IS NULL OR im.ends_at > now())
            ORDER BY im.id ASC
            LIMIT 1
            FOR SHARE;

            IF actor_mem_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP: '
                'requester must hold an active institutional membership in this tenant';
            END IF;

            SELECT mra.id INTO actor_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code = 'student_service.self.create'
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = actor_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (mra.scope_type = 'SELF' AND mra.scope_id = NEW.requester_user_id)
              )
            ORDER BY mra.id ASC
            LIMIT 1
            FOR SHARE OF mra;

            IF actor_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                'requester lacks active student_service.self.create permission';
            END IF;

            RETURN NEW;
          END IF;

          -- TG_OP = 'UPDATE'
          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.request_number IS DISTINCT FROM OLD.request_number
             OR NEW.student_id IS DISTINCT FROM OLD.student_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id
             OR NEW.category_id IS DISTINCT FROM OLD.category_id
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_IMMUTABLE_KEY: request identity keys are immutable';
          END IF;

          status_changed := NEW.status IS DISTINCT FROM OLD.status;
          dept_changed := NEW.department_id IS DISTINCT FROM OLD.department_id;
          assignee_changed := NEW.assigned_to_user_id IS DISTINCT FROM OLD.assigned_to_user_id;
          prio_changed := NEW.priority IS DISTINCT FROM OLD.priority;
          reason_changed := (
            NEW.status_reason IS DISTINCT FROM OLD.status_reason
            OR NEW.public_status_reason IS DISTINCT FROM OLD.public_status_reason
          );

          IF NOT (
            status_changed OR dept_changed OR assignee_changed OR prio_changed OR reason_changed
          ) THEN
            RETURN NEW;
          END IF;

          IF OLD.status IN ('closed', 'withdrawn', 'cancelled') THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_REQUEST_CLOSED: terminal status % cannot be modified',
              OLD.status;
          END IF;

          IF NOT status_changed AND reason_changed THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_INVALID_TRANSITION: '
              'status reasons can only change during a status transition';
          END IF;

          IF (NEW.status_reason IS NOT NULL AND char_length(btrim(NEW.status_reason)) = 0)
             OR (
               NEW.public_status_reason IS NOT NULL
               AND char_length(btrim(NEW.public_status_reason)) = 0
             ) THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_RESOLUTION_REQUIRED: status reason cannot be blank';
          END IF;

          actor_uid := NEW.updated_by_user_id;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_ACTOR_REQUIRED: request mutation requires updated_by_user_id';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          -- Lock linked Student row cleanly first.
          SELECT s.user_id INTO stu_user_id
          FROM students s
          WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
          FOR SHARE;

          IF stu_user_id IS NULL OR stu_user_id IS DISTINCT FROM NEW.requester_user_id THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_STUDENT_MISMATCH: request owner does not match linked student';
          END IF;

          -- Deterministically lock all relevant institutional_memberships (sorted by im.id ASC).
          FOR lock_rec IN
            SELECT im.id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND (
                im.user_id = actor_uid
                OR (NEW.assigned_to_user_id IS NOT NULL AND im.user_id = NEW.assigned_to_user_id)
              )
            ORDER BY im.id ASC
            FOR SHARE
          LOOP
            NULL;
          END LOOP;

          SELECT im.id INTO actor_mem_id
          FROM institutional_memberships im
          WHERE im.tenant_id = NEW.tenant_id
            AND im.user_id = actor_uid
            AND im.status = 'active'
            AND (im.starts_at IS NULL OR im.starts_at <= now())
            AND (im.ends_at IS NULL OR im.ends_at > now())
          ORDER BY im.id ASC
          LIMIT 1;

          IF actor_mem_id IS NULL THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP: '
              'actor must hold an active institutional membership in this tenant';
          END IF;

          IF NEW.assigned_to_user_id IS NOT NULL THEN
            SELECT im.id INTO assignee_mem_id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND im.user_id = NEW.assigned_to_user_id
              AND im.status = 'active'
              AND (im.starts_at IS NULL OR im.starts_at <= now())
              AND (im.ends_at IS NULL OR im.ends_at > now())
            ORDER BY im.id ASC
            LIMIT 1;
          END IF;

          -- Deterministically lock candidate mra rows across actor & assignee (sorted by mra.id).
          FOR lock_rec IN
            SELECT mra.id
            FROM membership_role_assignments mra
            WHERE mra.tenant_id = NEW.tenant_id
              AND (
                mra.membership_id = actor_mem_id
                OR (assignee_mem_id IS NOT NULL AND mra.membership_id = assignee_mem_id)
              )
            ORDER BY mra.id ASC
            FOR SHARE OF mra
          LOOP
            NULL;
          END LOOP;

          -- Evaluate status lifecycle & actor permissions when status or priority changes.
          IF status_changed THEN
            transition_ok := CASE OLD.status
              WHEN 'submitted' THEN NEW.status IN (
                'triaged', 'in_progress', 'waiting_for_student',
                'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'triaged' THEN NEW.status IN (
                'in_progress', 'waiting_for_student',
                'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'in_progress' THEN NEW.status IN (
                'waiting_for_student', 'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'waiting_for_student' THEN NEW.status IN (
                'in_progress', 'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'resolved' THEN NEW.status IN ('closed', 'in_progress')
              ELSE FALSE
            END;
            IF NOT COALESCE(transition_ok, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: cannot move request from % to %',
                OLD.status,
                NEW.status;
            END IF;

            IF actor_uid = NEW.requester_user_id THEN
              -- Owner-initiated transition: must hold active SELF/INSTITUTION self.update
              -- and is restricted strictly to owner-allowed transitions.
              SELECT mra.id INTO student_upd_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.self.update'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (mra.scope_type = 'SELF' AND mra.scope_id = NEW.requester_user_id)
                )
              ORDER BY mra.id ASC
              LIMIT 1;

              IF student_upd_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                  'requester lacks active student_service.self.update permission';
              END IF;

              IF NEW.status = 'withdrawn' THEN
                IF NEW.withdrawn_at IS NULL THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_TRANSITION: withdrawal requires withdrawn_at';
                END IF;
                IF NEW.status_reason IS NULL
                   OR char_length(btrim(NEW.status_reason)) < 3
                   OR NEW.public_status_reason IS NULL
                   OR char_length(btrim(NEW.public_status_reason)) < 3 THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                    'withdrawal requires status_reason and public_status_reason';
                END IF;
              ELSIF OLD.status = 'waiting_for_student' AND NEW.status = 'in_progress' THEN
                IF NEW.reopen_count IS DISTINCT FROM OLD.reopen_count THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                    'reply transition cannot alter reopen_count';
                END IF;
                IF NEW.status_reason IS NULL
                   OR char_length(btrim(NEW.status_reason)) < 3
                   OR NEW.public_status_reason IS NULL
                   OR char_length(btrim(NEW.public_status_reason)) < 3 THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                    'student reply requires status_reason and public_status_reason';
                END IF;
              ELSIF OLD.status = 'resolved' AND NEW.status = 'in_progress' THEN
                IF NEW.reopen_count <> OLD.reopen_count + 1
                   OR OLD.reopen_count >= 2
                   OR OLD.resolved_at IS NULL
                   OR (now() - OLD.resolved_at) > interval '14 days'
                   OR NEW.last_reopened_at IS NULL THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                    'student reopen outside allowed window or count limit';
                END IF;
                IF NEW.status_reason IS NULL
                   OR char_length(btrim(NEW.status_reason)) < 3
                   OR NEW.public_status_reason IS NULL
                   OR char_length(btrim(NEW.public_status_reason)) < 3 THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                    'student reopen requires status_reason and public_status_reason';
                END IF;
              ELSE
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                  'requester cannot perform staff transition % -> %',
                  OLD.status,
                  NEW.status;
              END IF;

              IF prio_changed THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: requester cannot modify priority';
              END IF;
            ELSE
              -- Staff-driven transition: 'withdrawn' is strictly owner-only.
              IF NEW.status = 'withdrawn' THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_TRANSITION: only requester may withdraw request';
              END IF;

              SELECT mra.id INTO staff_manage_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.manage'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY mra.id ASC
              LIMIT 1;

              IF staff_manage_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                  'actor lacks student_service.request.manage for request scope';
              END IF;

              IF OLD.status = 'resolved' AND NEW.status = 'in_progress' THEN
                IF NEW.reopen_count <> OLD.reopen_count + 1
                   OR NEW.last_reopened_at IS NULL
                   OR NEW.status_reason IS NULL
                   OR char_length(btrim(NEW.status_reason)) < 3 THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                    'reopening a resolved request requires reopen_count increment and reason';
                END IF;
              END IF;
            END IF;
          ELSIF prio_changed THEN
            IF actor_uid = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: requester cannot modify priority';
            END IF;

            SELECT mra.id INTO staff_manage_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code = 'student_service.request.manage'
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = actor_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (
                  NEW.department_id IS NOT NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = NEW.department_id
                )
              )
            ORDER BY mra.id ASC
            LIMIT 1;

            IF staff_manage_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                'actor lacks student_service.request.manage for priority change';
            END IF;
          END IF;

          IF NEW.status = 'resolved' AND status_changed THEN
            IF NEW.resolution_summary IS NULL
               OR char_length(btrim(NEW.resolution_summary)) < 5
               OR NEW.resolved_at IS NULL
               OR NEW.resolved_by_user_id IS NULL
               OR NEW.resolved_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'resolved state needs summary, timestamp, and matching actor';
            END IF;
          END IF;

          IF NEW.status = 'closed' AND status_changed THEN
            IF NEW.closed_at IS NULL
               OR NEW.closed_by_user_id IS NULL
               OR NEW.closed_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'closed state needs closing timestamp and matching actor';
            END IF;
          END IF;

          IF NEW.status = 'cancelled' AND status_changed THEN
            IF NEW.cancelled_at IS NULL
               OR NEW.status_reason IS NULL
               OR char_length(btrim(NEW.status_reason)) < 3 THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'cancelled state requires cancelled_at and reason';
            END IF;
          END IF;

          -- Department / assignee change requires actor with student_service.request.assign.
          IF dept_changed OR assignee_changed THEN
            IF actor_uid = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN: '
                'request owner cannot assign or reassign own request';
            END IF;

            IF dept_changed THEN
              -- Check if an INSTITUTION-scoped binding authorizes the cross-department move.
              SELECT mra.id INTO actor_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.assign'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND mra.scope_type = 'INSTITUTION'
                AND mra.scope_id IS NULL
              ORDER BY mra.id ASC
              LIMIT 1;

              IF actor_mra_id IS NULL THEN
                -- Central/NULL source or target requires INSTITUTION scope; fail closed.
                IF OLD.department_id IS NULL OR NEW.department_id IS NULL THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED: '
                    'actor lacks INSTITUTION student_service.request.assign for central move';
                END IF;

                -- Independently verify an active role assignment with assign permission on SOURCE.
                SELECT mra.id INTO source_assign_mra_id
                FROM membership_role_assignments mra
                JOIN roles r
                  ON r.id = mra.role_id
                 AND r.scope_category = 'institutional'
                JOIN role_permissions rp
                  ON rp.role_id = r.id
                JOIN permissions p
                  ON p.id = rp.permission_id
                 AND p.code = 'student_service.request.assign'
                 AND p.scope_category = 'institutional'
                WHERE mra.tenant_id = NEW.tenant_id
                  AND mra.membership_id = actor_mem_id
                  AND mra.revoked_at IS NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = OLD.department_id
                ORDER BY mra.id ASC
                LIMIT 1;

                -- Independently verify an active role assignment with assign permission on TARGET.
                SELECT mra.id INTO target_assign_mra_id
                FROM membership_role_assignments mra
                JOIN roles r
                  ON r.id = mra.role_id
                 AND r.scope_category = 'institutional'
                JOIN role_permissions rp
                  ON rp.role_id = r.id
                JOIN permissions p
                  ON p.id = rp.permission_id
                 AND p.code = 'student_service.request.assign'
                 AND p.scope_category = 'institutional'
                WHERE mra.tenant_id = NEW.tenant_id
                  AND mra.membership_id = actor_mem_id
                  AND mra.revoked_at IS NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = NEW.department_id
                ORDER BY mra.id ASC
                LIMIT 1;

                IF source_assign_mra_id IS NOT NULL AND target_assign_mra_id IS NOT NULL THEN
                  actor_mra_id := target_assign_mra_id;
                END IF;
              END IF;
            ELSE
              SELECT mra.id INTO actor_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.assign'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY mra.id ASC
              LIMIT 1;
            END IF;

            IF actor_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED: '
                'actor lacks student_service.request.assign permission for source/target scope';
            END IF;
          END IF;

          -- Validate target assignee if present and (re)assigned.
          IF NEW.assigned_to_user_id IS NOT NULL AND (assignee_changed OR dept_changed) THEN
            IF NEW.assigned_to_user_id = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN: '
                'request owner cannot be assigned to own request';
            END IF;

            IF NEW.assigned_at IS NULL
               OR NEW.assigned_by_user_id IS NULL
               OR NEW.assigned_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_REQUIRED: assignment requires assigned_at and assigned_by';
            END IF;

            IF assignee_mem_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_ASSIGNEE_MEMBERSHIP: '
                'assignee must hold an active institutional membership in this tenant';
            END IF;

            SELECT mra.id INTO assignee_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code IN ('student_service.request.manage', 'student_service.request.respond')
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = assignee_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (
                  NEW.department_id IS NOT NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = NEW.department_id
                )
              )
            ORDER BY mra.id ASC
            LIMIT 1;

            IF assignee_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED: '
                'assignee lacks student service handling permission for target scope';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 2. Replace deferred status-history trigger with exact internal & public reason matching.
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

    # 3. Replace deferred audit & assignment pairing trigger with exact reason chain
    #    verification across ALL transitions and atomic assignment audit matching.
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


def downgrade() -> None:
    # Restore exact 20261228_0030 trigger functions.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_ssvc_request_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          cat_status TEXT;
          stu_user_id UUID;
          session_uid UUID;
          actor_uid UUID;
          actor_mem_id UUID;
          actor_mra_id UUID;
          staff_manage_mra_id UUID;
          student_upd_mra_id UUID;
          assignee_mem_id UUID;
          assignee_mra_id UUID;
          lock_rec RECORD;
          status_changed BOOLEAN := FALSE;
          dept_changed BOOLEAN := FALSE;
          assignee_changed BOOLEAN := FALSE;
          prio_changed BOOLEAN := FALSE;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'STUDENT_SERVICE_DELETE_PROHIBITED: requests cannot be deleted';
          END IF;

          session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'submitted' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: new requests must start in submitted';
            END IF;
            IF NEW.assigned_to_user_id IS NOT NULL
               OR NEW.assigned_at IS NOT NULL
               OR NEW.assigned_by_user_id IS NOT NULL
               OR NEW.resolved_at IS NOT NULL
               OR NEW.resolved_by_user_id IS NOT NULL
               OR NEW.closed_at IS NOT NULL
               OR NEW.closed_by_user_id IS NOT NULL
               OR NEW.withdrawn_at IS NOT NULL
               OR NEW.cancelled_at IS NOT NULL
               OR NEW.reopen_count <> 0
               OR NEW.last_reopened_at IS NOT NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: initial request cannot pre-assign or close';
            END IF;
            IF NEW.created_by_user_id IS NULL
               OR NEW.updated_by_user_id IS NULL
               OR NEW.created_by_user_id IS DISTINCT FROM NEW.requester_user_id
               OR NEW.updated_by_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_REQUIRED: '
                'created_by and updated_by must match requester_user_id on create';
            END IF;
            IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_MISMATCH: actor does not match session identity';
            END IF;

            SELECT c.status INTO cat_status
            FROM student_service_categories c
            WHERE c.tenant_id = NEW.tenant_id AND c.id = NEW.category_id
            FOR SHARE;

            IF cat_status IS NULL OR cat_status <> 'active' THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_CATEGORY_INACTIVE: selected category is inactive or missing';
            END IF;

            SELECT s.user_id INTO stu_user_id
            FROM students s
            WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
            FOR SHARE;

            IF stu_user_id IS NULL OR stu_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_STUDENT_MISMATCH: request owner does not match linked student';
            END IF;

            SELECT im.id INTO actor_mem_id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND im.user_id = NEW.requester_user_id
              AND im.status = 'active'
              AND (im.starts_at IS NULL OR im.starts_at <= now())
              AND (im.ends_at IS NULL OR im.ends_at > now())
            ORDER BY im.id ASC
            LIMIT 1
            FOR SHARE;

            IF actor_mem_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP: '
                'requester must hold an active institutional membership in this tenant';
            END IF;

            SELECT mra.id INTO actor_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code = 'student_service.self.create'
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = actor_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (mra.scope_type = 'SELF' AND mra.scope_id = NEW.requester_user_id)
              )
            ORDER BY mra.id ASC
            LIMIT 1
            FOR SHARE OF mra;

            IF actor_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                'requester lacks active student_service.self.create permission';
            END IF;

            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.request_number IS DISTINCT FROM OLD.request_number
             OR NEW.student_id IS DISTINCT FROM OLD.student_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id
             OR NEW.category_id IS DISTINCT FROM OLD.category_id
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_IMMUTABLE_KEY: request identity keys are immutable';
          END IF;

          status_changed := NEW.status IS DISTINCT FROM OLD.status;
          dept_changed := NEW.department_id IS DISTINCT FROM OLD.department_id;
          assignee_changed := NEW.assigned_to_user_id IS DISTINCT FROM OLD.assigned_to_user_id;
          prio_changed := NEW.priority IS DISTINCT FROM OLD.priority;

          IF NOT (status_changed OR dept_changed OR assignee_changed OR prio_changed) THEN
            RETURN NEW;
          END IF;

          IF OLD.status IN ('closed', 'withdrawn', 'cancelled') THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_REQUEST_CLOSED: terminal status % cannot be modified',
              OLD.status;
          END IF;

          actor_uid := NEW.updated_by_user_id;
          IF actor_uid IS NULL THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_ACTOR_REQUIRED: request mutation requires updated_by_user_id';
          END IF;
          IF session_uid IS NOT NULL AND session_uid IS DISTINCT FROM actor_uid THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          SELECT s.user_id INTO stu_user_id
          FROM students s
          WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
          FOR SHARE;

          IF stu_user_id IS NULL OR stu_user_id IS DISTINCT FROM NEW.requester_user_id THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_STUDENT_MISMATCH: request owner does not match linked student';
          END IF;

          FOR lock_rec IN
            SELECT im.id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND (
                im.user_id = actor_uid
                OR (NEW.assigned_to_user_id IS NOT NULL AND im.user_id = NEW.assigned_to_user_id)
              )
            ORDER BY im.id ASC
            FOR SHARE
          LOOP
            NULL;
          END LOOP;

          SELECT im.id INTO actor_mem_id
          FROM institutional_memberships im
          WHERE im.tenant_id = NEW.tenant_id
            AND im.user_id = actor_uid
            AND im.status = 'active'
            AND (im.starts_at IS NULL OR im.starts_at <= now())
            AND (im.ends_at IS NULL OR im.ends_at > now())
          ORDER BY im.id ASC
          LIMIT 1;

          IF actor_mem_id IS NULL THEN
            RAISE EXCEPTION
              'STUDENT_SERVICE_INVALID_ACTOR_MEMBERSHIP: '
              'actor must hold an active institutional membership in this tenant';
          END IF;

          IF NEW.assigned_to_user_id IS NOT NULL THEN
            SELECT im.id INTO assignee_mem_id
            FROM institutional_memberships im
            WHERE im.tenant_id = NEW.tenant_id
              AND im.user_id = NEW.assigned_to_user_id
              AND im.status = 'active'
              AND (im.starts_at IS NULL OR im.starts_at <= now())
              AND (im.ends_at IS NULL OR im.ends_at > now())
            ORDER BY im.id ASC
            LIMIT 1;
          END IF;

          FOR lock_rec IN
            SELECT mra.id
            FROM membership_role_assignments mra
            WHERE mra.tenant_id = NEW.tenant_id
              AND (
                mra.membership_id = actor_mem_id
                OR (assignee_mem_id IS NOT NULL AND mra.membership_id = assignee_mem_id)
              )
            ORDER BY mra.id ASC
            FOR SHARE OF mra
          LOOP
            NULL;
          END LOOP;

          IF status_changed THEN
            transition_ok := CASE OLD.status
              WHEN 'submitted' THEN NEW.status IN (
                'triaged', 'in_progress', 'waiting_for_student',
                'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'triaged' THEN NEW.status IN (
                'in_progress', 'waiting_for_student',
                'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'in_progress' THEN NEW.status IN (
                'waiting_for_student', 'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'waiting_for_student' THEN NEW.status IN (
                'in_progress', 'resolved', 'withdrawn', 'cancelled'
              )
              WHEN 'resolved' THEN NEW.status IN ('closed', 'in_progress')
              ELSE FALSE
            END;
            IF NOT COALESCE(transition_ok, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_TRANSITION: cannot move request from % to %',
                OLD.status,
                NEW.status;
            END IF;

            IF actor_uid = NEW.requester_user_id THEN
              SELECT mra.id INTO student_upd_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.self.update'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (mra.scope_type = 'SELF' AND mra.scope_id = NEW.requester_user_id)
                )
              ORDER BY mra.id ASC
              LIMIT 1;

              IF student_upd_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                  'requester lacks active student_service.self.update permission';
              END IF;

              IF NEW.status = 'withdrawn' THEN
                IF NEW.withdrawn_at IS NULL THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_TRANSITION: withdrawal requires withdrawn_at';
                END IF;
              ELSIF OLD.status = 'waiting_for_student' AND NEW.status = 'in_progress' THEN
                IF NEW.reopen_count IS DISTINCT FROM OLD.reopen_count THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                    'reply transition cannot alter reopen_count';
                END IF;
              ELSIF OLD.status = 'resolved' AND NEW.status = 'in_progress' THEN
                IF NEW.reopen_count <> OLD.reopen_count + 1
                   OR OLD.reopen_count >= 2
                   OR OLD.resolved_at IS NULL
                   OR (now() - OLD.resolved_at) > interval '14 days'
                   OR NEW.last_reopened_at IS NULL THEN
                  RAISE EXCEPTION
                    'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                    'student reopen outside allowed window or count limit';
                END IF;
              ELSE
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_STUDENT_TRANSITION: '
                  'requester cannot perform staff transition % -> %',
                  OLD.status,
                  NEW.status;
              END IF;

              IF prio_changed THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: requester cannot modify priority';
              END IF;
            ELSE
              IF NEW.status = 'withdrawn' THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_INVALID_TRANSITION: only requester may withdraw request';
              END IF;

              SELECT mra.id INTO staff_manage_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.manage'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY mra.id ASC
              LIMIT 1;

              IF staff_manage_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                  'actor lacks student_service.request.manage for request scope';
              END IF;
            END IF;
          ELSIF prio_changed THEN
            IF actor_uid = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: requester cannot modify priority';
            END IF;

            SELECT mra.id INTO staff_manage_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code = 'student_service.request.manage'
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = actor_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (
                  NEW.department_id IS NOT NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = NEW.department_id
                )
              )
            ORDER BY mra.id ASC
            LIMIT 1;

            IF staff_manage_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_PERMISSION_DENIED: '
                'actor lacks student_service.request.manage for priority change';
            END IF;
          END IF;

          IF NEW.status = 'resolved' AND status_changed THEN
            IF NEW.resolution_summary IS NULL
               OR char_length(btrim(NEW.resolution_summary)) < 5
               OR NEW.resolved_at IS NULL
               OR NEW.resolved_by_user_id IS NULL
               OR NEW.resolved_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'resolved state needs summary, timestamp, and matching actor';
            END IF;
          END IF;

          IF NEW.status = 'closed' AND status_changed THEN
            IF NEW.closed_at IS NULL
               OR NEW.closed_by_user_id IS NULL
               OR NEW.closed_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'closed state needs closing timestamp and matching actor';
            END IF;
          END IF;

          IF NEW.status = 'cancelled' AND status_changed THEN
            IF NEW.cancelled_at IS NULL
               OR NEW.status_reason IS NULL
               OR char_length(btrim(NEW.status_reason)) < 3 THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_RESOLUTION_REQUIRED: '
                'cancelled state requires cancelled_at and reason';
            END IF;
          END IF;

          IF dept_changed OR assignee_changed THEN
            IF actor_uid = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN: '
                'request owner cannot assign or reassign own request';
            END IF;

            IF dept_changed THEN
              SELECT mra.id INTO actor_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.assign'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    OLD.department_id IS NOT NULL
                    AND NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = OLD.department_id
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY mra.id ASC
              LIMIT 1;
            ELSE
              SELECT mra.id INTO actor_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'student_service.request.assign'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = actor_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    NEW.department_id IS NOT NULL
                    AND mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY mra.id ASC
              LIMIT 1;
            END IF;

            IF actor_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGN_PERMISSION_DENIED: '
                'actor lacks student_service.request.assign permission for source/target scope';
            END IF;
          END IF;

          IF NEW.assigned_to_user_id IS NOT NULL AND (assignee_changed OR dept_changed) THEN
            IF NEW.assigned_to_user_id = NEW.requester_user_id THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_SELF_ASSIGNMENT_FORBIDDEN: '
                'request owner cannot be assigned to own request';
            END IF;

            IF NEW.assigned_at IS NULL
               OR NEW.assigned_by_user_id IS NULL
               OR NEW.assigned_by_user_id IS DISTINCT FROM actor_uid THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ACTOR_REQUIRED: assignment requires assigned_at and assigned_by';
            END IF;

            IF assignee_mem_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_INVALID_ASSIGNEE_MEMBERSHIP: '
                'assignee must hold an active institutional membership in this tenant';
            END IF;

            SELECT mra.id INTO assignee_mra_id
            FROM membership_role_assignments mra
            JOIN roles r
              ON r.id = mra.role_id
             AND r.scope_category = 'institutional'
            JOIN role_permissions rp
              ON rp.role_id = r.id
            JOIN permissions p
              ON p.id = rp.permission_id
             AND p.code IN ('student_service.request.manage', 'student_service.request.respond')
             AND p.scope_category = 'institutional'
            WHERE mra.tenant_id = NEW.tenant_id
              AND mra.membership_id = assignee_mem_id
              AND mra.revoked_at IS NULL
              AND (
                (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                OR (
                  NEW.department_id IS NOT NULL
                  AND mra.scope_type = 'DEPARTMENT'
                  AND mra.scope_id = NEW.department_id
                )
              )
            ORDER BY mra.id ASC
            LIMIT 1;

            IF assignee_mra_id IS NULL THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNEE_PERMISSION_DENIED: '
                'assignee lacks student service handling permission for target scope';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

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
                TG_OP = 'INSERT'
                OR h.public_reason IS NOT DISTINCT FROM NEW.public_status_reason
              )
              AND (
                (TG_OP = 'INSERT' AND h.from_status IS NULL)
                OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
              )
              AND (
                TG_OP = 'INSERT'
                OR NEW.status NOT IN ('withdrawn', 'cancelled')
                OR (h.reason IS NOT NULL AND char_length(btrim(h.reason)) >= 3)
              )
              AND (
                TG_OP = 'INSERT'
                OR NEW.status_reason IS NULL
                OR NEW.status_reason IS NOT DISTINCT FROM OLD.status_reason
                OR h.reason IS NOT DISTINCT FROM NEW.status_reason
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
          has_assign_log BOOLEAN;
          has_assign_audit BOOLEAN;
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
                  expected_action <> 'request_withdrawn'
                  OR (
                    e.reason IS NOT NULL
                    AND e.reason IS NOT DISTINCT FROM NEW.public_status_reason
                  )
                )
                AND (
                  expected_action <> 'request_reopened_by_student'
                  OR (
                    e.reason IS NOT NULL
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
                  OR (e.reason IS NOT NULL AND char_length(btrim(e.reason)) >= 3)
                )
            ) INTO has_status_audit;

            IF NOT COALESCE(has_status_audit, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_AUDIT_REQUIRED: '
                'status or priority change requires matching same-tx audit snapshot';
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

            SELECT EXISTS (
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
            ) INTO has_assign_log;

            IF NOT COALESCE(has_assign_log, FALSE) THEN
              RAISE EXCEPTION
                'STUDENT_SERVICE_ASSIGNMENT_LOG_REQUIRED: '
                'assignment or department change requires matching same-tx log';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM student_service_audit_events e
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
                AND EXISTS (
                  SELECT 1
                  FROM student_service_assignments a2
                  WHERE a2.tenant_id = NEW.tenant_id
                    AND a2.request_id = NEW.id
                    AND a2.created_txid = pg_current_xact_id()
                    AND a2.event_type = expected_event_type
                    AND a2.reason = e.reason
                )
            ) INTO has_assign_audit;

            IF NOT COALESCE(has_assign_audit, FALSE) THEN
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
