import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { SisApp } from "@/apps/SisApp";

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

const TENANT_ALPHA = "11111111-1111-1111-1111-111111111111";
const TENANT_BETA = "22222222-2222-2222-2222-222222222222";
const USER_ID = "33333333-3333-3333-3333-333333333333";
const STUDENT_ID = "44444444-4444-4444-4444-444444444444";
const PROG_ID = "55555555-5555-5555-5555-555555555555";
const DEPT_ID = "66666666-6666-6666-6666-666666666666";
const YEAR_ID = "77777777-7777-7777-7777-777777777777";
const ASSOC_ID = "88888888-8888-8888-8888-888888888888";

const SAMPLE_STUDENT_SUMMARY = {
  id: STUDENT_ID,
  tenant_id: TENANT_ALPHA,
  student_number: "STU-2027-000001",
  full_name: "Ananya Rao",
  preferred_name: null,
  status: "enrolled",
  enrolled_at: "2027-02-01T10:00:00Z",
  program_id: PROG_ID,
  program_code: "BTCSE",
  program_name: "B.Tech Computer Science",
  department_id: DEPT_ID,
  department_code: "CS",
  department_name: "Computer Science",
  academic_year_id: YEAR_ID,
  academic_year_code: "AY27",
  cohort_label: "AY27",
  academic_status: "active",
  created_at: "2027-02-01T10:00:00Z",
  updated_at: "2027-02-01T10:00:00Z",
};

const SAMPLE_STUDENT_DETAIL = {
  ...SAMPLE_STUDENT_SUMMARY,
  admission_application_id: "99999999-9999-9999-9999-999999999999",
  application_number: "ADM-LIVE27-000001",
  cycle_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
  cycle_code: "LIVE27",
  cycle_name: "Live 2027",
  applicant_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
  user_id: null,
  institutional_email: "ananya@alpha.edu",
  phone_number: "+919822211223",
  emergency_contact_name: "Kiran Rao",
  emergency_contact_phone: "+919800000000",
  created_by_user_id: USER_ID,
  updated_by_user_id: USER_ID,
  academic_associations: [
    {
      id: ASSOC_ID,
      student_id: STUDENT_ID,
      department_id: DEPT_ID,
      department_code: "CS",
      department_name: "Computer Science",
      program_id: PROG_ID,
      program_code: "BTCSE",
      program_name: "B.Tech Computer Science",
      academic_year_id: YEAR_ID,
      academic_year_code: "AY27",
      academic_year_name: "Academic Year 2027-28",
      academic_term_id: null,
      academic_term_code: null,
      academic_term_name: null,
      cohort_label: "AY27",
      academic_status: "active",
      is_primary: true,
      effective_from: "2027-02-01",
      notes: "Initial cohort enrollment",
      created_at: "2027-02-01T10:00:00Z",
      updated_at: "2027-02-01T10:00:00Z",
    },
  ],
};

function stubPolicyAndMe(
  meBody: unknown,
  extraHandler?: (url: string, init?: RequestInit) => Promise<Response>
) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith("/auth/policy")) {
      return jsonResponse({
        allow_self_registration: true,
        require_email_verification: false,
        oidc_configured: false,
        oidc_providers: [],
      });
    }
    if (url.endsWith("/auth/me")) {
      if (meBody === null) return jsonResponse({ detail: "Not authenticated" }, 401);
      return jsonResponse(meBody);
    }
    if (url.endsWith("/memberships")) {
      return jsonResponse({ items: [] });
    }
    if (extraHandler) {
      return extraHandler(url, init);
    }
    return jsonResponse({ detail: `Unhandled ${url}` }, 404);
  });
}

describe("SisApp unit tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=sis-unit-csrf; path=/";
  });

  it("blocks access fail-closed when user lacks SIS permissions", async () => {
    const fetchMock = stubPolicyAndMe({
      id: USER_ID,
      email: "student@alpha.edu",
      full_name: "Student User",
      status: "active",
      tenant_id: TENANT_ALPHA,
      tenant_slug: "alpha",
      tenant_name: "Alpha University",
      membership_status: "active",
      active_membership_id: "mem-1",
      active_roles: [{ role_key: "student", scope_type: "SELF", scope_id: USER_ID }],
      effective_permissions: ["institution.view", "student.self.view"],
      platform_permissions: [],
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <SisApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/Institutional Access Denied/i)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes("/sis/"))).toBe(false);
  });

  it("renders SIS directory, updates permitted profile with CSRF, and clears stale state on context switch", async () => {
    let activeTenant = TENANT_ALPHA;
    let activePerms = [
      "sis.student.view",
      "sis.student.manage",
      "sis.academic.view",
      "sis.academic.manage",
      "academic.program.view",
      "academic.structure.view",
    ];
    let profilePatched = false;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        return jsonResponse({
          id: USER_ID,
          email: "reg@alpha.edu",
          full_name: "Registrar",
          status: "active",
          tenant_id: activeTenant,
          tenant_slug: activeTenant === TENANT_ALPHA ? "alpha" : "beta",
          tenant_name: activeTenant === TENANT_ALPHA ? "Alpha University" : "Beta University",
          membership_status: "active",
          active_membership_id: activeTenant === TENANT_ALPHA ? "mem-a" : "mem-b",
          active_roles: [
            {
              role_key: activeTenant === TENANT_ALPHA ? "registrar" : "student",
              scope_type: activeTenant === TENANT_ALPHA ? "INSTITUTION" : "SELF",
              scope_id: null,
            },
          ],
          effective_permissions: activePerms,
          platform_permissions: [],
        });
      }
      if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
      if (url.endsWith("/memberships/select-context") && init?.method === "POST") {
        activeTenant = TENANT_BETA;
        activePerms = ["institution.view", "student.self.view"];
        return jsonResponse({ status: "ok" });
      }
      if (url.includes("/academics/programs")) {
        return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/academics/terms")) {
        return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes(`/sis/students/${STUDENT_ID}`) && init?.method === "PATCH") {
        expect(init.headers).toMatchObject({ "X-CSRF-Token": "sis-unit-csrf" });
        profilePatched = true;
        return jsonResponse({ ...SAMPLE_STUDENT_DETAIL, preferred_name: "Ana" });
      }
      if (url.includes(`/sis/students/${STUDENT_ID}`)) {
        return jsonResponse(
          profilePatched ? { ...SAMPLE_STUDENT_DETAIL, preferred_name: "Ana" } : SAMPLE_STUDENT_DETAIL
        );
      }
      if (url.includes("/sis/students")) {
        if (url.includes("status=enrolled")) {
          return jsonResponse({
            tenant_id: TENANT_ALPHA,
            items: [SAMPLE_STUDENT_SUMMARY],
            total: 1,
            limit: 1,
            offset: 0,
          });
        }
        if (url.includes("status=")) {
          return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 1, offset: 0 });
        }
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [SAMPLE_STUDENT_SUMMARY],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      return jsonResponse({ detail: `Unhandled ${url}` }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const { useAuth } = await import("@/components/auth/AuthProvider");
    function SwitchHarness() {
      const { selectInstitution } = useAuth();
      return (
        <div>
          <button type="button" onClick={() => void selectInstitution("mem-b")}>
            Switch To Beta
          </button>
          <SisApp />
        </div>
      );
    }

    render(
      <AuthProvider>
        <SwitchHarness />
      </AuthProvider>
    );

    expect(await screen.findByText(/Recently Enrolled Students/i)).toBeInTheDocument();
    expect(screen.getByText("STU-2027-000001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Student Directory/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Profile$/i }));

    expect(await screen.findByText(/ADM-LIVE27-000001/i)).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText(/Optional preferred name/i), {
      target: { value: "Ana" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Student Profile/i }));
    const confirmDialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(confirmDialog).getByRole("button", { name: /Save Student Profile/i }));

    await waitFor(() => expect(profilePatched).toBe(true));

    // Switch institution to Beta (student): stale Alpha student records clear immediately
    fireEvent.click(screen.getByRole("button", { name: /Switch To Beta/i }));

    expect(await screen.findByText(/Institutional Access Denied/i)).toBeInTheDocument();
    expect(screen.queryByText("STU-2027-000001")).not.toBeInTheDocument();
  });

  it("handles 401 session expiry cleanly", async () => {
    let authed = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        if (!authed) return jsonResponse({ detail: "Expired" }, 401);
        return jsonResponse({
          id: USER_ID,
          email: "reg@alpha.edu",
          full_name: "Registrar",
          status: "active",
          tenant_id: TENANT_ALPHA,
          tenant_slug: "alpha",
          tenant_name: "Alpha University",
          membership_status: "active",
          active_membership_id: "mem-a",
          active_roles: [{ role_key: "registrar", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: ["sis.student.view"],
          platform_permissions: [],
        });
      }
      if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
      if (url.includes("/sis/students")) {
        if (!authed) return jsonResponse({ detail: "Session expired" }, 401);
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [SAMPLE_STUDENT_SUMMARY],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <SisApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/Recently Enrolled Students/i)).toBeInTheDocument();
    authed = false;
    fireEvent.click(screen.getByRole("button", { name: /^Refresh$/i }));

    expect(await screen.findByText(/Sign In Required/i)).toBeInTheDocument();
  });
});
