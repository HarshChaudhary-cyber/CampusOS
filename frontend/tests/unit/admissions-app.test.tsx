import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { AdmissionsApp } from "@/apps/AdmissionsApp";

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
const OTHER_USER_ID = "44444444-4444-4444-4444-444444444444";
const PROG_ID = "55555555-5555-5555-5555-555555555555";
const DEPT_ID = "66666666-6666-6666-6666-666666666666";
const CYCLE_ID = "77777777-7777-7777-7777-777777777777";
const APPLICANT_ID = "88888888-8888-8888-8888-888888888888";
const APP_ID = "99999999-9999-9999-9999-999999999999";

function stubPolicyAndMe(meBody: unknown, extraHandler?: (url: string, init?: RequestInit) => Promise<Response>) {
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
      if (meBody === null) {
        return jsonResponse({ detail: "Not authenticated" }, 401);
      }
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

describe("AdmissionsApp unit tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("denies access fail-closed when user lacks admissions permissions", async () => {
    const fetchMock = stubPolicyAndMe({
      id: USER_ID,
      email: "student@alpha.edu",
      full_name: "Student User",
      status: "active",
      tenant_id: TENANT_ALPHA,
      tenant_slug: "alpha-u",
      tenant_name: "Alpha University",
      membership_status: "active",
      active_membership_id: "mem-1",
      active_roles: [{ role_key: "student", scope_type: "SELF", scope_id: null }],
      effective_permissions: ["institution.view", "student.self.view"],
      platform_permissions: [],
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AdmissionsApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/Institutional Access Denied/i)).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([u]) => String(u).includes("/admissions/"))
    ).toBe(false);
  });

  it("hides mutation controls for view-only user", async () => {
    const fetchMock = stubPolicyAndMe(
      {
        id: USER_ID,
        email: "viewer@alpha.edu",
        full_name: "Read Only Auditor",
        status: "active",
        tenant_id: TENANT_ALPHA,
        tenant_slug: "alpha-u",
        tenant_name: "Alpha University",
        membership_status: "active",
        active_membership_id: "mem-2",
        active_roles: [{ role_key: "department_head", scope_type: "DEPARTMENT", scope_id: DEPT_ID }],
        effective_permissions: ["admissions.cycle.view", "admissions.application.view"],
        platform_permissions: [],
      },
      async (url) => {
        if (url.endsWith(`/admissions/cycles/${CYCLE_ID}`)) {
        return jsonResponse({
          id: CYCLE_ID,
          tenant_id: TENANT_ALPHA,
          academic_year_id: null,
          academic_year_code: null,
          academic_year_name: null,
          name: "Alpha Cycle",
          code: "ALPHA27",
          start_date: "2027-03-01",
          end_date: "2027-06-30",
          application_open_date: "2027-03-10",
          application_close_date: "2027-04-30",
          status: "open",
          program_count: 1,
          description: null,
          admin_notes: null,
          form_schema: { fields: [] },
          programs: [],
          opened_at: null,
          closed_at: null,
          archived_at: null,
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        });
      }
      if (url.includes("/admissions/cycles")) {
          return jsonResponse({
            tenant_id: TENANT_ALPHA,
            items: [
              {
                id: CYCLE_ID,
                tenant_id: TENANT_ALPHA,
                academic_year_id: null,
                academic_year_code: null,
                academic_year_name: null,
                name: "Fall 2027",
                code: "FALL27",
                start_date: "2027-03-01",
                end_date: "2027-06-30",
                application_open_date: "2027-03-10",
                application_close_date: "2027-04-30",
                status: "open",
                program_count: 1,
                created_at: "2027-01-01T00:00:00Z",
                updated_at: "2027-01-01T00:00:00Z",
              },
            ],
            total: 1,
            limit: 10,
            offset: 0,
          });
        }
        if (url.includes("/admissions/applications")) {
          return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 10, offset: 0 });
        }
        return jsonResponse({ detail: "Not found" }, 404);
      }
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AdmissionsApp />
      </AuthProvider>
    );

    expect(await screen.findByRole("tab", { name: /^Admission Cycles$/i })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /^Applicants$/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /^Admission Cycles$/i }));
    expect(await screen.findByText("FALL27")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Create admission cycle/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit$/i })).not.toBeInTheDocument();
  });

  it("handles 409 conflicts, maker-checker disablement, and clears stale data on 401 or institution switch", async () => {
    let activeTenant: "alpha" | "beta" | "expired" = "alpha";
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
        if (activeTenant === "expired") {
          return jsonResponse({ detail: "Session expired" }, 401);
        }
        if (activeTenant === "beta") {
          return jsonResponse({
            id: USER_ID,
            email: "reg@alpha.edu",
            full_name: "Registrar",
            status: "active",
            tenant_id: TENANT_BETA,
            tenant_slug: "beta-u",
            tenant_name: "Beta University",
            membership_status: "active",
            active_membership_id: "mem-beta",
            active_roles: [{ role_key: "registrar", scope_type: "INSTITUTION", scope_id: null }],
            effective_permissions: [
              "admissions.cycle.view",
              "admissions.cycle.manage",
              "admissions.applicant.view",
              "admissions.applicant.manage",
              "admissions.application.view",
              "admissions.application.create",
              "admissions.application.review",
              "admissions.application.decide",
            ],
            platform_permissions: [],
          });
        }
        return jsonResponse({
          id: USER_ID,
          email: "reg@alpha.edu",
          full_name: "Registrar",
          status: "active",
          tenant_id: TENANT_ALPHA,
          tenant_slug: "alpha-u",
          tenant_name: "Alpha University",
          membership_status: "active",
          active_membership_id: "mem-alpha",
          active_roles: [{ role_key: "registrar", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "admissions.cycle.view",
            "admissions.cycle.manage",
            "admissions.applicant.view",
            "admissions.applicant.manage",
            "admissions.application.view",
            "admissions.application.create",
            "admissions.application.review",
            "admissions.application.decide",
            "academic.program.view",
            "academic.structure.view",
          ],
          platform_permissions: [],
        });
      }
      if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
      if (url.includes("/academics/programs")) {
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [
            {
              id: PROG_ID,
              tenant_id: TENANT_ALPHA,
              department_id: DEPT_ID,
              department_code: "CS",
              department_name: "Computer Science",
              name: "B.Tech CSE",
              code: "BTCSE",
              description: null,
              degree_type: "undergraduate",
              duration_semesters: 8,
              status: "active",
              created_at: "2027-01-01T00:00:00Z",
              updated_at: "2027-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.endsWith("/admissions/cycles") && init?.method === "POST") {
        return jsonResponse(
          { code: "ADMISSION_CYCLE_CODE_EXISTS", detail: "Admission cycle code already exists." },
          409
        );
      }
      if (url.endsWith(`/admissions/cycles/${CYCLE_ID}`)) {
        return jsonResponse({
          id: CYCLE_ID,
          tenant_id: TENANT_ALPHA,
          academic_year_id: null,
          academic_year_code: null,
          academic_year_name: null,
          name: "Alpha Cycle",
          code: "ALPHA27",
          start_date: "2027-03-01",
          end_date: "2027-06-30",
          application_open_date: "2027-03-10",
          application_close_date: "2027-04-30",
          status: "open",
          program_count: 1,
          description: null,
          admin_notes: null,
          form_schema: { fields: [] },
          programs: [],
          opened_at: null,
          closed_at: null,
          archived_at: null,
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        });
      }
      if (url.includes("/admissions/cycles")) {
        if (activeTenant === "beta") {
          return jsonResponse({ tenant_id: TENANT_BETA, items: [], total: 0, limit: 10, offset: 0 });
        }
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [
            {
              id: CYCLE_ID,
              tenant_id: TENANT_ALPHA,
              academic_year_id: null,
              academic_year_code: null,
              academic_year_name: null,
              name: "Alpha Cycle",
              code: "ALPHA27",
              start_date: "2027-03-01",
              end_date: "2027-06-30",
              application_open_date: "2027-03-10",
              application_close_date: "2027-04-30",
              status: "open",
              program_count: 1,
              created_at: "2027-01-01T00:00:00Z",
              updated_at: "2027-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.includes("/admissions/applicants")) {
        return jsonResponse({
          tenant_id: activeTenant === "beta" ? TENANT_BETA : TENANT_ALPHA,
          items:
            activeTenant === "beta"
              ? []
              : [
                  {
                    id: APPLICANT_ID,
                    tenant_id: TENANT_ALPHA,
                    full_name: "Alpha Applicant",
                    normalized_email: "alpha.app@example.org",
                    status: "active",
                    created_at: "2027-01-01T00:00:00Z",
                    updated_at: "2027-01-01T00:00:00Z",
                  },
                ],
          total: activeTenant === "beta" ? 0 : 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.endsWith(`/admissions/applications/${APP_ID}`)) {
        if (activeTenant === "expired") {
          return jsonResponse({ code: "SESSION_EXPIRED", detail: "Session expired" }, 401);
        }
        return jsonResponse({
          id: APP_ID,
          tenant_id: TENANT_ALPHA,
          application_number: "ADM-ALPHA27-000001",
          cycle_id: CYCLE_ID,
          cycle_code: "ALPHA27",
          cycle_name: "Alpha Cycle",
          applicant_id: APPLICANT_ID,
          applicant_name: "Alpha Applicant",
          applicant_email: "alpha.app@example.org",
          program_id: PROG_ID,
          program_code: "BTCSE",
          program_name: "B.Tech CSE",
          department_id: DEPT_ID,
          status: "under_review",
          submitted_at: "2027-03-11T09:00:00Z",
          reviewed_at: "2027-03-11T10:00:00Z",
          decision_at: null,
          withdrawn_at: null,
          created_at: "2027-03-11T08:00:00Z",
          updated_at: "2027-03-11T10:00:00Z",
          submitted_data: {},
          submitted_by_user_id: USER_ID,
          reviewed_by_user_id: OTHER_USER_ID,
          review_notes: "Reviewed",
          decision_by_user_id: null,
          decision_notes: null,
          withdrawn_by_user_id: null,
          withdrawal_reason: null,
          created_by_user_id: USER_ID,
          updated_by_user_id: OTHER_USER_ID,
          status_history: [],
        });
      }
      if (url.includes("/admissions/applications")) {
        if (activeTenant === "beta") {
          return jsonResponse({ tenant_id: TENANT_BETA, items: [], total: 0, limit: 10, offset: 0 });
        }
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [
            {
              id: APP_ID,
              tenant_id: TENANT_ALPHA,
              application_number: "ADM-ALPHA27-000001",
              cycle_id: CYCLE_ID,
              cycle_code: "ALPHA27",
              cycle_name: "Alpha Cycle",
              applicant_id: APPLICANT_ID,
              applicant_name: "Alpha Applicant",
              applicant_email: "alpha.app@example.org",
              program_id: PROG_ID,
              program_code: "BTCSE",
              program_name: "B.Tech CSE",
              department_id: DEPT_ID,
              status: "under_review",
              submitted_at: "2027-03-11T09:00:00Z",
              reviewed_at: "2027-03-11T10:00:00Z",
              decision_at: null,
              withdrawn_at: null,
              created_at: "2027-03-11T08:00:00Z",
              updated_at: "2027-03-11T10:00:00Z",
            },
          ],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const { rerender } = render(
      <AuthProvider>
        <AdmissionsApp />
      </AuthProvider>
    );

    // Alpha recent activity & application visible
    expect(await screen.findByText("ADM-ALPHA27-000001")).toBeInTheDocument();

    // Open application detail -> maker-checker disables Approve for self-created/submitted app
    fireEvent.click(screen.getByRole("button", { name: /^Open$/i }));
    expect(await screen.findByText(/Maker-checker policy: you created or submitted/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Approve Application/i })).toBeDisabled();

    // Navigate to cycles and trigger 409 conflict display
    fireEvent.click(screen.getByRole("tab", { name: /^Admission Cycles$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Create admission cycle/i }));
    fireEvent.change(screen.getByLabelText("Cycle Code"), { target: { value: "ALPHA27" } });
    fireEvent.change(screen.getByLabelText("Cycle Name"), { target: { value: "Dup Cycle" } });
    fireEvent.change(screen.getByLabelText("Cycle Start Date"), { target: { value: "2027-03-01" } });
    fireEvent.change(screen.getByLabelText("Cycle End Date"), { target: { value: "2027-06-30" } });
    fireEvent.change(screen.getByLabelText("Application Open Date (Inclusive)"), {
      target: { value: "2027-03-10" },
    });
    fireEvent.change(screen.getByLabelText("Application Close Date (Inclusive)"), {
      target: { value: "2027-04-30" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Create Cycle$/i }));
    expect(await screen.findByText(/Admission cycle code already exists\./i)).toBeInTheDocument();

    // Switch to Beta University via AuthProvider context -> Alpha data immediately cleared!
    activeTenant = "beta";
    // Verify 401 triggers refreshAuth() and transitions out of Alpha data:
    activeTenant = "expired";
    fireEvent.click(screen.getByRole("button", { name: /^Refresh$/i }));
    await waitFor(() =>
      expect(screen.queryByText("ADM-ALPHA27-000001")).not.toBeInTheDocument()
    );
    rerender(
      <AuthProvider>
        <AdmissionsApp />
      </AuthProvider>
    );
  });

  it("clears cached Alpha admissions state immediately when switching to Beta institution", async () => {
    let activeTenant: "alpha" | "beta" = "alpha";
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
        if (activeTenant === "alpha") {
          return jsonResponse({
            id: USER_ID,
            email: "multi@uni.edu",
            full_name: "Multi Uni User",
            status: "active",
            tenant_id: TENANT_ALPHA,
            tenant_slug: "alpha-u",
            tenant_name: "Alpha University",
            membership_status: "active",
            active_membership_id: "mem-alpha",
            active_roles: [{ role_key: "registrar", scope_type: "INSTITUTION", scope_id: null }],
            effective_permissions: ["admissions.cycle.view", "admissions.application.view"],
            platform_permissions: [],
          });
        }
        return jsonResponse({
          id: USER_ID,
          email: "multi@uni.edu",
          full_name: "Multi Uni User",
          status: "active",
          tenant_id: TENANT_BETA,
          tenant_slug: "beta-u",
          tenant_name: "Beta University",
          membership_status: "active",
          active_membership_id: "mem-beta",
          active_roles: [{ role_key: "student", scope_type: "SELF", scope_id: null }],
          effective_permissions: ["institution.view", "student.self.view"],
          platform_permissions: [],
        });
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse({ items: [] });
      }
      if (url.endsWith("/memberships/select-context") && init?.method === "POST") {
        activeTenant = "beta";
        return jsonResponse({ status: "ok" });
      }
      if (url.endsWith(`/admissions/cycles/${CYCLE_ID}`)) {
        return jsonResponse({
          id: CYCLE_ID,
          tenant_id: TENANT_ALPHA,
          academic_year_id: null,
          academic_year_code: null,
          academic_year_name: null,
          name: "Alpha Cycle",
          code: "ALPHA27",
          start_date: "2027-03-01",
          end_date: "2027-06-30",
          application_open_date: "2027-03-10",
          application_close_date: "2027-04-30",
          status: "open",
          program_count: 1,
          description: null,
          admin_notes: null,
          form_schema: { fields: [] },
          programs: [],
          opened_at: null,
          closed_at: null,
          archived_at: null,
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        });
      }
      if (url.includes("/admissions/cycles")) {
        return jsonResponse({
          tenant_id: TENANT_ALPHA,
          items: [
            {
              id: CYCLE_ID,
              tenant_id: TENANT_ALPHA,
              academic_year_id: null,
              academic_year_code: null,
              academic_year_name: null,
              name: "Alpha Exclusive Cycle",
              code: "ALPHA99",
              start_date: "2027-03-01",
              end_date: "2027-06-30",
              application_open_date: "2027-03-10",
              application_close_date: "2027-04-30",
              status: "open",
              program_count: 1,
              created_at: "2027-01-01T00:00:00Z",
              updated_at: "2027-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.includes("/admissions/applications")) {
        return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 10, offset: 0 });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    const { useAuth } = await import("@/components/auth/AuthProvider");
    function SwitchHarness() {
      const { selectInstitution } = useAuth();
      return (
        <div>
          <button type="button" onClick={() => void selectInstitution("mem-beta")}>
            Switch To Beta
          </button>
          <AdmissionsApp />
        </div>
      );
    }

    render(
      <AuthProvider>
        <SwitchHarness />
      </AuthProvider>
    );

    fireEvent.click(await screen.findByRole("tab", { name: /^Admission Cycles$/i }));
    expect(await screen.findByText("ALPHA99")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Switch To Beta/i }));
    expect(await screen.findByText(/Institutional Access Denied/i)).toBeInTheDocument();
    expect(screen.queryByText("ALPHA99")).not.toBeInTheDocument();
  });

  it("defers approval status banner until detail reload finishes so Convert to Student Record is immediately enabled", async () => {
    let appStatus: "under_review" | "approved" = "under_review";
    let releaseReload!: () => void;
    let blockReload = false;

    const makeDetail = () => ({
      id: APP_ID,
      tenant_id: TENANT_ALPHA,
      cycle_id: CYCLE_ID,
      cycle_code: "ALPHA99",
      cycle_name: "Alpha Intake",
      applicant_id: APPLICANT_ID,
      applicant_name: "Kabir Sen",
      applicant_email: "kabir@example.org",
      program_id: PROG_ID,
      program_code: "BTCSE",
      program_name: "B.Tech CS",
      department_id: DEPT_ID,
      department_name: "Computer Science",
      application_number: "ADM-ALPHA99-000001",
      status: appStatus,
      submitted_data: {},
      submitted_at: "2027-01-01T09:00:00Z",
      reviewed_by_user_id: USER_ID,
      reviewed_at: "2027-01-01T09:30:00Z",
      review_notes: "Verified",
      decided_by_user_id: appStatus === "approved" ? USER_ID : null,
      decided_at: appStatus === "approved" ? "2027-01-01T10:00:00Z" : null,
      decision_notes: appStatus === "approved" ? "Approved" : null,
      withdrawn_at: null,
      withdrawal_reason: null,
      converted_student_id: null,
      converted_student_number: null,
      converted_at: null,
      created_by_user_id: OTHER_USER_ID,
      submitted_by_user_id: OTHER_USER_ID,
      created_at: "2027-01-01T08:00:00Z",
      updated_at: "2027-01-01T09:30:00Z",
      status_history: [],
    });

    const fetchMock = stubPolicyAndMe(
      {
        id: USER_ID,
        email: "hod.cs@alpha.edu",
        full_name: "HOD CS",
        status: "active",
        tenant_id: TENANT_ALPHA,
        tenant_slug: "alpha-u",
        tenant_name: "Alpha University",
        membership_status: "active",
        active_membership_id: "mem-alpha",
        active_roles: [
          { role_key: "department_head", scope_type: "DEPARTMENT", scope_id: DEPT_ID },
        ],
        effective_permissions: [
          "institution.view",
          "admissions.cycle.view",
          "admissions.application.view",
          "admissions.application.review",
          "admissions.application.decide",
          "sis.student.convert",
        ],
        platform_permissions: [],
      },
      async (url, init) => {
        if (url.includes("/admissions/cycles/") && !url.endsWith("/cycles")) {
          return jsonResponse({
            id: CYCLE_ID,
            tenant_id: TENANT_ALPHA,
            academic_year_id: null,
            academic_year_code: null,
            academic_year_name: null,
            name: "Alpha Intake",
            code: "ALPHA99",
            start_date: "2027-03-01",
            end_date: "2027-06-30",
            application_open_date: "2027-01-01",
            application_close_date: "2027-04-30",
            status: "open",
            form_schema: { fields: [] },
            programs: [
              {
                id: "cp-1",
                program_id: PROG_ID,
                program_code: "BTCSE",
                program_name: "B.Tech CS",
                department_id: DEPT_ID,
                intake_capacity: 60,
                is_active: true,
              },
            ],
            created_at: "2027-01-01T00:00:00Z",
            updated_at: "2027-01-01T00:00:00Z",
          });
        }
        if (url.includes("/admissions/cycles")) {
          return jsonResponse({ tenant_id: TENANT_ALPHA, items: [], total: 0, limit: 10, offset: 0 });
        }
        if (url.endsWith(`/admissions/applications/${APP_ID}/decision`) && init?.method === "POST") {
          appStatus = "approved";
          blockReload = true;
          return jsonResponse(makeDetail());
        }
        if (url.endsWith(`/admissions/applications/${APP_ID}`)) {
          if (blockReload) {
            await new Promise<void>((resolve) => {
              releaseReload = resolve;
            });
            blockReload = false;
          }
          return jsonResponse(makeDetail());
        }
        if (url.includes("/admissions/applications")) {
          return jsonResponse({
            tenant_id: TENANT_ALPHA,
            items: [
              {
                id: APP_ID,
                tenant_id: TENANT_ALPHA,
                cycle_id: CYCLE_ID,
                cycle_code: "ALPHA99",
                applicant_id: APPLICANT_ID,
                applicant_name: "Kabir Sen",
                applicant_email: "kabir@example.org",
                program_id: PROG_ID,
                program_code: "BTCSE",
                program_name: "B.Tech CS",
                department_id: DEPT_ID,
                application_number: "ADM-ALPHA99-000001",
                status: appStatus,
                submitted_at: "2027-01-01T09:00:00Z",
                decided_at: appStatus === "approved" ? "2027-01-01T10:00:00Z" : null,
                converted_student_id: null,
                converted_student_number: null,
                created_at: "2027-01-01T08:00:00Z",
              },
            ],
            total: 1,
            limit: 10,
            offset: 0,
          });
        }
        return jsonResponse({ detail: "Not found" }, 404);
      }
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AdmissionsApp />
      </AuthProvider>
    );

    fireEvent.click(await screen.findByRole("tab", { name: /^Applications$/i }));
    fireEvent.click(await screen.findByRole("button", { name: /^Inspect$/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Approve Application/i }));

    const dialog = await screen.findByRole("alertdialog", {
      name: /Approve ADM-ALPHA99-000001/i,
    });
    fireEvent.click(dialog.querySelector("button")!);

    await waitFor(() => expect(releaseReload).toBeTypeOf("function"));
    // While detail reload is still in flight, success banner must NOT render prematurely
    expect(screen.queryByText(/ADM-ALPHA99-000001 approved/i)).not.toBeInTheDocument();

    releaseReload();

    expect(await screen.findByText(/ADM-ALPHA99-000001 approved/i)).toBeInTheDocument();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Convert to Student Record/i })).toBeEnabled();
  });
});
