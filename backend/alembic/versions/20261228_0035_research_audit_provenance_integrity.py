"""Research exact audit provenance and same-transaction snapshot integrity (`CAMPUSOS-021R`).

Revision ID: 20261228_0035
Revises: 20261228_0034
Create Date: 2026-12-30 13:00:00.000000+00:00

Hardens deferred Research integrity triggers so direct SQL mutations via `campusos_app`
must pair with exact same-transaction (`xid8`) `research_audit_events`,
`research_project_status_history`, `research_proposal_versions`, and
`research_proposal_reviews` rows matching:
- tenant, entity type, entity id
- actor_user_id and canonical action / event_type
- complete OLD / NEW JSONB snapshots across all tracked mutable fields
- reason provenance where applicable
- 1-to-1 unconsumed event tracking per transaction (`set_config(..., true)`)
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0035"
down_revision: str | None = "20261228_0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Strict JSONB field matchers (null-aware, type-safe, missing keys rejected)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_jsonb_is_null(snapshot JSONB)
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN snapshot IS NULL OR jsonb_typeof(snapshot) = 'null';
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_jsonb_matches_opt_text(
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

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_jsonb_matches_opt_bool(
          snapshot JSONB,
          key_name TEXT,
          expected_val BOOLEAN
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
          IF field_type <> 'boolean' THEN
            RETURN FALSE;
          END IF;
          RETURN (field_val #>> '{}')::boolean = expected_val;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_jsonb_matches_opt_int(
          snapshot JSONB,
          key_name TEXT,
          expected_val INTEGER
        )
        RETURNS BOOLEAN AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
          raw_text TEXT;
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
          IF field_type <> 'number' THEN
            RETURN FALSE;
          END IF;
          raw_text := field_val #>> '{}';
          IF raw_text !~ '^-?[0-9]{1,9}$' THEN
            RETURN FALSE;
          END IF;
          RETURN raw_text::integer = expected_val;
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_jsonb_matches_opt_num(
          snapshot JSONB,
          key_name TEXT,
          expected_val NUMERIC
        )
        RETURNS BOOLEAN AS $$
        DECLARE
          field_val JSONB;
          field_type TEXT;
          raw_text TEXT;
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
          IF field_type NOT IN ('string', 'number') THEN
            RETURN FALSE;
          END IF;
          raw_text := field_val #>> '{}';
          IF raw_text !~ '^-?[0-9]{1,12}([.][0-9]{1,2})?$' THEN
            RETURN FALSE;
          END IF;
          RETURN raw_text::numeric(14, 2) = expected_val::numeric(14, 2);
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    # 2. Transaction-local consumption helpers so one event never satisfies multiple mutations
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_is_consumed(p_guc TEXT, p_id UUID)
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
        CREATE OR REPLACE FUNCTION campusos_res_mark_consumed(p_guc TEXT, p_id UUID)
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

    # 3. Canonical full-row snapshot matchers per Research entity
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_project_snapshot(
          snapshot JSONB,
          p_row research_projects
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(snapshot, 'project_code', p_row.project_code)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'abstract', p_row.abstract)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'detailed_description', p_row.detailed_description
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'internal_notes', p_row.internal_notes
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'research_area', p_row.research_area
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'research_category', p_row.research_category
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'academic_program_id', p_row.academic_program_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'academic_term_id', p_row.academic_term_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'pi_user_id', p_row.pi_user_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'pi_membership_id', p_row.pi_membership_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'pi_employee_id', p_row.pi_employee_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'pi_faculty_profile_id', p_row.pi_faculty_profile_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'start_date', to_char(p_row.start_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'planned_end_date', to_char(p_row.planned_end_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot,
              'actual_completion_date',
              CASE
                WHEN p_row.actual_completion_date IS NULL THEN NULL
                ELSE to_char(p_row.actual_completion_date, 'YYYY-MM-DD')
              END
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'confidentiality_level', p_row.confidentiality_level
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'status_reason', p_row.status_reason
            )
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_team_snapshot(
          snapshot JSONB,
          p_row research_team_members
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(
              snapshot, 'project_id', p_row.project_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'participant_type', p_row.participant_type
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'role_in_project', p_row.role_in_project
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'user_id', p_row.user_id::text)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'membership_id', p_row.membership_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'employee_id', p_row.employee_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'faculty_profile_id', p_row.faculty_profile_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'student_id', p_row.student_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'external_name', p_row.external_name
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'external_email', p_row.external_email
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'external_affiliation', p_row.external_affiliation
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'external_orcid', p_row.external_orcid
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'start_date', to_char(p_row.start_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot,
              'end_date',
              CASE
                WHEN p_row.end_date IS NULL THEN NULL
                ELSE to_char(p_row.end_date, 'YYYY-MM-DD')
              END
            )
            AND campusos_res_jsonb_matches_opt_bool(snapshot, 'is_active', p_row.is_active)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'notes', p_row.notes)
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_proposal_snapshot(
          snapshot JSONB,
          p_row research_proposals
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(
              snapshot, 'proposal_code', p_row.proposal_code
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'project_id', p_row.project_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'submitted_by_user_id', p_row.submitted_by_user_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'abstract', p_row.abstract)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'research_area', p_row.research_area
            )
            AND campusos_res_jsonb_matches_opt_num(
              snapshot, 'estimated_budget', p_row.estimated_budget
            )
            AND campusos_res_jsonb_matches_opt_num(
              snapshot, 'requested_funding_amount', p_row.requested_funding_amount
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'currency', p_row.currency)
            AND campusos_res_jsonb_matches_opt_int(
              snapshot, 'version_number', p_row.version_number
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'assigned_reviewer_user_id', p_row.assigned_reviewer_user_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot,
              'assigned_reviewer_membership_id',
              p_row.assigned_reviewer_membership_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'review_decision', p_row.review_decision
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'decision_reason', p_row.decision_reason
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'applicant_feedback', p_row.applicant_feedback
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'internal_reviewer_notes', p_row.internal_reviewer_notes
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'decided_by_user_id', p_row.decided_by_user_id::text
            )
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_award_snapshot(
          snapshot JSONB,
          p_row research_funding_awards
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(snapshot, 'award_code', p_row.award_code)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'project_id', p_row.project_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'proposal_id', p_row.proposal_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'funding_source', p_row.funding_source
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'funding_type', p_row.funding_type)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'sponsor_name', p_row.sponsor_name)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'award_reference_number', p_row.award_reference_number
            )
            AND campusos_res_jsonb_matches_opt_num(
              snapshot, 'awarded_amount', p_row.awarded_amount
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'currency', p_row.currency)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'start_date', to_char(p_row.start_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'end_date', to_char(p_row.end_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'finance_cost_center_code', p_row.finance_cost_center_code
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'notes', p_row.notes)
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_allocation_snapshot(
          snapshot JSONB,
          p_row research_funding_allocations
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(snapshot, 'award_id', p_row.award_id::text)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'budget_head', p_row.budget_head)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'description', p_row.description)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'fiscal_year', p_row.fiscal_year)
            AND campusos_res_jsonb_matches_opt_num(
              snapshot, 'allocated_amount', p_row.allocated_amount
            )
            AND campusos_res_jsonb_matches_opt_num(
              snapshot, 'utilized_amount', p_row.utilized_amount
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'currency', p_row.currency)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_milestone_snapshot(
          snapshot JSONB,
          p_row research_milestones
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(snapshot, 'project_id', p_row.project_id::text)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'description', p_row.description)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'responsible_member_id', p_row.responsible_member_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'planned_due_date', to_char(p_row.planned_due_date, 'YYYY-MM-DD')
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot,
              'actual_completion_date',
              CASE
                WHEN p_row.actual_completion_date IS NULL THEN NULL
                ELSE to_char(p_row.actual_completion_date, 'YYYY-MM-DD')
              END
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'status', p_row.status)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'submission_state', p_row.submission_state
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'deliverable_description', p_row.deliverable_description
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'evidence_reference_code', p_row.evidence_reference_code
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'evidence_summary', p_row.evidence_summary
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'review_feedback', p_row.review_feedback
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'submitted_by_user_id', p_row.submitted_by_user_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'reviewed_by_user_id', p_row.reviewed_by_user_id::text
            )
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_res_match_publication_snapshot(
          snapshot JSONB,
          p_row research_publications
        )
        RETURNS BOOLEAN AS $$
        BEGIN
          RETURN (
            campusos_res_jsonb_matches_opt_text(snapshot, 'output_code', p_row.output_code)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'project_id', p_row.project_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'department_id', p_row.department_id::text
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'title', p_row.title)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'output_type', p_row.output_type)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot,
              'publication_date',
              CASE
                WHEN p_row.publication_date IS NULL THEN NULL
                ELSE to_char(p_row.publication_date, 'YYYY-MM-DD')
              END
            )
            AND campusos_res_jsonb_matches_opt_int(
              snapshot, 'publication_year', p_row.publication_year
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'doi', p_row.doi)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'external_identifier', p_row.external_identifier
            )
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'venue_name', p_row.venue_name)
            AND campusos_res_jsonb_matches_opt_text(snapshot, 'publisher', p_row.publisher)
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'volume_issue_pages', p_row.volume_issue_pages
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'public_summary', p_row.public_summary
            )
            AND campusos_res_jsonb_matches_opt_bool(
              snapshot, 'is_public_metadata', p_row.is_public_metadata
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'internal_notes', p_row.internal_notes
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'verification_status', p_row.verification_status
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'verification_notes', p_row.verification_notes
            )
            AND campusos_res_jsonb_matches_opt_text(
              snapshot, 'verified_by_user_id', p_row.verified_by_user_id::text
            )
          );
        END;
        $$ LANGUAGE plpgsql IMMUTABLE;
        """
    )

    # 4. Hardened deferred trigger: research_projects
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_project_audit_and_history()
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

    # 5. Hardened deferred trigger: research_team_members
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_res_team_audit()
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

    # 6. Hardened deferred trigger: research_proposals (versions + reviews + audit)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_proposal_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          expected_actor UUID;
          expected_action TEXT;
          expected_review_event TEXT;
          matched_ver_id UUID;
          matched_rev_id UUID;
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

          -- TG_OP = 'UPDATE': determine exact workflow event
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

          -- Submission: draft -> submitted requires version snapshot + review log + audit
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
            -- Same reviewer in submitted / under_review: either reviewer_assigned or review_noted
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
            -- Pair reviewer_assigned <-> reviewer_assigned OR review_noted <-> review_noted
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

    # 7. Hardened deferred trigger: research_funding_awards
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_res_fund_audit()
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

    # 8. Hardened deferred trigger: research_funding_allocations
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_res_alloc_audit()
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

    # 9. Hardened deferred trigger: research_milestones
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_res_mile_audit()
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

    # 10. Hardened deferred trigger: research_publications
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_res_pub_audit()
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


def downgrade() -> None:
    # Restore exact 0034 deferred verification trigger definitions before removing helpers.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_project_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_hist BOOLEAN;
          has_audit BOOLEAN;
        BEGIN
          IF TG_OP = 'INSERT' OR NEW.status IS DISTINCT FROM OLD.status THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_project_status_history h
              WHERE h.tenant_id = NEW.tenant_id
                AND h.project_id = NEW.id
                AND h.created_txid IS NOT NULL
                AND h.created_txid = pg_current_xact_id()
                AND h.to_status = NEW.status
                AND (
                  (TG_OP = 'INSERT' AND h.from_status IS NULL)
                  OR (TG_OP = 'UPDATE' AND h.from_status = OLD.status)
                )
                AND h.reason IS NOT DISTINCT FROM NEW.status_reason
            ) INTO has_hist;
            IF NOT COALESCE(has_hist, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_HISTORY_REQUIRED: lifecycle mutation requires same-tx history';
            END IF;
          END IF;

          IF TG_OP = 'INSERT'
             OR NEW.status IS DISTINCT FROM OLD.status
             OR NEW.pi_user_id IS DISTINCT FROM OLD.pi_user_id
             OR NEW.department_id IS DISTINCT FROM OLD.department_id
             OR NEW.confidentiality_level IS DISTINCT FROM OLD.confidentiality_level THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_audit_events e
              WHERE e.tenant_id = NEW.tenant_id
                AND e.entity_type = 'project'
                AND e.entity_id = NEW.id
                AND e.created_txid IS NOT NULL
                AND e.created_txid = pg_current_xact_id()
            ) INTO has_audit;
            IF NOT COALESCE(has_audit, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROJECT_AUDIT_REQUIRED: project mutation requires same-tx audit event';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_research_proposal_audit_and_history()
        RETURNS TRIGGER AS $$
        DECLARE
          has_ver BOOLEAN;
          has_rev BOOLEAN;
          has_audit BOOLEAN;
        BEGIN
          IF NEW.status = 'submitted'
             AND (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM 'submitted') THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_proposal_versions v
              WHERE v.tenant_id = NEW.tenant_id
                AND v.proposal_id = NEW.id
                AND v.version_number = NEW.version_number
                AND v.title = NEW.title
                AND v.abstract = NEW.abstract
                AND v.estimated_budget = NEW.estimated_budget
                AND v.requested_funding_amount = NEW.requested_funding_amount
                AND v.currency = NEW.currency
                AND v.created_txid IS NOT NULL
                AND v.created_txid = pg_current_xact_id()
            ) INTO has_ver;
            IF NOT COALESCE(has_ver, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_VERSION_REQUIRED: submit requires same-tx version snapshot';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' AND (
            NEW.status IS DISTINCT FROM OLD.status
            OR NEW.assigned_reviewer_user_id IS DISTINCT FROM OLD.assigned_reviewer_user_id
            OR NEW.internal_reviewer_notes IS DISTINCT FROM OLD.internal_reviewer_notes
            OR NEW.applicant_feedback IS DISTINCT FROM OLD.applicant_feedback
          ) THEN
            SELECT EXISTS (
              SELECT 1
              FROM research_proposal_reviews r
              WHERE r.tenant_id = NEW.tenant_id
                AND r.proposal_id = NEW.id
                AND r.to_status = NEW.status
                AND r.decision IS NOT DISTINCT FROM NEW.review_decision
                AND r.decision_reason IS NOT DISTINCT FROM NEW.decision_reason
                AND r.created_txid IS NOT NULL
                AND r.created_txid = pg_current_xact_id()
            ) INTO has_rev;
            IF NOT COALESCE(has_rev, FALSE) THEN
              RAISE EXCEPTION
                'RESEARCH_PROPOSAL_REVIEW_LOG_REQUIRED: mutation requires same-tx review log';
            END IF;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM research_audit_events e
            WHERE e.tenant_id = NEW.tenant_id
              AND e.entity_type = 'proposal'
              AND e.entity_id = NEW.id
              AND e.created_txid IS NOT NULL
              AND e.created_txid = pg_current_xact_id()
          ) INTO has_audit;
          IF NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'RESEARCH_PROPOSAL_AUDIT_REQUIRED: proposal mutation requires same-tx audit event';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    for etype, fn_name in (
        ("team_member", "campusos_verify_res_team_audit"),
        ("funding_award", "campusos_verify_res_fund_audit"),
        ("funding_allocation", "campusos_verify_res_alloc_audit"),
        ("milestone", "campusos_verify_res_mile_audit"),
        ("publication", "campusos_verify_res_pub_audit"),
    ):
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION {fn_name}()
            RETURNS TRIGGER AS $$
            DECLARE
              has_audit BOOLEAN;
            BEGIN
              SELECT EXISTS (
                SELECT 1
                FROM research_audit_events e
                WHERE e.tenant_id = NEW.tenant_id
                  AND e.entity_type = '{etype}'
                  AND e.entity_id = NEW.id
                  AND e.created_txid IS NOT NULL
                  AND e.created_txid = pg_current_xact_id()
              ) INTO has_audit;
              IF NOT COALESCE(has_audit, FALSE) THEN
                RAISE EXCEPTION
                  'RESEARCH_AUDIT_REQUIRED: % mutation requires same-tx audit event',
                  '{etype}';
              END IF;
              RETURN NEW;
            END;
            $$ LANGUAGE plpgsql;
            """
        )

    for helper_sig in (
        "campusos_res_match_publication_snapshot(JSONB, research_publications)",
        "campusos_res_match_milestone_snapshot(JSONB, research_milestones)",
        "campusos_res_match_allocation_snapshot(JSONB, research_funding_allocations)",
        "campusos_res_match_award_snapshot(JSONB, research_funding_awards)",
        "campusos_res_match_proposal_snapshot(JSONB, research_proposals)",
        "campusos_res_match_team_snapshot(JSONB, research_team_members)",
        "campusos_res_match_project_snapshot(JSONB, research_projects)",
        "campusos_res_mark_consumed(TEXT, UUID)",
        "campusos_res_is_consumed(TEXT, UUID)",
        "campusos_res_jsonb_matches_opt_num(JSONB, TEXT, NUMERIC)",
        "campusos_res_jsonb_matches_opt_int(JSONB, TEXT, INTEGER)",
        "campusos_res_jsonb_matches_opt_bool(JSONB, TEXT, BOOLEAN)",
        "campusos_res_jsonb_matches_opt_text(JSONB, TEXT, TEXT)",
        "campusos_res_jsonb_is_null(JSONB)",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {helper_sig};")
