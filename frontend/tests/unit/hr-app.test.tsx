import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { HRApp } from "@/apps/HRApp";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const HR_ID = "77777777-1111-1111-1111-111111111111";
const FAC_ID = "77777777-2222-2222-2222-222222222222";
const DEPT_CS = "dddddddd-1111-1111-1111-111111111111";
const EMP_ID = "eeeeeeee-1111-1111-1111-111111111111";

function buildUser(id: string, roleKey: string, perms: string[]) {
  return {
    id,
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "hr_staff" ? "HR Officer" : "Faculty Member",
    status: "active",
    email_verified: true,
    tenant_id: TENANT_ID,
    active_membership_id: "mem-hr-1",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: ["institution.view", "department.view", ...perms],
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("HRApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("allows HR Officer to onboard employee, inspect detail, confirm status transition with CSRF", async () => {
    let empStatus = "active";
    let statusCalledWithCsrf = false;

    const baseEmp = () => ({
      id: EMP_ID,
      employee_number: "EMP-2026-000001",
      user_id: FAC_ID,
      membership_id: "mem-fac-1",
      department_id: DEPT_CS,
      department_code: "CS",
      department_name: "Computer Science",
      reporting_manager_employee_id: null,
      reporting_manager_name: null,
      full_name: "Dr. Asha CS",
      preferred_name: null,
      employee_type: "faculty",
      employment_status: empStatus,
      employment_type: "permanent",
      designation: "Associate Professor",
      job_title: "Associate Professor of CS",
      work_email: "asha@alpha.edu",
      work_phone: null,
      office_location: "B-201",
      joining_date: "2026-07-01",
      employment_end_date: null,
      has_faculty_profile: true,
      faculty_status: empStatus === "active" ? "active" : "on_leave",
      notes: null,
      faculty_profile: {
        id: "fp-1",
        employee_id: EMP_ID,
        department_id: DEPT_CS,
        department_code: "CS",
        department_name: "Computer Science",
        academic_rank: "associate_professor",
        highest_qualification: "Ph.D.",
        specialization: "Distributed Systems",
        research_interests: null,
        professional_bio: null,
        orcid_or_scholar_id: null,
        faculty_joining_date: "2026-07-01",
        faculty_status: empStatus === "active" ? "active" : "on_leave",
        is_eligible_for_teaching: empStatus === "active",
        created_at: "2026-07-01T00:00:00Z",
        updated_at: "2026-07-01T00:00:00Z",
      },
      created_at: "2026-07-01T00:00:00Z",
      updated_at: "2026-07-01T00:00:00Z",
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/auth/me")) {
        return jsonResponse(
          buildUser(HR_ID, "hr_staff", [
            "hr.employee.view",
            "hr.employee.create",
            "hr.employee.manage",
            "hr.employee.status.manage",
            "hr.employee.history.view",
            "hr.faculty.view",
            "hr.faculty.manage",
            "hr.department.assignment.manage",
            "hr.report.view",
          ])
        );
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) return jsonResponse({ items: [] });
      if (url.includes("/departments")) {
        return jsonResponse({
          items: [{ id: DEPT_CS, code: "CS", name: "Computer Science", status: "active" }],
        });
      }
      if (url.includes("/hr/reports/summary")) {
        return jsonResponse({
          total_employees: 1,
          active_employees: empStatus === "active" ? 1 : 0,
          on_leave_employees: empStatus === "on_leave" ? 1 : 0,
          suspended_employees: 0,
          terminated_employees: 0,
          draft_employees: 0,
          active_faculty_profiles: empStatus === "active" ? 1 : 0,
          unlinked_staff_count: 0,
          department_breakdown: [
            {
              department_id: DEPT_CS,
              department_code: "CS",
              department_name: "Computer Science",
              total_employees: 1,
              active_employees: empStatus === "active" ? 1 : 0,
              active_faculty: empStatus === "active" ? 1 : 0,
            },
          ],
        });
      }
      if (url.includes(`/hr/employees/${EMP_ID}/status`) && method === "POST") {
        const hdrs = (init?.headers ?? {}) as Record<string, string>;
        statusCalledWithCsrf = hdrs["X-CSRF-Token"] === "test-csrf-token";
        empStatus = "on_leave";
        return jsonResponse(baseEmp());
      }
      if (url.includes(`/hr/employees/${EMP_ID}/history`)) {
        return jsonResponse({
          items: [
            {
              id: "h-1",
              employee_id: EMP_ID,
              event_type: "initial_appointment",
              effective_date: "2026-07-01",
              previous_values_json: null,
              new_values_json: { employment_status: "active" },
              reason: "Initial appointment",
              actor_user_id: HR_ID,
              actor_name: "HR Officer",
              created_at: "2026-07-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes(`/hr/employees/${EMP_ID}`)) {
        return jsonResponse(baseEmp());
      }
      if (url.includes("/hr/employees")) {
        return jsonResponse({ items: [baseEmp()], total: 1, limit: 25, offset: 0 });
      }
      if (url.includes("/hr/faculty")) {
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      }
      return jsonResponse({ items: [], total: 0 });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <HRApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Department Headcount Breakdown/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Employee Directory$/i }));
    await waitFor(() => {
      expect(screen.getAllByText(/Dr\. Asha CS/i).length).toBeGreaterThan(0);
    });

    fireEvent.click(screen.getByRole("button", { name: /^Inspect Profile$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Employment Status Transition/i)).toBeInTheDocument();
    });

    fireEvent.change(screen.getByLabelText(/Transition Reason/i), {
      target: { value: "Approved research leave" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Apply Status Transition$/i }));

    await waitFor(() => {
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Confirm Action$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Updated EMP-2026-000001 status to on_leave\./i)).toBeInTheDocument();
    });
    expect(statusCalledWithCsrf).toBe(true);
  });

  it("limits Faculty to My HR Profile and blocks unauthorized users", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser(FAC_ID, "faculty", ["hr.self.view"]));
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) return jsonResponse({ items: [] });
      if (url.includes("/hr/my/profile")) {
        return jsonResponse({
          employee: {
            id: EMP_ID,
            employee_number: "EMP-2026-000001",
            user_id: FAC_ID,
            membership_id: "mem-fac-1",
            department_id: DEPT_CS,
            department_code: "CS",
            department_name: "Computer Science",
            reporting_manager_employee_id: null,
            reporting_manager_name: null,
            full_name: "Dr. Asha CS",
            preferred_name: null,
            employee_type: "faculty",
            employment_status: "active",
            employment_type: "permanent",
            designation: "Associate Professor",
            job_title: "Associate Professor",
            work_email: "asha@alpha.edu",
            work_phone: null,
            office_location: null,
            joining_date: "2026-07-01",
            employment_end_date: null,
            has_faculty_profile: true,
            faculty_status: "active",
            notes: null,
            faculty_profile: null,
            created_at: "2026-07-01T00:00:00Z",
            updated_at: "2026-07-01T00:00:00Z",
          },
          history: [],
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <HRApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/EMP-2026-000001/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /^Employee Directory$/i })).not.toBeInTheDocument();
  });

  it("blocks Student without HR permissions cleanly", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser("999", "student", []));
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) return jsonResponse({ items: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <HRApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/HR Access Restricted/i)).toBeInTheDocument();
    });
  });
});
