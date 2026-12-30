"""Tamper-resistant Research audit & history consumption integrity (`CAMPUSOS-021S`).

Revision ID: 20261228_0036
Revises: 20261228_0035
Create Date: 2026-12-30 13:30:00.000000+00:00

Replaces transaction-local GUC tracking (`campusos.consumed_res_*`) from 0035 with a
database-enforced private schema/table (`campusos_internal.research_consumed_events`)
keyed by `(txid, event_kind, event_id)` where `txid = pg_current_xact_id()`.

Privilege & ownership model:
- `campusos_internal` schema, `campusos_internal.research_consumed_events` table,
  `campusos_internal.claim_research_event`, and all deferred Research trigger
  functions are owned by `campusos_migrator` (database/table owner, `NOBYPASSRLS`).
- `PUBLIC` and `campusos_app` have ZERO privileges on schema `campusos_internal`,
  table `campusos_internal.research_consumed_events`, and internal helpers.
- Deferred `DEFERRABLE INITIALLY DEFERRED` trigger functions (`RETURNS TRIGGER`) run
  with `SECURITY DEFINER SET search_path = pg_catalog, public` and schema-qualified
  references so only actual PostgreSQL DML triggers can claim consumed IDs while still
  honoring `FORCE ROW LEVEL SECURITY` (`campusos_migrator` is `NOBYPASSRLS`).
- Custom GUC settings have zero effect and all heap consumption inserts automatically
  participate in PostgreSQL transaction rollback and `SAVEPOINT` rollback.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0036"
down_revision: str | None = "20261228_0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Private internal schema & append-only consumption ledger (owned by campusos_migrator)
    op.execute("CREATE SCHEMA IF NOT EXISTS campusos_internal;")
    op.execute("REVOKE ALL ON SCHEMA campusos_internal FROM PUBLIC, campusos_app;")

    op.execute(
        """
        CREATE TABLE campusos_internal.research_consumed_events (
          txid xid8 NOT NULL DEFAULT pg_current_xact_id(),
          event_kind VARCHAR(24) NOT NULL,
          event_id UUID NOT NULL,
          tenant_id UUID NOT NULL,
          consumed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
          CONSTRAINT pk_research_consumed_events PRIMARY KEY (txid, event_kind, event_id),
          CONSTRAINT ck_res_cons_kind CHECK (
            event_kind IN (
              'audit_event', 'project_history', 'proposal_version', 'proposal_review'
            )
          )
        )
        """
    )
    op.execute(
        "REVOKE ALL ON TABLE campusos_internal.research_consumed_events FROM PUBLIC, campusos_app;"
    )
    op.execute("ALTER TABLE campusos_internal.research_consumed_events ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE campusos_internal.research_consumed_events FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY research_consumed_tenant_isolation
          ON campusos_internal.research_consumed_events
          USING (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          )
          WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
          )
        """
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
        """
        CREATE TRIGGER trg_prevent_research_consumption_mutation
          BEFORE UPDATE OR DELETE ON campusos_internal.research_consumed_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_internal.prevent_consumption_mutation();
        """
    )

    # 2. Internal atomic claim helper inside private schema (uninvokable by campusos_app)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_internal.claim_research_event(
          p_kind TEXT,
          p_event_id UUID,
          p_tenant_id UUID
        )
        RETURNS VOID
        LANGUAGE plpgsql
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
          INSERT INTO campusos_internal.research_consumed_events (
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
        "REVOKE ALL ON FUNCTION campusos_internal.claim_research_event(TEXT, UUID, UUID) "
        "FROM PUBLIC, campusos_app;"
    )

    # 3. Replace all 7 deferred triggers with SECURITY DEFINER + private table tracking
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_research_project_audit_and_history()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_hist_id UUID;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          IF expected_actor IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: project mutation requires actor';
          END IF;

          IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
            SELECT h.id INTO matched_hist_id
            FROM public.research_project_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.project_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_catalog.pg_current_xact_id()
              AND h.to_status = NEW.status
              AND h.actor_user_id IS NOT NULL
              AND h.actor_user_id = expected_actor
              AND (
                (TG_OP = 'INSERT' AND h.from_status IS NULL)
                OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
              )
              AND h.reason IS NOT DISTINCT FROM NEW.status_reason
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'project_history'
                  AND c.event_id = h.id
              )
            ORDER BY h.created_at ASC, h.id ASC
            LIMIT 1;

            IF matched_hist_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_HISTORY_REQUIRED: lifecycle mutation requires exact history';
            END IF;
            PERFORM campusos_internal.claim_research_event(
              'project_history', matched_hist_id, NEW.tenant_id
            );
          END IF;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.project.created';
          ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
            expected_action := 'research.project.' || NEW.status;
          ELSE
            expected_action := 'research.project.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'project'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM NEW.status_reason
            AND (
              (
                TG_OP = 'INSERT'
                AND public.campusos_res_jsonb_is_null(e.previous_value_json)
              )
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_project_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_project_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_PROJECT_AUDIT_REQUIRED: project mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_team_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.team_member.added'
            ELSE 'research.team_member.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'team_member'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND public.campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_team_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_team_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: team_member mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_research_proposal_audit_and_history()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_review_event TEXT;
          matched_ver_id UUID;
          matched_audit_id UUID;
          expected_reason TEXT;
          rev_row public.research_proposal_reviews;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          IF expected_actor IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: proposal mutation requires actor';
          END IF;

          IF TG_OP = 'INSERT' THEN
            SELECT e.id INTO matched_audit_id
            FROM public.research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.action = 'research.proposal.created'
              AND e.actor_user_id IS NOT NULL
              AND e.actor_user_id = expected_actor
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_catalog.pg_current_xact_id()
              AND e.reason IS NULL
              AND public.campusos_res_jsonb_is_null(e.previous_value_json)
              AND public.campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'audit_event'
                  AND c.event_id = e.id
              )
            ORDER BY e.created_at ASC, e.id ASC
            LIMIT 1;

            IF matched_audit_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal creation requires exact audit';
            END IF;
            PERFORM campusos_internal.claim_research_event(
              'audit_event', matched_audit_id, NEW.tenant_id
            );
            RETURN NEW;
          END IF;

          expected_reason := NULL;

          IF OLD.status = 'draft' AND NEW.status = 'draft' THEN
            expected_action := 'research.proposal.updated';
            SELECT e.id INTO matched_audit_id
            FROM public.research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.action = expected_action
              AND e.actor_user_id IS NOT NULL
              AND e.actor_user_id = expected_actor
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_catalog.pg_current_xact_id()
              AND e.reason IS NULL
              AND public.campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
              AND public.campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'audit_event'
                  AND c.event_id = e.id
              )
            ORDER BY e.created_at ASC, e.id ASC
            LIMIT 1;

            IF matched_audit_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_AUDIT_REQUIRED: draft proposal edit requires exact audit';
            END IF;
            PERFORM campusos_internal.claim_research_event(
              'audit_event', matched_audit_id, NEW.tenant_id
            );
            RETURN NEW;
          END IF;

          IF OLD.status = 'draft' AND NEW.status = 'submitted' THEN
            SELECT v.id INTO matched_ver_id
            FROM public.research_proposal_versions v
            WHERE v.tenant_id = NEW.tenant_id
              AND v.proposal_id = NEW.id
              AND v.version_number = NEW.version_number
              AND v.title = NEW.title
              AND v.abstract = NEW.abstract
              AND v.research_area = NEW.research_area
              AND v.estimated_budget = NEW.estimated_budget
              AND v.requested_funding_amount = NEW.requested_funding_amount
              AND v.currency = NEW.currency
              AND v.submitted_by_user_id = NEW.submitted_by_user_id
              AND v.created_by_user_id IS NOT NULL
              AND v.created_by_user_id = expected_actor
              AND v.created_txid IS NOT NULL
              AND v.created_txid = pg_catalog.pg_current_xact_id()
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'proposal_version'
                  AND c.event_id = v.id
              )
            ORDER BY v.created_at ASC, v.id ASC
            LIMIT 1;

            IF matched_ver_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_VERSION_REQUIRED: submit requires exact same-tx version';
            END IF;
            PERFORM campusos_internal.claim_research_event(
              'proposal_version', matched_ver_id, NEW.tenant_id
            );

            expected_review_event := 'submitted';
            expected_action := 'research.proposal.submitted';
          ELSIF OLD.status = 'rejected' AND NEW.status = 'draft' THEN
            expected_review_event := 'revised';
            expected_action := 'research.proposal.revised';
          ELSIF NEW.status IN ('approved', 'rejected') THEN
            expected_review_event := NEW.status;
            expected_action := 'research.proposal.' || NEW.status;
            expected_reason := NEW.decision_reason;
          ELSIF NEW.assigned_reviewer_user_id IS DISTINCT FROM OLD.assigned_reviewer_user_id
                OR NEW.assigned_reviewer_membership_id
                   IS DISTINCT FROM OLD.assigned_reviewer_membership_id THEN
            expected_review_event := 'reviewer_assigned';
            expected_action := 'research.proposal.reviewer_assigned';
          ELSE
            expected_review_event := NULL;
            expected_action := NULL;
          END IF;

          IF expected_review_event IS NOT NULL THEN
            SELECT r.* INTO rev_row
            FROM public.research_proposal_reviews r
            WHERE r.tenant_id = NEW.tenant_id
              AND r.proposal_id = NEW.id
              AND r.version_number = NEW.version_number
              AND r.event_type = expected_review_event
              AND r.from_status IS NOT DISTINCT FROM OLD.status
              AND r.to_status = NEW.status
              AND r.actor_user_id IS NOT NULL
              AND r.actor_user_id = expected_actor
              AND r.created_txid IS NOT NULL
              AND r.created_txid = pg_catalog.pg_current_xact_id()
              AND (
                expected_review_event NOT IN ('approved', 'rejected')
                OR (
                  r.decision = NEW.status
                  AND r.decision_reason IS NOT DISTINCT FROM NEW.decision_reason
                )
              )
              AND (
                expected_review_event IN ('approved', 'rejected')
                OR (r.decision IS NULL AND r.decision_reason IS NULL)
              )
              AND (
                expected_review_event NOT IN ('reviewer_assigned', 'approved', 'rejected')
                OR r.reviewer_user_id IS NOT DISTINCT FROM NEW.assigned_reviewer_user_id
              )
              AND (
                expected_review_event <> 'revised'
                OR (
                  r.applicant_feedback IS NOT NULL
                  AND pg_catalog.char_length(pg_catalog.btrim(r.applicant_feedback)) >= 3
                )
              )
              AND (
                expected_review_event = 'revised'
                OR (
                  (
                    NEW.applicant_feedback IS NOT DISTINCT FROM OLD.applicant_feedback
                    OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
                  )
                  AND (
                    r.applicant_feedback IS NULL
                    OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
                  )
                )
              )
              AND (
                NEW.internal_reviewer_notes IS NOT DISTINCT FROM OLD.internal_reviewer_notes
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND (
                r.internal_reviewer_notes IS NULL
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'proposal_review'
                  AND c.event_id = r.id
              )
            ORDER BY r.created_at ASC, r.id ASC
            LIMIT 1;

            IF rev_row.id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: mutation requires exact review log';
            END IF;
            PERFORM campusos_internal.claim_research_event(
              'proposal_review', rev_row.id, NEW.tenant_id
            );

            IF expected_review_event = 'revised' THEN
              expected_reason := rev_row.applicant_feedback;
            END IF;
          ELSE
            SELECT r.id, e.id INTO rev_row.id, matched_audit_id
            FROM public.research_proposal_reviews r
            JOIN public.research_audit_events e
              ON e.tenant_id = NEW.tenant_id
             AND e.entity_type = 'proposal'
             AND e.entity_id = NEW.id
             AND e.created_txid IS NOT NULL
             AND e.created_txid = pg_catalog.pg_current_xact_id()
             AND e.actor_user_id IS NOT NULL
             AND e.actor_user_id = expected_actor
             AND e.reason IS NULL
             AND public.campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
             AND public.campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
             AND NOT EXISTS (
               SELECT 1
               FROM campusos_internal.research_consumed_events c
               WHERE c.txid = pg_catalog.pg_current_xact_id()
                 AND c.event_kind = 'audit_event'
                 AND c.event_id = e.id
             )
            WHERE r.tenant_id = NEW.tenant_id
              AND r.proposal_id = NEW.id
              AND r.version_number = NEW.version_number
              AND r.from_status IS NOT DISTINCT FROM OLD.status
              AND r.to_status = NEW.status
              AND r.decision IS NULL
              AND r.decision_reason IS NULL
              AND r.reviewer_user_id IS NOT DISTINCT FROM NEW.assigned_reviewer_user_id
              AND r.actor_user_id IS NOT NULL
              AND r.actor_user_id = expected_actor
              AND r.created_txid IS NOT NULL
              AND r.created_txid = pg_catalog.pg_current_xact_id()
              AND (
                (
                  r.event_type = 'reviewer_assigned'
                  AND e.action = 'research.proposal.reviewer_assigned'
                  AND NEW.assigned_reviewer_user_id IS NOT NULL
                  AND r.applicant_feedback IS NULL
                )
                OR (
                  r.event_type = 'review_noted'
                  AND e.action = 'research.proposal.review_noted'
                )
              )
              AND (
                NEW.applicant_feedback IS NOT DISTINCT FROM OLD.applicant_feedback
                OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
              )
              AND (
                r.applicant_feedback IS NULL
                OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
              )
              AND (
                NEW.internal_reviewer_notes IS NOT DISTINCT FROM OLD.internal_reviewer_notes
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND (
                r.internal_reviewer_notes IS NULL
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND NOT EXISTS (
                SELECT 1
                FROM campusos_internal.research_consumed_events c
                WHERE c.txid = pg_catalog.pg_current_xact_id()
                  AND c.event_kind = 'proposal_review'
                  AND c.event_id = r.id
              )
            ORDER BY r.created_at ASC, r.id ASC, e.created_at ASC, e.id ASC
            LIMIT 1;

            IF rev_row.id IS NULL OR matched_audit_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: review mutation requires paired audit/log';
            END IF;

            PERFORM campusos_internal.claim_research_event(
              'proposal_review', rev_row.id, NEW.tenant_id
            );
            PERFORM campusos_internal.claim_research_event(
              'audit_event', matched_audit_id, NEW.tenant_id
            );
            RETURN NEW;
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'proposal'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND public.campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
            AND public.campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_fund_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.funding_award.created'
            ELSE 'research.funding_award.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'funding_award'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND public.campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_award_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_award_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: funding_award mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_alloc_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.funding_allocation.created'
            ELSE 'research.funding_allocation.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'funding_allocation'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND public.campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_allocation_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_allocation_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: funding_allocation mutation requires exact audit';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_mile_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_reason TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_reason := NULL;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.milestone.created';
          ELSIF NEW.status = 'cancelled' AND OLD.status IS DISTINCT FROM 'cancelled' THEN
            expected_action := 'research.milestone.cancelled';
          ELSIF NEW.submission_state = 'approved' AND NEW.status = 'completed' THEN
            IF OLD.submission_state IS DISTINCT FROM 'submitted'
               OR NEW.reviewed_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: approval requires submitted & reviewer';
            END IF;
            expected_action := 'research.milestone.approved';
            expected_reason := NEW.review_feedback;
          ELSIF NEW.submission_state = 'revision_requested'
                AND OLD.submission_state IS DISTINCT FROM 'revision_requested' THEN
            IF OLD.submission_state IS DISTINCT FROM 'submitted'
               OR NEW.reviewed_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: revision requires submitted & reviewer';
            END IF;
            expected_action := 'research.milestone.revision_requested';
            expected_reason := NEW.review_feedback;
          ELSIF NEW.submission_state = 'submitted'
                AND NEW.status = 'submitted'
                AND (
                  OLD.submission_state IS DISTINCT FROM 'submitted'
                  OR OLD.status IS DISTINCT FROM 'submitted'
                  OR NEW.deliverable_description IS DISTINCT FROM OLD.deliverable_description
                  OR NEW.evidence_reference_code IS DISTINCT FROM OLD.evidence_reference_code
                  OR NEW.evidence_summary IS DISTINCT FROM OLD.evidence_summary
                ) THEN
            IF NEW.submitted_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: submitted_by_user_id must match actor';
            END IF;
            expected_action := 'research.milestone.submitted';
          ELSE
            expected_action := 'research.milestone.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'milestone'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND (
              (TG_OP = 'INSERT' AND public.campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_milestone_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_milestone_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: milestone mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_pub_audit()
        RETURNS TRIGGER
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        LANGUAGE plpgsql
        AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_reason TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_reason := NULL;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.publication.created';
          ELSIF NEW.verification_status IS DISTINCT FROM OLD.verification_status THEN
            IF NEW.verification_status = 'pending_verification'
               AND OLD.verification_status IN ('unverified', 'needs_revision') THEN
              expected_action := 'research.publication.submitted_for_verification';
            ELSIF NEW.verification_status IN ('verified', 'needs_revision', 'rejected') THEN
              expected_action := 'research.publication.' || NEW.verification_status;
              expected_reason := NEW.verification_notes;
            ELSE
              expected_action := 'research.publication.updated';
            END IF;
          ELSE
            expected_action := 'research.publication.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM public.research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'publication'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_catalog.pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND (
              (TG_OP = 'INSERT' AND public.campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND public.campusos_res_match_publication_snapshot(e.previous_value_json, OLD)
              )
            )
            AND public.campusos_res_match_publication_snapshot(e.new_value_json, NEW)
            AND NOT EXISTS (
              SELECT 1
              FROM campusos_internal.research_consumed_events c
              WHERE c.txid = pg_catalog.pg_current_xact_id()
                AND c.event_kind = 'audit_event'
                AND c.event_id = e.id
            )
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: publication mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_internal.claim_research_event(
            'audit_event', matched_audit_id, NEW.tenant_id
          );

          RETURN NEW;
        END;
        $$;
        """
    )

    # 4. Revoke direct execution of all deferred trigger functions from PUBLIC/campusos_app
    #    (PostgreSQL triggers invoke them as trigger owner; SQL cannot invoke RETURNS TRIGGER.)
    for fn_name in (
        "public.campusos_verify_research_project_audit_and_history()",
        "public.campusos_verify_res_team_audit()",
        "public.campusos_verify_research_proposal_audit_and_history()",
        "public.campusos_verify_res_fund_audit()",
        "public.campusos_verify_res_alloc_audit()",
        "public.campusos_verify_res_mile_audit()",
        "public.campusos_verify_res_pub_audit()",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {fn_name} FROM PUBLIC, campusos_app;")

    # 5. Drop the legacy GUC consumption helpers from 0035
    op.execute("DROP FUNCTION IF EXISTS public.campusos_res_mark_consumed(TEXT, UUID);")
    op.execute("DROP FUNCTION IF EXISTS public.campusos_res_is_consumed(TEXT, UUID);")


def downgrade() -> None:
    """
    Restore exact 0035 GUC-based consumption behavior and drop `campusos_internal`.
    Security note: downgrading to 0035 reintroduces transaction-local custom GUC tracking
    (`campusos.consumed_res_*`) instead of tamper-resistant table tracking.
    """
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_res_is_consumed(p_guc TEXT, p_id UUID)
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN position(
            ',' || p_id::text || ','
            IN COALESCE(current_setting(p_guc, true), '')
          ) > 0;
        END;
        $$ LANGUAGE plpgsql STABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_res_mark_consumed(p_guc TEXT, p_id UUID)
        RETURNS VOID AS $$
        DECLARE
          cur TEXT;
        BEGIN
          cur := COALESCE(current_setting(p_guc, true), '');
          IF cur = '' THEN
            cur := ',';
          END IF;
          PERFORM set_config(p_guc, cur || p_id::text || ',', true);
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_research_project_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_hist_id UUID;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          IF expected_actor IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: project mutation requires actor';
          END IF;

          IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
            SELECT h.id INTO matched_hist_id
            FROM research_project_status_history h
            WHERE h.tenant_id = NEW.tenant_id
              AND h.project_id = NEW.id
              AND h.created_txid IS NOT NULL
              AND h.created_txid = pg_current_xact_id()
              AND h.to_status = NEW.status
              AND h.actor_user_id IS NOT NULL
              AND h.actor_user_id = expected_actor
              AND (
                (TG_OP = 'INSERT' AND h.from_status IS NULL)
                OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
              )
              AND h.reason IS NOT DISTINCT FROM NEW.status_reason
              AND NOT campusos_res_is_consumed('campusos.consumed_res_proj_hist_ids', h.id)
            ORDER BY h.created_at ASC, h.id ASC
            LIMIT 1;

            IF matched_hist_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_HISTORY_REQUIRED: lifecycle mutation requires exact history';
            END IF;
            PERFORM campusos_res_mark_consumed(
              'campusos.consumed_res_proj_hist_ids', matched_hist_id
            );
          END IF;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.project.created';
          ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
            expected_action := 'research.project.' || NEW.status;
          ELSE
            expected_action := 'research.project.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'project'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM NEW.status_reason
            AND (
              (
                TG_OP = 'INSERT'
                AND campusos_res_jsonb_is_null(e.previous_value_json)
              )
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_project_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_project_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_PROJECT_AUDIT_REQUIRED: project mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_team_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.team_member.added'
            ELSE 'research.team_member.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'team_member'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_team_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_team_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: team_member mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_research_proposal_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_review_event TEXT;
          matched_ver_id UUID;
          matched_audit_id UUID;
          expected_reason TEXT;
          rev_row research_proposal_reviews;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          IF expected_actor IS NULL THEN
            RAISE EXCEPTION 'RESEARCH_ACTOR_REQUIRED: proposal mutation requires actor';
          END IF;

          IF TG_OP = 'INSERT' THEN
            SELECT e.id INTO matched_audit_id
            FROM research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.action = 'research.proposal.created'
              AND e.actor_user_id IS NOT NULL
              AND e.actor_user_id = expected_actor
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_current_xact_id()
              AND e.reason IS NULL
              AND campusos_res_jsonb_is_null(e.previous_value_json)
              AND campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
              AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
            ORDER BY e.created_at ASC, e.id ASC
            LIMIT 1;

            IF matched_audit_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal creation requires exact audit';
            END IF;
            PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);
            RETURN NEW;
          END IF;

          expected_reason := NULL;

          IF OLD.status = 'draft' AND NEW.status = 'draft' THEN
            expected_action := 'research.proposal.updated';
            SELECT e.id INTO matched_audit_id
            FROM research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.action = expected_action
              AND e.actor_user_id IS NOT NULL
              AND e.actor_user_id = expected_actor
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_current_xact_id()
              AND e.reason IS NULL
              AND campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
              AND campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
              AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
            ORDER BY e.created_at ASC, e.id ASC
            LIMIT 1;

            IF matched_audit_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_AUDIT_REQUIRED: draft proposal edit requires exact audit';
            END IF;
            PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);
            RETURN NEW;
          END IF;

          IF OLD.status = 'draft' AND NEW.status = 'submitted' THEN
            SELECT v.id INTO matched_ver_id
            FROM research_proposal_versions v
            WHERE v.tenant_id = NEW.tenant_id
              AND v.proposal_id = NEW.id
              AND v.version_number = NEW.version_number
              AND v.title = NEW.title
              AND v.abstract = NEW.abstract
              AND v.research_area = NEW.research_area
              AND v.estimated_budget = NEW.estimated_budget
              AND v.requested_funding_amount = NEW.requested_funding_amount
              AND v.currency = NEW.currency
              AND v.submitted_by_user_id = NEW.submitted_by_user_id
              AND v.created_by_user_id IS NOT NULL
              AND v.created_by_user_id = expected_actor
              AND v.created_txid IS NOT NULL
              AND v.created_txid = pg_current_xact_id()
              AND NOT campusos_res_is_consumed('campusos.consumed_res_prop_ver_ids', v.id)
            ORDER BY v.created_at ASC, v.id ASC
            LIMIT 1;

            IF matched_ver_id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_VERSION_REQUIRED: submit requires exact same-tx version';
            END IF;
            PERFORM campusos_res_mark_consumed(
              'campusos.consumed_res_prop_ver_ids', matched_ver_id
            );

            expected_review_event := 'submitted';
            expected_action := 'research.proposal.submitted';
          ELSIF OLD.status = 'rejected' AND NEW.status = 'draft' THEN
            expected_review_event := 'revised';
            expected_action := 'research.proposal.revised';
          ELSIF NEW.status IN ('approved', 'rejected') THEN
            expected_review_event := NEW.status;
            expected_action := 'research.proposal.' || NEW.status;
            expected_reason := NEW.decision_reason;
          ELSIF NEW.assigned_reviewer_user_id IS DISTINCT FROM OLD.assigned_reviewer_user_id
                OR NEW.assigned_reviewer_membership_id
                   IS DISTINCT FROM OLD.assigned_reviewer_membership_id THEN
            expected_review_event := 'reviewer_assigned';
            expected_action := 'research.proposal.reviewer_assigned';
          ELSE
            expected_review_event := NULL;
            expected_action := NULL;
          END IF;

          IF expected_review_event IS NOT NULL THEN
            SELECT r.* INTO rev_row
            FROM research_proposal_reviews r
            WHERE r.tenant_id = NEW.tenant_id
              AND r.proposal_id = NEW.id
              AND r.version_number = NEW.version_number
              AND r.event_type = expected_review_event
              AND r.from_status IS NOT DISTINCT FROM OLD.status
              AND r.to_status = NEW.status
              AND r.actor_user_id IS NOT NULL
              AND r.actor_user_id = expected_actor
              AND r.created_txid IS NOT NULL
              AND r.created_txid = pg_current_xact_id()
              AND (
                expected_review_event NOT IN ('approved', 'rejected')
                OR (
                  r.decision = NEW.status
                  AND r.decision_reason IS NOT DISTINCT FROM NEW.decision_reason
                )
              )
              AND (
                expected_review_event IN ('approved', 'rejected')
                OR (r.decision IS NULL AND r.decision_reason IS NULL)
              )
              AND (
                expected_review_event NOT IN ('reviewer_assigned', 'approved', 'rejected')
                OR r.reviewer_user_id IS NOT DISTINCT FROM NEW.assigned_reviewer_user_id
              )
              AND (
                expected_review_event <> 'revised'
                OR (
                  r.applicant_feedback IS NOT NULL
                  AND char_length(btrim(r.applicant_feedback)) >= 3
                )
              )
              AND (
                expected_review_event = 'revised'
                OR (
                  (
                    NEW.applicant_feedback IS NOT DISTINCT FROM OLD.applicant_feedback
                    OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
                  )
                  AND (
                    r.applicant_feedback IS NULL
                    OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
                  )
                )
              )
              AND (
                NEW.internal_reviewer_notes IS NOT DISTINCT FROM OLD.internal_reviewer_notes
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND (
                r.internal_reviewer_notes IS NULL
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND NOT campusos_res_is_consumed('campusos.consumed_res_prop_rev_ids', r.id)
            ORDER BY r.created_at ASC, r.id ASC
            LIMIT 1;

            IF rev_row.id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: mutation requires exact review log';
            END IF;
            PERFORM campusos_res_mark_consumed('campusos.consumed_res_prop_rev_ids', rev_row.id);

            IF expected_review_event = 'revised' THEN
              expected_reason := rev_row.applicant_feedback;
            END IF;
          ELSE
            SELECT r.* INTO rev_row
            FROM research_proposal_reviews r
            JOIN research_audit_events e
              ON e.tenant_id = NEW.tenant_id
             AND e.entity_type = 'proposal'
             AND e.entity_id = NEW.id
             AND e.created_txid IS NOT NULL
             AND e.created_txid = pg_current_xact_id()
             AND e.actor_user_id IS NOT NULL
             AND e.actor_user_id = expected_actor
             AND e.reason IS NULL
             AND campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
             AND campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
             AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
            WHERE r.tenant_id = NEW.tenant_id
              AND r.proposal_id = NEW.id
              AND r.version_number = NEW.version_number
              AND r.from_status IS NOT DISTINCT FROM OLD.status
              AND r.to_status = NEW.status
              AND r.decision IS NULL
              AND r.decision_reason IS NULL
              AND r.reviewer_user_id IS NOT DISTINCT FROM NEW.assigned_reviewer_user_id
              AND r.actor_user_id IS NOT NULL
              AND r.actor_user_id = expected_actor
              AND r.created_txid IS NOT NULL
              AND r.created_txid = pg_current_xact_id()
              AND (
                (
                  r.event_type = 'reviewer_assigned'
                  AND e.action = 'research.proposal.reviewer_assigned'
                  AND NEW.assigned_reviewer_user_id IS NOT NULL
                  AND r.applicant_feedback IS NULL
                )
                OR (
                  r.event_type = 'review_noted'
                  AND e.action = 'research.proposal.review_noted'
                )
              )
              AND (
                NEW.applicant_feedback IS NOT DISTINCT FROM OLD.applicant_feedback
                OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
              )
              AND (
                r.applicant_feedback IS NULL
                OR r.applicant_feedback IS NOT DISTINCT FROM NEW.applicant_feedback
              )
              AND (
                NEW.internal_reviewer_notes IS NOT DISTINCT FROM OLD.internal_reviewer_notes
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND (
                r.internal_reviewer_notes IS NULL
                OR r.internal_reviewer_notes IS NOT DISTINCT FROM NEW.internal_reviewer_notes
              )
              AND NOT campusos_res_is_consumed('campusos.consumed_res_prop_rev_ids', r.id)
            ORDER BY r.created_at ASC, r.id ASC
            LIMIT 1;

            IF rev_row.id IS NULL THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: review mutation requires paired audit/log';
            END IF;

            SELECT e.id INTO matched_audit_id
            FROM research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.action = 'research.proposal.' || rev_row.event_type
              AND e.actor_user_id = expected_actor
              AND e.created_txid = pg_current_xact_id()
              AND e.reason IS NULL
              AND campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
              AND campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
              AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
            ORDER BY e.created_at ASC, e.id ASC
            LIMIT 1;

            PERFORM campusos_res_mark_consumed('campusos.consumed_res_prop_rev_ids', rev_row.id);
            PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);
            RETURN NEW;
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'proposal'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND campusos_res_match_proposal_snapshot(e.previous_value_json, OLD)
            AND campusos_res_match_proposal_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_fund_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.funding_award.created'
            ELSE 'research.funding_award.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'funding_award'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_award_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_award_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: funding_award mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_alloc_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_action := CASE
            WHEN TG_OP = 'INSERT' THEN 'research.funding_allocation.created'
            ELSE 'research.funding_allocation.updated'
          END;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'funding_allocation'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NULL
            AND (
              (TG_OP = 'INSERT' AND campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_allocation_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_allocation_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: funding_allocation mutation requires exact audit';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_mile_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_reason TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_reason := NULL;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.milestone.created';
          ELSIF NEW.status = 'cancelled' AND OLD.status IS DISTINCT FROM 'cancelled' THEN
            expected_action := 'research.milestone.cancelled';
          ELSIF NEW.submission_state = 'approved' AND NEW.status = 'completed' THEN
            IF OLD.submission_state IS DISTINCT FROM 'submitted'
               OR NEW.reviewed_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: approval requires submitted & reviewer';
            END IF;
            expected_action := 'research.milestone.approved';
            expected_reason := NEW.review_feedback;
          ELSIF NEW.submission_state = 'revision_requested'
                AND OLD.submission_state IS DISTINCT FROM 'revision_requested' THEN
            IF OLD.submission_state IS DISTINCT FROM 'submitted'
               OR NEW.reviewed_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: revision requires submitted & reviewer';
            END IF;
            expected_action := 'research.milestone.revision_requested';
            expected_reason := NEW.review_feedback;
          ELSIF NEW.submission_state = 'submitted'
                AND NEW.status = 'submitted'
                AND (
                  OLD.submission_state IS DISTINCT FROM 'submitted'
                  OR OLD.status IS DISTINCT FROM 'submitted'
                  OR NEW.deliverable_description IS DISTINCT FROM OLD.deliverable_description
                  OR NEW.evidence_reference_code IS DISTINCT FROM OLD.evidence_reference_code
                  OR NEW.evidence_summary IS DISTINCT FROM OLD.evidence_summary
                ) THEN
            IF NEW.submitted_by_user_id IS DISTINCT FROM expected_actor THEN
              RAISE EXCEPTION
                'RESEARCH_MILESTONE_PROVENANCE_INVALID: submitted_by_user_id must match actor';
            END IF;
            expected_action := 'research.milestone.submitted';
          ELSE
            expected_action := 'research.milestone.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'milestone'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND (
              (TG_OP = 'INSERT' AND campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_milestone_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_milestone_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: milestone mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.campusos_verify_res_pub_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_reason TEXT;
          matched_audit_id UUID;
        BEGIN
          expected_actor := CASE
            WHEN TG_OP = 'INSERT' THEN NEW.created_by_user_id
            ELSE NEW.updated_by_user_id
          END;
          expected_reason := NULL;

          IF TG_OP = 'INSERT' THEN
            expected_action := 'research.publication.created';
          ELSIF NEW.verification_status IS DISTINCT FROM OLD.verification_status THEN
            IF NEW.verification_status = 'pending_verification'
               AND OLD.verification_status IN ('unverified', 'needs_revision') THEN
              expected_action := 'research.publication.submitted_for_verification';
            ELSIF NEW.verification_status IN ('verified', 'needs_revision', 'rejected') THEN
              expected_action := 'research.publication.' || NEW.verification_status;
              expected_reason := NEW.verification_notes;
            ELSE
              expected_action := 'research.publication.updated';
            END IF;
          ELSE
            expected_action := 'research.publication.updated';
          END IF;

          SELECT e.id INTO matched_audit_id
          FROM research_audit_events e
          WHERE e.tenant_id = NEW.tenant_id
            AND e.entity_type = 'publication'
            AND e.entity_id = NEW.id
            AND e.action = expected_action
            AND e.actor_user_id IS NOT NULL
            AND e.actor_user_id = expected_actor
            AND e.created_txid IS NOT NULL
            AND e.created_txid = pg_current_xact_id()
            AND e.reason IS NOT DISTINCT FROM expected_reason
            AND (
              (TG_OP = 'INSERT' AND campusos_res_jsonb_is_null(e.previous_value_json))
              OR (
                TG_OP = 'UPDATE'
                AND campusos_res_match_publication_snapshot(e.previous_value_json, OLD)
              )
            )
            AND campusos_res_match_publication_snapshot(e.new_value_json, NEW)
            AND NOT campusos_res_is_consumed('campusos.consumed_res_audit_ids', e.id)
          ORDER BY e.created_at ASC, e.id ASC
          LIMIT 1;

          IF matched_audit_id IS NULL THEN
            RAISE EXCEPTION
              'RESEARCH_AUDIT_REQUIRED: publication mutation requires exact audit provenance';
          END IF;
          PERFORM campusos_res_mark_consumed('campusos.consumed_res_audit_ids', matched_audit_id);

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_research_consumption_mutation "
        "ON campusos_internal.research_consumed_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.claim_research_event(TEXT, UUID, UUID);")
    op.execute("DROP FUNCTION IF EXISTS campusos_internal.prevent_consumption_mutation();")
    op.execute("DROP TABLE IF EXISTS campusos_internal.research_consumed_events;")
    op.execute("DROP SCHEMA IF EXISTS campusos_internal;")
