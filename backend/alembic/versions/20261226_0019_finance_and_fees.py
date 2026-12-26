"""Add Finance & Fees Management Foundation tables, triggers, RLS, grants, and RBAC.

Revision ID: 20261226_0019
Revises: 20261226_0018
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.security import RoleKey
from app.modules.access.catalog import (
    FINANCE_PERMISSION_CATALOG,
    FINANCE_ROLE_PERMISSION_MATRIX,
    FINANCE_STAFF_CROSS_MODULE_VIEWS,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261226_0019"
down_revision: str | Sequence[str] | None = "20261226_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed Finance RBAC permissions and role mappings
    permissions_table = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("scope_category", sa.String),
        sa.column("description", sa.Text),
    )
    op.bulk_insert(
        permissions_table,
        [
            {
                "id": p.id,
                "code": p.code,
                "scope_category": p.scope_category,
                "description": p.description,
            }
            for p in FINANCE_PERMISSION_CATALOG
        ],
    )

    seen_pairs: set[tuple[str, str]] = set()
    rp_rows: list[dict[str, object]] = []
    for role_key, perm_codes in FINANCE_ROLE_PERMISSION_MATRIX.items():
        role_def = ROLE_BY_KEY[role_key]
        for perm_code in perm_codes:
            perm_def = PERM_BY_CODE[perm_code]
            pair_key = (str(role_def.id), str(perm_def.id))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)
            rp_rows.append({"role_id": role_def.id, "permission_id": perm_def.id})

    insert_rp = sa.text(
        "INSERT INTO role_permissions (role_id, permission_id) "
        "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
    )
    conn = op.get_bind()
    for row in rp_rows:
        conn.execute(insert_rp, row)

    # 2. Composite unique anchor on student_academic_associations for SIS-linked fee assignments
    op.create_unique_constraint(
        "uq_student_assoc_tenant_student_id",
        "student_academic_associations",
        ["tenant_id", "student_id", "id"],
    )

    # 3. finance_policies
    op.create_table(
        "finance_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("default_currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column(
            "allow_self_payment_verification",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_finance_policies"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_finance_policies_tenant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_finance_policies_updated_by",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("tenant_id", name="uq_finance_policies_tenant"),
        sa.CheckConstraint(
            "char_length(default_currency) = 3 AND default_currency ~ '^[A-Z]{3}$'",
            name="ck_finance_policies_currency_iso3",
        ),
    )

    # 4. finance_counters (invoice & receipt sequence numbers)
    op.create_table(
        "finance_counters",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("counter_type", sa.String(length=16), nullable=False),
        sa.Column("period_key", sa.String(length=16), nullable=False),
        sa.Column("last_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("tenant_id", "counter_type", "period_key", name="pk_fin_counters"),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_fin_counters_tenant",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("counter_type IN ('invoice', 'receipt')", name="ck_fin_counters_type"),
        sa.CheckConstraint("last_seq >= 0", name="ck_fin_counters_nonneg"),
        sa.CheckConstraint("char_length(period_key) >= 1", name="ck_fin_counters_period"),
    )

    # 5. fee_categories
    op.create_table(
        "fee_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "is_mandatory_default",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_categories"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fee_categories_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_fee_categories_tenant_code"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_categories_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fee_categories_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fee_categories_updated_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_fee_categories_status"),
    )
    op.create_index("ix_fee_categories_tenant_status", "fee_categories", ["tenant_id", "status"])

    # 6. fee_structures
    op.create_table(
        "fee_structures",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fee_category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="INR"),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_structures"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fee_structures_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "currency", "id", name="uq_fee_structures_tenant_currency_id"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_structures_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_structures_tenant_category",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_structures_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_structures_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_structures_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fee_structures_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fee_structures_updated_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_structures_currency_iso3",
        ),
        sa.CheckConstraint("amount >= 0", name="ck_fee_structures_amount_nonneg"),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_fee_structures_dates_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'archived')", name="ck_fee_structures_status"
        ),
    )
    op.execute(
        """
        ALTER TABLE fee_structures
        ADD CONSTRAINT excl_fee_structures_active_overlap
        EXCLUDE USING gist (
            tenant_id WITH =,
            fee_category_id WITH =,
            academic_year_id WITH =,
            COALESCE(academic_term_id, '00000000-0000-0000-0000-000000000000'::uuid) WITH =,
            COALESCE(program_id, '00000000-0000-0000-0000-000000000000'::uuid) WITH =,
            daterange(
                effective_from,
                COALESCE(effective_to + 1, 'infinity'::date),
                '[)'
            ) WITH &&
        )
        WHERE (status = 'active');
        """
    )
    op.create_index("ix_fee_structures_tenant_status", "fee_structures", ["tenant_id", "status"])
    op.create_index(
        "ix_fee_structures_tenant_year_prog",
        "fee_structures",
        ["tenant_id", "academic_year_id", "program_id"],
    )

    # 7. student_fee_assignments
    op.create_table(
        "student_fee_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_academic_association_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fee_structure_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fee_category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("structure_name_snapshot", sa.String(length=160), nullable=False),
        sa.Column("category_code_snapshot", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount_snapshot", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="assigned"),
        sa.Column("bulk_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cancelled_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_student_fee_assignments"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fee_assign_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_assign_tenant_stu_curr_id",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_assign_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_assign_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "student_academic_association_id"],
            [
                "student_academic_associations.tenant_id",
                "student_academic_associations.student_id",
                "student_academic_associations.id",
            ],
            name="fk_fee_assign_tenant_stu_assoc",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "currency", "fee_structure_id"],
            ["fee_structures.tenant_id", "fee_structures.currency", "fee_structures.id"],
            name="fk_fee_assign_tenant_struct_curr",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_assign_tenant_category",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_assign_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_assign_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_assign_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_user_id"],
            ["users.id"],
            name="fk_fee_assign_assigned_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_user_id"],
            ["users.id"],
            name="fk_fee_assign_cancelled_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_assign_currency_iso3",
        ),
        sa.CheckConstraint("amount_snapshot >= 0", name="ck_fee_assign_amount_nonneg"),
        sa.CheckConstraint(
            "status IN ('assigned', 'invoiced', 'waived', 'cancelled')",
            name="ck_fee_assign_status",
        ),
    )
    op.create_index(
        "uq_fee_assign_active_dup",
        "student_fee_assignments",
        ["tenant_id", "student_id", "fee_structure_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('assigned', 'invoiced')"),
    )
    op.create_index(
        "ix_fee_assign_tenant_student",
        "student_fee_assignments",
        ["tenant_id", "student_id", "status"],
    )
    op.create_index(
        "ix_fee_assign_tenant_struct",
        "student_fee_assignments",
        ["tenant_id", "fee_structure_id"],
    )

    # 8. fee_invoices
    op.create_table(
        "fee_invoices",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_number", sa.String(length=32), nullable=True),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("program_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("issue_date", sa.Date(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "adjustment_amount",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "paid_amount",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("outstanding_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("issued_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_invoices"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fee_invoices_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_invoices_tenant_stu_curr_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "currency",
            "id",
            name="uq_fee_invoices_tenant_curr_id",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_invoices_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_invoices_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_fee_invoices_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_fee_invoices_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "program_id"],
            ["programs.tenant_id", "programs.id"],
            name="fk_fee_invoices_tenant_program",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issued_by_user_id"],
            ["users.id"],
            name="fk_fee_invoices_issued_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by_user_id"],
            ["users.id"],
            name="fk_fee_invoices_cancelled_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fee_invoices_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_fee_invoices_updated_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_invoices_currency_iso3",
        ),
        sa.CheckConstraint("subtotal_amount >= 0", name="ck_fee_invoices_subtotal_nonneg"),
        sa.CheckConstraint("total_amount >= 0", name="ck_fee_invoices_total_nonneg"),
        sa.CheckConstraint(
            "total_amount = subtotal_amount + adjustment_amount",
            name="ck_fee_invoices_total_math",
        ),
        sa.CheckConstraint(
            "paid_amount >= 0 AND paid_amount <= total_amount",
            name="ck_fee_invoices_paid_bounds",
        ),
        sa.CheckConstraint(
            "outstanding_amount >= 0 AND outstanding_amount = total_amount - paid_amount",
            name="ck_fee_invoices_outstanding_math",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'issued', 'partially_paid', 'paid', 'overdue', 'cancelled')",
            name="ck_fee_invoices_status",
        ),
        sa.CheckConstraint(
            "(status = 'draft' AND invoice_number IS NULL) OR "
            "(status <> 'draft' AND invoice_number IS NOT NULL)",
            name="ck_fee_invoices_number_on_issue",
        ),
    )
    op.create_index(
        "uq_fee_invoices_tenant_number",
        "fee_invoices",
        ["tenant_id", "invoice_number"],
        unique=True,
        postgresql_where=sa.text("invoice_number IS NOT NULL"),
    )
    op.create_index(
        "uq_fee_invoices_tenant_idem",
        "fee_invoices",
        ["tenant_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_fee_invoices_tenant_student",
        "fee_invoices",
        ["tenant_id", "student_id", "status"],
    )
    op.create_index(
        "ix_fee_invoices_tenant_status_due",
        "fee_invoices",
        ["tenant_id", "status", "due_date"],
    )

    # 9. fee_invoice_items
    op.create_table(
        "fee_invoice_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_fee_assignment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("fee_category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_code_snapshot", sa.String(length=32), nullable=False),
        sa.Column("category_name_snapshot", sa.String(length=120), nullable=False),
        sa.Column("description_snapshot", sa.String(length=240), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("quantity", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("unit_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("line_total", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_invoice_items"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_inv_items_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_inv_items_tenant_inv_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "student_fee_assignment_id"],
            [
                "student_fee_assignments.tenant_id",
                "student_fee_assignments.student_id",
                "student_fee_assignments.currency",
                "student_fee_assignments.id",
            ],
            name="fk_fee_inv_items_tenant_assign_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "fee_category_id"],
            ["fee_categories.tenant_id", "fee_categories.id"],
            name="fk_fee_inv_items_tenant_cat",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_inv_items_currency_iso3",
        ),
        sa.CheckConstraint("quantity >= 1", name="ck_fee_inv_items_qty_pos"),
        sa.CheckConstraint("unit_amount >= 0", name="ck_fee_inv_items_unit_nonneg"),
        sa.CheckConstraint(
            "line_total >= 0 AND line_total = unit_amount * quantity",
            name="ck_fee_inv_items_total_math",
        ),
    )
    op.create_index(
        "uq_fee_inv_items_assign_once",
        "fee_invoice_items",
        ["tenant_id", "student_fee_assignment_id"],
        unique=True,
        postgresql_where=sa.text("student_fee_assignment_id IS NOT NULL"),
    )
    op.create_index(
        "ix_fee_inv_items_tenant_invoice",
        "fee_invoice_items",
        ["tenant_id", "invoice_id"],
    )

    # 10. fee_invoice_adjustments
    op.create_table(
        "fee_invoice_adjustments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("adjustment_type", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_invoice_adjustments"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_inv_adj_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "currency", "invoice_id"],
            ["fee_invoices.tenant_id", "fee_invoices.currency", "fee_invoices.id"],
            name="fk_fee_inv_adj_tenant_inv",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fee_inv_adj_created_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "adjustment_type IN ('waiver', 'discount', 'late_fee', 'correction')",
            name="ck_fee_inv_adj_type",
        ),
        sa.CheckConstraint("amount <> 0", name="ck_fee_inv_adj_nonzero"),
        sa.CheckConstraint("char_length(btrim(reason)) >= 5", name="ck_fee_inv_adj_reason"),
    )
    op.create_index(
        "ix_fee_inv_adj_tenant_invoice",
        "fee_invoice_adjustments",
        ["tenant_id", "invoice_id", "created_at"],
    )

    # 11. fee_payments
    op.create_table(
        "fee_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("target_invoice_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "allocated_amount",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column(
            "refunded_amount",
            sa.Numeric(precision=14, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False),
        sa.Column("external_reference", sa.String(length=128), nullable=True),
        sa.Column("payer_name", sa.String(length=160), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="pending_verification",
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("recorded_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verification_note", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("reversed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_payments"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_fee_payments_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "student_id",
            "currency",
            "id",
            name="uq_fee_payments_tenant_stu_curr_id",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_payments_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fee_payments_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "target_invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_payments_tenant_target_inv",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by_user_id"],
            ["users.id"],
            name="fk_fee_payments_recorded_by",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"],
            ["users.id"],
            name="fk_fee_payments_verified_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_user_id"],
            ["users.id"],
            name="fk_fee_payments_reversed_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_payments_currency_iso3",
        ),
        sa.CheckConstraint("amount > 0", name="ck_fee_payments_amount_pos"),
        sa.CheckConstraint(
            "allocated_amount >= 0 AND refunded_amount >= 0 "
            "AND allocated_amount + refunded_amount <= amount",
            name="ck_fee_payments_allocation_refund_bounds",
        ),
        sa.CheckConstraint(
            "payment_method IN "
            "('cash', 'bank_transfer', 'card_external', 'upi_external', 'cheque', 'other_manual')",
            name="ck_fee_payments_method",
        ),
        sa.CheckConstraint(
            "status IN ('pending_verification', 'verified', 'rejected', 'reversed')",
            name="ck_fee_payments_status",
        ),
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_fee_payments_tenant_method_ref
        ON fee_payments (tenant_id, payment_method, upper(btrim(external_reference)))
        WHERE external_reference IS NOT NULL AND status <> 'rejected';
        """
    )
    op.create_index(
        "uq_fee_payments_tenant_idem",
        "fee_payments",
        ["tenant_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_fee_payments_tenant_student",
        "fee_payments",
        ["tenant_id", "student_id", "status"],
    )
    op.create_index(
        "ix_fee_payments_tenant_status",
        "fee_payments",
        ["tenant_id", "status", "payment_date"],
    )

    # 12. fee_payment_allocations
    op.create_table(
        "fee_payment_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invoice_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reversed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_fee_payment_allocations"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_alloc_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "payment_id"],
            [
                "fee_payments.tenant_id",
                "fee_payments.student_id",
                "fee_payments.currency",
                "fee_payments.id",
            ],
            name="fk_fee_alloc_tenant_payment",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "invoice_id"],
            [
                "fee_invoices.tenant_id",
                "fee_invoices.student_id",
                "fee_invoices.currency",
                "fee_invoices.id",
            ],
            name="fk_fee_alloc_tenant_invoice",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_fee_alloc_created_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_user_id"],
            ["users.id"],
            name="fk_fee_alloc_reversed_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint("amount > 0", name="ck_fee_alloc_amount_pos"),
        sa.CheckConstraint("status IN ('active', 'reversed')", name="ck_fee_alloc_status"),
    )
    op.create_index(
        "ix_fee_alloc_tenant_payment",
        "fee_payment_allocations",
        ["tenant_id", "payment_id", "status"],
    )
    op.create_index(
        "ix_fee_alloc_tenant_invoice",
        "fee_payment_allocations",
        ["tenant_id", "invoice_id", "status"],
    )

    # 13. fee_receipts
    op.create_table(
        "fee_receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("receipt_number", sa.String(length=32), nullable=False),
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("payment_method", sa.String(length=32), nullable=False),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("external_reference", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="issued"),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reversal_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_fee_receipts"),
        sa.UniqueConstraint("tenant_id", "receipt_number", name="uq_fee_receipts_tenant_number"),
        sa.UniqueConstraint("tenant_id", "payment_id", name="uq_fee_receipts_tenant_payment"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fee_receipts_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id", "currency", "payment_id"],
            [
                "fee_payments.tenant_id",
                "fee_payments.student_id",
                "fee_payments.currency",
                "fee_payments.id",
            ],
            name="fk_fee_receipts_tenant_payment_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["issued_by_user_id"],
            ["users.id"],
            name="fk_fee_receipts_issued_by",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reversed_by_user_id"],
            ["users.id"],
            name="fk_fee_receipts_reversed_by",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "char_length(currency) = 3 AND currency ~ '^[A-Z]{3}$'",
            name="ck_fee_receipts_currency_iso3",
        ),
        sa.CheckConstraint("amount > 0", name="ck_fee_receipts_amount_pos"),
        sa.CheckConstraint("status IN ('issued', 'reversed')", name="ck_fee_receipts_status"),
    )
    op.create_index(
        "ix_fee_receipts_tenant_student",
        "fee_receipts",
        ["tenant_id", "student_id", "issued_at"],
    )

    # 14. finance_audit_events (with xid8 transaction identity)
    op.create_table(
        "finance_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("previous_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("new_value_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_finance_audit_events"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_fin_audit_tenant", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_fin_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_fin_audit_actor",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "entity_type IN ("
            "'policy', 'category', 'fee_structure', 'assignment', "
            "'invoice', 'payment', 'allocation', 'receipt'"
            ")",
            name="ck_fin_audit_entity_type",
        ),
    )
    op.execute(
        "ALTER TABLE finance_audit_events "
        "ADD COLUMN created_txid xid8 NULL DEFAULT pg_current_xact_id();"
    )
    op.create_index(
        "ix_fin_audit_tenant_entity",
        "finance_audit_events",
        ["tenant_id", "entity_type", "entity_id", "created_at"],
    )
    op.create_index(
        "ix_fin_audit_tenant_student",
        "finance_audit_events",
        ["tenant_id", "student_id", "created_at"],
    )

    # 15. Database-level financial & audit triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_protect_issued_fee_invoice()
        RETURNS TRIGGER AS $$
        DECLARE
          adj_sum NUMERIC(14, 2);
          alloc_sum NUMERIC(14, 2);
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FINANCE_HISTORY_DELETE_FORBIDDEN: fee invoices cannot be deleted';
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id
             OR OLD.currency IS DISTINCT FROM NEW.currency THEN
            RAISE EXCEPTION
              'FINANCE_INVOICE_KEY_IMMUTABLE: invoice tenant, student, and currency are immutable';
          END IF;

          IF OLD.status = 'cancelled' THEN
            RAISE EXCEPTION
              'FINANCE_INVOICE_CANCELLED_IMMUTABLE: cancelled invoices cannot be modified';
          END IF;

          IF NEW.paid_amount IS DISTINCT FROM OLD.paid_amount THEN
            SELECT COALESCE(SUM(a.amount), 0.00)
              INTO alloc_sum
            FROM fee_payment_allocations a
            WHERE a.tenant_id = NEW.tenant_id
              AND a.invoice_id = NEW.id
              AND a.status = 'active';
            IF NEW.paid_amount <> alloc_sum THEN
              RAISE EXCEPTION
                'FINANCE_INVOICE_PAID_MISMATCH: paid_amount must equal active verified allocations';
            END IF;
          END IF;

          IF OLD.status <> 'draft' THEN
            IF NEW.invoice_number IS DISTINCT FROM OLD.invoice_number
               OR NEW.subtotal_amount IS DISTINCT FROM OLD.subtotal_amount
               OR NEW.issue_date IS DISTINCT FROM OLD.issue_date
               OR NEW.academic_year_id IS DISTINCT FROM OLD.academic_year_id
               OR NEW.academic_term_id IS DISTINCT FROM OLD.academic_term_id
               OR NEW.program_id IS DISTINCT FROM OLD.program_id
               OR NEW.issued_at IS DISTINCT FROM OLD.issued_at
               OR NEW.issued_by_user_id IS DISTINCT FROM OLD.issued_by_user_id THEN
              RAISE EXCEPTION
                'FINANCE_INVOICE_ISSUED_IMMUTABLE: issued invoice snapshots cannot be rewritten';
            END IF;

            IF NEW.adjustment_amount IS DISTINCT FROM OLD.adjustment_amount THEN
              SELECT COALESCE(SUM(adj.amount), 0.00)
                INTO adj_sum
              FROM fee_invoice_adjustments adj
              WHERE adj.tenant_id = NEW.tenant_id
                AND adj.invoice_id = NEW.id;
              IF NEW.adjustment_amount <> adj_sum THEN
                RAISE EXCEPTION
                  'FINANCE_INVOICE_ADJUSTMENT_MISMATCH: missing adjustment record';
              END IF;
            END IF;

            IF NEW.status = 'cancelled' AND (OLD.paid_amount > 0 OR NEW.paid_amount > 0) THEN
              RAISE EXCEPTION
                'FINANCE_INVOICE_HAS_PAYMENTS: reverse active payments before cancelling invoice';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_protect_issued_fee_invoice
          BEFORE UPDATE OR DELETE ON fee_invoices
          FOR EACH ROW
          EXECUTE FUNCTION campusos_protect_issued_fee_invoice();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_protect_issued_fee_invoice_items()
        RETURNS TRIGGER AS $$
        DECLARE
          parent_status TEXT;
          target_tenant UUID;
          target_invoice UUID;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            target_tenant := OLD.tenant_id;
            target_invoice := OLD.invoice_id;
          ELSE
            target_tenant := NEW.tenant_id;
            target_invoice := NEW.invoice_id;
          END IF;

          SELECT inv.status INTO parent_status
          FROM fee_invoices inv
          WHERE inv.tenant_id = target_tenant AND inv.id = target_invoice
          FOR UPDATE;

          IF parent_status IS NULL OR parent_status <> 'draft' THEN
            RAISE EXCEPTION
              'FINANCE_INVOICE_ISSUED_IMMUTABLE: invoice items only editable in draft';
          END IF;

          IF TG_OP = 'DELETE' THEN
            RETURN OLD;
          END IF;
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_protect_issued_fee_invoice_items
          BEFORE INSERT OR UPDATE OR DELETE ON fee_invoice_items
          FOR EACH ROW
          EXECUTE FUNCTION campusos_protect_issued_fee_invoice_items();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_fee_adjustment_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'FINANCE_ADJUSTMENT_APPEND_ONLY: adjustments cannot be updated or deleted';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_fee_adjustment_mutation
          BEFORE UPDATE OR DELETE ON fee_invoice_adjustments
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_fee_adjustment_mutation();
        """
    )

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
    op.execute(
        """
        CREATE TRIGGER trg_enforce_fee_payment_rules
          BEFORE INSERT OR UPDATE OR DELETE ON fee_payments
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_fee_payment_rules();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_fee_allocation_invariants()
        RETURNS TRIGGER AS $$
        DECLARE
          p_status TEXT;
          p_amount NUMERIC(14, 2);
          p_refunded NUMERIC(14, 2);
          inv_status TEXT;
          inv_total NUMERIC(14, 2);
          pay_alloc_sum NUMERIC(14, 2);
          inv_alloc_sum NUMERIC(14, 2);
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FINANCE_HISTORY_DELETE_FORBIDDEN: payment allocations cannot be deleted';
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.payment_id IS DISTINCT FROM NEW.payment_id
               OR OLD.invoice_id IS DISTINCT FROM NEW.invoice_id
               OR OLD.student_id IS DISTINCT FROM NEW.student_id
               OR OLD.currency IS DISTINCT FROM NEW.currency
               OR OLD.amount IS DISTINCT FROM NEW.amount THEN
              RAISE EXCEPTION
                'FINANCE_ALLOCATION_KEY_IMMUTABLE: allocation keys and amount cannot change';
            END IF;
            IF OLD.status = 'reversed' THEN
              RAISE EXCEPTION
                'FINANCE_ALLOCATION_REVERSED_FINAL: reversed allocations cannot be changed';
            END IF;
            IF OLD.status = 'active' AND NEW.status = 'reversed' THEN
              IF NEW.reversed_by_user_id IS NULL
                 OR NEW.reversed_at IS NULL
                 OR NEW.reversal_reason IS NULL
                 OR char_length(btrim(NEW.reversal_reason)) < 5 THEN
                RAISE EXCEPTION
                  'FINANCE_REVERSAL_REASON_REQUIRED: allocation reversal requires actor and reason';
              END IF;
              RETURN NEW;
            END IF;
            RETURN NEW;
          END IF;

          IF NEW.status <> 'active' THEN
            RAISE EXCEPTION
              'FINANCE_ALLOCATION_INVALID_STATE: new allocations must start active';
          END IF;

          SELECT p.status, p.amount, p.refunded_amount
            INTO p_status, p_amount, p_refunded
          FROM fee_payments p
          WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.payment_id
          FOR UPDATE;

          IF p_status IS NULL OR p_status <> 'verified' THEN
            RAISE EXCEPTION
              'FINANCE_ALLOCATION_PAYMENT_NOT_VERIFIED: requires verified active payment';
          END IF;

          SELECT inv.status, inv.total_amount
            INTO inv_status, inv_total
          FROM fee_invoices inv
          WHERE inv.tenant_id = NEW.tenant_id AND inv.id = NEW.invoice_id
          FOR UPDATE;

          IF inv_status IS NULL OR inv_status NOT IN ('issued', 'partially_paid', 'overdue') THEN
            RAISE EXCEPTION
              'FINANCE_ALLOCATION_INVOICE_NOT_PAYABLE: invoice is not in payable status';
          END IF;

          SELECT COALESCE(SUM(a.amount), 0.00)
            INTO pay_alloc_sum
          FROM fee_payment_allocations a
          WHERE a.tenant_id = NEW.tenant_id
            AND a.payment_id = NEW.payment_id
            AND a.status = 'active';
          IF pay_alloc_sum + NEW.amount > p_amount - p_refunded THEN
            RAISE EXCEPTION
              'FINANCE_ALLOCATION_EXCEEDS_PAYMENT: allocation exceeds verified payment';
          END IF;

          SELECT COALESCE(SUM(a.amount), 0.00)
            INTO inv_alloc_sum
          FROM fee_payment_allocations a
          WHERE a.tenant_id = NEW.tenant_id
            AND a.invoice_id = NEW.invoice_id
            AND a.status = 'active';
          IF inv_alloc_sum + NEW.amount > inv_total THEN
            RAISE EXCEPTION
              'FINANCE_ALLOCATION_EXCEEDS_INVOICE: allocation exceeds invoice balance';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_fee_allocation_invariants
          BEFORE INSERT OR UPDATE OR DELETE ON fee_payment_allocations
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_fee_allocation_invariants();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_fee_receipt_integrity()
        RETURNS TRIGGER AS $$
        DECLARE
          p_status TEXT;
          p_amount NUMERIC(14, 2);
          p_currency TEXT;
          p_method TEXT;
          p_date DATE;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'FINANCE_HISTORY_DELETE_FORBIDDEN: receipts cannot be deleted';
          END IF;

          IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'issued' THEN
              RAISE EXCEPTION
                'FINANCE_RECEIPT_REQUIRES_VERIFIED_PAYMENT: new receipt must start issued';
            END IF;
            SELECT p.status, p.amount, p.currency, p.payment_method, p.payment_date
              INTO p_status, p_amount, p_currency, p_method, p_date
            FROM fee_payments p
            WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.payment_id
            FOR SHARE;
            IF p_status IS NULL
               OR p_status <> 'verified'
               OR p_amount <> NEW.amount
               OR p_currency <> NEW.currency
               OR p_method <> NEW.payment_method
               OR p_date <> NEW.payment_date THEN
              RAISE EXCEPTION
                'FINANCE_RECEIPT_REQUIRES_VERIFIED_PAYMENT: requires verified payment';
            END IF;
            RETURN NEW;
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.receipt_number IS DISTINCT FROM NEW.receipt_number
             OR OLD.payment_id IS DISTINCT FROM NEW.payment_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id
             OR OLD.currency IS DISTINCT FROM NEW.currency
             OR OLD.amount IS DISTINCT FROM NEW.amount
             OR OLD.payment_method IS DISTINCT FROM NEW.payment_method
             OR OLD.payment_date IS DISTINCT FROM NEW.payment_date
             OR OLD.issued_at IS DISTINCT FROM NEW.issued_at THEN
            RAISE EXCEPTION
              'FINANCE_RECEIPT_IMMUTABLE: issued receipt details cannot be altered';
          END IF;

          IF OLD.status = 'reversed' THEN
            RAISE EXCEPTION
              'FINANCE_RECEIPT_IMMUTABLE: reversed receipts cannot be modified';
          END IF;

          IF OLD.status = 'issued' AND NEW.status = 'reversed' THEN
            IF NEW.reversed_by_user_id IS NULL
               OR NEW.reversed_at IS NULL
               OR NEW.reversal_reason IS NULL
               OR char_length(btrim(NEW.reversal_reason)) < 5 THEN
              RAISE EXCEPTION
                'FINANCE_REVERSAL_REASON_REQUIRED: receipt reversal requires actor and reason';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_fee_receipt_integrity
          BEFORE INSERT OR UPDATE OR DELETE ON fee_receipts
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_fee_receipt_integrity();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_set_finance_audit_created_txid()
        RETURNS TRIGGER AS $$
        BEGIN
          NEW.created_txid := pg_current_xact_id();
          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_set_finance_audit_created_txid
          BEFORE INSERT ON finance_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_set_finance_audit_created_txid();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_finance_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'FINANCE_AUDIT_APPEND_ONLY: finance audit events are strictly append-only';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_finance_audit_mutation
          BEFORE UPDATE OR DELETE ON finance_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_finance_audit_mutation();
        """
    )

    # 16. Row-Level Security & FORCE ROW LEVEL SECURITY across all Finance tables
    finance_tables = (
        "finance_policies",
        "finance_counters",
        "fee_categories",
        "fee_structures",
        "student_fee_assignments",
        "fee_invoices",
        "fee_invoice_items",
        "fee_invoice_adjustments",
        "fee_payments",
        "fee_payment_allocations",
        "fee_receipts",
        "finance_audit_events",
    )
    for tbl in finance_tables:
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_allow_app_{tbl} ON {tbl}
              AS PERMISSIVE
              FOR ALL
              TO campusos_app
              USING (true)
              WITH CHECK (true);
            """
        )
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{tbl} ON {tbl}
              AS RESTRICTIVE
              FOR ALL
              USING (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              )
              WITH CHECK (
                tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid
              );
            """
        )

    # 17. Least-privilege grants for campusos_app (no DELETE on any finance history table)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              finance_policies,
              finance_counters,
              fee_categories,
              fee_structures,
              student_fee_assignments,
              fee_invoices,
              fee_invoice_items,
              fee_invoice_adjustments,
              fee_payments,
              fee_payment_allocations,
              fee_receipts,
              finance_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              finance_policies,
              finance_counters,
              fee_categories,
              fee_structures,
              student_fee_assignments,
              fee_invoices,
              fee_payments,
              fee_payment_allocations,
              fee_receipts
            TO campusos_app;

            -- Draft-only item cleanup requires DELETE solely on draft invoice items (blocked
            -- on issued/cancelled invoices by trg_protect_issued_fee_invoice_items).
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE
              fee_invoice_items
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              fee_invoice_adjustments,
              finance_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_prevent_finance_audit_mutation ON finance_audit_events;")
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_finance_audit_mutation();")
    op.execute("DROP TRIGGER IF EXISTS trg_set_finance_audit_created_txid ON finance_audit_events;")
    op.execute("DROP FUNCTION IF EXISTS campusos_set_finance_audit_created_txid();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_fee_receipt_integrity ON fee_receipts;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_fee_receipt_integrity();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_fee_allocation_invariants ON fee_payment_allocations;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_fee_allocation_invariants();")

    op.execute("DROP TRIGGER IF EXISTS trg_enforce_fee_payment_rules ON fee_payments;")
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_fee_payment_rules();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_fee_adjustment_mutation ON fee_invoice_adjustments;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_fee_adjustment_mutation();")

    op.execute("DROP TRIGGER IF EXISTS trg_protect_issued_fee_invoice_items ON fee_invoice_items;")
    op.execute("DROP FUNCTION IF EXISTS campusos_protect_issued_fee_invoice_items();")

    op.execute("DROP TRIGGER IF EXISTS trg_protect_issued_fee_invoice ON fee_invoices;")
    op.execute("DROP FUNCTION IF EXISTS campusos_protect_issued_fee_invoice();")

    finance_tables_rev = (
        "finance_audit_events",
        "fee_receipts",
        "fee_payment_allocations",
        "fee_payments",
        "fee_invoice_adjustments",
        "fee_invoice_items",
        "fee_invoices",
        "student_fee_assignments",
        "fee_structures",
        "fee_categories",
        "finance_counters",
        "finance_policies",
    )
    for tbl in finance_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.drop_table(tbl)

    op.drop_constraint(
        "uq_student_assoc_tenant_student_id",
        "student_academic_associations",
        type_="unique",
    )

    conn = op.get_bind()
    fin_staff_id = ROLE_BY_KEY[RoleKey.FINANCE_STAFF].id
    for perm_code in FINANCE_STAFF_CROSS_MODULE_VIEWS:
        perm_def = PERM_BY_CODE[perm_code]
        conn.execute(
            sa.text(
                "DELETE FROM role_permissions WHERE role_id = :role_id AND permission_id = :perm_id"
            ),
            {"role_id": fin_staff_id, "perm_id": perm_def.id},
        )

    fin_perm_ids = [p.id for p in FINANCE_PERMISSION_CATALOG]
    conn.execute(
        sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": fin_perm_ids},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE id = ANY(:ids)"),
        {"ids": fin_perm_ids},
    )
