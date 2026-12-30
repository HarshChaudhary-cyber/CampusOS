import {
  AuthBoundaryNotice,
  DemoPersonaConfig,
  DemoPersonaId,
  WorkspaceId,
} from "@/types/desktop";

/**
 * Explicit boundary marker:
 * CAMPUSOS-004 does NOT implement real login or university database queries.
 * All persona layouts below are demonstration-only previews.
 */
export const AUTH_BOUNDARY_NOTICE: AuthBoundaryNotice = {
  authenticated: false,
  note: "Module Preview Data — Global user identity is verified by the backend; institutional tenant memberships, university RBAC, and business module records are scheduled for upcoming milestones.",
};

export const WORKSPACES: { id: WorkspaceId; description: string }[] = [
  { id: "General", description: "Entry overview, notices & preferences" },
  { id: "Academics", description: "Curriculum, timetables, SIS & attendance" },
  { id: "Examinations", description: "Exam cycles, eligibility & moderation" },
  { id: "Finance", description: "Student fee sub-ledger & exports" },
  { id: "Reports", description: "Institutional metrics & audit readiness" },
];

export const DEMO_PERSONAS: Record<DemoPersonaId, DemoPersonaConfig> = {
  student: {
    id: "student",
    label: "Student (Demo)",
    displayName: "Demo Student Workspace",
    subtitle: "Sample UG Engineering Layout · Not an authenticated session",
    defaultWorkspace: "General",
    pinnedModules: [
      "overview",
      "admissions",
      "academics",
      "attendance",
      "examinations",
      "finance",
      "hr",
      "facilities",
      "placement",
      "student_services",
      "research",
      "communications",
    ],
    summaryCards: [
      {
        label: "Sample Schedule",
        value: "3 Classes Today",
        hint: "CS301, CS303, CS305L (Demo)",
        targetModule: "academics",
      },
      {
        label: "Sample Attendance",
        value: "83.3% Overall",
        hint: "Threshold check preview",
        targetModule: "attendance",
      },
      {
        label: "Sample Notices",
        value: "2 Active Circulars",
        hint: "Institutional communications boundary",
        targetModule: "communications",
      },
    ],
    quickTasks: [
      {
        title: "Open Sample Academic Workspace",
        detail: "Preview future Course Registration & Timetable module route.",
        targetModule: "academics",
      },
      {
        title: "Open Sample Attendance Foundation",
        detail: "Preview attendance module boundary (M4).",
        targetModule: "attendance",
      },
    ],
  },
  faculty: {
    id: "faculty",
    label: "Faculty (Demo)",
    displayName: "Demo Faculty Workspace",
    subtitle: "Sample Teaching & Roster Layout · Not an authenticated session",
    defaultWorkspace: "Academics",
    pinnedModules: [
      "overview",
      "academics",
      "attendance",
      "examinations",
      "hr",
      "facilities",
      "placement",
      "student_services",
      "research",
      "communications",
    ],
    summaryCards: [
      {
        label: "Assigned Sections (Demo)",
        value: "2 Course Sections",
        hint: "Scope: Course / Section",
        targetModule: "academics",
      },
      {
        label: "Attendance Marking (Demo)",
        value: "Session Ready",
        hint: "Maker-checker post-lock workflow planned",
        targetModule: "attendance",
      },
      {
        label: "Assessment Window (Demo)",
        value: "Draft Stage",
        hint: "Strict Exam Controller publish gate",
        targetModule: "examinations",
      },
    ],
    quickTasks: [
      {
        title: "Open Academic Schedule Route",
        detail: "Review timetable & section allocation boundary (M3).",
        targetModule: "academics",
      },
      {
        title: "Open Attendance Module Foundation",
        detail: "Review session marking module boundary (M4).",
        targetModule: "attendance",
      },
    ],
  },
  admin: {
    id: "admin",
    label: "University Admin (Demo)",
    displayName: "Demo University Admin Workspace",
    subtitle: "Sample Institutional Governance Layout · Not an authenticated session",
    defaultWorkspace: "Academics",
    pinnedModules: [
      "overview",
      "admissions",
      "sis",
      "academics",
      "finance",
      "hr",
      "facilities",
      "placement",
      "student_services",
      "research",
      "communications",
    ],
    summaryCards: [
      {
        label: "Tenant Boundary",
        value: "Foundation Ready",
        hint: "RLS & tenant roles pending next milestone",
        targetModule: "sis",
      },
      {
        label: "Admissions & SIS (Demo)",
        value: "Vertical Slice R1",
        hint: "Single-entry applicant promotion planned",
        targetModule: "admissions",
      },
      {
        label: "Finance Sub-Ledger (Demo)",
        value: "Export Boundary",
        hint: "TallyPrime/Zoho integration planned",
        targetModule: "finance",
      },
    ],
    quickTasks: [
      {
        title: "Inspect Admissions Module Route",
        detail: "Planned intake & document quarantine module (M1).",
        targetModule: "admissions",
      },
      {
        title: "Inspect SIS Module Route",
        detail: "Canonical student master boundary (M2).",
        targetModule: "sis",
      },
    ],
  },
};
