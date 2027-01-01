"""Complete workflow timestamp audit provenance & transition integrity (`022S`).

Revision ID: 20261230_0041
Revises: 20261230_0040
Create Date: 2027-01-01 10:30:00.000000+00:00

Hardens `CAMPUSOS-022R`:
1. Strict, null-aware, type-checked PostgreSQL `TIMESTAMPTZ` JSONB matcher
   (`campusos_cwf_jsonb_matches_opt_timestamptz`) preserving timezone-aware
   microsecond precision while rejecting missing keys, NULL/type mismatches,
   date-only strings, naive timestamps, and malformed strings.
2. Complete canonical JSONB snapshot matching on `workflow_instances`
   (replacing lossy `completed_at_set` with exact `completed_at` and adding
   `domain_action_executed_at`, `updated_by_user_id`, `cancelled_by_user_id`,
   `summary`, `requester_membership_id`) and `workflow_tasks` (adding exact
   `due_at`, `escalated_at`, `acted_at`, `created_by_user_id`, `updated_by_user_id`).
3. Database transition & timestamp lifecycle integrity in
   `campusos_enforce_wf_instance_rules` and `campusos_enforce_wf_task_rules`
   plus audited `workflow_task.due_date_updated` support in
   `campusos_verify_wf_task_audit`, preserving `SECURITY DEFINER` and `REVOKE ALL`
   restrictions and `campusos_internal.cwf_consumed_events` ledger guarantees.
4. Safe downgrade restoring exact `20261230_0040` functions without altering data.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261230_0041"
down_revision: str | None = "20261230_0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Strict, null-aware, type-checked TIMESTAMPTZ JSONB matcher
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_jsonb_matches_opt_timestamptz(
          snapshot JSONB,
          key_name TEXT,
          expected_val TIMESTAMPTZ
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        STABLE
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
          raw_text TEXT;
          parsed_ts TIMESTAMPTZ;
        BEGIN
          IF snapshot IS NULL OR pg_catalog.jsonb_typeof(snapshot) <> 'object' THEN
            RETURN FALSE;
          END IF;
          IF NOT (snapshot ? key_name) THEN
            RETURN FALSE;
          END IF;
          field_val := snapshot -> key_name;
          field_type := pg_catalog.jsonb_typeof(field_val);
          IF expected_val IS NULL THEN
            RETURN field_type = 'null';
          END IF;
          IF field_type <> 'string' THEN
            RETURN FALSE;
          END IF;
          raw_text := field_val #>> '{}';
          IF raw_text !~
             '^[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}'
             '([.][0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$' THEN
            RETURN FALSE;
          END IF;
          BEGIN
            parsed_ts := raw_text::timestamptz;
          EXCEPTION WHEN OTHERS THEN
            RETURN FALSE;
          END;
          RETURN parsed_ts = expected_val;
        END;
        $$;
        """
    )

    # 2. Replace workflow_instances and workflow_tasks snapshot matchers with exact timestamps
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_match_wf_instance_snapshot(
          snapshot JSONB,
          p_row public.workflow_instances
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        STABLE
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RETURN (
            public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'instance_code', p_row.instance_code
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'definition_id', p_row.definition_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'definition_version', p_row.definition_version
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'target_domain', p_row.target_domain
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'entity_type', p_row.entity_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'entity_id', p_row.entity_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'summary', p_row.summary)
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'current_step_order', p_row.current_step_order
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'requester_user_id', p_row.requester_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'requester_membership_id', p_row.requester_membership_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_timestamptz(
              snapshot, 'completed_at', p_row.completed_at
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'cancelled_reason', p_row.cancelled_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'cancelled_by_user_id', p_row.cancelled_by_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'updated_by_user_id', p_row.updated_by_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'status_reason', p_row.status_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_status', p_row.domain_action_status
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_type', p_row.domain_action_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot,
              'domain_action_idempotency_key',
              p_row.domain_action_idempotency_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'domain_action_attempt_count', p_row.domain_action_attempt_count
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_last_error', p_row.domain_action_last_error
            )
            AND public.campusos_cwf_jsonb_matches_opt_timestamptz(
              snapshot, 'domain_action_executed_at', p_row.domain_action_executed_at
            )
          );
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_match_wf_task_snapshot(
          snapshot JSONB,
          p_row public.workflow_tasks
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        STABLE
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RETURN (
            public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'instance_id', p_row.instance_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'step_id', p_row.step_id::text)
            AND public.campusos_cwf_jsonb_matches_opt_int(snapshot, 'step_order', p_row.step_order)
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assignment_type', p_row.assignment_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_role_key', p_row.assigned_role_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_department_id', p_row.assigned_department_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_user_id', p_row.assigned_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'required_domain_permission', p_row.required_domain_permission
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND public.campusos_cwf_jsonb_matches_opt_timestamptz(
              snapshot, 'due_at', p_row.due_at
            )
            AND public.campusos_cwf_jsonb_matches_opt_timestamptz(
              snapshot, 'escalated_at', p_row.escalated_at
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'escalated_to_role_key', p_row.escalated_to_role_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'escalation_reason', p_row.escalation_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'acted_by_user_id', p_row.acted_by_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_timestamptz(
              snapshot, 'acted_at', p_row.acted_at
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'decision_comment', p_row.decision_comment
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'decision_reason', p_row.decision_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'created_by_user_id', p_row.created_by_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'updated_by_user_id', p_row.updated_by_user_id::text
            )
          );
        END;
        $$;
        """
    )

    # 3. Harden synchronous workflow_instances & workflow_tasks timestamp/lifecycle rules
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_enforce_wf_instance_rules()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_def_status TEXT;
          v_def_domain TEXT;
          v_def_ver INTEGER;
          v_req_status TEXT;
          v_req_uid UUID;
          v_is_ext BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_INST_DELETE_FORBIDDEN: workflow instances cannot be deleted';
          END IF;

          v_session_uid := NULLIF(
            pg_catalog.current_setting('app.current_user_id', true), ''
          )::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.requester_user_id
                              ELSE COALESCE(NEW.updated_by_user_id, NEW.cancelled_by_user_id) END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION 'WF_ACTOR_REQUIRED: workflow instance mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
            RAISE EXCEPTION 'WF_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          v_is_ext := NEW.entity_type IN (
            'research_proposal', 'admission_application', 'fee_payment', 'examination'
          );

          IF TG_OP = 'INSERT' THEN
            SELECT d.status, d.target_domain, d.version_number
              INTO v_def_status, v_def_domain, v_def_ver
            FROM public.workflow_definitions d
            WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.definition_id
            FOR SHARE;

            IF v_def_status IS DISTINCT FROM 'active' THEN
              RAISE EXCEPTION
                'WF_DEF_NOT_ACTIVE: workflow instances require an active workflow definition';
            END IF;
            IF v_def_domain IS DISTINCT FROM NEW.target_domain
               OR v_def_ver IS DISTINCT FROM NEW.definition_version THEN
              RAISE EXCEPTION
                'WF_DEF_METADATA_MISMATCH: instance domain/version must match workflow definition';
            END IF;

            SELECT m.status, m.user_id INTO v_req_status, v_req_uid
            FROM public.institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id AND m.id = NEW.requester_membership_id
            FOR SHARE;

            IF v_req_status IS DISTINCT FROM 'active'
               OR v_req_uid IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'WF_REQUESTER_INACTIVE: requester must have an active membership in this tenant';
            END IF;

            IF NEW.status <> 'in_progress' OR NEW.current_step_order <> 1 THEN
              RAISE EXCEPTION
                'WF_INST_INITIAL_STATE: workflow instances must begin at in_progress step 1';
            END IF;
            IF v_is_ext AND NEW.domain_action_status NOT IN ('pending', 'not_required') THEN
              RAISE EXCEPTION
                'WF_INST_INITIAL_DOMAIN_STATE: new external workflow cannot start finalized';
            END IF;
            IF NEW.completed_at IS NOT NULL
               OR NEW.domain_action_executed_at IS NOT NULL
               OR NEW.cancelled_by_user_id IS NOT NULL
               OR NEW.cancelled_reason IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_INST_TIMESTAMP_INVALID: new workflow cannot carry completion timestamps';
            END IF;
            IF NEW.updated_by_user_id IS NOT NULL
               AND NEW.updated_by_user_id IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'WF_ACTOR_MISMATCH: initial updated_by_user_id must match requester';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_code IS DISTINCT FROM OLD.instance_code
             OR NEW.definition_id IS DISTINCT FROM OLD.definition_id
             OR NEW.definition_version IS DISTINCT FROM OLD.definition_version
             OR NEW.target_domain IS DISTINCT FROM OLD.target_domain
             OR NEW.entity_type IS DISTINCT FROM OLD.entity_type
             OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
             OR NEW.department_id IS DISTINCT FROM OLD.department_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id
             OR NEW.requester_membership_id IS DISTINCT FROM OLD.requester_membership_id
             OR NEW.title IS DISTINCT FROM OLD.title
             OR NEW.summary IS DISTINCT FROM OLD.summary
             OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
            RAISE EXCEPTION 'WF_INST_IMMUTABLE_KEY: workflow instance identity keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'cancelled') THEN
            RAISE EXCEPTION 'WF_INST_TERMINAL: terminal workflow instance cannot be modified';
          END IF;

          IF NOT (
            (OLD.status = 'in_progress' AND NEW.status IN (
              'in_progress', 'returned_for_correction', 'approved', 'rejected', 'cancelled'
            ))
            OR (
              OLD.status = 'returned_for_correction'
              AND NEW.status IN ('in_progress', 'cancelled')
            )
          ) THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: invalid workflow status transition from % to %',
              OLD.status, NEW.status;
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order
             AND NEW.domain_action_status IS NOT DISTINCT FROM 'failed_retryable'
             AND NEW.domain_action_attempt_count <= OLD.domain_action_attempt_count THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: failed_retryable update must increment attempt_count';
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order
             AND NEW.domain_action_status IS DISTINCT FROM 'failed_retryable' THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: instance update requires a valid state transition';
          END IF;

          IF NEW.status = 'cancelled' THEN
            IF v_actor_uid IS DISTINCT FROM OLD.requester_user_id
               AND public.campusos_has_cwf_permission(
                 NEW.tenant_id, v_actor_uid, 'workflow.definition.manage', NULL, TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_INST_CANCEL_DENIED: only requester or workflow.definition.manage may cancel';
            END IF;
            IF NEW.cancelled_by_user_id IS NULL
               OR NEW.cancelled_by_user_id IS DISTINCT FROM v_actor_uid
               OR NEW.cancelled_reason IS NULL
               OR pg_catalog.char_length(pg_catalog.btrim(NEW.cancelled_reason)) < 3 THEN
              RAISE EXCEPTION
                'WF_INST_TIMESTAMP_INVALID: cancellation requires matching actor and reason';
            END IF;
          ELSE
            IF NEW.cancelled_by_user_id IS NOT NULL OR NEW.cancelled_reason IS NOT NULL THEN
              RAISE EXCEPTION
                'WF_INST_TIMESTAMP_INVALID: non-cancelled workflow cannot set cancellation fields';
            END IF;
          END IF;

          IF NEW.domain_action_status IN ('succeeded', 'reconciled') THEN
            IF NEW.domain_action_executed_at IS NULL OR NEW.domain_action_type IS NULL THEN
              RAISE EXCEPTION
                'WF_INST_TIMESTAMP_INVALID: finalized domain action requires executed_at and type';
            END IF;
          ELSIF NEW.domain_action_executed_at IS NOT NULL THEN
            RAISE EXCEPTION
              'WF_INST_TIMESTAMP_INVALID: incomplete domain action cannot set executed_at';
          END IF;

          IF OLD.domain_action_status IN ('succeeded', 'reconciled')
             AND (
               NEW.domain_action_status IS DISTINCT FROM OLD.domain_action_status
               OR NEW.domain_action_executed_at IS DISTINCT FROM OLD.domain_action_executed_at
             ) THEN
            RAISE EXCEPTION
              'WF_INST_TIMESTAMP_INVALID: finalized domain action execution cannot be rewritten';
          END IF;

          IF (
            NEW.status = 'approved'
            AND NEW.entity_type IN (
              'research_proposal', 'admission_application', 'fee_payment', 'examination'
            )
            AND NEW.domain_action_status NOT IN ('succeeded', 'reconciled')
          ) OR (
            NEW.status = 'rejected'
            AND NEW.entity_type IN ('research_proposal', 'admission_application')
            AND NEW.domain_action_status NOT IN ('succeeded', 'reconciled')
          ) THEN
            RAISE EXCEPTION
              'WF_DOMAIN_FINALITY_REQUIRED: external domain action must succeed before finality';
          END IF;

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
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
    )

    # 4. Update deferred SECURITY DEFINER task audit trigger to audit due_at updates as well
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_wf_task_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          v_txid xid8 := pg_catalog.pg_current_xact_id();
          v_actor UUID;
          v_action TEXT;
          v_reason TEXT;
          v_is_reassign BOOLEAN := FALSE;
          v_hist_id UUID;
          v_audit_id UUID;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            v_actor := NEW.created_by_user_id;
            v_reason := NULL;

            SELECT EXISTS (
              SELECT 1
              FROM public.workflow_tasks prev_t
              WHERE prev_t.tenant_id = NEW.tenant_id
                AND prev_t.instance_id = NEW.instance_id
                AND prev_t.step_order = NEW.step_order
                AND prev_t.id <> NEW.id
                AND prev_t.status = 'returned'
            ) INTO v_is_reassign;

            IF v_is_reassign THEN
              v_action := 'workflow_task.reassigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'resubmitted'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: reassigned task requires matching resubmitted history';
              END IF;
            ELSIF NEW.step_order > 1 THEN
              v_action := 'workflow_task.assigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'task_assigned'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND NOT EXISTS (
                  SELECT 1
                  FROM campusos_internal.cwf_consumed_events c
                  WHERE c.txid = v_txid
                    AND c.event_kind = 'workflow_history'
                    AND c.event_id = h.id
                )
              ORDER BY h.created_at ASC, h.id ASC
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: step advancement task requires task_assigned history';
              END IF;
              PERFORM campusos_internal.claim_cwf_event(
                'workflow_history', v_hist_id, NEW.tenant_id
              );
            ELSE
              v_action := 'workflow_task.assigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'started'
                AND h.step_order = 1
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: initial workflow task requires started history';
              END IF;
            END IF;
          ELSIF NEW.status IS NOT DISTINCT FROM OLD.status
                AND NEW.due_at IS DISTINCT FROM OLD.due_at THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_task.due_date_updated';
            v_reason := NULL;
          ELSE
            v_actor := CASE
              WHEN NEW.status IN ('approved', 'rejected', 'returned') THEN NEW.acted_by_user_id
              ELSE NEW.updated_by_user_id
            END;
            v_action := 'workflow_task.' || NEW.status;
            IF NEW.status IN ('approved', 'rejected', 'returned') THEN
              v_reason := pg_catalog.left(
                COALESCE(NEW.decision_reason, NEW.decision_comment), 255
              );
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = NEW.status
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND COALESCE(
                  h.reason, pg_catalog.left(h.comment, 255)
                ) IS NOT DISTINCT FROM v_reason
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task decision requires matching workflow_history';
              END IF;
            ELSIF NEW.status = 'escalated' THEN
              v_reason := pg_catalog.left(NEW.escalation_reason, 255);
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'escalated'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND h.reason IS NOT DISTINCT FROM v_reason
                AND NOT EXISTS (
                  SELECT 1
                  FROM campusos_internal.cwf_consumed_events c
                  WHERE c.txid = v_txid
                    AND c.event_kind = 'workflow_history'
                    AND c.event_id = h.id
                )
              ORDER BY h.created_at ASC, h.id ASC
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task escalation requires matching workflow_history';
              END IF;
              PERFORM campusos_internal.claim_cwf_event(
                'workflow_history', v_hist_id, NEW.tenant_id
              );
            ELSIF NEW.status = 'cancelled' THEN
              v_reason := pg_catalog.left(NEW.decision_reason, 255);
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'cancelled'
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND h.reason IS NOT DISTINCT FROM v_reason
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task cancellation requires matching workflow_history';
              END IF;
            ELSE
              RAISE EXCEPTION
                'WF_TASK_MISSING_AUDIT: unsupported task status transition %', NEW.status;
            END IF;
          END IF;

          IF v_actor IS NULL THEN
            RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: task provenance requires actor';
          END IF;

          SELECT e.id INTO v_audit_id
          FROM public.comms_workflow_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'workflow_task'
            AND e.entity_id = NEW.id
            AND e.action = v_action
            AND e.actor_user_id = v_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = v_txid
            AND e.reason IS NOT DISTINCT FROM v_reason
            AND (
              (TG_OP = 'INSERT' AND public.campusos_cwf_jsonb_is_null(e.previous_snapshot))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_cwf_match_wf_task_snapshot(e.previous_snapshot, OLD)
              )
            )
            AND public.campusos_cwf_match_wf_task_snapshot(e.new_snapshot, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.cwf_consumed_events c
              WHERE c.txid = v_txid
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF v_audit_id IS NULL THEN
            RAISE EXCEPTION
              'WF_TASK_MISSING_AUDIT: exact same-transaction audit provenance required for task %',
              NEW.id;
          END IF;
          PERFORM campusos_internal.claim_cwf_event('audit_event', v_audit_id, NEW.tenant_id);

          RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_task_audit() FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_instance_audit() "
        "FROM PUBLIC, campusos_app;"
    )


def downgrade() -> None:
    """Restore exact 20261230_0040 snapshot matchers and trigger functions."""
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_match_wf_instance_snapshot(
          snapshot JSONB,
          p_row public.workflow_instances
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RETURN (
            public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'instance_code', p_row.instance_code
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'definition_id', p_row.definition_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'definition_version', p_row.definition_version
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'target_domain', p_row.target_domain
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'entity_type', p_row.entity_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'entity_id', p_row.entity_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'current_step_order', p_row.current_step_order
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'requester_user_id', p_row.requester_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_bool(
              snapshot, 'completed_at_set', p_row.completed_at IS NOT NULL
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'cancelled_reason', p_row.cancelled_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'status_reason', p_row.status_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_status', p_row.domain_action_status
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_type', p_row.domain_action_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot,
              'domain_action_idempotency_key',
              p_row.domain_action_idempotency_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_int(
              snapshot, 'domain_action_attempt_count', p_row.domain_action_attempt_count
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'domain_action_last_error', p_row.domain_action_last_error
            )
          );
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_match_wf_task_snapshot(
          snapshot JSONB,
          p_row public.workflow_tasks
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RETURN (
            public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'instance_id', p_row.instance_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'step_id', p_row.step_id::text)
            AND public.campusos_cwf_jsonb_matches_opt_int(snapshot, 'step_order', p_row.step_order)
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assignment_type', p_row.assignment_type
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_role_key', p_row.assigned_role_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_department_id', p_row.assigned_department_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'assigned_user_id', p_row.assigned_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'required_domain_permission', p_row.required_domain_permission
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'escalated_to_role_key', p_row.escalated_to_role_key
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'escalation_reason', p_row.escalation_reason
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'acted_by_user_id', p_row.acted_by_user_id::text
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'decision_comment', p_row.decision_comment
            )
            AND public.campusos_cwf_jsonb_matches_opt_text(
              snapshot, 'decision_reason', p_row.decision_reason
            )
          );
        END;
        $$;
        """
    )

    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_jsonb_matches_opt_timestamptz("
        "JSONB, TEXT, TIMESTAMPTZ);"
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_enforce_wf_instance_rules()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_def_status TEXT;
          v_def_domain TEXT;
          v_def_ver INTEGER;
          v_req_status TEXT;
          v_req_uid UUID;
          v_is_ext BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_INST_DELETE_FORBIDDEN: workflow instances cannot be deleted';
          END IF;

          v_session_uid := NULLIF(
            pg_catalog.current_setting('app.current_user_id', true), ''
          )::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.requester_user_id
                              ELSE COALESCE(NEW.updated_by_user_id, NEW.cancelled_by_user_id) END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION 'WF_ACTOR_REQUIRED: workflow instance mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND v_session_uid IS DISTINCT FROM v_actor_uid THEN
            RAISE EXCEPTION 'WF_ACTOR_MISMATCH: actor does not match session identity';
          END IF;

          v_is_ext := NEW.entity_type IN (
            'research_proposal', 'admission_application', 'fee_payment', 'examination'
          );

          IF TG_OP = 'INSERT' THEN
            SELECT d.status, d.target_domain, d.version_number
              INTO v_def_status, v_def_domain, v_def_ver
            FROM public.workflow_definitions d
            WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.definition_id
            FOR SHARE;

            IF v_def_status IS DISTINCT FROM 'active' THEN
              RAISE EXCEPTION
                'WF_DEF_NOT_ACTIVE: workflow instances require an active workflow definition';
            END IF;
            IF v_def_domain IS DISTINCT FROM NEW.target_domain
               OR v_def_ver IS DISTINCT FROM NEW.definition_version THEN
              RAISE EXCEPTION
                'WF_DEF_METADATA_MISMATCH: instance domain/version must match workflow definition';
            END IF;

            SELECT m.status, m.user_id INTO v_req_status, v_req_uid
            FROM public.institutional_memberships m
            WHERE m.tenant_id = NEW.tenant_id AND m.id = NEW.requester_membership_id
            FOR SHARE;

            IF v_req_status IS DISTINCT FROM 'active'
               OR v_req_uid IS DISTINCT FROM NEW.requester_user_id THEN
              RAISE EXCEPTION
                'WF_REQUESTER_INACTIVE: requester must have an active membership in this tenant';
            END IF;

            IF NEW.status <> 'in_progress' OR NEW.current_step_order <> 1 THEN
              RAISE EXCEPTION
                'WF_INST_INITIAL_STATE: workflow instances must begin at in_progress step 1';
            END IF;
            IF v_is_ext AND NEW.domain_action_status NOT IN ('pending', 'not_required') THEN
              RAISE EXCEPTION
                'WF_INST_INITIAL_DOMAIN_STATE: new external workflow cannot start finalized';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_code IS DISTINCT FROM OLD.instance_code
             OR NEW.definition_id IS DISTINCT FROM OLD.definition_id
             OR NEW.definition_version IS DISTINCT FROM OLD.definition_version
             OR NEW.target_domain IS DISTINCT FROM OLD.target_domain
             OR NEW.entity_type IS DISTINCT FROM OLD.entity_type
             OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
             OR NEW.department_id IS DISTINCT FROM OLD.department_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id
             OR NEW.requester_membership_id IS DISTINCT FROM OLD.requester_membership_id
             OR NEW.title IS DISTINCT FROM OLD.title
             OR NEW.summary IS DISTINCT FROM OLD.summary THEN
            RAISE EXCEPTION 'WF_INST_IMMUTABLE_KEY: workflow instance identity keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'cancelled') THEN
            RAISE EXCEPTION 'WF_INST_TERMINAL: terminal workflow instance cannot be modified';
          END IF;

          IF NOT (
            (OLD.status = 'in_progress' AND NEW.status IN (
              'in_progress', 'returned_for_correction', 'approved', 'rejected', 'cancelled'
            ))
            OR (
              OLD.status = 'returned_for_correction'
              AND NEW.status IN ('in_progress', 'cancelled')
            )
          ) THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: invalid workflow status transition from % to %',
              OLD.status, NEW.status;
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order
             AND NEW.domain_action_status IS NOT DISTINCT FROM 'failed_retryable'
             AND NEW.domain_action_attempt_count <= OLD.domain_action_attempt_count THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: failed_retryable update must increment attempt_count';
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order
             AND NEW.domain_action_status IS DISTINCT FROM 'failed_retryable' THEN
            RAISE EXCEPTION
              'WF_INST_INVALID_TRANSITION: instance update requires a valid state transition';
          END IF;

          IF NEW.status = 'cancelled' THEN
            IF v_actor_uid IS DISTINCT FROM OLD.requester_user_id
               AND public.campusos_has_cwf_permission(
                 NEW.tenant_id, v_actor_uid, 'workflow.definition.manage', NULL, TRUE
               ) IS NULL THEN
              RAISE EXCEPTION
                'WF_INST_CANCEL_DENIED: only requester or workflow.definition.manage may cancel';
            END IF;
          END IF;

          IF (
            NEW.status = 'approved'
            AND NEW.entity_type IN (
              'research_proposal', 'admission_application', 'fee_payment', 'examination'
            )
            AND NEW.domain_action_status NOT IN ('succeeded', 'reconciled')
          ) OR (
            NEW.status = 'rejected'
            AND NEW.entity_type IN ('research_proposal', 'admission_application')
            AND NEW.domain_action_status NOT IN ('succeeded', 'reconciled')
          ) THEN
            RAISE EXCEPTION
              'WF_DOMAIN_FINALITY_REQUIRED: external domain action must succeed before finality';
          END IF;

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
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
             OR NEW.created_by_user_id IS DISTINCT FROM OLD.created_by_user_id THEN
            RAISE EXCEPTION 'WF_TASK_IMMUTABLE_KEY: task identity/assignment keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'returned', 'cancelled') THEN
            RAISE EXCEPTION 'WF_TASK_TERMINAL: terminal workflow task cannot be modified';
          END IF;

          IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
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

          IF NEW.status IN ('approved', 'rejected', 'returned') THEN
            v_actor_uid := NEW.acted_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: decision requires acted_by_user_id';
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
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_wf_task_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          v_txid xid8 := pg_catalog.pg_current_xact_id();
          v_actor UUID;
          v_action TEXT;
          v_reason TEXT;
          v_is_reassign BOOLEAN := FALSE;
          v_hist_id UUID;
          v_audit_id UUID;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            v_actor := NEW.created_by_user_id;
            v_reason := NULL;

            SELECT EXISTS (
              SELECT 1
              FROM public.workflow_tasks prev_t
              WHERE prev_t.tenant_id = NEW.tenant_id
                AND prev_t.instance_id = NEW.instance_id
                AND prev_t.step_order = NEW.step_order
                AND prev_t.id <> NEW.id
                AND prev_t.status = 'returned'
            ) INTO v_is_reassign;

            IF v_is_reassign THEN
              v_action := 'workflow_task.reassigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'resubmitted'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: reassigned task requires matching resubmitted history';
              END IF;
            ELSIF NEW.step_order > 1 THEN
              v_action := 'workflow_task.assigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'task_assigned'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND NOT EXISTS (
                  SELECT 1
                  FROM campusos_internal.cwf_consumed_events c
                  WHERE c.txid = v_txid
                    AND c.event_kind = 'workflow_history'
                    AND c.event_id = h.id
                )
              ORDER BY h.created_at ASC, h.id ASC
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: step advancement task requires task_assigned history';
              END IF;
              PERFORM campusos_internal.claim_cwf_event(
                'workflow_history', v_hist_id, NEW.tenant_id
              );
            ELSE
              v_action := 'workflow_task.assigned';
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'started'
                AND h.step_order = 1
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: initial workflow task requires started history';
              END IF;
            END IF;
          ELSE
            v_actor := CASE
              WHEN NEW.status IN ('approved', 'rejected', 'returned') THEN NEW.acted_by_user_id
              ELSE NEW.updated_by_user_id
            END;
            v_action := 'workflow_task.' || NEW.status;
            IF NEW.status IN ('approved', 'rejected', 'returned') THEN
              v_reason := pg_catalog.left(
                COALESCE(NEW.decision_reason, NEW.decision_comment), 255
              );
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = NEW.status
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND COALESCE(
                  h.reason, pg_catalog.left(h.comment, 255)
                ) IS NOT DISTINCT FROM v_reason
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task decision requires matching workflow_history';
              END IF;
            ELSIF NEW.status = 'escalated' THEN
              v_reason := pg_catalog.left(NEW.escalation_reason, 255);
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.task_id = NEW.id
                AND h.event_type = 'escalated'
                AND h.step_order = NEW.step_order
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND h.reason IS NOT DISTINCT FROM v_reason
                AND NOT EXISTS (
                  SELECT 1
                  FROM campusos_internal.cwf_consumed_events c
                  WHERE c.txid = v_txid
                    AND c.event_kind = 'workflow_history'
                    AND c.event_id = h.id
                )
              ORDER BY h.created_at ASC, h.id ASC
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task escalation requires matching workflow_history';
              END IF;
              PERFORM campusos_internal.claim_cwf_event(
                'workflow_history', v_hist_id, NEW.tenant_id
              );
            ELSIF NEW.status = 'cancelled' THEN
              v_reason := pg_catalog.left(NEW.decision_reason, 255);
              SELECT h.id INTO v_hist_id
              FROM public.workflow_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.instance_id = NEW.instance_id
                AND h.event_type = 'cancelled'
                AND h.actor_user_id = v_actor
                AND h.created_txid = v_txid
                AND h.reason IS NOT DISTINCT FROM v_reason
              LIMIT 1;
              IF v_hist_id IS NULL THEN
                RAISE EXCEPTION
                  'WF_TASK_HISTORY_REQUIRED: task cancellation requires matching workflow_history';
              END IF;
            ELSE
              RAISE EXCEPTION
                'WF_TASK_MISSING_AUDIT: unsupported task status transition %', NEW.status;
            END IF;
          END IF;

          IF v_actor IS NULL THEN
            RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: task provenance requires actor';
          END IF;

          SELECT e.id INTO v_audit_id
          FROM public.comms_workflow_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'workflow_task'
            AND e.entity_id = NEW.id
            AND e.action = v_action
            AND e.actor_user_id = v_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = v_txid
            AND e.reason IS NOT DISTINCT FROM v_reason
            AND (
              (TG_OP = 'INSERT' AND public.campusos_cwf_jsonb_is_null(e.previous_snapshot))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_cwf_match_wf_task_snapshot(e.previous_snapshot, OLD)
              )
            )
            AND public.campusos_cwf_match_wf_task_snapshot(e.new_snapshot, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.cwf_consumed_events c
              WHERE c.txid = v_txid
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF v_audit_id IS NULL THEN
            RAISE EXCEPTION
              'WF_TASK_MISSING_AUDIT: exact same-transaction audit provenance required for task %',
              NEW.id;
          END IF;
          PERFORM campusos_internal.claim_cwf_event('audit_event', v_audit_id, NEW.tenant_id);

          RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_task_audit() FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_instance_audit() "
        "FROM PUBLIC, campusos_app;"
    )
