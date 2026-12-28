"""Enforce placement verifier RBAC permission & scope in PostgreSQL (`CAMPUSOS-019T`).

Revision ID: 20261227_0028
Revises: 20261227_0027
Create Date: 2026-12-28 10:45:00.000000+00:00

Security & Lock-Ordering Guarantees:
- Forward-only hardening after revision `20261227_0027`.
- Preserves all historical `placement_applications`, RLS `ENABLE`/`FORCE`, composite tenant
  foreign keys, `campusos_app` least-privilege grants, append-only history/audit triggers,
  `xid8` audit snapshot verification (`campusos_verify_placement_app_eligibility_audit`),
  and all initial-insertion & provenance-immutability invariants from `0026`/`0027`.
- Replaces `campusos_enforce_placement_application_rules()` so any eligibility transition
  independently proves in PostgreSQL:
  1. `students (FOR SHARE)` -> verifier is not the student owner.
  2. `institutional_memberships (FOR SHARE)` -> verifier holds an active, non-expired
     membership in `NEW.tenant_id`.
  3. `membership_role_assignments (FOR SHARE OF mra)` joined against `roles`,
     `role_permissions`, and `permissions` -> that active membership holds an unrevoked
     institutional role assignment granting `'placement.eligibility.evaluate'` whose scope
     covers `NEW.department_id` (`scope_type = 'INSTITUTION'` with `scope_id IS NULL`, or
     `scope_type = 'DEPARTMENT'` with `scope_id = NEW.department_id`).
- Canonical lock order inside trigger:
  `placement_applications (UPDATE) -> students (FOR SHARE) ->
   institutional_memberships (FOR SHARE) -> membership_role_assignments (FOR SHARE OF mra)`.
  `FOR SHARE OF mra` deliberately avoids locking read-only catalog tables (`roles`,
  `role_permissions`, `permissions`) on which `campusos_app` only holds `SELECT`.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261227_0028"
down_revision: str | None = "20261227_0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM permissions
            WHERE code = 'placement.eligibility.evaluate'
              AND scope_category = 'institutional'
          ) THEN
            RAISE EXCEPTION
              'PLACEMENT_PREFLIGHT_FAILED: permission placement.eligibility.evaluate is missing';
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
          verifier_mra_id UUID;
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
              -- -> institutional_memberships (FOR SHARE)
              -- -> membership_role_assignments (FOR SHARE OF mra).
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

              SELECT mra.id INTO verifier_mra_id
              FROM membership_role_assignments mra
              JOIN roles r
                ON r.id = mra.role_id
               AND r.scope_category = 'institutional'
              JOIN role_permissions rp
                ON rp.role_id = r.id
              JOIN permissions p
                ON p.id = rp.permission_id
               AND p.code = 'placement.eligibility.evaluate'
               AND p.scope_category = 'institutional'
              WHERE mra.tenant_id = NEW.tenant_id
                AND mra.membership_id = verifier_mem_id
                AND mra.revoked_at IS NULL
                AND (
                  (mra.scope_type = 'INSTITUTION' AND mra.scope_id IS NULL)
                  OR (
                    mra.scope_type = 'DEPARTMENT'
                    AND mra.scope_id = NEW.department_id
                  )
                )
              ORDER BY
                CASE mra.scope_type WHEN 'INSTITUTION' THEN 0 ELSE 1 END,
                mra.id
              LIMIT 1
              FOR SHARE OF mra;

              IF verifier_mra_id IS NULL THEN
                RAISE EXCEPTION
                  'PLACEMENT_VERIFIER_PERMISSION_DENIED: '
                  'verifier lacks active placement.eligibility.evaluate permission for department';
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
