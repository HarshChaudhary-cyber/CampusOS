"""Enforce dedicated workflow.task.manage authorization for task mutations.

Revision ID: 20261230_0042
Revises: 20261230_0041
Create Date: 2026-12-30 23:45:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.security import RoleKey
from app.modules.access.catalog import PERM_BY_CODE, ROLE_BY_KEY

revision: str = "20261230_0042"
down_revision: str | None = "20261230_0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TASK_MANAGE_PERM_CODE = "workflow.task.manage"
_TASK_MANAGE_ROLE_KEYS: tuple[RoleKey, ...] = (
    RoleKey.UNIVERSITY_ADMIN,
    RoleKey.REGISTRAR,
    RoleKey.DEPARTMENT_HEAD,
)

_HAS_CWF_PERMISSION_0042 = """
        CREATE OR REPLACE FUNCTION public.campusos_has_cwf_permission(
          p_tenant_id UUID,
          p_user_id UUID,
          p_perm_code TEXT,
          p_department_id UUID DEFAULT NULL,
          p_allow_institution BOOLEAN DEFAULT TRUE
        )
        RETURNS TEXT AS $$
        DECLARE
          v_membership_id UUID;
          v_matched_role TEXT;
        BEGIN
          IF p_tenant_id IS NULL OR p_user_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT m.id INTO v_membership_id
          FROM public.institutional_memberships m
          WHERE m.tenant_id = p_tenant_id
            AND m.user_id = p_user_id
            AND m.status = 'active'
            AND m.revoked_at IS NULL
            AND (m.ends_at IS NULL OR m.ends_at > now())
          FOR SHARE;

          IF v_membership_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT r.key INTO v_matched_role
          FROM public.membership_role_assignments mra
          JOIN public.roles r ON r.id = mra.role_id
          JOIN public.role_permissions rp ON rp.role_id = r.id
          JOIN public.permissions p ON p.id = rp.permission_id
          WHERE mra.tenant_id = p_tenant_id
            AND mra.membership_id = v_membership_id
            AND mra.revoked_at IS NULL
            AND p.code = p_perm_code
            AND (
              (mra.scope_type = 'INSTITUTION' AND p_allow_institution)
              OR (
                p_department_id IS NOT NULL
                AND mra.scope_type = 'DEPARTMENT'
                AND mra.scope_id = p_department_id
              )
            )
          LIMIT 1
          FOR SHARE OF mra;

          RETURN v_matched_role;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
"""

_HAS_CWF_PERMISSION_0039 = """
        CREATE OR REPLACE FUNCTION campusos_has_cwf_permission(
          p_tenant_id UUID,
          p_user_id UUID,
          p_perm_code TEXT,
          p_department_id UUID DEFAULT NULL,
          p_allow_institution BOOLEAN DEFAULT TRUE
        )
        RETURNS TEXT AS $$
        DECLARE
          v_membership_id UUID;
          v_matched_role TEXT;
        BEGIN
          IF p_tenant_id IS NULL OR p_user_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT m.id INTO v_membership_id
          FROM institutional_memberships m
          WHERE m.tenant_id = p_tenant_id
            AND m.user_id = p_user_id
            AND m.status = 'active'
            AND (m.ends_at IS NULL OR m.ends_at > now())
          FOR SHARE;

          IF v_membership_id IS NULL THEN
            RETURN NULL;
          END IF;

          SELECT r.key INTO v_matched_role
          FROM membership_role_assignments mra
          JOIN roles r ON r.id = mra.role_id
          JOIN role_permissions rp ON rp.role_id = r.id
          JOIN permissions p ON p.id = rp.permission_id
          WHERE mra.tenant_id = p_tenant_id
            AND mra.membership_id = v_membership_id
            AND p.code = p_perm_code
            AND (
              (mra.scope_type = 'INSTITUTION' AND p_allow_institution)
              OR (
                p_department_id IS NOT NULL
                AND mra.scope_type = 'DEPARTMENT'
                AND mra.scope_id = p_department_id
              )
            )
          LIMIT 1
          FOR SHARE OF mra;

          RETURN v_matched_role;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
"""

_ENFORCE_WF_TASK_RULES_0042 = """
        CREATE OR REPLACE FUNCTION public.campusos_enforce_wf_task_rules()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_session_uid UUID;
          v_inst_status TEXT;
          v_inst_req_uid UUID;
          v_inst_dept UUID;
          v_inst_step INTEGER;
          v_def_id UUID;
          v_require_mc BOOLEAN;
          v_actor_uid UUID;
          v_mem_id UUID;
          v_eligible BOOLEAN := FALSE;
          v_domain_ok BOOLEAN := FALSE;
          v_due_auth BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_TASK_DELETE_FORBIDDEN: workflow tasks cannot be deleted';
          END IF;

          v_session_uid := NULLIF(
            pg_catalog.current_setting('app.current_user_id', true), ''
          )::uuid;

          SELECT wi.status, wi.requester_user_id, wi.department_id, wi.definition_id,
                 wi.current_step_order
            INTO v_inst_status, v_inst_req_uid, v_inst_dept, v_def_id, v_inst_step
          FROM public.workflow_instances wi
          WHERE wi.tenant_id = NEW.tenant_id AND wi.id = NEW.instance_id
          FOR SHARE;

          SELECT wd.require_maker_checker INTO v_require_mc
          FROM public.workflow_definitions wd
          WHERE wd.tenant_id = NEW.tenant_id AND wd.id = v_def_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF v_inst_status IS DISTINCT FROM 'in_progress' OR NEW.status <> 'pending' THEN
              RAISE EXCEPTION
                'WF_TASK_INITIAL_STATE: new workflow tasks must start pending on active instances';
            END IF;
            IF NEW.step_order IS DISTINCT FROM v_inst_step THEN
              RAISE EXCEPTION
                'WF_TASK_STEP_MISMATCH: new task step_order must match instance current_step_order';
            END IF;
            IF NEW.created_by_user_id IS NULL THEN
              RAISE EXCEPTION
                'WF_TASK_ACTOR_REQUIRED: new workflow task requires created_by_user_id';
            END IF;
            IF v_session_uid IS NOT NULL
               AND v_session_uid IS DISTINCT FROM NEW.created_by_user_id THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: task creator does not match session identity';
            END IF;
            IF NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL
               OR NEW.escalated_at IS NOT NULL
               OR NEW.escalated_to_role_key IS NOT NULL
               OR NEW.escalation_reason IS NOT NULL
               OR NEW.decision_comment IS NOT NULL
               OR NEW.decision_reason IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: new task cannot carry decision or escalation state';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_id IS DISTINCT FROM OLD.instance_id
             OR NEW.step_id IS DISTINCT FROM OLD.step_id
             OR NEW.step_order IS DISTINCT FROM OLD.step_order
             OR NEW.assignment_type IS DISTINCT FROM OLD.assignment_type
             OR NEW.assigned_role_key IS DISTINCT FROM OLD.assigned_role_key
             OR NEW.assigned_department_id IS DISTINCT FROM OLD.assigned_department_id
             OR NEW.assigned_user_id IS DISTINCT FROM OLD.assigned_user_id
             OR NEW.required_domain_permission IS DISTINCT FROM OLD.required_domain_permission
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'WF_TASK_IMMUTABLE_KEY: task identity/assignment keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'returned', 'cancelled') THEN
            RAISE EXCEPTION 'WF_TASK_TERMINAL: terminal workflow task cannot be modified';
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
            IF OLD.status IN ('pending', 'escalated')
               AND NEW.due_at IS DISTINCT FROM OLD.due_at THEN
              IF NEW.acted_by_user_id IS DISTINCT FROM OLD.acted_by_user_id
                 OR NEW.acted_at IS DISTINCT FROM OLD.acted_at
                 OR NEW.decision_comment IS DISTINCT FROM OLD.decision_comment
                 OR NEW.decision_reason IS DISTINCT FROM OLD.decision_reason
                 OR NEW.escalated_at IS DISTINCT FROM OLD.escalated_at
                 OR NEW.escalated_to_role_key IS DISTINCT FROM OLD.escalated_to_role_key
                 OR NEW.escalation_reason IS DISTINCT FROM OLD.escalation_reason THEN
                RAISE EXCEPTION
                  'WF_TASK_TIMESTAMP_INVALID: due_at update cannot alter decision/escalation';
              END IF;
              v_actor_uid := NEW.updated_by_user_id;
              IF v_actor_uid IS NULL THEN
                RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: due_at update requires updated_by_user_id';
              END IF;
              IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
                RAISE EXCEPTION 'WF_ACTOR_MISMATCH: due_at actor does not match session identity';
              END IF;
              SELECT m.id INTO v_mem_id
              FROM public.institutional_memberships m
              WHERE m.tenant_id = NEW.tenant_id
                AND m.user_id = v_actor_uid
                AND m.status = 'active'
                AND m.revoked_at IS NULL
                AND (m.ends_at IS NULL OR m.ends_at > now())
              FOR SHARE;
              IF v_mem_id IS NULL THEN
                RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
              END IF;
              v_due_auth := (
                public.campusos_has_cwf_permission(
                  NEW.tenant_id,
                  v_actor_uid,
                  'workflow.task.manage',
                  COALESCE(NEW.assigned_department_id, v_inst_dept),
                  TRUE
                ) IS NOT NULL
              );
              IF NOT v_due_auth THEN
                RAISE EXCEPTION
                  'WF_TASK_DUE_DATE_DENIED: actor lacks workflow.task.manage for task scope';
              END IF;
              RETURN NEW;
            END IF;
            RAISE EXCEPTION
              'WF_TASK_INVALID_TRANSITION: workflow task update requires a status transition';
          END IF;

          IF NOT (
            (OLD.status = 'pending' AND NEW.status IN (
              'approved', 'rejected', 'returned', 'cancelled', 'escalated'
            ))
            OR (OLD.status = 'escalated' AND NEW.status IN (
              'approved', 'rejected', 'returned', 'cancelled'
            ))
          ) THEN
            RAISE EXCEPTION
              'WF_TASK_INVALID_TRANSITION: invalid workflow task transition from % to %',
              OLD.status, NEW.status;
          END IF;

          IF NEW.due_at IS DISTINCT FROM OLD.due_at THEN
            RAISE EXCEPTION
              'WF_TASK_TIMESTAMP_INVALID: due_at cannot be modified during status transition';
          END IF;

          IF NEW.status IN ('approved', 'rejected', 'returned') THEN
            v_actor_uid := NEW.acted_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: decision requires acted_by_user_id';
            END IF;
            IF NEW.acted_at IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_TIMESTAMP_INVALID: decision requires acted_at';
            END IF;
            IF NEW.escalated_at IS DISTINCT FROM OLD.escalated_at
               OR NEW.escalated_to_role_key IS DISTINCT FROM OLD.escalated_to_role_key
               OR NEW.escalation_reason IS DISTINCT FROM OLD.escalation_reason THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: escalation metadata cannot change during task decision';
            END IF;
            IF NEW.updated_by_user_id IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION
                'WF_TASK_ACTOR_MISMATCH: updated_by_user_id must match acted_by_user_id';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: decision actor does not match session identity';
            END IF;

            IF v_require_mc AND v_actor_uid = v_inst_req_uid THEN
              RAISE EXCEPTION
                'WF_MAKER_CHECKER_VIOLATION: requester cannot decide their own workflow task';
            END IF;

            SELECT m.id INTO v_mem_id
            FROM public.institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id
              AND m.user_id = v_actor_uid
              AND m.status = 'active'
              AND m.revoked_at IS NULL
              AND (m.ends_at IS NULL OR m.ends_at > now())
            FOR SHARE;

            IF v_mem_id IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM public.membership_role_assignments mra
              JOIN public.roles r ON r.id = mra.role_id
              JOIN public.role_permissions rp ON rp.role_id = r.id
              JOIN public.permissions p ON p.id = rp.permission_id
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = v_mem_id
                AND mra.revoked_at IS NULL
                AND p.code = 'workflow.task.act'
                AND (
                  (NEW.assignment_type = 'specific_user' AND v_actor_uid = NEW.assigned_user_id)
                  OR (
                    NEW.assignment_type = 'role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        NEW.assigned_department_id IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = NEW.assigned_department_id
                      )
                    )
                  )
                  OR (
                    NEW.assignment_type = 'department_role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                      )
                    )
                  )
                )
              FOR SHARE OF mra
            ) INTO v_eligible;

            IF NOT v_eligible THEN
              RAISE EXCEPTION
                'WF_TASK_ASSIGNEE_DENIED: actor is not eligible or lacks workflow.task.act';
            END IF;

            IF NEW.required_domain_permission IS NOT NULL THEN
              SELECT EXISTS (
                SELECT 1
                FROM public.membership_role_assignments mra
                JOIN public.roles r ON r.id = mra.role_id
                JOIN public.role_permissions rp ON rp.role_id = r.id
                JOIN public.permissions p ON p.id = rp.permission_id
                WHERE mra.tenant_id = NEW.tenant_id
                  AND mra.membership_id = v_mem_id
                  AND mra.revoked_at IS NULL
                  AND p.code = NEW.required_domain_permission
                  AND (
                    mra.scope_type = 'INSTITUTION'
                    OR (
                      COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                      AND mra.scope_type = 'DEPARTMENT'
                      AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                    )
                  )
                FOR SHARE OF mra
              ) INTO v_domain_ok;

              IF NOT v_domain_ok THEN
                RAISE EXCEPTION
                  'WF_TASK_DOMAIN_PERM_DENIED: actor lacks required domain permission %',
                  NEW.required_domain_permission;
              END IF;
            END IF;
          ELSIF NEW.status = 'escalated' THEN
            v_actor_uid := NEW.updated_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: escalation requires updated_by_user_id';
            END IF;
            IF NEW.escalated_at IS NULL
               OR NEW.escalated_to_role_key IS NULL
               OR NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: escalation requires escalated_at and role key';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: escalation actor does not match session identity';
            END IF;
            SELECT m.id INTO v_mem_id
            FROM public.institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id
              AND m.user_id = v_actor_uid
              AND m.status = 'active'
              AND m.revoked_at IS NULL
              AND (m.ends_at IS NULL OR m.ends_at > now())
            FOR SHARE;
            IF v_mem_id IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
            END IF;
            IF public.campusos_has_cwf_permission(
                 NEW.tenant_id,
                 v_actor_uid,
                 'workflow.task.manage',
                 COALESCE(NEW.assigned_department_id, v_inst_dept),
                 TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_TASK_ESCALATION_DENIED: actor lacks workflow.task.manage for task scope';
            END IF;
          ELSIF NEW.status = 'cancelled' THEN
            v_actor_uid := NEW.updated_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: cancellation requires updated_by_user_id';
            END IF;
            IF NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL
               OR NEW.escalated_at IS DISTINCT FROM OLD.escalated_at THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: cancelled task cannot set acted_at or change esc';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION
                'WF_ACTOR_MISMATCH: cancellation actor does not match session identity';
            END IF;
            IF v_actor_uid IS DISTINCT FROM v_inst_req_uid
               AND public.campusos_has_cwf_permission(
                 NEW.tenant_id, v_actor_uid, 'workflow.definition.manage', NULL, TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_INST_CANCEL_DENIED: actor lacks permission to cancel workflow task';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$;
"""

_ENFORCE_WF_TASK_RULES_0041 = """
        CREATE OR REPLACE FUNCTION public.campusos_enforce_wf_task_rules()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_session_uid UUID;
          v_inst_status TEXT;
          v_inst_req_uid UUID;
          v_inst_dept UUID;
          v_inst_step INTEGER;
          v_def_id UUID;
          v_require_mc BOOLEAN;
          v_actor_uid UUID;
          v_mem_id UUID;
          v_eligible BOOLEAN := FALSE;
          v_domain_ok BOOLEAN := FALSE;
          v_due_auth BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_TASK_DELETE_FORBIDDEN: workflow tasks cannot be deleted';
          END IF;

          v_session_uid := NULLIF(
            pg_catalog.current_setting('app.current_user_id', true), ''
          )::uuid;

          SELECT wi.status, wi.requester_user_id, wi.department_id, wi.definition_id,
                 wi.current_step_order
            INTO v_inst_status, v_inst_req_uid, v_inst_dept, v_def_id, v_inst_step
          FROM public.workflow_instances wi
          WHERE wi.tenant_id = NEW.tenant_id AND wi.id = NEW.instance_id
          FOR SHARE;

          SELECT wd.require_maker_checker INTO v_require_mc
          FROM public.workflow_definitions wd
          WHERE wd.tenant_id = NEW.tenant_id AND wd.id = v_def_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF v_inst_status IS DISTINCT FROM 'in_progress' OR NEW.status <> 'pending' THEN
              RAISE EXCEPTION
                'WF_TASK_INITIAL_STATE: new workflow tasks must start pending on active instances';
            END IF;
            IF NEW.step_order IS DISTINCT FROM v_inst_step THEN
              RAISE EXCEPTION
                'WF_TASK_STEP_MISMATCH: new task step_order must match instance current_step_order';
            END IF;
            IF NEW.created_by_user_id IS NULL THEN
              RAISE EXCEPTION
                'WF_TASK_ACTOR_REQUIRED: new workflow task requires created_by_user_id';
            END IF;
            IF v_session_uid IS NOT NULL
               AND v_session_uid IS DISTINCT FROM NEW.created_by_user_id THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: task creator does not match session identity';
            END IF;
            IF NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL
               OR NEW.escalated_at IS NOT NULL
               OR NEW.escalated_to_role_key IS NOT NULL
               OR NEW.escalation_reason IS NOT NULL
               OR NEW.decision_comment IS NOT NULL
               OR NEW.decision_reason IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: new task cannot carry decision or escalation state';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_id IS DISTINCT FROM OLD.instance_id
             OR NEW.step_id IS DISTINCT FROM OLD.step_id
             OR NEW.step_order IS DISTINCT FROM OLD.step_order
             OR NEW.assignment_type IS DISTINCT FROM OLD.assignment_type
             OR NEW.assigned_role_key IS DISTINCT FROM OLD.assigned_role_key
             OR NEW.assigned_department_id IS DISTINCT FROM OLD.assigned_department_id
             OR NEW.assigned_user_id IS DISTINCT FROM OLD.assigned_user_id
             OR NEW.required_domain_permission IS DISTINCT FROM OLD.required_domain_permission
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'WF_TASK_IMMUTABLE_KEY: task identity/assignment keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'returned', 'cancelled') THEN
            RAISE EXCEPTION 'WF_TASK_TERMINAL: terminal workflow task cannot be modified';
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
            IF OLD.status IN ('pending', 'escalated')
               AND NEW.due_at IS DISTINCT FROM OLD.due_at THEN
              IF NEW.acted_by_user_id IS DISTINCT FROM OLD.acted_by_user_id
                 OR NEW.acted_at IS DISTINCT FROM OLD.acted_at
                 OR NEW.decision_comment IS DISTINCT FROM OLD.decision_comment
                 OR NEW.decision_reason IS DISTINCT FROM OLD.decision_reason
                 OR NEW.escalated_at IS DISTINCT FROM OLD.escalated_at
                 OR NEW.escalated_to_role_key IS DISTINCT FROM OLD.escalated_to_role_key
                 OR NEW.escalation_reason IS DISTINCT FROM OLD.escalation_reason THEN
                RAISE EXCEPTION
                  'WF_TASK_TIMESTAMP_INVALID: due_at update cannot alter decision/escalation';
              END IF;
              v_actor_uid := NEW.updated_by_user_id;
              IF v_actor_uid IS NULL THEN
                RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: due_at update requires updated_by_user_id';
              END IF;
              IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
                RAISE EXCEPTION 'WF_ACTOR_MISMATCH: due_at actor does not match session identity';
              END IF;
              SELECT m.id INTO v_mem_id
              FROM public.institutional_memberships m
              WHERE m.tenant_id = NEW.tenant_id
                AND m.user_id = v_actor_uid
                AND m.status = 'active'
                AND m.revoked_at IS NULL
                AND (m.ends_at IS NULL OR m.ends_at > now())
              FOR SHARE;
              IF v_mem_id IS NULL THEN
                RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
              END IF;
              v_due_auth := (
                public.campusos_has_cwf_permission(
                  NEW.tenant_id,
                  v_actor_uid,
                  'workflow.definition.manage',
                  COALESCE(NEW.assigned_department_id, v_inst_dept),
                  TRUE
                ) IS NOT NULL
                OR public.campusos_has_cwf_permission(
                  NEW.tenant_id,
                  v_actor_uid,
                  'workflow.report.view',
                  COALESCE(NEW.assigned_department_id, v_inst_dept),
                  TRUE
                ) IS NOT NULL
              );
              IF NOT v_due_auth THEN
                RAISE EXCEPTION
                  'WF_TASK_DUE_DATE_DENIED: actor lacks permission to alter task due_at';
              END IF;
              RETURN NEW;
            END IF;
            RAISE EXCEPTION
              'WF_TASK_INVALID_TRANSITION: workflow task update requires a status transition';
          END IF;

          IF NOT (
            (OLD.status = 'pending' AND NEW.status IN (
              'approved', 'rejected', 'returned', 'cancelled', 'escalated'
            ))
            OR (OLD.status = 'escalated' AND NEW.status IN (
              'approved', 'rejected', 'returned', 'cancelled'
            ))
          ) THEN
            RAISE EXCEPTION
              'WF_TASK_INVALID_TRANSITION: invalid workflow task transition from % to %',
              OLD.status, NEW.status;
          END IF;

          IF NEW.due_at IS DISTINCT FROM OLD.due_at THEN
            RAISE EXCEPTION
              'WF_TASK_TIMESTAMP_INVALID: due_at cannot be modified during status transition';
          END IF;

          IF NEW.status IN ('approved', 'rejected', 'returned') THEN
            v_actor_uid := NEW.acted_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: decision requires acted_by_user_id';
            END IF;
            IF NEW.acted_at IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_TIMESTAMP_INVALID: decision requires acted_at';
            END IF;
            IF NEW.escalated_at IS DISTINCT FROM OLD.escalated_at
               OR NEW.escalated_to_role_key IS DISTINCT FROM OLD.escalated_to_role_key
               OR NEW.escalation_reason IS DISTINCT FROM OLD.escalation_reason THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: escalation metadata cannot change during task decision';
            END IF;
            IF NEW.updated_by_user_id IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION
                'WF_TASK_ACTOR_MISMATCH: updated_by_user_id must match acted_by_user_id';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: decision actor does not match session identity';
            END IF;

            IF v_require_mc AND v_actor_uid = v_inst_req_uid THEN
              RAISE EXCEPTION
                'WF_MAKER_CHECKER_VIOLATION: requester cannot decide their own workflow task';
            END IF;

            SELECT m.id INTO v_mem_id
            FROM public.institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id
              AND m.user_id = v_actor_uid
              AND m.status = 'active'
              AND m.revoked_at IS NULL
              AND (m.ends_at IS NULL OR m.ends_at > now())
            FOR SHARE;

            IF v_mem_id IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_MEMBERSHIP_INVALID: actor lacks active tenant membership';
            END IF;

            SELECT EXISTS (
              SELECT 1
              FROM public.membership_role_assignments mra
              JOIN public.roles r ON r.id = mra.role_id
              JOIN public.role_permissions rp ON rp.role_id = r.id
              JOIN public.permissions p ON p.id = rp.permission_id
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = v_mem_id
                AND mra.revoked_at IS NULL
                AND p.code = 'workflow.task.act'
                AND (
                  (NEW.assignment_type = 'specific_user' AND v_actor_uid = NEW.assigned_user_id)
                  OR (
                    NEW.assignment_type = 'role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        NEW.assigned_department_id IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = NEW.assigned_department_id
                      )
                    )
                  )
                  OR (
                    NEW.assignment_type = 'department_role'
                    AND r.key = NEW.assigned_role_key
                    AND (
                      mra.scope_type = 'INSTITUTION'
                      OR (
                        COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                        AND mra.scope_type = 'DEPARTMENT'
                        AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                      )
                    )
                  )
                )
              FOR SHARE OF mra
            ) INTO v_eligible;

            IF NOT v_eligible THEN
              RAISE EXCEPTION
                'WF_TASK_ASSIGNEE_DENIED: actor is not eligible or lacks workflow.task.act';
            END IF;

            IF NEW.required_domain_permission IS NOT NULL THEN
              SELECT EXISTS (
                SELECT 1
                FROM public.membership_role_assignments mra
                JOIN public.roles r ON r.id = mra.role_id
                JOIN public.role_permissions rp ON rp.role_id = r.id
                JOIN public.permissions p ON p.id = rp.permission_id
                WHERE mra.tenant_id = NEW.tenant_id
                  AND mra.membership_id = v_mem_id
                  AND mra.revoked_at IS NULL
                  AND p.code = NEW.required_domain_permission
                  AND (
                    mra.scope_type = 'INSTITUTION'
                    OR (
                      COALESCE(NEW.assigned_department_id, v_inst_dept) IS NOT NULL
                      AND mra.scope_type = 'DEPARTMENT'
                      AND mra.scope_id = COALESCE(NEW.assigned_department_id, v_inst_dept)
                    )
                  )
                FOR SHARE OF mra
              ) INTO v_domain_ok;

              IF NOT v_domain_ok THEN
                RAISE EXCEPTION
                  'WF_TASK_DOMAIN_PERM_DENIED: actor lacks required domain permission %',
                  NEW.required_domain_permission;
              END IF;
            END IF;
          ELSIF NEW.status = 'escalated' THEN
            v_actor_uid := NEW.updated_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: escalation requires updated_by_user_id';
            END IF;
            IF NEW.escalated_at IS NULL
               OR NEW.escalated_to_role_key IS NULL
               OR NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: escalation requires escalated_at and role key';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION 'WF_ACTOR_MISMATCH: escalation actor does not match session identity';
            END IF;
            IF public.campusos_has_cwf_permission(
                 NEW.tenant_id,
                 v_actor_uid,
                 'workflow.definition.manage',
                 COALESCE(NEW.assigned_department_id, v_inst_dept),
                 TRUE
               ) IS NULL
               AND public.campusos_has_cwf_permission(
                 NEW.tenant_id,
                 v_actor_uid,
                 'workflow.report.view',
                 COALESCE(NEW.assigned_department_id, v_inst_dept),
                 TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_TASK_ESCALATION_DENIED: actor lacks permission to escalate workflow task';
            END IF;
          ELSIF NEW.status = 'cancelled' THEN
            v_actor_uid := NEW.updated_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: cancellation requires updated_by_user_id';
            END IF;
            IF NEW.acted_at IS NOT NULL
               OR NEW.acted_by_user_id IS NOT NULL
               OR NEW.escalated_at IS DISTINCT FROM OLD.escalated_at THEN
              RAISE EXCEPTION
                'WF_TASK_TIMESTAMP_INVALID: cancelled task cannot set acted_at or change esc';
            END IF;
            IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
              RAISE EXCEPTION
                'WF_ACTOR_MISMATCH: cancellation actor does not match session identity';
            END IF;
            IF v_actor_uid IS DISTINCT FROM v_inst_req_uid
               AND public.campusos_has_cwf_permission(
                 NEW.tenant_id, v_actor_uid, 'workflow.definition.manage', NULL, TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_INST_CANCEL_DENIED: actor lacks permission to cancel workflow task';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$;
"""


def upgrade() -> None:
    conn = op.get_bind()
    perm_def = PERM_BY_CODE[_TASK_MANAGE_PERM_CODE]

    conn.execute(
        sa.text(
            "INSERT INTO public.permissions (id, code, scope_category, description) "
            "VALUES (:id, :code, :scope_category, :description) "
            "ON CONFLICT (id) DO UPDATE SET "
            "code = EXCLUDED.code, "
            "scope_category = EXCLUDED.scope_category, "
            "description = EXCLUDED.description"
        ),
        {
            "id": perm_def.id,
            "code": perm_def.code,
            "scope_category": perm_def.scope_category,
            "description": perm_def.description,
        },
    )

    insert_rp = sa.text(
        "INSERT INTO public.role_permissions (role_id, permission_id) "
        "SELECT r.id, :permission_id FROM public.roles r "
        "WHERE r.id = :role_id "
        "ON CONFLICT DO NOTHING"
    )
    for role_key in _TASK_MANAGE_ROLE_KEYS:
        role_def = ROLE_BY_KEY[role_key]
        conn.execute(insert_rp, {"role_id": role_def.id, "permission_id": perm_def.id})

    op.execute(_HAS_CWF_PERMISSION_0042)
    op.execute(_ENFORCE_WF_TASK_RULES_0042)


def downgrade() -> None:
    op.execute(_ENFORCE_WF_TASK_RULES_0041)
    op.execute(_HAS_CWF_PERMISSION_0039)

    conn = op.get_bind()
    perm_def = PERM_BY_CODE[_TASK_MANAGE_PERM_CODE]
    conn.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = :pid"),
        {"pid": perm_def.id},
    )
    conn.execute(
        sa.text("DELETE FROM public.permissions WHERE id = :pid"),
        {"pid": perm_def.id},
    )
