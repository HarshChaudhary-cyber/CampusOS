"""Placement eligibility verification provenance & fail-closed DB integrity (`CAMPUSOS-019S`).

Revision ID: 20261227_0027
Revises: 20261227_0026
Create Date: 2026-12-27 20:45:00.000000+00:00

Security & Integrity Invariants:
- Forward-only hardening after accepted revision `20261227_0026`.
- Preserves all existing tables, historical records (never silently rewrites past rows),
  RLS ENABLE/FORCE policies, tenant composite foreign keys, least-privilege
  `campusos_app` grants, and append-only audit/history tables.
- Replaces `campusos_enforce_placement_application_rules()` and
  `campusos_verify_placement_app_eligibility_audit()` to close three gaps:
  1. Fail-closed initial insertion: newly inserted `placement_applications` rows cannot
     start with `eligibility_status = 'eligible'` and cannot pre-set verifier metadata
     (`eligibility_verified_by_user_id`, `eligibility_verified_at`,
     `eligibility_verification_notes`).
  2. Immutable verification provenance: verifier user, timestamp, and verification
     notes cannot be set, replaced, edited, or cleared when `eligibility_status` is
     unchanged; legitimate transitions require complete metadata, non-self check
     (`students FOR SHARE`), and a `FOR SHARE` row lock on an active, non-expired
     `institutional_memberships` row in the same tenant (closing membership-revocation
     races while keeping lock order `placement_applications -> students ->
     institutional_memberships`).
  3. Complete deferred audit snapshot matching (`xid8` same-tx): requires a row in
     `placement_audit_events` matching tenant, `entity_type='application'`, `entity_id`,
     `action='application_eligibility_verified'`, `actor_user_id`, current `xid8`,
     `previous_value_json` (`eligibility_status = OLD.eligibility_status`,
     `status = OLD.status`), `new_value_json` (`eligibility_status = NEW.eligibility_status`,
     `status = NEW.status`), and exact `reason = NEW.eligibility_verification_notes`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261227_0027"
down_revision: str | None = "20261227_0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Pre-flight validation: fail clearly if pre-existing verified records lack metadata,
    # without silently modifying or rewriting any historical application rows.
    op.execute(
        """
        DO $$
        DECLARE
          bad_verified_cnt INTEGER;
        BEGIN
          SELECT count(*) INTO bad_verified_cnt
          FROM placement_applications
          WHERE (
            eligibility_verified_by_user_id IS NOT NULL
            OR eligibility_verified_at IS NOT NULL
            OR eligibility_verification_notes IS NOT NULL
          ) AND (
            eligibility_verified_by_user_id IS NULL
            OR eligibility_verified_at IS NULL
            OR eligibility_verification_notes IS NULL
            OR char_length(btrim(eligibility_verification_notes)) < 3
          );
          IF bad_verified_cnt > 0 THEN
            RAISE EXCEPTION
              'PLACEMENT_PREFLIGHT_FAILED: % historical verified placement_applications '
              'rows have incomplete verifier metadata',
              bad_verified_cnt;
          END IF;
        END $$;
        """
    )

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
          verifier_mem_id UUID;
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
               OR NEW.eligibility_verified_at IS NOT NULL
               OR NEW.eligibility_verification_notes IS NOT NULL THEN
              RAISE EXCEPTION
                'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED: '
                'new applications cannot pre-set verification metadata';
            END IF;
            IF NEW.eligibility_status = 'eligible' THEN
              RAISE EXCEPTION
                'PLACEMENT_UNVERIFIED_INITIAL_ELIGIBILITY: '
                'new applications cannot start as eligible and must undergo manual verification';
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

            IF NEW.eligibility_status IS NOT DISTINCT FROM OLD.eligibility_status THEN
              IF (
                   NEW.eligibility_verified_by_user_id
                     IS DISTINCT FROM OLD.eligibility_verified_by_user_id
                   OR NEW.eligibility_verified_at
                     IS DISTINCT FROM OLD.eligibility_verified_at
                   OR NEW.eligibility_verification_notes
                     IS DISTINCT FROM OLD.eligibility_verification_notes
                 ) THEN
                RAISE EXCEPTION
                  'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_IMMUTABLE: '
                  'verifier metadata cannot change without an eligibility transition';
              END IF;
            ELSE
              IF NEW.eligibility_verified_by_user_id IS NULL
                 OR NEW.eligibility_verified_at IS NULL
                 OR NEW.eligibility_verification_notes IS NULL
                 OR char_length(btrim(NEW.eligibility_verification_notes)) < 3 THEN
                RAISE EXCEPTION
                  'PLACEMENT_ELIGIBILITY_VERIFICATION_METADATA_REQUIRED: '
                  'manual eligibility change requires verifier user, timestamp, and notes';
              END IF;

              -- Lock order: placement_applications (UPDATE) -> students (FOR SHARE)
              -- -> institutional_memberships (FOR SHARE). Prevents membership revocation races.
              SELECT s.user_id INTO stu_user_id
              FROM students s
              WHERE s.tenant_id = NEW.tenant_id AND s.id = NEW.student_id
              FOR SHARE;

              IF stu_user_id IS NOT NULL AND NEW.eligibility_verified_by_user_id = stu_user_id THEN
                RAISE EXCEPTION
                  'PLACEMENT_SELF_ELIGIBILITY_VERIFICATION_FORBIDDEN: '
                  'student cannot verify own eligibility';
              END IF;

              SELECT im.id INTO verifier_mem_id
              FROM institutional_memberships im
              WHERE im.tenant_id = NEW.tenant_id
                AND im.user_id = NEW.eligibility_verified_by_user_id
                AND im.status = 'active'
                AND (im.starts_at IS NULL OR im.starts_at <= now())
                AND (im.ends_at IS NULL OR im.ends_at > now())
              FOR SHARE;

              IF verifier_mem_id IS NULL THEN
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
              AND ev.actor_user_id IS NOT NULL
              AND ev.actor_user_id = NEW.eligibility_verified_by_user_id
              AND ev.created_txid IS NOT NULL
              AND ev.created_txid = pg_current_xact_id()
              AND ev.previous_value_json IS NOT NULL
              AND jsonb_typeof(ev.previous_value_json) = 'object'
              AND ev.new_value_json IS NOT NULL
              AND jsonb_typeof(ev.new_value_json) = 'object'
              AND jsonb_typeof(ev.previous_value_json -> 'eligibility_status') = 'string'
              AND (ev.previous_value_json ->> 'eligibility_status') = OLD.eligibility_status
              AND jsonb_typeof(ev.new_value_json -> 'eligibility_status') = 'string'
              AND (ev.new_value_json ->> 'eligibility_status') = NEW.eligibility_status
              AND jsonb_typeof(ev.previous_value_json -> 'status') = 'string'
              AND (ev.previous_value_json ->> 'status') = OLD.status
              AND jsonb_typeof(ev.new_value_json -> 'status') = 'string'
              AND (ev.new_value_json ->> 'status') = NEW.status
              AND ev.reason IS NOT NULL
              AND ev.reason = NEW.eligibility_verification_notes
          ) INTO has_audit;

          IF NOT COALESCE(has_audit, FALSE) THEN
            RAISE EXCEPTION
              'PLACEMENT_ELIGIBILITY_AUDIT_REQUIRED: '
              'manual eligibility change requires same-tx audit snapshot match';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )


def downgrade() -> None:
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
