import uuid
from dataclasses import dataclass

from app.core.security import PermissionScope, RoleKey


@dataclass(frozen=True, slots=True)
class PermissionDef:
    id: uuid.UUID
    code: str
    scope_category: str  # "institutional" | "platform"
    description: str


@dataclass(frozen=True, slots=True)
class RoleDef:
    id: uuid.UUID
    key: RoleKey
    name: str
    scope_category: str  # "institutional" | "platform"
    max_scope: PermissionScope
    description: str


def _stable_uuid(kind: str, key: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"campusos.in/{kind}/{key}")


BASE_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    # Institutional permissions
    PermissionDef(
        id=_stable_uuid("perm", "institution.view"),
        code="institution.view",
        scope_category="institutional",
        description="View active university tenant profile and overview.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "institution.manage"),
        code="institution.manage",
        scope_category="institutional",
        description="Manage institutional profile and tenant configuration settings.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "membership.view"),
        code="membership.view",
        scope_category="institutional",
        description="List memberships and invitations within the active university.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "membership.invite"),
        code="membership.invite",
        scope_category="institutional",
        description="Create and revoke single-use institutional membership invitations.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "membership.approve"),
        code="membership.approve",
        scope_category="institutional",
        description="Approve pending memberships or reactivate suspended memberships.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "membership.revoke"),
        code="membership.revoke",
        scope_category="institutional",
        description="Suspend or revoke active institutional memberships.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "role.view"),
        code="role.view",
        scope_category="institutional",
        description="View available roles and active membership role assignments.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "role.assign"),
        code="role.assign",
        scope_category="institutional",
        description="Assign or revoke scoped institutional role bindings.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "role.manage"),
        code="role.manage",
        scope_category="institutional",
        description="Inspect role permission definitions and governance metadata.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "department.view"),
        code="department.view",
        scope_category="institutional",
        description="View departments within authorized tenant/department scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "department.manage"),
        code="department.manage",
        scope_category="institutional",
        description="Create or update departments within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "audit.view"),
        code="audit.view",
        scope_category="institutional",
        description="Read tenant-scoped security and authorization audit events.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "course.resource.view"),
        code="course.resource.view",
        scope_category="institutional",
        description="Foundation permission for course-scoped resources (M3/M4 anchor).",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student.self.view"),
        code="student.self.view",
        scope_category="institutional",
        description=(
            "Foundation permission for student self-owned institutional resources (M2 anchor)."
        ),
    ),
    # Platform-only permissions (strictly isolated from institutional data)
    PermissionDef(
        id=_stable_uuid("perm", "platform.tenant.view"),
        code="platform.tenant.view",
        scope_category="platform",
        description="List tenant registry metadata without accessing institutional PII.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "platform.tenant.manage"),
        code="platform.tenant.manage",
        scope_category="platform",
        description="Provision or update university tenant lifecycle status.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "platform.role.assign"),
        code="platform.role.assign",
        scope_category="platform",
        description="Assign or revoke platform-level super administrator bindings.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "platform.audit.view"),
        code="platform.audit.view",
        scope_category="platform",
        description="View platform-level audit events (never private tenant records).",
    ),
)

ACADEMIC_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "academic.structure.view"),
        code="academic.structure.view",
        scope_category="institutional",
        description="View university academic years and terms calendar.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.year.manage"),
        code="academic.year.manage",
        scope_category="institutional",
        description="Create, update, activate, complete, or archive academic years.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.term.manage"),
        code="academic.term.manage",
        scope_category="institutional",
        description="Create, update, activate, complete, or archive academic terms.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.program.view"),
        code="academic.program.view",
        scope_category="institutional",
        description="View academic degree programs within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.program.manage"),
        code="academic.program.manage",
        scope_category="institutional",
        description="Create, update, or archive academic programs within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.course.view"),
        code="academic.course.view",
        scope_category="institutional",
        description="View course catalog entries within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.course.manage"),
        code="academic.course.manage",
        scope_category="institutional",
        description="Create, update, or archive course catalog entries within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.curriculum.view"),
        code="academic.curriculum.view",
        scope_category="institutional",
        description="View program curricula within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.curriculum.manage"),
        code="academic.curriculum.manage",
        scope_category="institutional",
        description="Add, update, or remove curriculum course mappings within scope.",
    ),
)

ADMISSIONS_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "admissions.cycle.view"),
        code="admissions.cycle.view",
        scope_category="institutional",
        description="View admission cycles, supported programs, and form schemas.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.cycle.manage"),
        code="admissions.cycle.manage",
        scope_category="institutional",
        description="Create, configure, open, close, and archive admission cycles.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.applicant.view"),
        code="admissions.applicant.view",
        scope_category="institutional",
        description="View applicant directory and prospective student profiles.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.applicant.manage"),
        code="admissions.applicant.manage",
        scope_category="institutional",
        description="Create and update institutional applicant master records.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.application.view"),
        code="admissions.application.view",
        scope_category="institutional",
        description="View applications and status history within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.application.create"),
        code="admissions.application.create",
        scope_category="institutional",
        description="Create draft applications, edit drafts, submit, and withdraw.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.application.review"),
        code="admissions.application.review",
        scope_category="institutional",
        description="Move submitted applications into review and record review notes.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "admissions.application.decide"),
        code="admissions.application.decide",
        scope_category="institutional",
        description="Approve or reject reviewed applications within authorized scope.",
    ),
)

SIS_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "sis.student.view"),
        code="sis.student.view",
        scope_category="institutional",
        description="View student directory and profiles within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "sis.student.convert"),
        code="sis.student.convert",
        scope_category="institutional",
        description=(
            "Convert eligible approved admission applications into enrolled student records."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "sis.student.manage"),
        code="sis.student.manage",
        scope_category="institutional",
        description="Update permitted student profile details and institutional student status.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "sis.academic.view"),
        code="sis.academic.view",
        scope_category="institutional",
        description="View student program and academic cohort associations within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "sis.academic.manage"),
        code="sis.academic.manage",
        scope_category="institutional",
        description="Manage student academic program, year, term, and status associations.",
    ),
)

ACADEMIC_REGISTRATION_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "academic.offering.view"),
        code="academic.offering.view",
        scope_category="institutional",
        description="View term-based course offerings within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.offering.manage"),
        code="academic.offering.manage",
        scope_category="institutional",
        description="Create, update, open, close, and archive course offerings within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.section.view"),
        code="academic.section.view",
        scope_category="institutional",
        description="View course sections and enrollment capacity within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.section.manage"),
        code="academic.section.manage",
        scope_category="institutional",
        description="Create and update course section capacity and status within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.registration.view"),
        code="academic.registration.view",
        scope_category="institutional",
        description="View section enrollments and student course registrations within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.registration.manage"),
        code="academic.registration.manage",
        scope_category="institutional",
        description="Register eligible students into open course sections within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.registration.drop"),
        code="academic.registration.drop",
        scope_category="institutional",
        description="Drop student course registrations and restore section capacity within scope.",
    ),
)

ACADEMIC_TIMETABLE_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "academic.room.view"),
        code="academic.room.view",
        scope_category="institutional",
        description="View academic room inventory and schedule availability within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.room.manage"),
        code="academic.room.manage",
        scope_category="institutional",
        description="Create, update, and activate/deactivate academic rooms within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.view"),
        code="academic.timetable.view",
        scope_category="institutional",
        description="View versioned timetables and scheduled sessions within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.manage"),
        code="academic.timetable.manage",
        scope_category="institutional",
        description=(
            "Create draft timetables, manage draft sessions, fork versions, and submit for review."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.review"),
        code="academic.timetable.review",
        scope_category="institutional",
        description="Review submitted timetables and return revisions to draft within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.approve"),
        code="academic.timetable.approve",
        scope_category="institutional",
        description="Approve conflict-free reviewed timetables for publication within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.publish"),
        code="academic.timetable.publish",
        scope_category="institutional",
        description="Publish approved timetables into immutable institutional schedules.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "academic.timetable.conflict.view"),
        code="academic.timetable.conflict.view",
        scope_category="institutional",
        description="Run and inspect room, faculty, section, and student timetable conflicts.",
    ),
)

ATTENDANCE_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "attendance.session.view"),
        code="attendance.session.view",
        scope_category="institutional",
        description="View scheduled class occurrences, attendance sessions, and eligible rosters.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.session.create"),
        code="attendance.session.create",
        scope_category="institutional",
        description="Open an attendance session for an eligible published timetable occurrence.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.record.mark"),
        code="attendance.record.mark",
        scope_category="institutional",
        description="Mark or update student attendance records inside an open attendance session.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.session.submit"),
        code="attendance.session.submit",
        scope_category="institutional",
        description="Submit a completed open attendance session for academic record.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.session.lock"),
        code="attendance.session.lock",
        scope_category="institutional",
        description="Lock a submitted attendance session against further ordinary edits.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.record.correct"),
        code="attendance.record.correct",
        scope_category="institutional",
        description=(
            "Reopen or perform audited corrections on submitted or locked attendance sessions."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.report.view"),
        code="attendance.report.view",
        scope_category="institutional",
        description="View attendance history, course summaries, and session audit logs.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "attendance.self.view"),
        code="attendance.self.view",
        scope_category="institutional",
        description="View own student attendance records and session summaries.",
    ),
)

EXAMS_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "exams.cycle.view"),
        code="exams.cycle.view",
        scope_category="institutional",
        description="View examination cycles, dates, and institutional grading policy settings.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.cycle.manage"),
        code="exams.cycle.manage",
        scope_category="institutional",
        description="Create, update, configure, open, advance, and archive examination cycles.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.exam.view"),
        code="exams.exam.view",
        scope_category="institutional",
        description="View examinations, assessment components, schedules, and rooms within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.exam.manage"),
        code="exams.exam.manage",
        scope_category="institutional",
        description="Create and configure examinations and assessment components within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.schedule.manage"),
        code="exams.schedule.manage",
        scope_category="institutional",
        description=(
            "Schedule examination sessions, allocate rooms/invigilators, and run conflicts."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.candidate.view"),
        code="exams.candidate.view",
        scope_category="institutional",
        description="View examination candidates, eligibility records, and seating assignments.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.eligibility.evaluate"),
        code="exams.eligibility.evaluate",
        scope_category="institutional",
        description=(
            "Evaluate candidate eligibility from registrations and record explicit decisions."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.seating.manage"),
        code="exams.seating.manage",
        scope_category="institutional",
        description="Assign, update, and cancel candidate examination seating within capacity.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.marks.enter"),
        code="exams.marks.enter",
        scope_category="institutional",
        description="Enter and submit component marks for assigned examinations.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.marks.verify"),
        code="exams.marks.verify",
        scope_category="institutional",
        description="Verify or moderate entered examination marks prior to result approval.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.results.approve"),
        code="exams.results.approve",
        scope_category="institutional",
        description="Compute and approve examination results (subject to maker-checker policy).",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.results.publish"),
        code="exams.results.publish",
        scope_category="institutional",
        description=(
            "Publish approved examination results to make them official and student-visible."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.results.correct"),
        code="exams.results.correct",
        scope_category="institutional",
        description="Perform authorized, audited corrections on published examination results.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.reports.view"),
        code="exams.reports.view",
        scope_category="institutional",
        description="View examination summary reports and immutable examination audit history.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "exams.self.view"),
        code="exams.self.view",
        scope_category="institutional",
        description="View own published examination results and schedule details.",
    ),
)

FINANCE_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "finance.category.view"),
        code="finance.category.view",
        scope_category="institutional",
        description="View institutional fee categories and default classifications.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.category.manage"),
        code="finance.category.manage",
        scope_category="institutional",
        description="Create, update, and activate or deactivate fee categories.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.structure.view"),
        code="finance.structure.view",
        scope_category="institutional",
        description="View institutional fee structures, schedules, and amounts.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.structure.manage"),
        code="finance.structure.manage",
        scope_category="institutional",
        description="Create, edit, activate, and archive fee structures.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.assignment.view"),
        code="finance.assignment.view",
        scope_category="institutional",
        description="View student fee assignments and applicability status.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.assignment.manage"),
        code="finance.assignment.manage",
        scope_category="institutional",
        description="Assign fees to eligible students individually or in bulk.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.invoice.view"),
        code="finance.invoice.view",
        scope_category="institutional",
        description="View student fee invoices, line items, and balances.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.invoice.manage"),
        code="finance.invoice.manage",
        scope_category="institutional",
        description="Create and manage draft student fee invoices.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.invoice.issue"),
        code="finance.invoice.issue",
        scope_category="institutional",
        description="Issue draft invoices and allocate institutional invoice numbers.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.invoice.adjust"),
        code="finance.invoice.adjust",
        scope_category="institutional",
        description="Apply audited post-issue adjustments or cancel eligible invoices.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.payment.view"),
        code="finance.payment.view",
        scope_category="institutional",
        description="View recorded payments, allocations, and verification state.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.payment.record"),
        code="finance.payment.record",
        scope_category="institutional",
        description="Record incoming offline/manual student payments for verification.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.payment.verify"),
        code="finance.payment.verify",
        scope_category="institutional",
        description="Verify or reject recorded payments subject to maker-checker policy.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.payment.reverse"),
        code="finance.payment.reverse",
        scope_category="institutional",
        description="Reverse verified payments or refund verified overpayment credits.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.receipt.view"),
        code="finance.receipt.view",
        scope_category="institutional",
        description="View issued and reversed student payment receipts.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.report.view"),
        code="finance.report.view",
        scope_category="institutional",
        description="View currency-grouped finance summary reports, statements, and audit trail.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "finance.self.view"),
        code="finance.self.view",
        scope_category="institutional",
        description="View own student fee statement, invoices, and receipts.",
    ),
)

FINANCE_POLICY_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "finance.policy.manage"),
        code="finance.policy.manage",
        scope_category="institutional",
        description=(
            "Configure institutional finance default currency and maker-checker verification "
            "policy."
        ),
    ),
)

HR_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "hr.employee.view"),
        code="hr.employee.view",
        scope_category="institutional",
        description="View employee directory records and non-sensitive institutional profiles.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.employee.create"),
        code="hr.employee.create",
        scope_category="institutional",
        description=(
            "Create employee records with institutional number assignment and optional link."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.employee.manage"),
        code="hr.employee.manage",
        scope_category="institutional",
        description="Update institutional employee profile attributes, designation, and contacts.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.employee.status.manage"),
        code="hr.employee.status.manage",
        scope_category="institutional",
        description=(
            "Transition employment status across draft, active, on_leave, suspended, terminated."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.employee.history.view"),
        code="hr.employee.history.view",
        scope_category="institutional",
        description="View append-only employment history and HR audit trail.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.faculty.view"),
        code="hr.faculty.view",
        scope_category="institutional",
        description="View faculty profiles, specializations, and academic teaching eligibility.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.faculty.manage"),
        code="hr.faculty.manage",
        scope_category="institutional",
        description="Create and update faculty profiles, academic rank, and faculty readiness.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.department.assignment.manage"),
        code="hr.department.assignment.manage",
        scope_category="institutional",
        description="Assign or transfer employees across institutional departments and managers.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.report.view"),
        code="hr.report.view",
        scope_category="institutional",
        description="View HR workforce summary reports and headcount statistics.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "hr.self.view"),
        code="hr.self.view",
        scope_category="institutional",
        description="View own linked employee record, faculty profile, and employment history.",
    ),
)

FACILITIES_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "facilities.campus.view"),
        code="facilities.campus.view",
        scope_category="institutional",
        description="View campus sites and institutional physical facility metadata.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.campus.manage"),
        code="facilities.campus.manage",
        scope_category="institutional",
        description="Create, update, and govern campus sites and operational statuses.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.building.view"),
        code="facilities.building.view",
        scope_category="institutional",
        description="View campus buildings, floors, and operational availability.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.building.manage"),
        code="facilities.building.manage",
        scope_category="institutional",
        description="Create and update campus buildings and floor inventories.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.room.view"),
        code="facilities.room.view",
        scope_category="institutional",
        description="View physical facility rooms, capacities, accessibility, and availability.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.room.manage"),
        code="facilities.room.manage",
        scope_category="institutional",
        description=(
            "Create and update facility rooms, operational state, and academic room links."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.asset.view"),
        code="facilities.asset.view",
        scope_category="institutional",
        description="View facility equipment and asset inventory.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.asset.manage"),
        code="facilities.asset.manage",
        scope_category="institutional",
        description="Register, update, relocate, and maintain facility equipment assets.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.maintenance.view"),
        code="facilities.maintenance.view",
        scope_category="institutional",
        description="View institutional facility maintenance requests and work-order history.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.maintenance.create"),
        code="facilities.maintenance.create",
        scope_category="institutional",
        description="Submit maintenance requests for campus buildings, rooms, or assets.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.maintenance.manage"),
        code="facilities.maintenance.manage",
        scope_category="institutional",
        description=(
            "Acknowledge, assign, execute, resolve, reopen, close, or cancel work orders."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "facilities.report.view"),
        code="facilities.report.view",
        scope_category="institutional",
        description="View facility utilization, maintenance workload, and audit summary reports.",
    ),
)

PLACEMENT_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "placement.employer.view"),
        code="placement.employer.view",
        scope_category="institutional",
        description="View institutional employer organizations and partnership profiles.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.employer.contact.view"),
        code="placement.employer.contact.view",
        scope_category="institutional",
        description=(
            "View confidential employer recruiter contact names, emails, and phone numbers."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.employer.manage"),
        code="placement.employer.manage",
        scope_category="institutional",
        description="Create, update, and govern employer records and recruiter contacts.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.opportunity.view"),
        code="placement.opportunity.view",
        scope_category="institutional",
        description="View institutional job and internship placement opportunities.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.opportunity.manage"),
        code="placement.opportunity.manage",
        scope_category="institutional",
        description="Create, update, open, close, and archive placement opportunities.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.drive.view"),
        code="placement.drive.view",
        scope_category="institutional",
        description="View institutional placement drives, schedules, and instructions.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.drive.manage"),
        code="placement.drive.manage",
        scope_category="institutional",
        description="Create, update, and transition placement drives and linked opportunities.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.eligibility.evaluate"),
        code="placement.eligibility.evaluate",
        scope_category="institutional",
        description=(
            "Evaluate student placement eligibility explanations and verify manual review cases."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.application.view"),
        code="placement.application.view",
        scope_category="institutional",
        description="View student placement applications and staff review notes within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.application.review"),
        code="placement.application.review",
        scope_category="institutional",
        description="Shortlist, reject, or mark student placement applications as selected.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.interview.manage"),
        code="placement.interview.manage",
        scope_category="institutional",
        description="Manage placement interview stages, schedules, outcomes, and staff notes.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.offer.manage"),
        code="placement.offer.manage",
        scope_category="institutional",
        description="Record, revise, expire, or withdraw employer placement offers.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.outcome.verify"),
        code="placement.outcome.verify",
        scope_category="institutional",
        description=(
            "Verify accepted offers into final placement outcomes and record reasoned corrections."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.report.view"),
        code="placement.report.view",
        scope_category="institutional",
        description="View placement summary statistics, outcomes, and audit events.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.self.view"),
        code="placement.self.view",
        scope_category="institutional",
        description=(
            "View permitted opportunities, personal eligibility explanation, own applications, "
            "interview schedules, offers, and placement outcomes."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "placement.self.apply"),
        code="placement.self.apply",
        scope_category="institutional",
        description=(
            "Create, submit, and withdraw own placement applications and respond to own offers."
        ),
    ),
)

STUDENT_SERVICES_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "student_service.category.view"),
        code="student_service.category.view",
        scope_category="institutional",
        description="View student service categories and helpdesk intake metadata.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.category.manage"),
        code="student_service.category.manage",
        scope_category="institutional",
        description="Create, update, reorder, activate, and deactivate service categories.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.self.view"),
        code="student_service.self.view",
        scope_category="institutional",
        description="View own student service requests, public responses, and status history.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.self.create"),
        code="student_service.self.create",
        scope_category="institutional",
        description="Submit new student service requests for active service categories.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.self.update"),
        code="student_service.self.update",
        scope_category="institutional",
        description=(
            "Post follow-up messages, withdraw eligible active requests, and reopen "
            "eligible resolved requests owned by self."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.request.view"),
        code="student_service.request.view",
        scope_category="institutional",
        description="View student service requests and public message threads within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.request.assign"),
        code="student_service.request.assign",
        scope_category="institutional",
        description="Assign, reassign, or unassign requests to authorized staff or departments.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.request.manage"),
        code="student_service.request.manage",
        scope_category="institutional",
        description=(
            "Triage, prioritize, progress, resolve, reopen, close, or cancel requests "
            "within authorized scope."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.request.respond"),
        code="student_service.request.respond",
        scope_category="institutional",
        description="Post student-visible official service responses within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.request.internal_note"),
        code="student_service.request.internal_note",
        scope_category="institutional",
        description="View and record private internal staff notes on student service requests.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "student_service.report.view"),
        code="student_service.report.view",
        scope_category="institutional",
        description="View student services queue workload statistics and audit history.",
    ),
)

RESEARCH_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "research.project.view"),
        code="research.project.view",
        scope_category="institutional",
        description="View research projects within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.project.create"),
        code="research.project.create",
        scope_category="institutional",
        description="Create draft research projects within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.project.update"),
        code="research.project.update",
        scope_category="institutional",
        description="Update non-terminal research project details within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.project.manage"),
        code="research.project.manage",
        scope_category="institutional",
        description=(
            "Submit, review, approve, activate, suspend, complete, reject, or cancel "
            "research projects within authorized scope."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.team.view"),
        code="research.team.view",
        scope_category="institutional",
        description="View research project team members within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.team.manage"),
        code="research.team.manage",
        scope_category="institutional",
        description="Assign, update, and deactivate research team members within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.proposal.view"),
        code="research.proposal.view",
        scope_category="institutional",
        description="View research proposals and researcher-visible feedback within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.proposal.submit"),
        code="research.proposal.submit",
        scope_category="institutional",
        description="Create, revise, and submit research proposals within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.proposal.review"),
        code="research.proposal.review",
        scope_category="institutional",
        description="Assign reviewers and record internal/applicant review feedback on proposals.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.proposal.decide"),
        code="research.proposal.decide",
        scope_category="institutional",
        description="Approve or reject reviewed research proposals with decision rationale.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.funding.view"),
        code="research.funding.view",
        scope_category="institutional",
        description="View research funding awards, allocations, and utilization records.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.funding.manage"),
        code="research.funding.manage",
        scope_category="institutional",
        description="Create and manage research funding awards and project allocations.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.milestone.view"),
        code="research.milestone.view",
        scope_category="institutional",
        description="View research project milestones and deliverable status.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.milestone.submit"),
        code="research.milestone.submit",
        scope_category="institutional",
        description="Update milestone progress and submit deliverables on authorized projects.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.milestone.manage"),
        code="research.milestone.manage",
        scope_category="institutional",
        description="Create milestones and review/approve/request revision on deliverables.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.publication.view"),
        code="research.publication.view",
        scope_category="institutional",
        description="View research outputs and publications within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.publication.manage"),
        code="research.publication.manage",
        scope_category="institutional",
        description="Register and update research outputs/publications within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.publication.verify"),
        code="research.publication.verify",
        scope_category="institutional",
        description="Verify or flag institutional research outputs via explicit review state.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "research.report.view"),
        code="research.report.view",
        scope_category="institutional",
        description="View institutional research reporting metrics and audit history.",
    ),
)

COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    PermissionDef(
        id=_stable_uuid("perm", "comms.announcement.view"),
        code="comms.announcement.view",
        scope_category="institutional",
        description=(
            "View published institutional announcements targeted to actor audience "
            "and authorized drafts."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "comms.announcement.manage"),
        code="comms.announcement.manage",
        scope_category="institutional",
        description="Create, edit, and submit announcements within authorized scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "comms.announcement.publish"),
        code="comms.announcement.publish",
        scope_category="institutional",
        description=(
            "Approve, schedule, publish, and archive announcements within authorized scope."
        ),
    ),
    PermissionDef(
        id=_stable_uuid("perm", "comms.announcement.audience.manage"),
        code="comms.announcement.audience.manage",
        scope_category="institutional",
        description="Configure department, role, and program announcement targeting rules.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "comms.notification.self"),
        code="comms.notification.self",
        scope_category="institutional",
        description="View own notification inbox, update read state, and manage own preferences.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "comms.notification.send"),
        code="comms.notification.send",
        scope_category="institutional",
        description="Dispatch or reconcile internal institutional notifications within scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.definition.view"),
        code="workflow.definition.view",
        scope_category="institutional",
        description="Inspect versioned institutional workflow definitions and approval steps.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.definition.manage"),
        code="workflow.definition.manage",
        scope_category="institutional",
        description="Create, version, activate, and deprecate institutional workflow definitions.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.task.view"),
        code="workflow.task.view",
        scope_category="institutional",
        description="View assigned workflow tasks, instances, and approval history.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.task.act"),
        code="workflow.task.act",
        scope_category="institutional",
        description="Approve, reject, return, resubmit, or cancel assigned workflow tasks.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.task.manage"),
        code="workflow.task.manage",
        scope_category="institutional",
        description="Manage workflow task deadlines and SLA escalations within permitted scope.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "workflow.report.view"),
        code="workflow.report.view",
        scope_category="institutional",
        description="View workflow backlog, turnaround, and escalation metrics.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "analytics.self.view"),
        code="analytics.self.view",
        scope_category="institutional",
        description="View self-scoped personal academic and operational metrics.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "analytics.department.view"),
        code="analytics.department.view",
        scope_category="institutional",
        description="View department-scoped operational analytics across authorized modules.",
    ),
    PermissionDef(
        id=_stable_uuid("perm", "analytics.institution.view"),
        code="analytics.institution.view",
        scope_category="institutional",
        description="View institution-wide operational analytics subject to module sensitivity.",
    ),
)

PERMISSION_CATALOG: tuple[PermissionDef, ...] = (
    *BASE_PERMISSION_CATALOG,
    *ACADEMIC_PERMISSION_CATALOG,
    *ADMISSIONS_PERMISSION_CATALOG,
    *SIS_PERMISSION_CATALOG,
    *ACADEMIC_REGISTRATION_PERMISSION_CATALOG,
    *ACADEMIC_TIMETABLE_PERMISSION_CATALOG,
    *ATTENDANCE_PERMISSION_CATALOG,
    *EXAMS_PERMISSION_CATALOG,
    *FINANCE_PERMISSION_CATALOG,
    *FINANCE_POLICY_PERMISSION_CATALOG,
    *HR_PERMISSION_CATALOG,
    *FACILITIES_PERMISSION_CATALOG,
    *PLACEMENT_PERMISSION_CATALOG,
    *STUDENT_SERVICES_PERMISSION_CATALOG,
    *RESEARCH_PERMISSION_CATALOG,
    *COMMS_WORKFLOW_ANALYTICS_PERMISSION_CATALOG,
)

ROLE_CATALOG: tuple[RoleDef, ...] = (
    RoleDef(
        id=_stable_uuid("role", RoleKey.PLATFORM_SUPER_ADMIN),
        key=RoleKey.PLATFORM_SUPER_ADMIN,
        name="Platform Super Administrator",
        scope_category="platform",
        max_scope=PermissionScope.PLATFORM,
        description=(
            "SaaS tenant registry and platform operations; zero default access to university data."
        ),
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.UNIVERSITY_ADMIN),
        key=RoleKey.UNIVERSITY_ADMIN,
        name="University Administrator",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description="Institution-wide governance, memberships, role assignments, and settings.",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.REGISTRAR),
        key=RoleKey.REGISTRAR,
        name="Registrar / Academic Administrator",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description=(
            "Institutional academic administration, membership onboarding, and audit oversight."
        ),
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.DEPARTMENT_HEAD),
        key=RoleKey.DEPARTMENT_HEAD,
        name="Department Head",
        scope_category="institutional",
        max_scope=PermissionScope.DEPARTMENT,
        description="Department-scoped management strictly bound to assigned department IDs.",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.FACULTY),
        key=RoleKey.FACULTY,
        name="Faculty Member",
        scope_category="institutional",
        max_scope=PermissionScope.COURSE,
        description="Faculty access scoped to assigned courses or departments.",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.EXAM_CONTROLLER),
        key=RoleKey.EXAM_CONTROLLER,
        name="Examination Controller",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description=(
            "Institutional examination governance, verification, approval, and publication."
        ),
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.FINANCE_STAFF),
        key=RoleKey.FINANCE_STAFF,
        name="Finance Officer",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description="Institutional finance governance (future M6 module permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.HR_STAFF),
        key=RoleKey.HR_STAFF,
        name="HR Officer",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description="Human resources governance (future M7 module permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.PLACEMENT_STAFF),
        key=RoleKey.PLACEMENT_STAFF,
        name="Placement Officer",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description="Career and placement coordination (future M9 module permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.STUDENT),
        key=RoleKey.STUDENT,
        name="Student",
        scope_category="institutional",
        max_scope=PermissionScope.SELF,
        description="Student institutional membership strictly scoped to self-owned resources.",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.PARENT_GUARDIAN),
        key=RoleKey.PARENT_GUARDIAN,
        name="Parent / Guardian",
        scope_category="institutional",
        max_scope=PermissionScope.ASSIGNED,
        description="Optional parent/guardian role scoped to assigned wards (future modules).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.LIBRARIAN),
        key=RoleKey.LIBRARIAN,
        name="Librarian",
        scope_category="institutional",
        max_scope=PermissionScope.CAMPUS,
        description="Library operations role (future M8 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.HOSTEL_WARDEN),
        key=RoleKey.HOSTEL_WARDEN,
        name="Hostel Warden",
        scope_category="institutional",
        max_scope=PermissionScope.CAMPUS,
        description="Hostel administration role (future M8 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.TRANSPORT_ADMIN),
        key=RoleKey.TRANSPORT_ADMIN,
        name="Transport Administrator",
        scope_category="institutional",
        max_scope=PermissionScope.CAMPUS,
        description="Campus transport role (future M8 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.LAB_MANAGER),
        key=RoleKey.LAB_MANAGER,
        name="Laboratory Manager",
        scope_category="institutional",
        max_scope=PermissionScope.DEPARTMENT,
        description="Laboratory equipment and booking role (future M8 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.RESEARCH_COORDINATOR),
        key=RoleKey.RESEARCH_COORDINATOR,
        name="Research Coordinator",
        scope_category="institutional",
        max_scope=PermissionScope.INSTITUTION,
        description="Research and IP administration role (future M11 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.STUDENT_SUPPORT_STAFF),
        key=RoleKey.STUDENT_SUPPORT_STAFF,
        name="Student Support Staff",
        scope_category="institutional",
        max_scope=PermissionScope.CAMPUS,
        description="Student helpdesk and welfare support role (future M10 permissions).",
    ),
    RoleDef(
        id=_stable_uuid("role", RoleKey.MAINTENANCE_STAFF),
        key=RoleKey.MAINTENANCE_STAFF,
        name="Maintenance Staff",
        scope_category="institutional",
        max_scope=PermissionScope.ASSIGNED,
        description="Campus maintenance work-order role (future M8 permissions).",
    ),
)

# Explicit least-privilege mappings for CampusOS-007 foundation permissions.
BASE_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.PLATFORM_SUPER_ADMIN: (
        "platform.tenant.view",
        "platform.tenant.manage",
        "platform.role.assign",
        "platform.audit.view",
        "role.view",
    ),
    RoleKey.UNIVERSITY_ADMIN: (
        "institution.view",
        "institution.manage",
        "membership.view",
        "membership.invite",
        "membership.approve",
        "membership.revoke",
        "role.view",
        "role.assign",
        "role.manage",
        "department.view",
        "department.manage",
        "audit.view",
    ),
    RoleKey.REGISTRAR: (
        "institution.view",
        "membership.view",
        "membership.invite",
        "membership.approve",
        "role.view",
        "department.view",
        "audit.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "institution.view",
        "membership.view",
        "role.view",
        "department.view",
        "department.manage",
        "course.resource.view",
    ),
    RoleKey.FACULTY: (
        "institution.view",
        "department.view",
        "course.resource.view",
    ),
    RoleKey.EXAM_CONTROLLER: ("institution.view", "department.view"),
    RoleKey.FINANCE_STAFF: ("institution.view", "department.view"),
    RoleKey.HR_STAFF: ("institution.view", "department.view"),
    RoleKey.PLACEMENT_STAFF: ("institution.view", "department.view"),
    RoleKey.STUDENT: ("institution.view", "student.self.view"),
    RoleKey.PARENT_GUARDIAN: ("institution.view",),
    RoleKey.LIBRARIAN: ("institution.view",),
    RoleKey.HOSTEL_WARDEN: ("institution.view",),
    RoleKey.TRANSPORT_ADMIN: ("institution.view",),
    RoleKey.LAB_MANAGER: ("institution.view", "department.view"),
    RoleKey.RESEARCH_COORDINATOR: ("institution.view", "department.view"),
    RoleKey.STUDENT_SUPPORT_STAFF: ("institution.view",),
    RoleKey.MAINTENANCE_STAFF: ("institution.view",),
}

ACADEMIC_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "academic.structure.view",
        "academic.year.manage",
        "academic.term.manage",
        "academic.program.view",
        "academic.program.manage",
        "academic.course.view",
        "academic.course.manage",
        "academic.curriculum.view",
        "academic.curriculum.manage",
    ),
    RoleKey.REGISTRAR: (
        "academic.structure.view",
        "academic.year.manage",
        "academic.term.manage",
        "academic.program.view",
        "academic.program.manage",
        "academic.course.view",
        "academic.course.manage",
        "academic.curriculum.view",
        "academic.curriculum.manage",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "academic.structure.view",
        "academic.program.view",
        "academic.program.manage",
        "academic.course.view",
        "academic.course.manage",
        "academic.curriculum.view",
        "academic.curriculum.manage",
    ),
    RoleKey.FACULTY: (
        "academic.structure.view",
        "academic.program.view",
        "academic.course.view",
        "academic.curriculum.view",
    ),
    RoleKey.EXAM_CONTROLLER: (
        "academic.structure.view",
        "academic.program.view",
        "academic.course.view",
        "academic.curriculum.view",
    ),
    RoleKey.LAB_MANAGER: (
        "academic.structure.view",
        "academic.course.view",
    ),
    RoleKey.RESEARCH_COORDINATOR: (
        "academic.structure.view",
        "academic.program.view",
        "academic.course.view",
    ),
    RoleKey.PLACEMENT_STAFF: (
        "academic.structure.view",
        "academic.program.view",
    ),
}

ADMISSIONS_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "admissions.cycle.view",
        "admissions.cycle.manage",
        "admissions.applicant.view",
        "admissions.applicant.manage",
        "admissions.application.view",
        "admissions.application.create",
        "admissions.application.review",
        "admissions.application.decide",
    ),
    RoleKey.REGISTRAR: (
        "admissions.cycle.view",
        "admissions.cycle.manage",
        "admissions.applicant.view",
        "admissions.applicant.manage",
        "admissions.application.view",
        "admissions.application.create",
        "admissions.application.review",
        "admissions.application.decide",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "admissions.cycle.view",
        "admissions.application.view",
        "admissions.application.review",
        "admissions.application.decide",
    ),
}

SIS_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "sis.student.view",
        "sis.student.convert",
        "sis.student.manage",
        "sis.academic.view",
        "sis.academic.manage",
    ),
    RoleKey.REGISTRAR: (
        "sis.student.view",
        "sis.student.convert",
        "sis.student.manage",
        "sis.academic.view",
        "sis.academic.manage",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "sis.student.view",
        "sis.student.convert",
        "sis.student.manage",
        "sis.academic.view",
        "sis.academic.manage",
    ),
}

ACADEMIC_REGISTRATION_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "academic.offering.view",
        "academic.offering.manage",
        "academic.section.view",
        "academic.section.manage",
        "academic.registration.view",
        "academic.registration.manage",
        "academic.registration.drop",
    ),
    RoleKey.REGISTRAR: (
        "academic.offering.view",
        "academic.offering.manage",
        "academic.section.view",
        "academic.section.manage",
        "academic.registration.view",
        "academic.registration.manage",
        "academic.registration.drop",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "academic.offering.view",
        "academic.offering.manage",
        "academic.section.view",
        "academic.section.manage",
        "academic.registration.view",
        "academic.registration.manage",
        "academic.registration.drop",
    ),
}

ACADEMIC_TIMETABLE_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "academic.room.view",
        "academic.room.manage",
        "academic.timetable.view",
        "academic.timetable.manage",
        "academic.timetable.review",
        "academic.timetable.approve",
        "academic.timetable.publish",
        "academic.timetable.conflict.view",
    ),
    RoleKey.REGISTRAR: (
        "academic.room.view",
        "academic.room.manage",
        "academic.timetable.view",
        "academic.timetable.manage",
        "academic.timetable.review",
        "academic.timetable.approve",
        "academic.timetable.publish",
        "academic.timetable.conflict.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "academic.room.view",
        "academic.room.manage",
        "academic.timetable.view",
        "academic.timetable.manage",
        "academic.timetable.review",
        "academic.timetable.approve",
        "academic.timetable.conflict.view",
    ),
}

ATTENDANCE_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.session.lock",
        "attendance.record.correct",
        "attendance.report.view",
    ),
    RoleKey.REGISTRAR: (
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.session.lock",
        "attendance.record.correct",
        "attendance.report.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.session.lock",
        "attendance.record.correct",
        "attendance.report.view",
    ),
    RoleKey.FACULTY: (
        "attendance.session.view",
        "attendance.session.create",
        "attendance.record.mark",
        "attendance.session.submit",
        "attendance.report.view",
    ),
    RoleKey.STUDENT: ("attendance.self.view",),
}

# Read-only academic/SIS lookup permissions needed by Exam Controller without granting
# unrelated write privileges or unauthorized attendance access.
# ("academic.structure.view", "academic.program.view", "academic.course.view",
# and "academic.curriculum.view" are already granted via ACADEMIC_ROLE_PERMISSION_MATRIX.)
EXAM_CONTROLLER_CROSS_MODULE_VIEWS: tuple[str, ...] = (
    "academic.offering.view",
    "academic.section.view",
    "academic.room.view",
    "academic.registration.view",
    "academic.timetable.view",
    "sis.student.view",
    "audit.view",
)

EXAMS_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "exams.cycle.view",
        "exams.cycle.manage",
        "exams.exam.view",
        "exams.exam.manage",
        "exams.schedule.manage",
        "exams.candidate.view",
        "exams.eligibility.evaluate",
        "exams.seating.manage",
        "exams.marks.enter",
        "exams.marks.verify",
        "exams.results.approve",
        "exams.results.publish",
        "exams.results.correct",
        "exams.reports.view",
    ),
    RoleKey.REGISTRAR: (
        "exams.cycle.view",
        "exams.cycle.manage",
        "exams.exam.view",
        "exams.exam.manage",
        "exams.schedule.manage",
        "exams.candidate.view",
        "exams.eligibility.evaluate",
        "exams.seating.manage",
        "exams.marks.enter",
        "exams.marks.verify",
        "exams.results.approve",
        "exams.results.publish",
        "exams.results.correct",
        "exams.reports.view",
    ),
    RoleKey.EXAM_CONTROLLER: (
        *EXAM_CONTROLLER_CROSS_MODULE_VIEWS,
        "exams.cycle.view",
        "exams.cycle.manage",
        "exams.exam.view",
        "exams.exam.manage",
        "exams.schedule.manage",
        "exams.candidate.view",
        "exams.eligibility.evaluate",
        "exams.seating.manage",
        "exams.marks.enter",
        "exams.marks.verify",
        "exams.results.approve",
        "exams.results.publish",
        "exams.results.correct",
        "exams.reports.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "exams.cycle.view",
        "exams.exam.view",
        "exams.exam.manage",
        "exams.schedule.manage",
        "exams.candidate.view",
        "exams.eligibility.evaluate",
        "exams.seating.manage",
        "exams.marks.enter",
        "exams.marks.verify",
        "exams.results.approve",
        "exams.reports.view",
    ),
    RoleKey.FACULTY: (
        "exams.cycle.view",
        "exams.exam.view",
        "exams.candidate.view",
        "exams.marks.enter",
        "exams.reports.view",
    ),
    RoleKey.STUDENT: ("exams.self.view",),
}

# Read-only academic/SIS lookup permissions needed by Finance Officers without granting
# write privileges on Academic, Admissions, SIS, Attendance, or Examination records.
FINANCE_STAFF_CROSS_MODULE_VIEWS: tuple[str, ...] = (
    "academic.structure.view",
    "academic.program.view",
    "sis.student.view",
    "sis.academic.view",
    "audit.view",
)

FINANCE_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "finance.category.view",
        "finance.category.manage",
        "finance.structure.view",
        "finance.structure.manage",
        "finance.assignment.view",
        "finance.assignment.manage",
        "finance.invoice.view",
        "finance.invoice.manage",
        "finance.invoice.issue",
        "finance.invoice.adjust",
        "finance.payment.view",
        "finance.payment.record",
        "finance.payment.verify",
        "finance.payment.reverse",
        "finance.receipt.view",
        "finance.report.view",
    ),
    RoleKey.FINANCE_STAFF: (
        *FINANCE_STAFF_CROSS_MODULE_VIEWS,
        "finance.category.view",
        "finance.category.manage",
        "finance.structure.view",
        "finance.structure.manage",
        "finance.assignment.view",
        "finance.assignment.manage",
        "finance.invoice.view",
        "finance.invoice.manage",
        "finance.invoice.issue",
        "finance.invoice.adjust",
        "finance.payment.view",
        "finance.payment.record",
        "finance.payment.verify",
        "finance.payment.reverse",
        "finance.receipt.view",
        "finance.report.view",
    ),
    RoleKey.REGISTRAR: (
        "finance.category.view",
        "finance.structure.view",
        "finance.assignment.view",
        "finance.invoice.view",
        "finance.payment.view",
        "finance.receipt.view",
        "finance.report.view",
    ),
    RoleKey.STUDENT: ("finance.self.view",),
}

FINANCE_POLICY_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: ("finance.policy.manage",),
}

HR_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "hr.employee.view",
        "hr.employee.create",
        "hr.employee.manage",
        "hr.employee.status.manage",
        "hr.employee.history.view",
        "hr.faculty.view",
        "hr.faculty.manage",
        "hr.department.assignment.manage",
        "hr.report.view",
    ),
    RoleKey.HR_STAFF: (
        "hr.employee.view",
        "hr.employee.create",
        "hr.employee.manage",
        "hr.employee.status.manage",
        "hr.employee.history.view",
        "hr.faculty.view",
        "hr.faculty.manage",
        "hr.department.assignment.manage",
        "hr.report.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "hr.employee.view",
        "hr.employee.history.view",
        "hr.faculty.view",
        "hr.faculty.manage",
        "hr.report.view",
    ),
    RoleKey.REGISTRAR: ("hr.faculty.view",),
    RoleKey.FACULTY: ("hr.self.view",),
}

FACILITIES_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "facilities.campus.view",
        "facilities.campus.manage",
        "facilities.building.view",
        "facilities.building.manage",
        "facilities.room.view",
        "facilities.room.manage",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    ),
    RoleKey.LAB_MANAGER: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.room.manage",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    ),
    RoleKey.MAINTENANCE_STAFF: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.asset.view",
        "facilities.asset.manage",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.maintenance.manage",
        "facilities.report.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.asset.view",
        "facilities.maintenance.view",
        "facilities.maintenance.create",
        "facilities.report.view",
    ),
    RoleKey.REGISTRAR: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.report.view",
    ),
    RoleKey.EXAM_CONTROLLER: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.report.view",
    ),
    RoleKey.FACULTY: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.maintenance.create",
    ),
    RoleKey.STUDENT: (
        "facilities.campus.view",
        "facilities.building.view",
        "facilities.room.view",
        "facilities.maintenance.create",
    ),
}

# Read-only cross-module views required by Placement Staff for authoritative SIS/Exam eligibility.
PLACEMENT_STAFF_CROSS_MODULE_VIEWS: tuple[str, ...] = (
    "academic.course.view",
    "sis.student.view",
    "sis.academic.view",
    "exams.cycle.view",
    "exams.exam.view",
    "exams.reports.view",
    "audit.view",
)

PLACEMENT_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "placement.employer.view",
        "placement.employer.contact.view",
        "placement.employer.manage",
        "placement.opportunity.view",
        "placement.opportunity.manage",
        "placement.drive.view",
        "placement.drive.manage",
        "placement.eligibility.evaluate",
        "placement.application.view",
        "placement.application.review",
        "placement.interview.manage",
        "placement.offer.manage",
        "placement.outcome.verify",
        "placement.report.view",
    ),
    RoleKey.PLACEMENT_STAFF: (
        *PLACEMENT_STAFF_CROSS_MODULE_VIEWS,
        "placement.employer.view",
        "placement.employer.contact.view",
        "placement.employer.manage",
        "placement.opportunity.view",
        "placement.opportunity.manage",
        "placement.drive.view",
        "placement.drive.manage",
        "placement.eligibility.evaluate",
        "placement.application.view",
        "placement.application.review",
        "placement.interview.manage",
        "placement.offer.manage",
        "placement.outcome.verify",
        "placement.report.view",
    ),
    RoleKey.REGISTRAR: (
        "placement.employer.view",
        "placement.opportunity.view",
        "placement.drive.view",
        "placement.application.view",
        "placement.outcome.verify",
        "placement.report.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "placement.employer.view",
        "placement.opportunity.view",
        "placement.drive.view",
        "placement.eligibility.evaluate",
        "placement.application.view",
        "placement.report.view",
    ),
    RoleKey.FACULTY: (
        "placement.opportunity.view",
        "placement.drive.view",
    ),
    RoleKey.STUDENT: (
        "placement.self.view",
        "placement.self.apply",
    ),
}

STUDENT_SERVICES_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "student_service.category.view",
        "student_service.category.manage",
        "student_service.request.view",
        "student_service.request.assign",
        "student_service.request.manage",
        "student_service.request.respond",
        "student_service.request.internal_note",
        "student_service.report.view",
    ),
    RoleKey.STUDENT_SUPPORT_STAFF: (
        "student_service.category.view",
        "student_service.category.manage",
        "student_service.request.view",
        "student_service.request.assign",
        "student_service.request.manage",
        "student_service.request.respond",
        "student_service.request.internal_note",
        "student_service.report.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "student_service.category.view",
        "student_service.request.view",
        "student_service.request.assign",
        "student_service.request.manage",
        "student_service.request.respond",
        "student_service.request.internal_note",
        "student_service.report.view",
    ),
    RoleKey.REGISTRAR: (
        "student_service.category.view",
        "student_service.request.view",
        "student_service.report.view",
    ),
    RoleKey.FACULTY: ("student_service.category.view",),
    RoleKey.STUDENT: (
        "student_service.category.view",
        "student_service.self.view",
        "student_service.self.create",
        "student_service.self.update",
    ),
}

RESEARCH_ALL_PERMISSIONS: tuple[str, ...] = (
    "research.project.view",
    "research.project.create",
    "research.project.update",
    "research.project.manage",
    "research.team.view",
    "research.team.manage",
    "research.proposal.view",
    "research.proposal.submit",
    "research.proposal.review",
    "research.proposal.decide",
    "research.funding.view",
    "research.funding.manage",
    "research.milestone.view",
    "research.milestone.submit",
    "research.milestone.manage",
    "research.publication.view",
    "research.publication.manage",
    "research.publication.verify",
    "research.report.view",
)

RESEARCH_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: RESEARCH_ALL_PERMISSIONS,
    RoleKey.RESEARCH_COORDINATOR: (
        "audit.view",
        *RESEARCH_ALL_PERMISSIONS,
    ),
    RoleKey.DEPARTMENT_HEAD: RESEARCH_ALL_PERMISSIONS,
    RoleKey.FACULTY: (
        "research.project.view",
        "research.project.create",
        "research.project.update",
        "research.team.view",
        "research.proposal.view",
        "research.proposal.submit",
        "research.funding.view",
        "research.milestone.view",
        "research.milestone.submit",
        "research.publication.view",
        "research.publication.manage",
    ),
    RoleKey.STUDENT: (
        "research.project.view",
        "research.team.view",
        "research.proposal.view",
        "research.milestone.view",
        "research.publication.view",
    ),
    RoleKey.FINANCE_STAFF: ("research.funding.view",),
}

COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    RoleKey.UNIVERSITY_ADMIN: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.announcement.publish",
        "comms.announcement.audience.manage",
        "comms.notification.self",
        "comms.notification.send",
        "workflow.definition.view",
        "workflow.definition.manage",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.task.manage",
        "workflow.report.view",
        "analytics.department.view",
        "analytics.institution.view",
    ),
    RoleKey.REGISTRAR: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.announcement.publish",
        "comms.announcement.audience.manage",
        "comms.notification.self",
        "comms.notification.send",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.task.manage",
        "workflow.report.view",
        "analytics.department.view",
        "analytics.institution.view",
    ),
    RoleKey.DEPARTMENT_HEAD: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.announcement.publish",
        "comms.announcement.audience.manage",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.task.manage",
        "workflow.report.view",
        "analytics.department.view",
    ),
    RoleKey.FACULTY: (
        "comms.announcement.view",
        "comms.notification.self",
        "workflow.task.view",
        "workflow.task.act",
        "analytics.self.view",
    ),
    RoleKey.EXAM_CONTROLLER: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.report.view",
        "analytics.department.view",
        "analytics.institution.view",
    ),
    RoleKey.FINANCE_STAFF: (
        "comms.announcement.view",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.report.view",
        "analytics.institution.view",
    ),
    RoleKey.HR_STAFF: (
        "comms.announcement.view",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.report.view",
        "analytics.institution.view",
    ),
    RoleKey.PLACEMENT_STAFF: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "analytics.institution.view",
    ),
    RoleKey.STUDENT_SUPPORT_STAFF: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "analytics.institution.view",
    ),
    RoleKey.RESEARCH_COORDINATOR: (
        "comms.announcement.view",
        "comms.announcement.manage",
        "comms.notification.self",
        "workflow.definition.view",
        "workflow.task.view",
        "workflow.task.act",
        "workflow.report.view",
        "analytics.institution.view",
    ),
    RoleKey.MAINTENANCE_STAFF: (
        "comms.announcement.view",
        "comms.notification.self",
        "workflow.task.view",
        "analytics.self.view",
    ),
    RoleKey.STUDENT: (
        "comms.announcement.view",
        "comms.notification.self",
        "analytics.self.view",
    ),
    RoleKey.PARENT_GUARDIAN: (
        "comms.announcement.view",
        "comms.notification.self",
    ),
    RoleKey.LIBRARIAN: (
        "comms.announcement.view",
        "comms.notification.self",
    ),
    RoleKey.HOSTEL_WARDEN: (
        "comms.announcement.view",
        "comms.notification.self",
    ),
    RoleKey.TRANSPORT_ADMIN: (
        "comms.announcement.view",
        "comms.notification.self",
    ),
    RoleKey.LAB_MANAGER: (
        "comms.announcement.view",
        "comms.notification.self",
    ),
}

ROLE_PERMISSION_MATRIX: dict[RoleKey, tuple[str, ...]] = {
    rk: (
        *BASE_ROLE_PERMISSION_MATRIX[rk],
        *ACADEMIC_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *ADMISSIONS_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *SIS_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *ACADEMIC_REGISTRATION_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *ACADEMIC_TIMETABLE_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *ATTENDANCE_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *EXAMS_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *FINANCE_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *FINANCE_POLICY_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *HR_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *FACILITIES_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *PLACEMENT_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *STUDENT_SERVICES_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *RESEARCH_ROLE_PERMISSION_MATRIX.get(rk, ()),
        *COMMS_WORKFLOW_ANALYTICS_ROLE_PERMISSION_MATRIX.get(rk, ()),
    )
    for rk in BASE_ROLE_PERMISSION_MATRIX
}

PERM_BY_CODE: dict[str, PermissionDef] = {p.code: p for p in PERMISSION_CATALOG}
ROLE_BY_KEY: dict[RoleKey, RoleDef] = {r.key: r for r in ROLE_CATALOG}
