"""
Seed disposable `campusos_test` PostgreSQL database for live full-stack Admissions E2E tests.

Safety: fails closed unless BOTH `TEST_MIGRATION_DATABASE_URL` and `TEST_DATABASE_URL`
target `campusos_test` and report matching PostgreSQL server/database identity fields
(`current_database`, `db_oid`, `inet_server_addr`, `inet_server_port`,
`pg_postmaster_start_time`) before any destructive SQL runs. Never runs against `campusos`.
"""

import asyncio
import json
import os
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings  # noqa: E402
from app.core.security import Argon2PasswordService  # noqa: E402
from app.core.tenancy import TenantContext  # noqa: E402
from app.database.disposable_guard import (  # noqa: E402
    assert_disposable_db_url,
    verify_disposable_connection_pair,
)
from app.database.session import DatabaseManager  # noqa: E402

E2E_TEST_PASSWORD = os.getenv("CAMPUSOS_E2E_PASSWORD", "CampusOSLive2026!")


async def seed_e2e_data(
    *,
    runtime_url: str | None = None,
    migration_url: str | None = None,
    manager_factory: Callable[[Settings], Any] = DatabaseManager,
) -> dict[str, object]:
    raw_runtime = os.getenv("TEST_DATABASE_URL", "") if runtime_url is None else runtime_url
    raw_migration = (
        os.getenv("TEST_MIGRATION_DATABASE_URL", "") if migration_url is None else migration_url
    )
    safe_runtime_url = assert_disposable_db_url(raw_runtime, "TEST_DATABASE_URL")
    safe_migration_url = assert_disposable_db_url(raw_migration, "TEST_MIGRATION_DATABASE_URL")

    migrator_db = manager_factory(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=safe_migration_url,
            TEST_MIGRATION_DATABASE_URL=None,
            DB_POOL_SIZE=1,
            DB_MAX_OVERFLOW=0,
        )
    )
    app_db = manager_factory(
        Settings(
            APP_ENV="test",
            TEST_DATABASE_URL=safe_runtime_url,
            TEST_MIGRATION_DATABASE_URL=safe_migration_url,
            DB_POOL_SIZE=2,
            DB_MAX_OVERFLOW=0,
            DB_STATEMENT_CACHE_SIZE=0,
        )
    )

    try:
        # Must validate and match BOTH real PostgreSQL identities BEFORE any TRUNCATE or INSERT.
        await verify_disposable_connection_pair(
            migrator_db,
            app_db,
            migration_label="TEST_MIGRATION_DATABASE_URL",
            runtime_label="TEST_DATABASE_URL",
        )

        async with migrator_db.unscoped_session() as mig:
            await mig.execute(
                text(
                    "TRUNCATE TABLE comms_workflow_audit_events, comms_notifications, "
                    "comms_notification_preferences, comms_announcement_reads, "
                    "comms_announcement_audiences, comms_announcements, "
                    "workflow_history, workflow_tasks, workflow_instances, "
                    "workflow_steps, workflow_definitions, comms_workflow_counters, "
                    "research_audit_events, research_project_status_history, "
                    "research_publication_authors, research_publications, research_milestones, "
                    "research_funding_allocations, research_funding_awards, "
                    "research_proposal_reviews, research_proposal_versions, research_proposals, "
                    "research_team_members, research_projects, research_counters, "
                    "student_service_audit_events, student_service_status_history, "
                    "student_service_assignments, student_service_messages, "
                    "student_service_requests, student_service_categories, "
                    "student_service_counters, facility_audit_events, "
                    "facility_maintenance_history, "
                    "facility_maintenance_requests, facility_assets, facility_rooms, "
                    "facility_floors, facility_buildings, facility_campuses, facility_counters, "
                    "hr_audit_events, employee_employment_history, "
                    "faculty_profiles, employees, hr_employee_number_counters, "
                    "finance_audit_events, fee_receipts, "
                    "fee_payment_allocations, fee_payments, fee_invoice_adjustments, "
                    "placement_audit_events, placement_outcomes, placement_offers, "
                    "placement_interviews, placement_interview_stages, "
                    "placement_application_status_history, placement_applications, "
                    "placement_drive_opportunities, placement_drives, placement_opportunities, "
                    "placement_employer_contacts, placement_employers, placement_counters, "
                    "fee_invoice_items, fee_invoices, student_fee_assignments, "
                    "fee_structures, fee_categories, finance_counters, finance_policies, "
                    "examination_audit_events, examination_results, "
                    "examination_marks, examination_seating, examination_candidates, "
                    "examination_sessions, examination_assessment_components, examinations, "
                    "examination_cycles, attendance_audit_events, attendance_records, "
                    "attendance_sessions, timetable_sessions, timetables, academic_rooms, "
                    "course_registrations, course_sections, course_offerings, "
                    "student_academic_associations, students, student_number_counters, "
                    "application_status_history, applications, applicants, "
                    "admission_cycle_programs, admission_cycles, program_curricula, courses, "
                    "programs, academic_terms, academic_years, authz_audit_events, "
                    "membership_role_assignments, membership_invitations, "
                    "institutional_memberships, departments, platform_role_assignments, "
                    "auth_audit_events, user_sessions, user_credentials, users, "
                    "tenant_settings, tenant_profiles, tenants CASCADE;"
                )
            )

        tenant_alpha = uuid.uuid4()
        tenant_beta = uuid.uuid4()
        dept_cs = uuid.uuid4()
        dept_me = uuid.uuid4()
        dept_beta = uuid.uuid4()
        prog_cs = uuid.uuid4()
        prog_me = uuid.uuid4()

        hasher = Argon2PasswordService()
        pw_hash = hasher.hash_password(E2E_TEST_PASSWORD)
        now = datetime.now(UTC)

        reg_id = uuid.uuid4()
        admin_id = uuid.uuid4()
        hr_id = uuid.uuid4()
        maint_id = uuid.uuid4()
        placement_id = uuid.uuid4()
        research_id = uuid.uuid4()
        support_id = uuid.uuid4()
        exam_ctrl_id = uuid.uuid4()
        fin_officer_id = uuid.uuid4()
        fin_manager_id = uuid.uuid4()
        hod_id = uuid.uuid4()
        faculty_id = uuid.uuid4()
        student_id = uuid.uuid4()
        student_me_id = uuid.uuid4()

        async with migrator_db.unscoped_session() as mig:
            await mig.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, country_code, status) VALUES "
                    "(:ta, 'Alpha University', 'alpha-live', 'IN', 'active'), "
                    "(:tb, 'Beta University', 'beta-live', 'IN', 'active')"
                ),
                {"ta": tenant_alpha, "tb": tenant_beta},
            )
            for uid, email, name in (
                (reg_id, "reg@alpha.edu", "Registrar Alpha"),
                (admin_id, "admin@alpha.edu", "University Admin Alpha"),
                (hr_id, "hr@alpha.edu", "HR Officer Alpha"),
                (maint_id, "maint@alpha.edu", "Maintenance Staff Alpha"),
                (placement_id, "placement@alpha.edu", "Placement Officer Alpha"),
                (research_id, "research@alpha.edu", "Dr. Kavita Research Coordinator"),
                (support_id, "support@alpha.edu", "Student Support Alpha"),
                (exam_ctrl_id, "exam@alpha.edu", "Exam Controller Alpha"),
                (fin_officer_id, "finance@alpha.edu", "Finance Officer Alpha"),
                (fin_manager_id, "finance.manager@alpha.edu", "Finance Manager Alpha"),
                (hod_id, "hod.cs@alpha.edu", "HOD Computer Science"),
                (faculty_id, "faculty@alpha.edu", "Dr. Priya CS Faculty"),
                (student_id, "student@alpha.edu", "Student Alpha"),
                (student_me_id, "student.me@alpha.edu", "Mechanical Student Alpha"),
            ):
                await mig.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, status, email_verified) "
                        "VALUES (:uid, :em, :fn, 'active', true)"
                    ),
                    {"uid": uid, "em": email, "fn": name},
                )
                await mig.execute(
                    text(
                        "INSERT INTO user_credentials "
                        "(id, user_id, provider_type, password_hash, "
                        "password_updated_at, failed_attempts) "
                        "VALUES (:cid, :uid, 'local_password', :ph, :now, 0)"
                    ),
                    {"cid": uuid.uuid4(), "uid": uid, "ph": pw_hash, "now": now},
                )

            role_rows = (await mig.execute(text("SELECT key, id FROM roles"))).all()
            roles = {str(k): v for k, v in role_rows}

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_alpha, tenant_slug="alpha-live", source="e2e-seed")
        ) as s_alpha:
            await s_alpha.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:dcs, :ta, 'CS', 'Computer Science', 'active'), "
                    "(:dme, :ta, 'ME', 'Mechanical Engineering', 'active')"
                ),
                {"dcs": dept_cs, "dme": dept_me, "ta": tenant_alpha},
            )
            await s_alpha.execute(
                text(
                    "INSERT INTO programs "
                    "(id, tenant_id, department_id, name, code, degree_type, "
                    "duration_semesters, status) "
                    "VALUES "
                    "(:pcs, :ta, :dcs, 'B.Tech Computer Science', 'BTCSE', "
                    "'undergraduate', 8, 'active'), "
                    "(:pme, :ta, :dme, 'B.Tech Mechanical', 'BTME', 'undergraduate', 8, 'active')"
                ),
                {
                    "pcs": prog_cs,
                    "pme": prog_me,
                    "ta": tenant_alpha,
                    "dcs": dept_cs,
                    "dme": dept_me,
                },
            )
            fac_mem_id = uuid.uuid4()
            for mid, uid, rk, stype, scid in (
                (uuid.uuid4(), reg_id, "registrar", "INSTITUTION", None),
                (uuid.uuid4(), admin_id, "university_admin", "INSTITUTION", None),
                (uuid.uuid4(), hr_id, "hr_staff", "INSTITUTION", None),
                (uuid.uuid4(), maint_id, "maintenance_staff", "INSTITUTION", None),
                (uuid.uuid4(), placement_id, "placement_staff", "INSTITUTION", None),
                (uuid.uuid4(), research_id, "research_coordinator", "INSTITUTION", None),
                (uuid.uuid4(), support_id, "student_support_staff", "INSTITUTION", None),
                (uuid.uuid4(), exam_ctrl_id, "exam_controller", "INSTITUTION", None),
                (uuid.uuid4(), fin_officer_id, "finance_staff", "INSTITUTION", None),
                (uuid.uuid4(), fin_manager_id, "finance_staff", "INSTITUTION", None),
                (uuid.uuid4(), hod_id, "department_head", "DEPARTMENT", dept_cs),
                (fac_mem_id, faculty_id, "faculty", "DEPARTMENT", dept_cs),
                (uuid.uuid4(), student_id, "student", "SELF", student_id),
                (uuid.uuid4(), student_me_id, "student", "SELF", student_me_id),
            ):
                await s_alpha.execute(
                    text(
                        "INSERT INTO institutional_memberships "
                        "(id, tenant_id, user_id, status, starts_at, approved_at) "
                        "VALUES (:mid, :ta, :uid, 'active', :now, :now)"
                    ),
                    {"mid": mid, "ta": tenant_alpha, "uid": uid, "now": now},
                )
                await s_alpha.execute(
                    text(
                        "INSERT INTO membership_role_assignments "
                        "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                        "VALUES (:aid, :ta, :mid, :rid, :st, :sid)"
                    ),
                    {
                        "aid": uuid.uuid4(),
                        "ta": tenant_alpha,
                        "mid": mid,
                        "rid": roles[rk],
                        "st": stype,
                        "sid": scid,
                    },
                )

            # Seed active HR faculty profile for Dr. Priya CS Faculty so live academic E2E
            # suites verify RBAC + active HR faculty eligibility seamlessly.
            fac_emp_id = uuid.uuid4()
            await s_alpha.execute(
                text(
                    "INSERT INTO hr_employee_number_counters "
                    "(id, tenant_id, period_key, last_seq) "
                    "VALUES (:cid, :ta, '2026', 1)"
                ),
                {"cid": uuid.uuid4(), "ta": tenant_alpha},
            )
            await s_alpha.execute(
                text(
                    "INSERT INTO employees "
                    "(id, tenant_id, employee_number, user_id, membership_id, department_id, "
                    "full_name, employee_type, employment_status, employment_type, designation, "
                    "job_title, work_email, joining_date, created_by_user_id, updated_by_user_id) "
                    "VALUES "
                    "(:eid, :ta, 'EMP-2026-000001', :uid, :mid, :dcs, "
                    "'Dr. Priya CS Faculty', 'faculty', 'active', 'permanent', "
                    "'Associate Professor', 'Associate Professor of Computer Science', "
                    "'faculty@alpha.edu', '2026-01-15', :uid, :uid)"
                ),
                {
                    "eid": fac_emp_id,
                    "ta": tenant_alpha,
                    "uid": faculty_id,
                    "mid": fac_mem_id,
                    "dcs": dept_cs,
                },
            )
            await s_alpha.execute(
                text(
                    "INSERT INTO faculty_profiles "
                    "(id, tenant_id, employee_id, department_id, academic_rank, "
                    "highest_qualification, specialization, faculty_joining_date, faculty_status, "
                    "is_eligible_for_teaching, created_by_user_id, updated_by_user_id) "
                    "VALUES "
                    "(:fpid, :ta, :eid, :dcs, 'associate_professor', 'Ph.D. Computer Science', "
                    "'Distributed Systems', '2026-01-15', 'active', true, :uid, :uid)"
                ),
                {
                    "fpid": uuid.uuid4(),
                    "ta": tenant_alpha,
                    "eid": fac_emp_id,
                    "dcs": dept_cs,
                    "uid": faculty_id,
                },
            )
            await s_alpha.execute(
                text(
                    "INSERT INTO employee_employment_history "
                    "(id, tenant_id, employee_id, event_type, effective_date, "
                    "new_values_json, reason, actor_user_id) "
                    "VALUES "
                    "(:hid, :ta, :eid, 'initial_appointment', '2026-01-15', "
                    "jsonb_build_object('employee_number', 'EMP-2026-000001', "
                    "'employment_status', 'active'), "
                    "'Seeded active CS faculty appointment', :uid)"
                ),
                {
                    "hid": uuid.uuid4(),
                    "ta": tenant_alpha,
                    "eid": fac_emp_id,
                    "uid": faculty_id,
                },
            )

        async with app_db.tenant_session(
            TenantContext(tenant_id=tenant_beta, tenant_slug="beta-live", source="e2e-seed")
        ) as s_beta:
            await s_beta.execute(
                text(
                    "INSERT INTO departments (id, tenant_id, code, name, status) VALUES "
                    "(:db, :tb, 'GEN', 'General Studies', 'active')"
                ),
                {"db": dept_beta, "tb": tenant_beta},
            )
            beta_reg_mid = uuid.uuid4()
            await s_beta.execute(
                text(
                    "INSERT INTO institutional_memberships "
                    "(id, tenant_id, user_id, status, starts_at, approved_at) "
                    "VALUES (:mid, :tb, :uid, 'active', :now, :now)"
                ),
                {"mid": beta_reg_mid, "tb": tenant_beta, "uid": reg_id, "now": now},
            )
            await s_beta.execute(
                text(
                    "INSERT INTO membership_role_assignments "
                    "(id, tenant_id, membership_id, role_id, scope_type, scope_id) "
                    "VALUES (:aid, :tb, :mid, :rid, 'SELF', :sid)"
                ),
                {
                    "aid": uuid.uuid4(),
                    "tb": tenant_beta,
                    "mid": beta_reg_mid,
                    "rid": roles["student"],
                    "sid": reg_id,
                },
            )

        return {
            "alpha_tenant_id": str(tenant_alpha),
            "beta_tenant_id": str(tenant_beta),
            "dept_cs_id": str(dept_cs),
            "prog_cs_id": str(prog_cs),
            "prog_me_id": str(prog_me),
        }
    finally:
        await app_db.dispose()
        await migrator_db.dispose()


if __name__ == "__main__":
    summary = asyncio.run(seed_e2e_data())
    print(json.dumps(summary))
