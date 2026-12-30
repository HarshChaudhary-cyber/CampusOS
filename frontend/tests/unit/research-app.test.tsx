import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ResearchApp } from "@/apps/ResearchApp";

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
const DEPT_CS_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const PROJ_ID = "cccccccc-1111-1111-1111-111111111111";
const PROP_ID = "dddddddd-1111-1111-1111-111111111111";

function buildUser(roleKey: string, perms: string[]) {
  return {
    id: "77777777-1111-1111-1111-111111111111",
    email: `${roleKey}@alpha.edu`,
    full_name: roleKey === "research_coordinator" ? "Dr. Kavita Research" : "Student Researcher",
    status: "active",
    email_verified: true,
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-univ",
    tenant_name: "Alpha University",
    active_membership_id: "mem-1",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: ["institution.view", "department.view", ...perms],
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("ResearchApp UI unit tests", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.cookie = "campusos_csrf=test-csrf-token";
  });

  it("denies access cleanly when user lacks Research permissions", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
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
        return jsonResponse(buildUser("registrar", ["admissions.cycle.view"]));
      }
      if (url.endsWith("/memberships")) {
        return jsonResponse([]);
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <ResearchApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Research Workspace Access Not Granted/i)).toBeInTheDocument();
    });
  });

  it("hides funding, reports, and internal reviewer notes in student view", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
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
          buildUser("student", [
            "research.project.view",
            "research.team.view",
            "research.proposal.view",
            "research.milestone.view",
            "research.publication.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.endsWith("/research/departments")) {
        return jsonResponse([{ id: DEPT_CS_ID, code: "CS", name: "Computer Science" }]);
      }
      if (url.endsWith("/research/academic-options")) {
        return jsonResponse({ programs: [], terms: [] });
      }
      if (url.includes("/research/projects?") || url.endsWith("/research/projects")) {
        return jsonResponse({
          items: [
            {
              id: PROJ_ID,
              tenant_id: TENANT_ID,
              project_code: "RES-2026-000001",
              title: "Campus Energy Grid",
              abstract: "Smart grid optimization project.",
              detailed_description: null,
              internal_notes: "MUST NOT APPEAR",
              research_area: "Energy",
              research_category: "applied_research",
              department_id: DEPT_CS_ID,
              department_code: "CS",
              department_name: "Computer Science",
              pi_user_id: "88888888-1111-1111-1111-111111111111",
              pi_name: "Dr. Priya",
              pi_membership_id: "mem-pi",
              start_date: "2026-07-01",
              planned_end_date: "2027-06-30",
              actual_completion_date: null,
              status: "active",
              confidentiality_level: "internal",
              status_reason: null,
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.endsWith(`/research/projects/${PROJ_ID}`)) {
        return jsonResponse({
          project: {
            id: PROJ_ID,
            tenant_id: TENANT_ID,
            project_code: "RES-2026-000001",
            title: "Campus Energy Grid",
            abstract: "Smart grid optimization project.",
            detailed_description: null,
            internal_notes: null,
            research_area: "Energy",
            research_category: "applied_research",
            department_id: DEPT_CS_ID,
            pi_user_id: "88888888-1111-1111-1111-111111111111",
            pi_name: "Dr. Priya",
            pi_membership_id: "mem-pi",
            start_date: "2026-07-01",
            planned_end_date: "2027-06-30",
            status: "active",
            confidentiality_level: "internal",
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
          },
          team_members: [],
          status_history: [],
        });
      }
      if (url.includes("/research/proposals?") || url.endsWith("/research/proposals")) {
        return jsonResponse({
          items: [
            {
              id: PROP_ID,
              tenant_id: TENANT_ID,
              proposal_code: "RPR-2026-000001",
              project_id: PROJ_ID,
              department_id: DEPT_CS_ID,
              submitted_by_user_id: "88888888-1111-1111-1111-111111111111",
              title: "Grid Phase 1",
              abstract: "Proposal abstract.",
              research_area: "Energy",
              estimated_budget: "100000.00",
              requested_funding_amount: "80000.00",
              currency: "INR",
              version_number: 1,
              status: "approved",
              applicant_feedback: "Approved for phase 1.",
              internal_reviewer_notes: "SECRET REVIEWER NOTE",
              created_at: new Date().toISOString(),
              updated_at: new Date().toISOString(),
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.endsWith(`/research/proposals/${PROP_ID}`)) {
        return jsonResponse({
          proposal: {
            id: PROP_ID,
            tenant_id: TENANT_ID,
            proposal_code: "RPR-2026-000001",
            project_id: PROJ_ID,
            department_id: DEPT_CS_ID,
            submitted_by_user_id: "88888888-1111-1111-1111-111111111111",
            title: "Grid Phase 1",
            abstract: "Proposal abstract.",
            research_area: "Energy",
            estimated_budget: "100000.00",
            requested_funding_amount: "80000.00",
            currency: "INR",
            version_number: 1,
            status: "approved",
            applicant_feedback: "Approved for phase 1.",
            internal_reviewer_notes: "SECRET REVIEWER NOTE",
            created_at: new Date().toISOString(),
            updated_at: new Date().toISOString(),
          },
          versions: [],
          reviews: [],
        });
      }
      if (url.includes("/research/milestones") || url.includes("/research/publications")) {
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <ResearchApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /^Projects$/i })).toBeInTheDocument();
    });
    expect(screen.queryByRole("tab", { name: /^Funding$/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /^Reports$/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /^Proposals & Reviews$/i }));
    await waitFor(() => {
      expect(screen.getByText(/Approved for phase 1\./i)).toBeInTheDocument();
    });
    expect(screen.queryByText(/SECRET REVIEWER NOTE/i)).not.toBeInTheDocument();
  });

  it("allows Research Coordinator to create a draft project with CSRF header", async () => {
    const csrfHeaders: string[] = [];
    const createdProjects: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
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
          buildUser("research_coordinator", [
            "research.project.view",
            "research.project.create",
            "research.project.manage",
            "research.team.view",
            "research.team.manage",
            "research.report.view",
          ])
        );
      }
      if (url.endsWith("/memberships")) return jsonResponse([]);
      if (url.endsWith("/research/departments")) {
        return jsonResponse([{ id: DEPT_CS_ID, code: "CS", name: "Computer Science" }]);
      }
      if (url.endsWith("/research/academic-options")) {
        return jsonResponse({ programs: [], terms: [] });
      }
      if (url.includes("/research/participant-candidates")) return jsonResponse([]);
      if (url.endsWith("/research/projects") && method === "POST") {
        const hdrs = (init?.headers ?? {}) as Record<string, string>;
        csrfHeaders.push(hdrs["X-CSRF-Token"] ?? "");
        const proj = {
          id: PROJ_ID,
          tenant_id: TENANT_ID,
          project_code: "RES-2026-000001",
          title: "AI Campus Research",
          abstract: "Machine learning scheduling optimization across university campus.",
          research_area: "Machine Learning",
          research_category: "applied_research",
          department_id: DEPT_CS_ID,
          department_code: "CS",
          department_name: "Computer Science",
          pi_user_id: "77777777-1111-1111-1111-111111111111",
          pi_name: "Dr. Kavita Research",
          pi_membership_id: "mem-1",
          start_date: "2026-07-01",
          planned_end_date: "2027-06-30",
          status: "draft",
          confidentiality_level: "internal",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        };
        createdProjects.push(proj);
        return jsonResponse({ project: proj, team_members: [], status_history: [] }, 201);
      }
      if (url.includes("/research/projects?") || url.endsWith("/research/projects")) {
        return jsonResponse({
          items: createdProjects,
          total: createdProjects.length,
          limit: 100,
          offset: 0,
        });
      }
      if (url.endsWith(`/research/projects/${PROJ_ID}`)) {
        return jsonResponse({
          project: createdProjects[0],
          team_members: [],
          status_history: [],
        });
      }
      if (url.endsWith("/research/reports")) {
        return jsonResponse({
          summary: {
            total_projects: createdProjects.length,
            active_projects: 0,
            pending_review_projects: 0,
            total_proposals: 0,
            pending_review_proposals: 0,
            total_funding_awards: 0,
            total_milestones: 0,
            pending_milestone_reviews: 0,
            total_publications: 0,
            verified_publications: 0,
            funding_totals_by_currency: [],
          },
          projects_by_status: {},
          proposals_by_status: {},
          publications_by_type: {},
          publications_by_verification: {},
          department_breakdown: [],
        });
      }
      return jsonResponse({ detail: "Not mocked" }, 404);
    });

    render(
      <AuthProvider>
        <ResearchApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /^Projects$/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("tab", { name: /^Projects$/i }));
    fireEvent.click(screen.getByRole("button", { name: /Register Research Project/i }));

    fireEvent.change(screen.getByLabelText(/Project Title/i), {
      target: { value: "AI Campus Research" },
    });
    fireEvent.change(screen.getByLabelText(/Research Area/i), {
      target: { value: "Machine Learning" },
    });
    fireEvent.change(screen.getByLabelText(/Abstract/i), {
      target: { value: "Machine learning scheduling optimization across university campus." },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save Draft Project/i }));

    await waitFor(() => {
      expect(screen.getByText(/Research project saved as draft\./i)).toBeInTheDocument();
    });
    expect(csrfHeaders).toContain("test-csrf-token");
  });
});
