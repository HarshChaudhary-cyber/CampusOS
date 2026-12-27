"""Placement & Career Management hardening: DB-enforced eligibility verification (`CAMPUSOS-019R`).

Revision ID: 20261227_0026
Revises: 20261227_0025
Create Date: 2026-12-27 20:15:00.000000+00:00

Safety & Non-Destructive Guarantees:
- Forward-only hardening after accepted/current revision `20261227_0025`.
- Does not alter, drop, or truncate existing Placement tables, eligibility snapshots,
  status histories, RLS ENABLE/FORCE policies, or least-privilege `campusos_app` grants.
- Replaces `campusos_enforce_placement_application_rules()` and
  `campusos_enforce_placement_offer_rules()` and adds a `DEFERRABLE INITIALLY DEFERRED`
  same-transaction eligibility audit trigger (`trg_verify_placement_app_eligibility_audit`)
  so PostgreSQL independently enforces:
  1. `requires_review` applications cannot advance to `shortlisted`, `selected`,
     `offer_issued`, `offer_accepted`, or `placed`.
  2. `ineligible` applications can never advance past `draft`.
  3. Changing `eligibility_status` requires valid verifier metadata (`user_id`,
     `verified_at`, non-empty notes), blocks self-verification, verifies active
     institutional membership in `NEW.tenant_id`, and requires a matching
     `xid8`-verified `placement_audit_events` row in the same transaction.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261227_0026"
down_revision: str | None = "20261227_0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_application_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_status TEXT;
          opp_open TIMESTAMPTZ;
          opp_close TIMESTAMPTZ;
          drv_status TEXT;
          drv_open TIMESTAMPTZ;
          drv_close TIMESTAMPTZ;
          drv_linked BOOLEAN;
          stu_user_id UUID;
          verifier_active BOOLEAN;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: applications cannot be deleted';
          END IF;

          IF NEW.drive_id IS NOT NULL THEN
            SELECT EXISTS (
              SELECT 1 FROM placement_drive_opportunities pdo
              WHERE pdo.tenant_id = NEW.tenant_id
                AND pdo.drive_id = NEW.drive_id
                AND pdo.opportunity_id = NEW.opportunity_id
            ) INTO drv_linked;
            IF NOT COALESCE(drv_linked, FALSE) THEN
              RAISE EXCEPTION
                'PLACEMENT_DRIVE_OPPORTUNITY_NOT_LINKED: opportunity is not part of drive';
            END IF;
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status NOT IN ('draft', 'submitted') THEN
              RAISE EXCEPTION
                'PLACEMENT_INVALID_APPLICATION_TRANSITION: '
                'new applications must start as draft or submitted';
            END IF;
            IF NEW.eligibility_verified_by_user_id IS NOT NULL
               OR NEW.eligibility_verified_at IS NOT NULL THEN
              RAISE EXCEPTION
                'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED: '
                'new applications cannot pre-set verification metadata';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.application_number IS DISTINCT FROM OLD.application_number
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.drive_id IS DISTINCT FROM OLD.drive_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id
               OR NEW.department_id IS DISTINCT FROM OLD.department_id
               OR NEW.program_id IS DISTINCT FROM OLD.program_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: application identity fields are immutable';
            END IF;

            IF OLD.eligibility_verified_by_user_id IS NOT NULL AND (
                 NEW.eligibility_verified_by_user_id IS NULL
                 OR NEW.eligibility_verified_at IS NULL
                 OR NEW.eligibility_verification_notes IS NULL
                 OR char_length(btrim(NEW.eligibility_verification_notes)) < 3
               ) THEN
              RAISE EXCEPTION
                'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE: '
                'verified eligibility metadata cannot be cleared or invalidated';
            END IF;

            IF NEW.eligibility_status IS DISTINCT FROM OLD.eligibility_status THEN
              IF NEW.eligibility_verified_by_user_id IS NULL
                 OR NEW.eligibility_verified_at IS NULL
                 OR NEW.eligibility_verification_notes IS NULL
                 OR char_length(btrim(NEW.eligibility_verification_notes)) < 3 THEN
                RAISE EXCEPTION
                  'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED: '
                  'manual eligibility change requires verifier user, timestamp, and notes';
              END IF;

              SELECT s.user_id INTO stu_user_id
              FROM students s
              WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
              FOR SHARE;

              IF stu_user_id IS NOT NULL AND NEW.eligibility_verified_by_user_id = stu_user_id THEN
                RAISE EXCEPTION
                  'PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN: '
                  'student cannot verify own eligibility';
              END IF;

              SELECT EXISTS (
                SELECT 1
                FROM institutional_memberships im
                WHERE im.tenant_id = NEW.tenant_id
                  AND im.user_id = NEW.eligibility_verified_by_user_id
                  AND im.status = 'active'
              ) INTO verifier_active;

              IF NOT COALESCE(verifier_active, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_VERIFIER_MEMBERSHIP: '
                  'verifier must hold an active institutional membership in this university';
              END IF;
            END IF;
          END IF;

          IF NEW.eligibility_status = 'ineligible' AND NEW.status IN (
            'submitted', 'shortlisted', 'selected', 'offer_issued', 'offer_accepted', 'placed'
          ) THEN
            RAISE EXCEPTION
              'PLACEMENT_STUDENT_INELIGIBLE: ineligible application cannot advance past draft';
          END IF;

          IF NEW.eligibility_status = 'requires_review' AND NEW.status IN (
            'shortlisted', 'selected', 'offer_issued', 'offer_accepted', 'placed'
          ) THEN
            RAISE EXCEPTION
              'PLACEMENT_ELIGIBILITY_REVIEW_PENDING: '
              'cannot advance requires_review application to % without verified eligibility',
              NEW.status;
          END IF;

          IF TG_OP = 'UPDATE' AND NEW.status IS DISTINCT FROM OLD.status THEN
            transition_ok := CASE OLD.status
              WHEN 'draft' THEN NEW.status IN ('submitted', 'withdrawn')
              WHEN 'submitted' THEN NEW.status IN ('shortlisted', 'rejected', 'withdrawn')
              WHEN 'shortlisted' THEN NEW.status IN ('selected', 'rejected', 'withdrawn')
              WHEN 'selected' THEN NEW.status IN ('offer_issued', 'rejected')
              WHEN 'offer_issued' THEN NEW.status IN (
                'offer_accepted', 'offer_declined', 'rejected'
              )
              WHEN 'offer_accepted' THEN NEW.status IN ('placed', 'offer_declined')
              ELSE FALSE
            END;
            IF NOT COALESCE(transition_ok, FALSE) THEN
              RAISE EXCEPTION
                'PLACEMENT_INVALID_APPLICATION_TRANSITION: cannot move from % to %',
                OLD.status,
                NEW.status;
            END IF;
          END IF;

          -- Enforce open window on direct or draft->submitted transition
          IF (TG_OP = 'INSERT' AND NEW.status = 'submitted')
             OR (TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status = 'submitted') THEN
            SELECT o.status, o.applications_open_at, o.applications_close_at
            INTO opp_status, opp_open, opp_close
            FROM placement_opportunities o
            WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.opportunity_id
            FOR SHARE;

            IF opp_status <> 'open' THEN
              RAISE EXCEPTION
                'PLACEMENT_OPPORTUNITY_NOT_OPEN: opportunity status is %', opp_status;
            END IF;
            IF now() < opp_open OR now() > opp_close THEN
              RAISE EXCEPTION
                'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside opportunity application window';
            END IF;

            IF NEW.drive_id IS NOT NULL THEN
              SELECT d.status, d.application_open_at, d.application_close_at
              INTO drv_status, drv_open, drv_close
              FROM placement_drives d
              WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.drive_id
              FOR SHARE;

              IF drv_status <> 'open' THEN
                RAISE EXCEPTION
                  'PLACEMENT_DRIVE_NOT_OPEN: drive status is %', drv_status;
              END IF;
              IF now() < drv_open OR now() > drv_close THEN
                RAISE EXCEPTION
                  'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside drive application window';
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_verify_placement_app_eligibility_audit()
        RETURNS TRIGGER AS $$
        DECLARE
          has_audit BOOLEAN;
        BEGIN
          IF OLD.eligibility_status IS NOT DISTINCT FROM NEW.eligibility_status THEN
            RETURN NEW;
          END IF;

          SELECT EXISTS (
            SELECT 1
            FROM placement_audit_events ev
            WHERE ev.tenant_id = NEW.tenant_id
              AND ev.entity_type = 'application'
              AND ev.entity_id = NEW.id
              AND ev.action = 'application_eligibility_verified'
              AND ev.actor_user_id = NEW.eligibility_verified_by_user_id
              AND ev.created_txid IS NOT NULL
              AND ev.created_txid = pg_current_xact_id()
          ) INTO has_audit;

          IF NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED: '
              'manual eligibility change requires same-tx audit event';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_verify_placement_app_eligibility_audit
          AFTER UPDATE OF eligibility_status ON placement_applications
          DEFERRABLE INITIALLY DEFERRED
          FOR EACH ROW
          EXECUTE FUNCTION campusos_verify_placement_app_eligibility_audit();
        """
    )

    # Also enforce eligibility_status = 'eligible' in offer trigger as defense-in-depth
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_offer_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_emp UUID;
          opp_vacancy INTEGER;
          app_status TEXT;
          app_elig TEXT;
          used_cnt INTEGER;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: offers cannot be deleted';
          END IF;

          SELECT employer_id, vacancy_count INTO opp_emp, opp_vacancy
          FROM placement_opportunities
          WHERE tenant_id = NEW.tenant_id AND id = NEW.opportunity_id
          FOR UPDATE;

          IF opp_emp IS DISTINCT FROM NEW.employer_id THEN
            RAISE EXCEPTION
              'PLACEMENT_OFFER_EMPLOYER_MISMATCH: offer employer does not match opportunity';
          END IF;

          SELECT status, eligibility_status INTO app_status, app_elig
          FROM placement_applications
          WHERE tenant_id = NEW.tenant_id AND id = NEW.application_id
          FOR SHARE;

          IF app_elig = 'ineligible' THEN
            RAISE EXCEPTION
              'PLACEMENT_STUDENT_INELIGIBLE: cannot manage offer for ineligible application';
          END IF;
          IF app_elig = 'requires_review' THEN
            RAISE EXCEPTION
              'PLACEMENT_ELIGIBILITY_REVIEW_PENDING: '
              'cannot manage offer before manual eligibility verification';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF app_status NOT IN ('selected', 'offer_issued') THEN
              RAISE EXCEPTION
                'PLACEMENT_OFFER_REQUIRES_SELECTED: application must be selected before offer';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.offer_number IS DISTINCT FROM OLD.offer_number
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION 'PLACEMENT_IMMUTABLE_KEY: offer identity keys are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'pending_student_response' THEN NEW.status IN (
                  'accepted', 'declined', 'withdrawn', 'expired'
                )
                WHEN 'accepted' THEN NEW.status IN ('verified_placed', 'withdrawn')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_OFFER_TRANSITION: cannot move offer from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF OLD.status = 'pending_student_response' AND NEW.status = 'accepted' THEN
              IF CURRENT_DATE > NEW.response_deadline THEN
                RAISE EXCEPTION
                  'PLACEMENT_OFFER_DEADLINE_PASSED: cannot accept offer past response deadline';
              END IF;
            END IF;
          END IF;

          IF NEW.status IN ('accepted', 'verified_placed') AND opp_vacancy IS NOT NULL THEN
            SELECT count(*) INTO used_cnt
            FROM placement_offers o
            WHERE o.tenant_id = NEW.tenant_id
              AND o.opportunity_id = NEW.opportunity_id
              AND o.status IN ('accepted', 'verified_placed')
              AND o.id <> NEW.id;
            IF used_cnt >= opp_vacancy THEN
              RAISE EXCEPTION
                'PLACEMENT_VACANCY_LIMIT_REACHED: opportunity vacancy limit (%) reached',
                opp_vacancy;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_verify_placement_app_eligibility_audit "
        "ON placement_applications;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_verify_placement_app_eligibility_audit();")

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_application_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_status TEXT;
          opp_open TIMESTAMPTZ;
          opp_close TIMESTAMPTZ;
          drv_status TEXT;
          drv_open TIMESTAMPTZ;
          drv_close TIMESTAMPTZ;
          drv_linked BOOLEAN;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: applications cannot be deleted';
          END IF;

          IF NEW.drive_id IS NOT NULL THEN
            SELECT EXISTS (
              SELECT 1 FROM placement_drive_opportunities pdo
              WHERE pdo.tenant_id = NEW.tenant_id
                AND pdo.drive_id = NEW.drive_id
                AND pdo.opportunity_id = NEW.opportunity_id
            ) INTO drv_linked;
            IF NOT COALESCE(drv_linked, FALSE) THEN
              RAISE EXCEPTION
                'PLACEMENT_DRIVE_OPPORTUNITY_NOT_LINKED: opportunity is not part of drive';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.application_number IS DISTINCT FROM OLD.application_number
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.drive_id IS DISTINCT FROM OLD.drive_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION
                'PLACEMENT_IMMUTABLE_KEY: application identity fields are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'draft' THEN NEW.status IN ('submitted', 'withdrawn')
                WHEN 'submitted' THEN NEW.status IN ('shortlisted', 'rejected', 'withdrawn')
                WHEN 'shortlisted' THEN NEW.status IN ('selected', 'rejected', 'withdrawn')
                WHEN 'selected' THEN NEW.status IN ('offer_issued', 'rejected')
                WHEN 'offer_issued' THEN NEW.status IN (
                  'offer_accepted', 'offer_declined', 'rejected'
                )
                WHEN 'offer_accepted' THEN NEW.status IN ('placed', 'offer_declined')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_APPLICATION_TRANSITION: cannot move from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;
          END IF;

          IF NEW.eligibility_status = 'ineligible' AND NEW.status IN (
            'submitted', 'shortlisted', 'selected', 'offer_issued', 'offer_accepted', 'placed'
          ) THEN
            RAISE EXCEPTION
              'PLACEMENT_STUDENT_INELIGIBLE: ineligible application cannot advance past draft';
          END IF;

          IF (TG_OP = 'INSERT' AND NEW.status = 'submitted')
             OR (TG_OP = 'UPDATE' AND OLD.status = 'draft' AND NEW.status = 'submitted') THEN
            SELECT o.status, o.applications_open_at, o.applications_close_at
            INTO opp_status, opp_open, opp_close
            FROM placement_opportunities o
            WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.opportunity_id
            FOR SHARE;

            IF opp_status <> 'open' THEN
              RAISE EXCEPTION
                'PLACEMENT_OPPORTUNITY_NOT_OPEN: opportunity status is %', opp_status;
            END IF;
            IF now() < opp_open OR now() > opp_close THEN
              RAISE EXCEPTION
                'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside opportunity application window';
            END IF;

            IF NEW.drive_id IS NOT NULL THEN
              SELECT d.status, d.application_open_at, d.application_close_at
              INTO drv_status, drv_open, drv_close
              FROM placement_drives d
              WHERE d.tenant_id = NEW.tenant_id AND d.id = NEW.drive_id
              FOR SHARE;

              IF drv_status <> 'open' THEN
                RAISE EXCEPTION
                  'PLACEMENT_DRIVE_NOT_OPEN: drive status is %', drv_status;
              END IF;
              IF now() < drv_open OR now() > drv_close THEN
                RAISE EXCEPTION
                  'PLACEMENT_APPLICATION_WINDOW_CLOSED: outside drive application window';
              END IF;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_placement_offer_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          opp_emp UUID;
          opp_vacancy INTEGER;
          app_status TEXT;
          used_cnt INTEGER;
          transition_ok BOOLEAN := FALSE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'PLACEMENT_DELETE_PROHIBITED: offers cannot be deleted';
          END IF;

          SELECT employer_id, vacancy_count INTO opp_emp, opp_vacancy
          FROM placement_opportunities
          WHERE tenant_id = NEW.tenant_id AND id = NEW.opportunity_id
          FOR UPDATE;

          IF opp_emp IS DISTINCT FROM NEW.employer_id THEN
            RAISE EXCEPTION
              'PLACEMENT_OFFER_EMPLOYER_MISMATCH: offer employer does not match opportunity';
          END IF;

          SELECT status INTO app_status
          FROM placement_applications
          WHERE tenant_id = NEW.tenant_id AND id = NEW.application_id
          FOR SHARE;

          IF TG_OP = 'INSERT' THEN
            IF app_status NOT IN ('selected', 'offer_issued') THEN
              RAISE EXCEPTION
                'PLACEMENT_OFFER_REQUIRES_SELECTED: application must be selected before offer';
            END IF;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
               OR NEW.offer_number IS DISTINCT FROM OLD.offer_number
               OR NEW.application_id IS DISTINCT FROM OLD.application_id
               OR NEW.opportunity_id IS DISTINCT FROM OLD.opportunity_id
               OR NEW.employer_id IS DISTINCT FROM OLD.employer_id
               OR NEW.student_id IS DISTINCT FROM OLD.student_id THEN
              RAISE EXCEPTION 'PLACEMENT_IMMUTABLE_KEY: offer identity keys are immutable';
            END IF;

            IF NEW.status IS DISTINCT FROM OLD.status THEN
              transition_ok := CASE OLD.status
                WHEN 'pending_student_response' THEN NEW.status IN (
                  'accepted', 'declined', 'withdrawn', 'expired'
                )
                WHEN 'accepted' THEN NEW.status IN ('verified_placed', 'withdrawn')
                ELSE FALSE
              END;
              IF NOT COALESCE(transition_ok, FALSE) THEN
                RAISE EXCEPTION
                  'PLACEMENT_INVALID_OFFER_TRANSITION: cannot move offer from % to %',
                  OLD.status,
                  NEW.status;
              END IF;
            END IF;

            IF OLD.status = 'pending_student_response' AND NEW.status = 'accepted' THEN
              IF CURRENT_DATE > NEW.response_deadline THEN
                RAISE EXCEPTION
                  'PLACEMENT_OFFER_DEADLINE_PASSED: cannot accept offer past response deadline';
              END IF;
            END IF;
          END IF;

          IF NEW.status IN ('accepted', 'verified_placed') AND opp_vacancy IS NOT NULL THEN
            SELECT count(*) INTO used_cnt
            FROM placement_offers o
            WHERE o.tenant_id = NEW.tenant_id
              AND o.opportunity_id = NEW.opportunity_id
              AND o.status IN ('accepted', 'verified_placed')
              AND o.id <> NEW.id;
            IF used_cnt >= opp_vacancy THEN
              RAISE EXCEPTION
                'PLACEMENT_VACANCY_LIMIT_REACHED: opportunity vacancy limit (%) reached',
                opp_vacancy;
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
