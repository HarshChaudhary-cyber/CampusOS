"""Workflow exact audit provenance, tamper-resistant consumption & domain orchestration (`022R`).

Revision ID: 20261230_0040
Revises: 20261230_0039
Create Date: 2026-12-31 19:00:00.000000+00:00

Hardens `CAMPUSOS-022`:
1. Durable domain-action orchestration state on `workflow_instances` (`domain_action_status`,
   `domain_action_type`, `domain_action_idempotency_key`, `domain_action_attempt_count`,
   `domain_action_last_error`, `domain_action_executed_at`, `status_reason`) plus
   DB constraint `ck_wf_inst_domain_finality` forbidding terminal approval/rejection while
   an external domain action is pending or failed.
2. Exact actor columns on `workflow_tasks` (`created_by_user_id`, `updated_by_user_id`).
3. Private `campusos_internal.cwf_consumed_events` ledger (`FORCE ROW LEVEL SECURITY`,
   zero `PUBLIC`/`campusos_app` grants, append-only mutation block) paired with
   `SECURITY DEFINER SET search_path = pg_catalog, public` deferred triggers on
   `workflow_instances` and `workflow_tasks` verifying exact tenant, entity, actor,
   canonical action, reason provenance, full JSONB `OLD`/`NEW` snapshots, exact
   `xid8` same-transaction proof, and 1-to-1 workflow_history / audit_event consumption.
4. Safe downgrade preserving historical workflow and audit rows while restoring
   `20261230_0039` trigger definitions.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261230_0040"
down_revision: str | None = "20261230_0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Private internal schema & append-only consumption ledger (owned by campusos_migrator)
    op.execute("CREATE SCHEMA IF NOT EXISTS campusos_internal;")
    op.execute("REVOKE ALL ON SCHEMA campusos_internal FROM PUBLIC, campusos_app;")

    op.execute(
        """
        CREATE TABLE campusos_internal.cwf_consumed_events (
          txid xid8 NOT NULL DEFAULT pg_current_xact_id(),
          event_kind VARCHAR(24) NOT NULL,
          event_id UUID NOT NULL,
          tenant_id UUID NOT NULL,
          consumed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT pk_cwf_consumed_events PRIMARY KEY (txid, event_kind, event_id),
          CONSTRAINT ck_cwf_cons_kind CHECK (
            event_kind IN ('audit_event', 'workflow_history')
          )
        );
        """
    )
    op.execute(
        "REVOKE ALL ON TABLE campusos_internal.cwf_consumed_events FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "CREATE INDEX ix_cwf_cons_consumed_at_txid "
        "ON campusos_internal.cwf_consumed_events (consumed_at, txid);"
    )
    op.execute("ALTER TABLE campusos_internal.cwf_consumed_events ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE campusos_internal.cwf_consumed_events FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY cwf_consumed_tenant_isolation
          ON campusos_internal.cwf_consumed_events
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          )
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          );
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.prevent_cwf_consumption_mutation()
        RETURNS TRIGGER
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RAISE EXCEPTION
            'CWF_CONSUMPTION_APPEND_ONLY: workflow consumption ledger cannot be mutated';
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.prevent_cwf_consumption_mutation() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_cwf_consumption_mutation
          BEFORE UPDATE OR DELETE ON campusos_internal.cwf_consumed_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_internal.prevent_cwf_consumption_mutation();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.claim_cwf_event(
          p_kind TEXT,
          p_event_id UUID,
          p_tenant_id UUID
        )
        RETURNS VOID
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          INSERT INTO campusos_internal.cwf_consumed_events (
            txid, event_kind, event_id, tenant_id
          )
          VALUES (
            pg_catalog.pg_current_xact_id(), p_kind, p_event_id, p_tenant_id
          );
        END;
        $$;
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION campusos_internal.claim_cwf_event(TEXT, UUID, UUID) "
        "FROM PUBLIC, campusos_app;"
    )

    # 2. Additive columns & backfill on workflow_instances and workflow_tasks
    # Temporarily drop 0039 triggers while adding & backfilling columns cleanly as migrator.
    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_task_audit ON public.workflow_tasks;")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_task_rules ON public.workflow_tasks;")
    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_instance_audit ON public.workflow_instances;")
    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_instance_rules ON public.workflow_instances;")

    op.execute(
        """
        ALTER TABLE public.workflow_instances
          ADD COLUMN IF NOT EXISTS status_reason VARCHAR(255) NULL,
          ADD COLUMN IF NOT EXISTS domain_action_status VARCHAR(24) NOT NULL DEFAULT 'not_required',
          ADD COLUMN IF NOT EXISTS domain_action_type VARCHAR(48) NULL,
          ADD COLUMN IF NOT EXISTS domain_action_idempotency_key VARCHAR(160) NULL,
          ADD COLUMN IF NOT EXISTS domain_action_attempt_count INTEGER NOT NULL DEFAULT 0,
          ADD COLUMN IF NOT EXISTS domain_action_last_error VARCHAR(500) NULL,
          ADD COLUMN IF NOT EXISTS domain_action_executed_at TIMESTAMPTZ NULL;
        """
    )
    op.execute(
        """
        ALTER TABLE public.workflow_tasks
          ADD COLUMN IF NOT EXISTS created_by_user_id UUID NULL
            REFERENCES public.users(id) ON DELETE SET NULL,
          ADD COLUMN IF NOT EXISTS updated_by_user_id UUID NULL
            REFERENCES public.users(id) ON DELETE SET NULL;
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
          v_tid UUID;
        BEGIN
          FOR v_tid IN SELECT id FROM public.tenants LOOP
            PERFORM pg_catalog.set_config('app.current_tenant_id', v_tid::text, true);

            UPDATE public.workflow_instances
            SET domain_action_status = CASE
              WHEN (
                status = 'approved'
                AND entity_type IN (
                  'research_proposal', 'admission_application', 'fee_payment', 'examination'
                )
              ) OR (
                status = 'rejected'
                AND entity_type IN ('research_proposal', 'admission_application')
              ) THEN 'reconciled'
              WHEN status IN ('in_progress', 'returned_for_correction')
                   AND entity_type IN (
                     'research_proposal', 'admission_application', 'fee_payment', 'examination'
                   )
              THEN 'pending'
              ELSE 'not_required'
            END,
            status_reason = COALESCE(status_reason, cancelled_reason)
            WHERE tenant_id = v_tid;

            UPDATE public.workflow_tasks t
            SET created_by_user_id = COALESCE(t.created_by_user_id, wi.requester_user_id),
                updated_by_user_id = COALESCE(
                  t.updated_by_user_id, t.acted_by_user_id, wi.requester_user_id
                )
            FROM public.workflow_instances wi
            WHERE t.tenant_id = v_tid
              AND wi.tenant_id = t.tenant_id
              AND wi.id = t.instance_id;
          END LOOP;
          PERFORM pg_catalog.set_config('app.current_tenant_id', '', true);
        END $$;
        """
    )
    op.execute(
        """
        ALTER TABLE public.workflow_instances
          ADD CONSTRAINT ck_wf_inst_domain_action_status CHECK (
            domain_action_status IN (
              'not_required', 'pending', 'succeeded', 'failed_retryable', 'reconciled'
            )
          ),
          ADD CONSTRAINT ck_wf_inst_domain_attempt_nonneg CHECK (
            domain_action_attempt_count >= 0
          ),
          ADD CONSTRAINT ck_wf_inst_domain_finality CHECK (
            (
              status <> 'approved'
              OR entity_type NOT IN (
                'research_proposal', 'admission_application', 'fee_payment', 'examination'
              )
              OR domain_action_status IN ('succeeded', 'reconciled')
            )
            AND (
              status <> 'rejected'
              OR entity_type NOT IN ('research_proposal', 'admission_application')
              OR domain_action_status IN ('succeeded', 'reconciled')
            )
          );
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_wf_inst_tenant_domain_idem
          ON public.workflow_instances (tenant_id, domain_action_idempotency_key)
          WHERE domain_action_idempotency_key IS NOT NULL;
        """
    )

    # 3. Null-aware type-checked JSONB snapshot helpers (missing keys rejected)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_jsonb_is_null(snapshot JSONB)
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          RETURN snapshot IS NULL OR pg_catalog.jsonb_typeof(snapshot) = 'null';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_jsonb_matches_opt_text(
          snapshot JSONB,
          key_name TEXT,
          expected_val TEXT
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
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
          RETURN (field_val #>> '{}') = expected_val;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_jsonb_matches_opt_bool(
          snapshot JSONB,
          key_name TEXT,
          expected_val BOOLEAN
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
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
          IF field_type <> 'boolean' THEN
            RETURN FALSE;
          END IF;
          RETURN (field_val #>> '{}')::boolean = expected_val;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_cwf_jsonb_matches_opt_int(
          snapshot JSONB,
          key_name TEXT,
          expected_val INTEGER
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        IMMUTABLE
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
          raw_text TEXT;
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
          IF field_type <> 'number' THEN
            RETURN FALSE;
          END IF;
          raw_text := field_val #>> '{}';
          IF raw_text !~ '^-?[0-9]{1,9}$' THEN
            RETURN FALSE;
          END IF;
          RETURN raw_text::integer = expected_val;
        END;
        $$;
        """
    )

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

    # 4. Hardened synchronous rule triggers on workflow_instances & workflow_tasks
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
        CREATE TRIGGER trg_enforce_wf_instance_rules
          BEFORE INSERT OR UPDATE OR DELETE ON public.workflow_instances
          FOR EACH ROW
          EXECUTE FUNCTION public.campusos_enforce_wf_instance_rules();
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
        CREATE TRIGGER trg_enforce_wf_task_rules
          BEFORE INSERT OR UPDATE OR DELETE ON public.workflow_tasks
          FOR EACH ROW
          EXECUTE FUNCTION public.campusos_enforce_wf_task_rules();
        """
    )

    # 5. Deferred SECURITY DEFINER triggers verifying exact provenance & claiming events 1-to-1
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_wf_instance_audit()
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
          v_req_hist BOOLEAN := TRUE;
          v_hist_event TEXT;
          v_hist_from TEXT;
          v_hist_step INTEGER;
          v_hist_id UUID;
          v_audit_id UUID;
        BEGIN
          IF TG_OP = 'INSERT' THEN
            v_actor := NEW.requester_user_id;
            v_action := 'workflow_instance.started';
            v_reason := NEW.status_reason;
            v_hist_event := 'started';
            v_hist_from := NULL;
            v_hist_step := 1;
          ELSIF NEW.status IS NOT DISTINCT FROM OLD.status
                AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order
                AND NEW.domain_action_status = 'failed_retryable' THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_instance.domain_action_failed';
            v_reason := pg_catalog.left(NEW.domain_action_last_error, 255);
            v_req_hist := FALSE;
          ELSIF OLD.status = 'in_progress'
                AND NEW.status = 'in_progress'
                AND NEW.current_step_order > OLD.current_step_order THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_instance.step_approved';
            v_reason := NEW.status_reason;
            v_hist_event := 'approved';
            v_hist_from := 'in_progress';
            v_hist_step := OLD.current_step_order;
          ELSIF OLD.status = 'in_progress' AND NEW.status IN ('approved', 'rejected') THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_instance.' || NEW.status;
            v_reason := NEW.status_reason;
            v_hist_event := NEW.status;
            v_hist_from := 'in_progress';
            v_hist_step := OLD.current_step_order;
          ELSIF OLD.status = 'in_progress' AND NEW.status = 'returned_for_correction' THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_instance.returned';
            v_reason := NEW.status_reason;
            v_hist_event := 'returned';
            v_hist_from := 'in_progress';
            v_hist_step := OLD.current_step_order;
          ELSIF OLD.status = 'returned_for_correction' AND NEW.status = 'in_progress' THEN
            v_actor := NEW.updated_by_user_id;
            v_action := 'workflow_instance.resubmitted';
            v_reason := NEW.status_reason;
            v_hist_event := 'resubmitted';
            v_hist_from := 'returned_for_correction';
            v_hist_step := NEW.current_step_order;
          ELSIF NEW.status = 'cancelled' THEN
            v_actor := COALESCE(NEW.cancelled_by_user_id, NEW.updated_by_user_id);
            v_action := 'workflow_instance.cancelled';
            v_reason := COALESCE(NEW.cancelled_reason, NEW.status_reason);
            v_hist_event := 'cancelled';
            v_hist_from := OLD.status;
            v_hist_step := NEW.current_step_order;
          ELSE
            RAISE EXCEPTION
              'WF_MISSING_AUDIT: unrecognized workflow instance mutation state';
          END IF;

          IF v_actor IS NULL THEN
            RAISE EXCEPTION 'WF_ACTOR_REQUIRED: workflow instance provenance requires actor';
          END IF;

          IF v_req_hist THEN
            SELECT h.id INTO v_hist_id
            FROM public.workflow_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.instance_id = NEW.id
              AND h.event_type = v_hist_event
              AND h.from_status IS NOT DISTINCT FROM v_hist_from
              AND h.to_status = NEW.status
              AND h.step_order = v_hist_step
              AND h.actor_user_id = v_actor
              AND h.created_txid IS NOT NULL
              AND h.created_txid = v_txid
              AND (
                v_hist_event = 'started'
                OR COALESCE(h.reason, pg_catalog.left(h.comment, 255)) IS NOT DISTINCT FROM v_reason
              )
              AND (
                v_hist_event = 'cancelled'
                OR (
                  h.task_id IS NOT NULL
                  AND EXISTS (
                    SELECT 1
                    FROM public.workflow_tasks wt
                    WHERE wt.tenant_id = NEW.tenant_id
                      AND wt.id = h.task_id
                      AND wt.instance_id = NEW.id
                      AND wt.step_order = v_hist_step
                      AND (
                        (
                          v_hist_event = 'started'
                          AND wt.created_by_user_id = v_actor
                        )
                        OR (
                          v_hist_event = 'approved'
                          AND wt.status = 'approved'
                          AND wt.acted_by_user_id = v_actor
                        )
                        OR (
                          v_hist_event = 'rejected'
                          AND wt.status = 'rejected'
                          AND wt.acted_by_user_id = v_actor
                        )
                        OR (
                          v_hist_event = 'returned'
                          AND wt.status = 'returned'
                          AND wt.acted_by_user_id = v_actor
                        )
                        OR (
                          v_hist_event = 'resubmitted'
                          AND wt.status = 'pending'
                          AND wt.created_by_user_id = v_actor
                        )
                      )
                  )
                )
              )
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
                'WF_MISSING_HISTORY: exact same-tx workflow_history required for instance %',
                NEW.id;
            END IF;
            PERFORM campusos_internal.claim_cwf_event(
              'workflow_history', v_hist_id, NEW.tenant_id
            );
          END IF;

          SELECT e.id INTO v_audit_id
          FROM public.comms_workflow_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'workflow_instance'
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
                AND public.campusos_cwf_match_wf_instance_snapshot(e.previous_snapshot, OLD)
              )
            )
            AND public.campusos_cwf_match_wf_instance_snapshot(e.new_snapshot, NEW)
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
              'WF_MISSING_AUDIT: exact same-transaction audit provenance required for instance %',
              NEW.id;
          END IF;
          PERFORM campusos_internal.claim_cwf_event('audit_event', v_audit_id, NEW.tenant_id);

          RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_instance_audit
          AFTER INSERT OR UPDATE ON public.workflow_instances
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION public.campusos_verify_wf_instance_audit();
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
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_task_audit
          AFTER INSERT OR UPDATE ON public.workflow_tasks
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION public.campusos_verify_wf_task_audit();
        """
    )

    # 6. Revoke direct execution of deferred SECURITY DEFINER trigger functions
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_instance_audit() "
        "FROM PUBLIC, campusos_app;"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.campusos_verify_wf_task_audit() FROM PUBLIC, campusos_app;"
    )


def downgrade() -> None:
    """
    Safely restore 20261230_0039 triggers and remove 0040 hardening objects without
    discarding historical workflow instances, tasks, history, or audit events.
    """
    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_task_audit ON public.workflow_tasks;")
    op.execute("DROP FUNCTION IF EXISTS public.campusos_verify_wf_task_audit();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_task_rules ON public.workflow_tasks;")
    op.execute("DROP FUNCTION IF EXISTS public.campusos_enforce_wf_task_rules();")

    op.execute("DROP TRIGGER IF EXISTS trg_verify_wf_instance_audit ON public.workflow_instances;")
    op.execute("DROP FUNCTION IF EXISTS public.campusos_verify_wf_instance_audit();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_wf_instance_rules ON public.workflow_instances;")
    op.execute("DROP FUNCTION IF EXISTS public.campusos_enforce_wf_instance_rules();")

    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_match_wf_task_snapshot("
        "JSONB, public.workflow_tasks);"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_match_wf_instance_snapshot("
        "JSONB, public.workflow_instances);"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_jsonb_matches_opt_int(JSONB, TEXT, INTEGER);"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_jsonb_matches_opt_bool(JSONB, TEXT, BOOLEAN);"
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.campusos_cwf_jsonb_matches_opt_text(JSONB, TEXT, TEXT);"
    )
    op.execute("DROP FUNCTION IF EXISTS public.campusos_cwf_jsonb_is_null(JSONB);")

    op.execute("DROP INDEX IF EXISTS uq_wf_inst_tenant_domain_idem;")
    op.execute(
        """
        ALTER TABLE public.workflow_instances
          DROP CONSTRAINT IF EXISTS ck_wf_inst_domain_finality,
          DROP CONSTRAINT IF EXISTS ck_wf_inst_domain_attempt_nonneg,
          DROP CONSTRAINT IF EXISTS ck_wf_inst_domain_action_status,
          DROP COLUMN IF EXISTS domain_action_executed_at,
          DROP COLUMN IF EXISTS domain_action_last_error,
          DROP COLUMN IF EXISTS domain_action_attempt_count,
          DROP COLUMN IF EXISTS domain_action_idempotency_key,
          DROP COLUMN IF EXISTS domain_action_type,
          DROP COLUMN IF EXISTS domain_action_status,
          DROP COLUMN IF EXISTS status_reason;
        """
    )
    op.execute(
        """
        ALTER TABLE public.workflow_tasks
          DROP COLUMN IF EXISTS updated_by_user_id,
          DROP COLUMN IF EXISTS created_by_user_id;
        """
    )

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_cwf_consumption_mutation "
        "ON campusos_internal.cwf_consumed_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.claim_cwf_event(TEXT, UUID, UUID);")
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.prevent_cwf_consumption_mutation();")
    op.execute("DROP TABLE IF EXISTS campusos_internal.cwf_consumed_events;")

    # Restore exact 20261230_0039 triggers on workflow_instances & workflow_tasks
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_instance_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_session_uid UUID;
          v_actor_uid UUID;
          v_def_status TEXT;
          v_def_domain TEXT;
          v_def_ver INTEGER;
          v_req_status TEXT;
          v_req_uid UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'WF_INST_DELETE_FORBIDDEN: workflow instances cannot be deleted';
          END IF;

          v_session_uid := NULLIF(current_setting('app.current_user_id', true), '')::uuid;
          v_actor_uid := CASE WHEN TG_OP = 'INSERT'
                              THEN NEW.requester_user_id
                              ELSE COALESCE(NEW.updated_by_user_id, NEW.cancelled_by_user_id) END;
          IF v_actor_uid IS NULL THEN
            RAISE EXCEPTION 'WF_ACTOR_REQUIRED: workflow instance mutation requires actor user ID';
          END IF;
          IF v_session_uid IS NOT NULL AND TG_OP = 'INSERT'
             AND v_session_uid IS DISTINCT FROM NEW.requester_user_id THEN
            RAISE EXCEPTION 'WF_ACTOR_MISMATCH: requester does not match session identity';
          END IF;

          IF TG_OP = 'INSERT' THEN
            SELECT d.status, d.target_domain, d.version_number
              INTO v_def_status, v_def_domain, v_def_ver
            FROM workflow_definitions d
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
            FROM institutional_memberships m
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
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.definition_id IS DISTINCT FROM OLD.definition_id
             OR NEW.entity_type IS DISTINCT FROM OLD.entity_type
             OR NEW.entity_id IS DISTINCT FROM OLD.entity_id
             OR NEW.requester_user_id IS DISTINCT FROM OLD.requester_user_id THEN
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

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_instance_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_instances
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_instance_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_wf_instance_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          v_txid xid8 := pg_current_xact_id();
          v_hist_exists BOOLEAN;
          v_audit_exists BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE'
             AND NEW.status IS NOT DISTINCT FROM OLD.status
             AND NEW.current_step_order IS NOT DISTINCT FROM OLD.current_step_order THEN
            RETURN NULL;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM workflow_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.instance_id = NEW.id
              AND h.to_status = NEW.status
              AND h.created_txid = v_txid
          ) INTO v_hist_exists;

          IF NOT v_hist_exists THEN
            RAISE EXCEPTION
              'WF_MISSING_HISTORY: same-tx workflow_history required for instance %',
              NEW.id;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM comms_workflow_audit_events a
            WHERE a.tenant_id = NEW.tenant_id
              AND a.entity_type = 'workflow_instance'
              AND a.entity_id = NEW.id
              AND a.created_txid = v_txid
          ) INTO v_audit_exists;

          IF NOT v_audit_exists THEN
            RAISE EXCEPTION
              'WF_MISSING_AUDIT: same-transaction audit event required for workflow instance %',
              NEW.id;
          END IF;

          RETURN NULL;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_instance_audit
          AFTER INSERT OR UPDATE ON workflow_instances
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_wf_instance_audit();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_wf_task_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          v_inst_status TEXT;
          v_inst_req_uid UUID;
          v_inst_dept UUID;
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

          SELECT wi.status, wi.requester_user_id, wi.department_id, wi.definition_id
            INTO v_inst_status, v_inst_req_uid, v_inst_dept, v_def_id
          FROM workflow_instances wi
          WHERE wi.tenant_id = NEW.tenant_id AND wi.id = NEW.instance_id
          FOR SHARE;

          SELECT wd.require_maker_checker INTO v_require_mc
          FROM workflow_definitions wd
          WHERE wd.tenant_id = NEW.tenant_id AND wd.id = v_def_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF v_inst_status IS DISTINCT FROM 'in_progress' OR NEW.status <> 'pending' THEN
              RAISE EXCEPTION
                'WF_TASK_INITIAL_STATE: new workflow tasks must start pending on active instances';
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
             OR NEW.instance_id IS DISTINCT FROM OLD.instance_id
             OR NEW.step_id IS DISTINCT FROM OLD.step_id THEN
            RAISE EXCEPTION 'WF_TASK_IMMUTABLE_KEY: task identity keys are immutable';
          END IF;

          IF OLD.status IN ('approved', 'rejected', 'returned', 'cancelled') THEN
            RAISE EXCEPTION 'WF_TASK_TERMINAL: terminal workflow task cannot be modified';
          END IF;

          IF NEW.status IN ('approved', 'rejected', 'returned') THEN
            v_actor_uid := NEW.acted_by_user_id;
            IF v_actor_uid IS NULL THEN
              RAISE EXCEPTION 'WF_TASK_ACTOR_REQUIRED: decision requires acted_by_user_id';
            END IF;

            IF v_require_mc AND v_actor_uid = v_inst_req_uid THEN
              RAISE EXCEPTION
                'WF_MAKER_CHECKER_VIOLATION: requester cannot decide their own workflow task';
            END IF;

            SELECT m.id INTO v_mem_id
            FROM institutional_memberships m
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
              FROM membership_role_assignments mra
              JOIN roles r ON r.id = mra.role_id
              JOIN role_permissions rp ON rp.role_id = r.id
              JOIN permissions p ON p.id = rp.permission_id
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
                FROM membership_role_assignments mra
                JOIN roles r ON r.id = mra.role_id
                JOIN role_permissions rp ON rp.role_id = r.id
                JOIN permissions p ON p.id = rp.permission_id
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
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_wf_task_rules
          BEFORE INSERT OR UPDATE OR DELETE ON workflow_tasks
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_wf_task_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_wf_task_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          v_txid xid8 := pg_current_xact_id();
          v_audit_exists BOOLEAN;
        BEGIN
          IF TG_OP = 'UPDATE' AND NEW.status IS NOT DISTINCT FROM OLD.status THEN
            RETURN NULL;
          END IF;

          SELECT EXISTS (
            SELECT 1 FROM comms_workflow_audit_events a
            WHERE a.tenant_id = NEW.tenant_id
              AND a.entity_type = 'workflow_task'
              AND a.entity_id = NEW.id
              AND a.created_txid = v_txid
          ) INTO v_audit_exists;

          IF NOT v_audit_exists THEN
            RAISE EXCEPTION
              'WF_TASK_MISSING_AUDIT: same-transaction audit event required for workflow task %',
              NEW.id;
          END IF;
          RETURN NULL;
        END;
        $$ LANGUAGE plpgsql SET search_path = pg_catalog, public;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_wf_task_audit
          AFTER INSERT OR UPDATE ON workflow_tasks
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_wf_task_audit();
        """
    )
