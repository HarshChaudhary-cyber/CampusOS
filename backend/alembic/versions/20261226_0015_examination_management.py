"""Add examination management cycles, exams, components, sessions, candidates, seating,
marks, results, audit trail, triggers, RLS, grants, and RBAC.

Revision ID: 20261226_0015
Revises: 20261226_0014
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.security import RoleKey
from app.modules.access.catalog import (
    EXAM_CONTROLLER_CROSS_MODULE_VIEWS,
    EXAMS_PERMISSION_CATALOG,
    EXAMS_ROLE_PERMISSION_MATRIX,
    PERM_BY_CODE,
    ROLE_BY_KEY,
)

revision: str = "20261226_0015"
down_revision: str | Sequence[str] | None = "20261226_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Seed Examination RBAC permissions and role mappings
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
            for p in EXAMS_PERMISSION_CATALOG
        ],
    )

    seen_pairs: set[tuple[str, str]] = set()
    rp_rows: list[dict[str, object]] = []
    for role_key, perm_codes in EXAMS_ROLE_PERMISSION_MATRIX.items():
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

    # 2. Composite unique anchor on course_offerings for examination tenant-context FK
    op.create_unique_constraint(
        "uq_course_offerings_tenant_ctx",
        "course_offerings",
        ["tenant_id", "department_id", "academic_term_id", "course_id", "id"],
    )

    # 3. examination_cycles
    op.create_table(
        "examination_cycles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_year_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("exam_type", sa.String(length=32), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("eligibility_open_date", sa.Date(), nullable=True),
        sa.Column("eligibility_close_date", sa.Date(), nullable=True),
        sa.Column("grading_scale_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("allow_self_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("start_date <= end_date", name="ck_exam_cycles_date_order"),
        sa.CheckConstraint(
            "(eligibility_open_date IS NULL AND eligibility_close_date IS NULL) OR "
            "(eligibility_open_date IS NOT NULL AND eligibility_close_date IS NOT NULL "
            "AND eligibility_open_date <= eligibility_close_date)",
            name="ck_exam_cycles_elig_window",
        ),
        sa.CheckConstraint(
            "exam_type IN ('midterm', 'end_term', 'supplementary', 'internal', "
            "'practical', 'arrear', 'special')",
            name="ck_exam_cycles_type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'scheduled', 'open', 'in_progress', 'completed', "
            "'results_processing', 'results_published', 'archived')",
            name="ck_exam_cycles_status_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_year_id"],
            ["academic_years.tenant_id", "academic_years.id"],
            name="fk_exam_cycles_tenant_year",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id"],
            ["academic_terms.tenant_id", "academic_terms.id"],
            name="fk_exam_cycles_tenant_term",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["published_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_cycles_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "academic_term_id",
            "id",
            name="uq_exam_cycles_tenant_term_id",
        ),
        sa.UniqueConstraint("tenant_id", "code", name="uq_exam_cycles_tenant_code"),
    )
    op.create_index(
        "ix_exam_cycles_tenant_term_status",
        "examination_cycles",
        ["tenant_id", "academic_term_id", "status"],
    )

    # 4. examinations
    op.create_table(
        "examinations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cycle_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("academic_term_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_offering_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=48), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="written"),
        sa.Column("max_marks", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("passing_marks", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False, server_default="180"),
        sa.Column("primary_examiner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("instructions", sa.Text(), nullable=True),
        sa.Column("assessment_config_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
        sa.CheckConstraint(
            "max_marks > 0 AND max_marks <= 10000", name="ck_examinations_max_marks"
        ),
        sa.CheckConstraint(
            "passing_marks >= 0 AND passing_marks <= max_marks",
            name="ck_examinations_passing_marks",
        ),
        sa.CheckConstraint(
            "duration_minutes >= 10 AND duration_minutes <= 720",
            name="ck_examinations_duration",
        ),
        sa.CheckConstraint(
            "category IN ('written', 'practical', 'viva', 'project', 'internal', 'combined')",
            name="ck_examinations_category_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'scheduled', 'active', 'marks_entry', 'verified', "
            "'approved', 'published', 'archived')",
            name="ck_examinations_status_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "academic_term_id", "cycle_id"],
            [
                "examination_cycles.tenant_id",
                "examination_cycles.academic_term_id",
                "examination_cycles.id",
            ],
            name="fk_examinations_tenant_term_cycle",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "tenant_id",
                "department_id",
                "academic_term_id",
                "course_id",
                "course_offering_id",
            ],
            [
                "course_offerings.tenant_id",
                "course_offerings.department_id",
                "course_offerings.academic_term_id",
                "course_offerings.course_id",
                "course_offerings.id",
            ],
            name="fk_examinations_tenant_offering_ctx",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_offering_id", "course_section_id"],
            [
                "course_sections.tenant_id",
                "course_sections.offering_id",
                "course_sections.id",
            ],
            name="fk_examinations_tenant_offering_section",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["primary_examiner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_examinations_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "cycle_id", "code", name="uq_examinations_tenant_cycle_code"
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "course_section_id",
            "id",
            name="uq_examinations_tenant_section_id",
        ),
        sa.UniqueConstraint("tenant_id", "cycle_id", "id", name="uq_examinations_tenant_cycle_id"),
    )
    op.create_index(
        "ix_examinations_tenant_cycle_status",
        "examinations",
        ["tenant_id", "cycle_id", "status"],
    )
    op.create_index("ix_examinations_tenant_dept", "examinations", ["tenant_id", "department_id"])
    op.create_index(
        "ix_examinations_tenant_section", "examinations", ["tenant_id", "course_section_id"]
    )

    # 5. examination_assessment_components
    op.create_table(
        "examination_assessment_components",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("component_type", sa.String(length=32), nullable=False, server_default="theory"),
        sa.Column("max_marks", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("passing_marks", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("display_order", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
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
        sa.CheckConstraint("max_marks > 0 AND max_marks <= 10000", name="ck_exam_comp_max_marks"),
        sa.CheckConstraint(
            "passing_marks >= 0 AND passing_marks <= max_marks",
            name="ck_exam_comp_passing_marks",
        ),
        sa.CheckConstraint(
            "component_type IN ('theory', 'practical', 'internal', 'viva', 'project')",
            name="ck_exam_comp_type_valid",
        ),
        sa.CheckConstraint("display_order >= 1 AND display_order <= 50", name="ck_exam_comp_order"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_comp_tenant_exam",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_comp_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_comp_tenant_exam_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "code",
            name="uq_exam_comp_tenant_exam_code",
        ),
    )
    op.create_index(
        "ix_exam_comp_tenant_exam",
        "examination_assessment_components",
        ["tenant_id", "examination_id", "display_order"],
    )

    # 6. examination_sessions
    op.create_table(
        "examination_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("invigilator_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("session_date", sa.Date(), nullable=False),
        sa.Column("start_time", sa.Time(timezone=False), nullable=False),
        sa.Column("end_time", sa.Time(timezone=False), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("allocated_capacity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="scheduled"),
        sa.Column("notes", sa.Text(), nullable=True),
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
        sa.CheckConstraint("start_time < end_time", name="ck_exam_sess_time_order"),
        sa.CheckConstraint(
            "allocated_capacity > 0 AND allocated_capacity <= 5000",
            name="ck_exam_sess_capacity",
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'in_progress', 'completed', 'cancelled')",
            name="ck_exam_sess_status_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_sess_tenant_exam",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "room_id"],
            ["academic_rooms.tenant_id", "academic_rooms.id"],
            name="fk_exam_sess_tenant_room",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["invigilator_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_sess_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_sess_tenant_exam_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "room_id",
            "id",
            name="uq_exam_sess_tenant_room_id",
        ),
    )
    op.create_index(
        "ix_exam_sess_tenant_date_room",
        "examination_sessions",
        ["tenant_id", "session_date", "room_id"],
    )
    op.create_index(
        "ix_exam_sess_tenant_exam",
        "examination_sessions",
        ["tenant_id", "examination_id"],
    )
    op.create_index(
        "ix_exam_sess_tenant_invig",
        "examination_sessions",
        ["tenant_id", "invigilator_user_id", "session_date"],
    )

    # 7. examination_candidates
    op.create_table(
        "examination_candidates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_section_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("course_registration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("hall_ticket_number", sa.String(length=64), nullable=True),
        sa.Column(
            "eligibility_status", sa.String(length=32), nullable=False, server_default="pending"
        ),
        sa.Column("eligibility_reason", sa.Text(), nullable=True),
        sa.Column("eligibility_decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("eligibility_decided_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attendance_rate_snapshot", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("attendance_marked_sessions_snapshot", sa.Integer(), nullable=True),
        sa.Column("attendance_attended_sessions_snapshot", sa.Integer(), nullable=True),
        sa.Column(
            "enrollment_status", sa.String(length=32), nullable=False, server_default="enrolled"
        ),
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
        sa.CheckConstraint(
            "eligibility_status IN ('pending', 'eligible', 'ineligible', 'exempted', 'withdrawn')",
            name="ck_exam_cand_elig_valid",
        ),
        sa.CheckConstraint(
            "enrollment_status IN ('enrolled', 'withdrawn', 'barred')",
            name="ck_exam_cand_enroll_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_section_id", "examination_id"],
            [
                "examinations.tenant_id",
                "examinations.course_section_id",
                "examinations.id",
            ],
            name="fk_exam_cand_tenant_exam_section",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_exam_cand_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "course_section_id", "student_id", "course_registration_id"],
            [
                "course_registrations.tenant_id",
                "course_registrations.section_id",
                "course_registrations.student_id",
                "course_registrations.id",
            ],
            name="fk_exam_cand_tenant_reg_sec_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "examination_session_id"],
            [
                "examination_sessions.tenant_id",
                "examination_sessions.examination_id",
                "examination_sessions.id",
            ],
            name="fk_exam_cand_tenant_exam_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["eligibility_decided_by_user_id"], ["users.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_cand_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "id",
            name="uq_exam_cand_tenant_exam_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "student_id",
            name="uq_exam_cand_tenant_exam_student",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "student_id",
            "id",
            name="uq_exam_cand_tenant_exam_stu_id",
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "examination_session_id",
            "id",
            name="uq_exam_cand_tenant_exam_sess_id",
        ),
    )
    op.create_index(
        "uq_exam_cand_tenant_exam_hall_ticket",
        "examination_candidates",
        ["tenant_id", "examination_id", "hall_ticket_number"],
        unique=True,
        postgresql_where=sa.text("hall_ticket_number IS NOT NULL"),
    )
    op.create_index(
        "ix_exam_cand_tenant_exam_elig",
        "examination_candidates",
        ["tenant_id", "examination_id", "eligibility_status"],
    )
    op.create_index(
        "ix_exam_cand_tenant_student",
        "examination_candidates",
        ["tenant_id", "student_id"],
    )

    # 8. examination_seating
    op.create_table(
        "examination_seating",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seat_code", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="assigned"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("assigned_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("char_length(btrim(seat_code)) >= 1", name="ck_exam_seat_code_nonempty"),
        sa.CheckConstraint("status IN ('assigned', 'cancelled')", name="ck_exam_seat_status_valid"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "examination_session_id"],
            [
                "examination_sessions.tenant_id",
                "examination_sessions.examination_id",
                "examination_sessions.id",
            ],
            name="fk_exam_seat_tenant_exam_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "room_id", "examination_session_id"],
            [
                "examination_sessions.tenant_id",
                "examination_sessions.room_id",
                "examination_sessions.id",
            ],
            name="fk_exam_seat_tenant_room_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "examination_session_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.examination_session_id",
                "examination_candidates.id",
            ],
            name="fk_exam_seat_tenant_cand_sess",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["assigned_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_seat_tenant_id_id"),
    )
    op.create_index(
        "uq_exam_seating_active_seat",
        "examination_seating",
        ["tenant_id", "examination_session_id", "seat_code"],
        unique=True,
        postgresql_where=sa.text("status = 'assigned'"),
    )
    op.create_index(
        "uq_exam_seating_active_cand",
        "examination_seating",
        ["tenant_id", "examination_session_id", "candidate_id"],
        unique=True,
        postgresql_where=sa.text("status = 'assigned'"),
    )
    op.create_index(
        "ix_exam_seat_tenant_sess",
        "examination_seating",
        ["tenant_id", "examination_session_id", "status"],
    )

    # 9. examination_marks
    op.create_table(
        "examination_marks",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("component_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "attendance_status", sa.String(length=32), nullable=False, server_default="present"
        ),
        sa.Column("marks_obtained", sa.Numeric(precision=7, scale=2), nullable=True),
        sa.Column("max_marks_snapshot", sa.Numeric(precision=7, scale=2), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("moderation_delta", sa.Numeric(precision=7, scale=2), nullable=True),
        sa.Column("moderation_reason", sa.Text(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("entered_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "attendance_status IN ('present', 'absent', 'exempted')",
            name="ck_exam_marks_att_valid",
        ),
        sa.CheckConstraint(
            "(attendance_status = 'present' AND marks_obtained IS NOT NULL "
            "AND marks_obtained >= 0 AND marks_obtained <= max_marks_snapshot) OR "
            "(attendance_status IN ('absent', 'exempted') AND marks_obtained IS NULL)",
            name="ck_exam_marks_value_bounds",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'verified', 'moderated')",
            name="ck_exam_marks_status_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "component_id"],
            [
                "examination_assessment_components.tenant_id",
                "examination_assessment_components.examination_id",
                "examination_assessment_components.id",
            ],
            name="fk_exam_marks_tenant_comp",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "student_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.student_id",
                "examination_candidates.id",
            ],
            name="fk_exam_marks_tenant_cand_stu",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["entered_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["verified_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_marks_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "candidate_id",
            "component_id",
            name="uq_exam_marks_cand_comp",
        ),
    )
    op.create_index(
        "ix_exam_marks_tenant_exam",
        "examination_marks",
        ["tenant_id", "examination_id", "status"],
    )

    # 10. examination_results
    op.create_table(
        "examination_results",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("student_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("total_marks_obtained", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("max_marks", sa.Numeric(precision=8, scale=2), nullable=False),
        sa.Column("percentage", sa.Numeric(precision=6, scale=2), nullable=False),
        sa.Column("grade", sa.String(length=16), nullable=True),
        sa.Column("result_status", sa.String(length=32), nullable=False),
        sa.Column(
            "approval_status", sa.String(length=32), nullable=False, server_default="pending"
        ),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("calculated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_published", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_corrected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_corrected_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_correction_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "total_marks_obtained >= 0 AND total_marks_obtained <= max_marks",
            name="ck_exam_results_marks_bounds",
        ),
        sa.CheckConstraint(
            "percentage >= 0 AND percentage <= 100",
            name="ck_exam_results_pct_bounds",
        ),
        sa.CheckConstraint(
            "result_status IN ('pass', 'fail', 'absent', 'incomplete', 'withheld')",
            name="ck_exam_results_status_valid",
        ),
        sa.CheckConstraint(
            "approval_status IN ('pending', 'approved', 'withheld')",
            name="ck_exam_results_approval_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id", "student_id", "candidate_id"],
            [
                "examination_candidates.tenant_id",
                "examination_candidates.examination_id",
                "examination_candidates.student_id",
                "examination_candidates.id",
            ],
            name="fk_exam_results_tenant_cand_stu",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["calculated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["published_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["last_corrected_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_exam_results_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "examination_id",
            "candidate_id",
            name="uq_exam_results_tenant_exam_cand",
        ),
    )
    op.create_index(
        "ix_exam_results_tenant_exam_pub",
        "examination_results",
        ["tenant_id", "examination_id", "is_published"],
    )
    op.create_index(
        "ix_exam_results_tenant_student_pub",
        "examination_results",
        ["tenant_id", "student_id", "is_published"],
    )

    # 11. examination_audit_events (append-only)
    op.create_table(
        "examination_audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cycle_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("examination_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("examination_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("candidate_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("mark_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("result_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "cycle_id"],
            ["examination_cycles.tenant_id", "examination_cycles.id"],
            name="fk_exam_audit_tenant_cycle",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_id"],
            ["examinations.tenant_id", "examinations.id"],
            name="fk_exam_audit_tenant_exam",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "examination_session_id"],
            ["examination_sessions.tenant_id", "examination_sessions.id"],
            name="fk_exam_audit_tenant_session",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "candidate_id"],
            ["examination_candidates.tenant_id", "examination_candidates.id"],
            name="fk_exam_audit_tenant_candidate",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "mark_id"],
            ["examination_marks.tenant_id", "examination_marks.id"],
            name="fk_exam_audit_tenant_mark",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "result_id"],
            ["examination_results.tenant_id", "examination_results.id"],
            name="fk_exam_audit_tenant_result",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "student_id"],
            ["students.tenant_id", "students.id"],
            name="fk_exam_audit_tenant_student",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_exam_audit_tenant_exam_time",
        "examination_audit_events",
        ["tenant_id", "examination_id", "created_at"],
    )
    op.create_index(
        "ix_exam_audit_tenant_cycle_time",
        "examination_audit_events",
        ["tenant_id", "cycle_id", "created_at"],
    )

    # 12. PostgreSQL integrity, concurrency, and immutability triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_exam_seating_capacity()
        RETURNS TRIGGER AS $$
        DECLARE
          sess_cap INTEGER;
          sess_status TEXT;
          assigned_count INTEGER;
        BEGIN
          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.examination_id IS DISTINCT FROM NEW.examination_id
               OR OLD.examination_session_id IS DISTINCT FROM NEW.examination_session_id
               OR OLD.candidate_id IS DISTINCT FROM NEW.candidate_id THEN
              RAISE EXCEPTION
                'EXAM_SEATING_KEY_IMMUTABLE: seating identity keys cannot be modified';
            END IF;
          END IF;

          SELECT allocated_capacity, status INTO sess_cap, sess_status
          FROM examination_sessions
          WHERE id = NEW.examination_session_id
            AND tenant_id = NEW.tenant_id
          FOR UPDATE;

          IF sess_cap IS NULL THEN
            RAISE EXCEPTION
              'EXAM_SESSION_NOT_FOUND: parent examination session does not exist';
          END IF;

          IF sess_status = 'cancelled' AND NEW.status = 'assigned' THEN
            RAISE EXCEPTION
              'EXAM_SESSION_CANCELLED: cannot assign seats to a cancelled examination session';
          END IF;

          IF NEW.status = 'assigned' THEN
            SELECT COUNT(*) INTO assigned_count
            FROM examination_seating
            WHERE tenant_id = NEW.tenant_id
              AND examination_session_id = NEW.examination_session_id
              AND status = 'assigned'
              AND id <> NEW.id;

            IF assigned_count >= sess_cap THEN
              RAISE EXCEPTION
                'EXAM_SESSION_CAPACITY_EXCEEDED: examination session allocated capacity exceeded';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_exam_seating_capacity
          BEFORE INSERT OR UPDATE ON examination_seating
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_exam_seating_capacity();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_enforce_exam_mark_bounds_and_lock()
        RETURNS TRIGGER AS $$
        DECLARE
          comp_max NUMERIC(7, 2);
          res_published BOOLEAN;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            SELECT is_published INTO res_published
            FROM examination_results
            WHERE tenant_id = OLD.tenant_id
              AND examination_id = OLD.examination_id
              AND candidate_id = OLD.candidate_id
            FOR UPDATE;

            IF COALESCE(res_published, FALSE) THEN
              RAISE EXCEPTION
                'EXAM_MARK_PUBLISHED_LOCKED: published marks cannot be deleted';
            END IF;
            RETURN OLD;
          END IF;

          IF TG_OP = 'UPDATE' THEN
            IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
               OR OLD.examination_id IS DISTINCT FROM NEW.examination_id
               OR OLD.component_id IS DISTINCT FROM NEW.component_id
               OR OLD.candidate_id IS DISTINCT FROM NEW.candidate_id
               OR OLD.student_id IS DISTINCT FROM NEW.student_id THEN
              RAISE EXCEPTION
                'EXAM_MARK_KEY_IMMUTABLE: mark identity keys cannot be modified';
            END IF;
          END IF;

          SELECT max_marks INTO comp_max
          FROM examination_assessment_components
          WHERE id = NEW.component_id
            AND examination_id = NEW.examination_id
            AND tenant_id = NEW.tenant_id
          FOR SHARE;

          IF comp_max IS NULL THEN
            RAISE EXCEPTION
              'EXAM_COMPONENT_NOT_FOUND: assessment component does not exist';
          END IF;

          IF NEW.max_marks_snapshot IS DISTINCT FROM comp_max THEN
            RAISE EXCEPTION
              'EXAM_MARK_MAX_MISMATCH: max_marks_snapshot must match component max_marks';
          END IF;

          IF NEW.attendance_status = 'present' THEN
            IF NEW.marks_obtained IS NULL
               OR NEW.marks_obtained < 0
               OR NEW.marks_obtained > comp_max THEN
              RAISE EXCEPTION
                'EXAM_MARK_OUT_OF_RANGE: marks_obtained must be between 0 and component max_marks';
            END IF;
          ELSIF NEW.marks_obtained IS NOT NULL THEN
            RAISE EXCEPTION
              'EXAM_MARK_OUT_OF_RANGE: absent or exempted candidate must have NULL marks_obtained';
          END IF;

          SELECT is_published INTO res_published
          FROM examination_results
          WHERE tenant_id = NEW.tenant_id
            AND examination_id = NEW.examination_id
            AND candidate_id = NEW.candidate_id
          FOR UPDATE;

          IF COALESCE(res_published, FALSE) THEN
            RAISE EXCEPTION
              'EXAM_MARK_PUBLISHED_LOCKED: marks cannot be altered after result publication';
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_enforce_exam_mark_bounds_and_lock
          BEFORE INSERT OR UPDATE OR DELETE ON examination_marks
          FOR EACH ROW
          EXECUTE FUNCTION campusos_enforce_exam_mark_bounds_and_lock();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_published_exam_result_overwrite()
        RETURNS TRIGGER AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION
              'EXAM_RESULT_DELETE_FORBIDDEN: examination results cannot be deleted';
          END IF;

          IF OLD.tenant_id IS DISTINCT FROM NEW.tenant_id
             OR OLD.examination_id IS DISTINCT FROM NEW.examination_id
             OR OLD.candidate_id IS DISTINCT FROM NEW.candidate_id
             OR OLD.student_id IS DISTINCT FROM NEW.student_id THEN
            RAISE EXCEPTION
              'EXAM_RESULT_KEY_IMMUTABLE: result identity keys cannot be modified';
          END IF;

          IF OLD.is_published THEN
            IF NOT NEW.is_published THEN
              RAISE EXCEPTION
                'EXAM_RESULT_UNPUBLISH_FORBIDDEN: published results cannot be unpublished';
            END IF;
            IF NEW.last_corrected_at IS NULL
               OR NEW.last_corrected_at IS NOT DISTINCT FROM OLD.last_corrected_at
               OR NEW.last_corrected_by_user_id IS NULL
               OR NEW.last_correction_reason IS NULL
               OR char_length(btrim(NEW.last_correction_reason)) < 5 THEN
              RAISE EXCEPTION
                'EXAM_RESULT_PUBLISHED_IMMUTABLE: correction metadata required';
            END IF;
          END IF;

          RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_published_exam_result_overwrite
          BEFORE UPDATE OR DELETE ON examination_results
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_published_exam_result_overwrite();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION campusos_prevent_exam_audit_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
          RAISE EXCEPTION
            'EXAM_AUDIT_APPEND_ONLY: examination audit events are immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_prevent_exam_audit_mutation
          BEFORE UPDATE OR DELETE ON examination_audit_events
          FOR EACH ROW
          EXECUTE FUNCTION campusos_prevent_exam_audit_mutation();
        """
    )

    # 13. Enable & FORCE Row-Level Security on all 9 examination tables
    exam_tables = (
        "examination_cycles",
        "examinations",
        "examination_assessment_components",
        "examination_sessions",
        "examination_candidates",
        "examination_seating",
        "examination_marks",
        "examination_results",
        "examination_audit_events",
    )
    for tbl in exam_tables:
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

    # 14. Least-privilege grants for campusos_app (no DELETE; INSERT+SELECT only on audit)
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'campusos_app') THEN
            REVOKE ALL ON TABLE
              examination_cycles,
              examinations,
              examination_assessment_components,
              examination_sessions,
              examination_candidates,
              examination_seating,
              examination_marks,
              examination_results,
              examination_audit_events
            FROM campusos_app;

            GRANT SELECT, INSERT, UPDATE ON TABLE
              examination_cycles,
              examinations,
              examination_assessment_components,
              examination_sessions,
              examination_candidates,
              examination_seating,
              examination_marks,
              examination_results
            TO campusos_app;

            GRANT SELECT, INSERT ON TABLE
              examination_audit_events
            TO campusos_app;
          END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_exam_audit_mutation ON examination_audit_events;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_exam_audit_mutation();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_prevent_published_exam_result_overwrite "
        "ON examination_results;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_prevent_published_exam_result_overwrite();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_exam_mark_bounds_and_lock ON examination_marks;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_exam_mark_bounds_and_lock();")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_enforce_exam_seating_capacity ON examination_seating;"
    )
    op.execute("DROP FUNCTION IF EXISTS campusos_enforce_exam_seating_capacity();")

    exam_tables_rev = (
        "examination_audit_events",
        "examination_results",
        "examination_marks",
        "examination_seating",
        "examination_candidates",
        "examination_sessions",
        "examination_assessment_components",
        "examinations",
        "examination_cycles",
    )
    for tbl in exam_tables_rev:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{tbl} ON {tbl};")
        op.execute(f"DROP POLICY IF EXISTS tenant_allow_app_{tbl} ON {tbl};")
        op.execute(f"ALTER TABLE {tbl} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {tbl} DISABLE ROW LEVEL SECURITY;")

    op.drop_index("ix_exam_audit_tenant_cycle_time", table_name="examination_audit_events")
    op.drop_index("ix_exam_audit_tenant_exam_time", table_name="examination_audit_events")
    op.drop_table("examination_audit_events")

    op.drop_index("ix_exam_results_tenant_student_pub", table_name="examination_results")
    op.drop_index("ix_exam_results_tenant_exam_pub", table_name="examination_results")
    op.drop_table("examination_results")

    op.drop_index("ix_exam_marks_tenant_exam", table_name="examination_marks")
    op.drop_table("examination_marks")

    op.drop_index("ix_exam_seat_tenant_sess", table_name="examination_seating")
    op.drop_index("uq_exam_seating_active_cand", table_name="examination_seating")
    op.drop_index("uq_exam_seating_active_seat", table_name="examination_seating")
    op.drop_table("examination_seating")

    op.drop_index("ix_exam_cand_tenant_student", table_name="examination_candidates")
    op.drop_index("ix_exam_cand_tenant_exam_elig", table_name="examination_candidates")
    op.drop_index("uq_exam_cand_tenant_exam_hall_ticket", table_name="examination_candidates")
    op.drop_table("examination_candidates")

    op.drop_index("ix_exam_sess_tenant_invig", table_name="examination_sessions")
    op.drop_index("ix_exam_sess_tenant_exam", table_name="examination_sessions")
    op.drop_index("ix_exam_sess_tenant_date_room", table_name="examination_sessions")
    op.drop_table("examination_sessions")

    op.drop_index("ix_exam_comp_tenant_exam", table_name="examination_assessment_components")
    op.drop_table("examination_assessment_components")

    op.drop_index("ix_examinations_tenant_section", table_name="examinations")
    op.drop_index("ix_examinations_tenant_dept", table_name="examinations")
    op.drop_index("ix_examinations_tenant_cycle_status", table_name="examinations")
    op.drop_table("examinations")

    op.drop_index("ix_exam_cycles_tenant_term_status", table_name="examination_cycles")
    op.drop_table("examination_cycles")

    op.drop_constraint("uq_course_offerings_tenant_ctx", "course_offerings", type_="unique")

    # Remove ONLY EXAM_CONTROLLER's new cross-module read bindings added in 0015
    exam_ctrl_id = ROLE_BY_KEY[RoleKey.EXAM_CONTROLLER].id
    cross_perm_ids = [PERM_BY_CODE[code].id for code in EXAM_CONTROLLER_CROSS_MODULE_VIEWS]
    if cross_perm_ids:
        op.execute(
            sa.text(
                "DELETE FROM role_permissions "
                "WHERE role_id = :role_id AND permission_id = ANY(:ids)"
            ).bindparams(
                sa.bindparam("role_id", exam_ctrl_id, type_=postgresql.UUID(as_uuid=True)),
                sa.bindparam(
                    "ids", cross_perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True))
                ),
            )
        )

    perm_ids = [p.id for p in EXAMS_PERMISSION_CATALOG]
    if perm_ids:
        op.execute(
            sa.text("DELETE FROM role_permissions WHERE permission_id = ANY(:ids)").bindparams(
                sa.bindparam(
                    "ids", perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True))
                )
            )
        )
        op.execute(
            sa.text("DELETE FROM permissions WHERE id = ANY(:ids)").bindparams(
                sa.bindparam(
                    "ids", perm_ids, type_=postgresql.ARRAY(postgresql.UUID(as_uuid=True))
                )
            )
        )
