"""Restrict finance policy management permission and harden maker-checker locking.

Revision ID: 20261226_0020
Revises: 20261226_0019
Create Date: 2026-12-26 22:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.core.security import RoleKey
from app.modules.access.catalog import (
    FINANCE_POLICY_PERMISSION_CATALOG,
    FINANCE_POLICY_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

# revision identifiers, used by Alembic.
revision: str = "20261226_0020"
down_revision: str | None = "20261226_0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    permissions_table = sa.table(
        "permissions",
        sa.column("id", sa.UUID()),
        sa.column("code", sa.String()),
        sa.column("scope_category", sa.String()),
        sa.column("description", sa.Text()),
    )
    conn = op.get_bind()

    for perm in FINANCE_POLICY_PERMISSION_CATALOG:
        conn.execute(
            sa.text(
                "INSERT INTO permissions (id, code, scope_category, description) "
                "VALUES (:id, :code, :scope_category, :description) "
                "ON CONFLICT (id) DO UPDATE SET "
                "code = EXCLUDED.code, "
                "scope_category = EXCLUDED.scope_category, "
                "description = EXCLUDED.description"
            ),
            {
                "id": perm.id,
                "code": perm.code,
                "scope_category": perm.scope_category,
                "description": perm.description,
            },
        )
    _ = permissions_table

    # Grant finance.policy.manage exclusively to RoleKey.UNIVERSITY_ADMIN.
    insert_rp = sa.text(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
    )
    for role_key, perm_codes in FINANCE_POLICY_ROLE_PERMISSION_MATRIX.items():
        if role_key != RoleKey.UNIVERSITY_ADMIN:
            continue
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            conn.execute(
                insert_rp,
                {"role_id": role_def.id, "permission_id": perm_def.id},
            )

    # Harden PostgreSQL trigger to take FOR SHARE on finance_policies when checking
    # allow_self_payment_verification so even direct SQL serializes against policy writes.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_fee_payment_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          allow_self BOOLEAN;
          has_active_alloc BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FINANCE_HISTORY_DELETE_FORBIDDEN: payment records cannot be deleted';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending_verification'
               OR NEW.allocated_amount <> 0
               OR NEW.refunded_amount <> 0 THEN
              RAISE EXCEPTION
                'FINANCE_PAYMENT_INITIAL_STATE_INVALID: payments start pending_verification';
            END IF;
            RETURN NEW;
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id
             OR OLD.currency IS DISTINCT FROM NEW.currency
             OR OLD.amount IS DISTINCT FROM NEW.amount
             OR OLD.payment_method IS DISTINCT FROM NEW.payment_method
             OR OLD.payment_date IS DISTINCT FROM NEW.payment_date
             OR OLD.recorded_by_user_id IS DISTINCT FROM NEW.recorded_by_user_id THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_KEY_IMMUTABLE: core payment attributes cannot be rewritten';
          END IF;

          IF NEW.status IN ('pending_verification', 'rejected')
             AND (NEW.allocated_amount <> 0 OR NEW.refunded_amount <> 0) THEN
            RAISE EXCEPTION
              'FINANCE_UNVERIFIED_PAYMENT_CANNOT_ALLOCATE: unverified payments cannot allocate';
          END IF;

          IF OLD.status = 'rejected' AND NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_REJECTED_FINAL: rejected payments cannot transition states';
          END IF;

          IF OLD.status = 'reversed' AND NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_REVERSED_FINAL: reversed payments cannot transition states';
          END IF;

          IF OLD.status = 'pending_verification' AND NEW.status IN ('verified', 'rejected') THEN
            IF NEW.verified_by_user_id IS NULL OR NEW.verified_at IS NULL THEN
              RAISE EXCEPTION
                'FINANCE_VERIFICATION_METADATA_REQUIRED: verifier and timestamp required';
            END IF;
            SELECT COALESCE(p.allow_self_payment_verification, FALSE)
              INTO allow_self
            FROM finance_policies p
            WHERE p.tenant_id = NEW.tenant_id
            FOR SHARE;
            IF NOT COALESCE(allow_self, FALSE)
               AND NEW.verified_by_user_id = OLD.recorded_by_user_id THEN
              RAISE EXCEPTION
                'FINANCE_SELF_VERIFICATION_FORBIDDEN: recorder cannot verify own payment';
            END IF;
            IF NEW.status = 'rejected'
               AND (NEW.rejection_reason IS NULL
                    OR char_length(btrim(NEW.rejection_reason)) < 5) THEN
              RAISE EXCEPTION
                'FINANCE_REJECTION_REASON_REQUIRED: rejection requires an explicit reason';
            END IF;
          ELSIF OLD.status = 'pending_verification' AND NEW.status = 'reversed' THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_NOT_VERIFIED: only verified payments can be reversed';
          END IF;

          IF NEW.status = 'reversed' AND OLD.status = 'verified' THEN
            IF NEW.reversed_by_user_id IS NULL
               OR NEW.reversed_at IS NULL
               OR NEW.reversal_reason IS NULL
               OR char_length(btrim(NEW.reversal_reason)) < 5 THEN
              RAISE EXCEPTION
                'FINANCE_REVERSAL_REASON_REQUIRED: payment reversal requires actor and reason';
            END IF;
            SELECT EXISTS (
              SELECT 1 FROM fee_payment_allocations a
              WHERE a.tenant_id = NEW.tenant_id
                AND a.payment_id = NEW.id
                AND a.status = 'active'
            ) INTO has_active_alloc;
            IF NEW.allocated_amount <> 0 OR COALESCE(has_active_alloc, FALSE) THEN
              RAISE EXCEPTION
                'FINANCE_PAYMENT_ACTIVE_ALLOCATIONS_EXIST: reverse allocations first';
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
        CREATE OR REPLACE FUNCTION campusos_enforce_fee_payment_rules()
        RETURNS TRIGGER AS $$
        DECLARE
          allow_self BOOLEAN;
          has_active_alloc BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FINANCE_HISTORY_DELETE_FORBIDDEN: payment records cannot be deleted';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'pending_verification'
               OR NEW.allocated_amount <> 0
               OR NEW.refunded_amount <> 0 THEN
              RAISE EXCEPTION
                'FINANCE_PAYMENT_INITIAL_STATE_INVALID: payments start pending_verification';
            END IF;
            RETURN NEW;
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id
             OR OLD.currency IS DISTINCT FROM NEW.currency
             OR OLD.amount IS DISTINCT FROM NEW.amount
             OR OLD.payment_method IS DISTINCT FROM NEW.payment_method
             OR OLD.payment_date IS DISTINCT FROM NEW.payment_date
             OR OLD.recorded_by_user_id IS DISTINCT FROM NEW.recorded_by_user_id THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_KEY_IMMUTABLE: core payment attributes cannot be rewritten';
          END IF;

          IF NEW.status IN ('pending_verification', 'rejected')
             AND (NEW.allocated_amount <> 0 OR NEW.refunded_amount <> 0) THEN
            RAISE EXCEPTION
              'FINANCE_UNVERIFIED_PAYMENT_CANNOT_ALLOCATE: unverified payments cannot allocate';
          END IF;

          IF OLD.status = 'rejected' AND NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_REJECTED_FINAL: rejected payments cannot transition states';
          END IF;

          IF OLD.status = 'reversed' AND NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_REVERSED_FINAL: reversed payments cannot transition states';
          END IF;

          IF OLD.status = 'pending_verification' AND NEW.status IN ('verified', 'rejected') THEN
            IF NEW.verified_by_user_id IS NULL OR NEW.verified_at IS NULL THEN
              RAISE EXCEPTION
                'FINANCE_VERIFICATION_METADATA_REQUIRED: verifier and timestamp required';
            END IF;
            SELECT COALESCE(p.allow_self_payment_verification, FALSE)
              INTO allow_self
            FROM finance_policies p
            WHERE p.tenant_id = NEW.tenant_id;
            IF NOT COALESCE(allow_self, FALSE)
               AND NEW.verified_by_user_id = OLD.recorded_by_user_id THEN
              RAISE EXCEPTION
                'FINANCE_SELF_VERIFICATION_FORBIDDEN: recorder cannot verify own payment';
            END IF;
            IF NEW.status = 'rejected'
               AND (NEW.rejection_reason IS NULL
                    OR char_length(btrim(NEW.rejection_reason)) < 5) THEN
              RAISE EXCEPTION
                'FINANCE_REJECTION_REASON_REQUIRED: rejection requires an explicit reason';
            END IF;
          ELSIF OLD.status = 'pending_verification' AND NEW.status = 'reversed' THEN
            RAISE EXCEPTION
              'FINANCE_PAYMENT_NOT_VERIFIED: only verified payments can be reversed';
          END IF;

          IF NEW.status = 'reversed' AND OLD.status = 'verified' THEN
            IF NEW.reversed_by_user_id IS NULL
               OR NEW.reversed_at IS NULL
               OR NEW.reversal_reason IS NULL
               OR char_length(btrim(NEW.reversal_reason)) < 5 THEN
              RAISE EXCEPTION
                'FINANCE_REVERSAL_REASON_REQUIRED: payment reversal requires actor and reason';
            END IF;
            SELECT EXISTS (
              SELECT 1 FROM fee_payment_allocations a
              WHERE a.tenant_id = NEW.tenant_id
                AND a.payment_id = NEW.id
                AND a.status = 'active'
            ) INTO has_active_alloc;
            IF NEW.allocated_amount <> 0 OR COALESCE(has_active_alloc, FALSE) THEN
              RAISE EXCEPTION
                'FINANCE_PAYMENT_ACTIVE_ALLOCATIONS_EXIST: reverse allocations first';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    conn = op.get_bind()
    policy_perm_ids = [p.id for p in FINANCE_POLICY_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": policy_perm_ids},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": policy_perm_ids},
    )
