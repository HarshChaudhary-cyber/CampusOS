import { AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, ModuleKey, ModuleManifest } from "@/types/desktop";

export const MODULE_REGISTRY: ModuleManifest[] = [
  {
    id: "overview",
    title: "CampusOS Workspace Overview",
    shortTitle: "Overview",
    routeSlug: "overview",
    workspace: "General",
    category: "Workspace",
    description:
      "Authenticated workspace overview showing active institutional context and API readiness.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
  },
  {
    id: "access",
    title: "Institutions & Access Control",
    shortTitle: "Institutions",
    routeSlug: "access",
    workspace: "General",
    category: "Workspace",
    description:
      "Switch active university memberships, accept invitations, and manage scoped RBAC roles.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
  },
  {
    id: "account",
    title: "Account & Security",
    shortTitle: "Account",
    routeSlug: "account",
    workspace: "General",
    category: "Workspace",
    description:
      "Global identity summary, Argon2id password change, and active server-side session revocation.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
  },
  {
    id: "admissions",
    title: "Admissions & Enrollment (M1)",
    shortTitle: "Admissions",
    routeSlug: "admissions",
    workspace: "Academics",
    category: "Academic Core",
    description:
      "Admission cycles, application-window governance, applicant directory, and review workflows.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "admissions.cycle.view",
      "admissions.applicant.view",
      "admissions.application.view",
    ],
  },
  {
    id: "sis",
    title: "Student Information System (M2)",
    shortTitle: "SIS",
    routeSlug: "sis",
    workspace: "Academics",
    category: "Academic Core",
    description:
      "Canonical student directory, approved admission conversions, student profiles, and academic associations.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: ["sis.student.view", "sis.academic.view"],
  },
  {
    id: "academics",
    title: "Academic Management (M3)",
    shortTitle: "Academics",
    routeSlug: "academics",
    workspace: "Academics",
    category: "Academic Core",
    description:
      "Academic years, terms, degree programs, course catalog, curricula, course offerings, sections, student registration, and timetables.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "academic.structure.view",
      "academic.program.view",
      "academic.course.view",
      "academic.curriculum.view",
      "academic.offering.view",
      "academic.section.view",
      "academic.registration.view",
      "academic.timetable.view",
      "academic.room.view",
    ],
  },
  {
    id: "attendance",
    title: "Attendance Management",
    shortTitle: "Attendance",
    routeSlug: "attendance",
    workspace: "Academics",
    category: "Academic Core",
    description:
      "Scheduled class attendance sessions, roster marking, submission, locking, and audited corrections.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: ["attendance.session.view", "attendance.report.view", "attendance.self.view"],
  },
  {
    id: "examinations",
    title: "Examinations & Results",
    shortTitle: "Exams",
    routeSlug: "examinations",
    workspace: "Examinations",
    category: "Operations & Finance",
    description:
      "Examination cycles, room scheduling and conflicts, eligibility, seating, marks verification, and published results.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "exams.cycle.view",
      "exams.exam.view",
      "exams.candidate.view",
      "exams.reports.view",
      "exams.self.view",
    ],
  },
  {
    id: "finance",
    title: "Finance & Fees Management",
    shortTitle: "Finance",
    routeSlug: "finance",
    workspace: "Finance",
    category: "Operations & Finance",
    description:
      "Fee categories, fee structures, student assignments, invoices, verified payments, receipts, and statements.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "admin"],
    requiredPermissions: [
      "finance.category.view",
      "finance.structure.view",
      "finance.assignment.view",
      "finance.invoice.view",
      "finance.payment.view",
      "finance.receipt.view",
      "finance.report.view",
      "finance.self.view",
    ],
  },
  {
    id: "hr",
    title: "Faculty & HR Management",
    shortTitle: "Faculty & HR",
    routeSlug: "hr",
    workspace: "General",
    category: "Operations & Finance",
    description:
      "Institutional employee records, faculty academic profiles, department transfers, employment history, and academic eligibility.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "hr.employee.view",
      "hr.faculty.view",
      "hr.report.view",
      "hr.self.view",
    ],
  },
  {
    id: "facilities",
    title: "Campus Facilities & Maintenance",
    shortTitle: "Facilities",
    routeSlug: "facilities",
    workspace: "General",
    category: "Operations & Finance",
    description:
      "Campuses, buildings, floors, physical rooms linked with academic scheduling, equipment assets, and maintenance work orders.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "facilities.campus.view",
      "facilities.building.view",
      "facilities.room.view",
      "facilities.asset.view",
      "facilities.maintenance.view",
      "facilities.maintenance.create",
      "facilities.report.view",
    ],
  },
  {
    id: "placement",
    title: "Placement & Career Management",
    shortTitle: "Placement",
    routeSlug: "placement",
    workspace: "General",
    category: "Operations & Finance",
    description:
      "Partner employers, job and internship postings, placement drives, eligibility evaluation, interviews, offers, and verified outcomes.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "placement.employer.view",
      "placement.opportunity.view",
      "placement.drive.view",
      "placement.application.view",
      "placement.report.view",
      "placement.self.view",
    ],
  },
  {
    id: "student_services",
    title: "Student Services & Support",
    shortTitle: "Support",
    routeSlug: "student-services",
    workspace: "General",
    category: "Operations & Finance",
    description:
      "Student helpdesk tickets, service request categories, staff triage, departmental assignment, public replies, internal notes, and resolution tracking.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "student_service.category.view",
      "student_service.request.view",
      "student_service.report.view",
      "student_service.self.view",
    ],
  },
  {
    id: "research",
    title: "Research & Institutional Development",
    shortTitle: "Research",
    routeSlug: "research",
    workspace: "General",
    category: "Academic Core",
    description:
      "Research projects, team memberships, grant proposals and institutional review, funding awards, milestones, publications, and institutional reporting.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "research.project.view",
      "research.proposal.view",
      "research.funding.view",
      "research.milestone.view",
      "research.publication.view",
      "research.report.view",
    ],
  },
  {
    id: "communications",
    title: "Communication, Workflows & Analytics",
    shortTitle: "Comms & Analytics",
    routeSlug: "communications",
    workspace: "Reports",
    category: "Operations & Finance",
    description:
      "Institutional announcements, notification inbox & preferences, maker-checker approval workflows, and role-authorized analytics.",
    implementedInFoundation: true,
    demoVisibleTo: ["student", "faculty", "admin"],
    requiredPermissions: [
      "comms.announcement.view",
      "comms.notification.self",
      "workflow.definition.view",
      "workflow.task.view",
      "analytics.self.view",
      "analytics.department.view",
      "analytics.institution.view",
    ],
  },
];

export function getModuleByKey(key: ModuleKey): ModuleManifest | undefined {
  return MODULE_REGISTRY.find((m) => m.id === key);
}

export function getModuleBySlug(slug: string): ModuleManifest | undefined {
  return MODULE_REGISTRY.find((m) => m.routeSlug === slug);
}

/**
 * Combine active institutional and platform permissions evaluated for UI visibility.
 * Backend endpoints still enforce authorization and row-level isolation authoritatively.
 */
export function getUserEffectivePermissions(user: AuthUserResponse | null): string[] {
  if (!user) return [];
  return Array.from(
    new Set([...(user.effective_permissions ?? []), ...(user.platform_permissions ?? [])])
  );
}

/**
 * Usability-only navigation visibility filter; backend enforces every permission independently.
 */
export function isModuleVisibleForPermissions(
  mod: ModuleManifest,
  effectivePermissions: string[]
): boolean {
  if (!mod.requiredPermissions || mod.requiredPermissions.length === 0) {
    return true;
  }
  return mod.requiredPermissions.some((perm) => effectivePermissions.includes(perm));
}

/**
 * Resolve visible modules using actual authenticated permissions when signed in,
 * falling back to explicit demonstration persona configuration only when unauthenticated.
 */
export function getVisibleModules({
  user,
  persona,
}: {
  user: AuthUserResponse | null;
  persona?: DemoPersonaConfig;
}): ModuleManifest[] {
  if (user) {
    const perms = getUserEffectivePermissions(user);
    return MODULE_REGISTRY.filter((mod) => isModuleVisibleForPermissions(mod, perms));
  }
  if (persona) {
    return MODULE_REGISTRY.filter((mod) => mod.demoVisibleTo.includes(persona.id));
  }
  return MODULE_REGISTRY;
}
