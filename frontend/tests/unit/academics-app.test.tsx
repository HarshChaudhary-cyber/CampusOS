import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { AcademicsApp } from "@/apps/AcademicsApp";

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
const DEPT_ID = "dddddddd-1111-1111-1111-111111111111";
const YEAR_ID = "11111111-aaaa-1111-1111-111111111111";
const PROG_ID = "22222222-bbbb-2222-2222-222222222222";
const COURSE_ID = "33333333-cccc-3333-3333-333333333333";

function buildUser(opts: {
  tenantId: string | null;
  roleKey: string;
  permissions: string[];
}) {
  return {
    id: "99999999-1111-1111-1111-111111111111",
    email: "user@alpha.edu",
    full_name: "Campus User",
    status: "active",
    email_verified: true,
    active_session_id: "88888888-1111-1111-1111-111111111111",
    tenant_id: opts.tenantId,
    tenant_slug: opts.tenantId ? "alpha-u" : null,
    tenant_name: opts.tenantId ? "Alpha University" : null,
    active_membership_id: opts.tenantId ? "77777777-1111-1111-1111-111111111111" : null,
    membership_status: opts.tenantId ? "active" : "none_selected",
    active_roles: opts.tenantId
      ? [{ role_key: opts.roleKey, scope_type: "INSTITUTION", scope_id: null }]
      : [],
    effective_permissions: opts.permissions,
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("AcademicsApp unit tests (mocked backend HTTP boundary)", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("shows empty institutional state when no active university context is selected", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
          return jsonResponse(buildUser({ tenantId: null, roleKey: "student", permissions: [] }));
        }
        if (url.endsWith("/memberships")) {
          return jsonResponse({ items: [] });
        }
        return jsonResponse({ detail: "Not found" }, 404);
      })
    );

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/No Active University Context/i)).toBeInTheDocument();
  });

  it("denies access fail-closed in UI when student lacks academic permissions", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
          return jsonResponse(
            buildUser({
              tenantId: TENANT_ID,
              roleKey: "student",
              permissions: ["institution.view", "student.self.view"],
            })
          );
        }
        if (url.endsWith("/memberships")) {
          return jsonResponse({ items: [] });
        }
        return jsonResponse({ detail: "Not found" }, 404);
      })
    );

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    expect(await screen.findByText(/Academic Catalog Access Denied/i)).toBeInTheDocument();
  });

  it("hides management forms for read-only faculty while displaying academic catalog", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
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
          return jsonResponse(
            buildUser({
              tenantId: TENANT_ID,
              roleKey: "faculty",
              permissions: [
                "academic.structure.view",
                "academic.program.view",
                "academic.course.view",
                "academic.curriculum.view",
              ],
            })
          );
        }
        if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
        if (url.includes("/academics/years")) {
          return jsonResponse({
            tenant_id: TENANT_ID,
            items: [
              {
                id: YEAR_ID,
                tenant_id: TENANT_ID,
                name: "2027-2028",
                code: "AY-2027-28",
                start_date: "2027-08-01",
                end_date: "2028-05-31",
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
        if (url.includes("/academics/terms")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0, limit: 100, offset: 0 });
        }
        if (url.includes("/academics/programs")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0, limit: 100, offset: 0 });
        }
        if (url.includes("/academics/courses")) {
          return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0, limit: 100, offset: 0 });
        }
        return jsonResponse({ items: [] });
      })
    );

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    expect(await screen.findByText("AY-2027-28")).toBeInTheDocument();
    expect(screen.queryByText(/Create Academic Year/i)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Archive/i })).not.toBeInTheDocument();
  });

  it("validates dates, creates academic year with CSRF, confirms activation, and loads curriculum", async () => {
    const years = [
      {
        id: YEAR_ID,
        tenant_id: TENANT_ID,
        name: "2027-2028",
        code: "AY-2027-28",
        start_date: "2027-08-01",
        end_date: "2028-05-31",
        status: "draft",
        created_at: "2027-01-01T00:00:00Z",
        updated_at: "2027-01-01T00:00:00Z",
      },
    ];
    let createdPostHeaders: HeadersInit | undefined;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/auth/me")) {
        return jsonResponse(
          buildUser({
            tenantId: TENANT_ID,
            roleKey: "registrar",
            permissions: [
              "department.view",
              "academic.structure.view",
              "academic.year.manage",
              "academic.term.manage",
              "academic.program.view",
              "academic.program.manage",
              "academic.course.view",
              "academic.course.manage",
              "academic.curriculum.view",
              "academic.curriculum.manage",
            ],
          })
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse({ items: [] });
      if (url.endsWith("/departments")) {
        return jsonResponse({
          items: [{ id: DEPT_ID, tenant_id: TENANT_ID, code: "CSE", name: "Computer Science", status: "active" }],
        });
      }
      if (url.includes("/academics/years") && method === "GET") {
        return jsonResponse({ tenant_id: TENANT_ID, items: years, total: years.length, limit: 100, offset: 0 });
      }
      if (url.endsWith("/academics/years") && method === "POST") {
        createdPostHeaders = init?.headers;
        const body = JSON.parse(String(init?.body)) as {
          name: string;
          code: string;
          start_date: string;
          end_date: string;
        };
        const nextYear = {
          id: "11111111-aaaa-1111-1111-999999999999",
          tenant_id: TENANT_ID,
          name: body.name,
          code: body.code.toUpperCase(),
          start_date: body.start_date,
          end_date: body.end_date,
          status: "draft",
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        };
        years.push(nextYear);
        return jsonResponse(nextYear, 201);
      }
      if (url.endsWith(`/academics/years/${YEAR_ID}/status`) && method === "POST") {
        const firstYear = years[0];
        if (firstYear) {
          firstYear.status = "active";
        }
        return jsonResponse(firstYear);
      }
      if (url.includes("/academics/terms")) {
        return jsonResponse({ tenant_id: TENANT_ID, items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/academics/programs")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: PROG_ID,
              tenant_id: TENANT_ID,
              department_id: DEPT_ID,
              department_code: "CSE",
              department_name: "Computer Science",
              name: "B.Tech CSE",
              code: "BTECH-CSE",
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
      if (url.includes("/academics/courses")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: COURSE_ID,
              tenant_id: TENANT_ID,
              department_id: DEPT_ID,
              department_code: "CSE",
              department_name: "Computer Science",
              code: "CS101",
              title: "Computing Foundations",
              description: null,
              credits: 4,
              course_type: "core",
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
      if (url.includes("/academics/curricula")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          items: [
            {
              id: "44444444-dddd-4444-4444-444444444444",
              tenant_id: TENANT_ID,
              program_id: PROG_ID,
              program_code: "BTECH-CSE",
              program_name: "B.Tech CSE",
              department_id: DEPT_ID,
              course_id: COURSE_ID,
              course_code: "CS101",
              course_title: "Computing Foundations",
              course_credits: 4,
              curriculum_version: 1,
              academic_year_id: YEAR_ID,
              academic_year_code: "AY-2027-28",
              semester_number: 1,
              course_category: "core",
              is_mandatory: true,
              created_at: "2027-01-01T00:00:00Z",
              updated_at: "2027-01-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      return jsonResponse({ detail: "Not found" }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <AcademicsApp />
      </AuthProvider>
    );

    expect(await screen.findByText("AY-2027-28")).toBeInTheDocument();
    // Explicit lifecycle rule: draft years only show Activate / Archive (no invalid Complete button)
    expect(screen.queryByRole("button", { name: /^Complete$/i })).not.toBeInTheDocument();

    // Reject invalid start_date >= end_date locally
    fireEvent.change(screen.getByLabelText("Academic year code"), { target: { value: "AY-2028-29" } });
    fireEvent.change(screen.getByLabelText("Academic year name"), { target: { value: "2028-2029" } });
    fireEvent.change(screen.getByLabelText("Academic year start date"), { target: { value: "2029-05-01" } });
    fireEvent.change(screen.getByLabelText("Academic year end date"), { target: { value: "2028-08-01" } });
    fireEvent.click(screen.getByRole("button", { name: /^Create Year$/i }));
    expect(await screen.findByText(/start date must be strictly before end date/i)).toBeInTheDocument();

    // Submit valid dates -> sends CSRF header & adds record
    fireEvent.change(screen.getByLabelText("Academic year start date"), { target: { value: "2028-08-01" } });
    fireEvent.change(screen.getByLabelText("Academic year end date"), { target: { value: "2029-05-31" } });
    fireEvent.click(screen.getByRole("button", { name: /^Create Year$/i }));

    expect(await screen.findByText(/Academic year created in draft status/i)).toBeInTheDocument();
    expect((createdPostHeaders as Record<string, string>)["X-CSRF-Token"]).toBe("unit-csrf-token");

    // Confirmation dialog before activating AY-2027-28
    const activateBtn = screen.getAllByRole("button", { name: /^Activate$/i })[0];
    expect(activateBtn).toBeDefined();
    if (activateBtn) {
      fireEvent.click(activateBtn);
    }
    expect(await screen.findByRole("alertdialog")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Confirm Action$/i }));
    await waitFor(() => expect(screen.getByText(/transitioned to active/i)).toBeInTheDocument());

    // Switch to Curriculum tab and verify credit summary
    fireEvent.click(screen.getByRole("tab", { name: /^Curriculum$/i }));
    expect(await screen.findByText(/Total visible credits: 4/i)).toBeInTheDocument();
    expect(screen.getByText("Computing Foundations")).toBeInTheDocument();
  });
});
