import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const DEPT_CS_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const PROJ_ID = "cccccccc-1111-1111-1111-111111111111";
const COORD_ID = "77777777-1111-1111-1111-111111111111";

test("Research mocked workspace renders tabs, projects, and passes WCAG 2.1 AA", async ({ page }) => {
  const projects: Array<Record<string, unknown>> = [];

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();

    if (url.endsWith("/auth/policy")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        }),
      });
    }
    if (url.endsWith("/auth/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: COORD_ID,
          email: "research@alpha.edu",
          full_name: "Dr. Kavita Research Coordinator",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          tenant_slug: "alpha-univ",
          tenant_name: "Alpha University",
          active_membership_id: "mem-1",
          membership_status: "active",
          active_roles: [{ role_key: "research_coordinator", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "department.view",
            "audit.view",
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
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/memberships")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    if (url.endsWith("/research/departments")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([{ id: DEPT_CS_ID, code: "CS", name: "Computer Science" }]),
      });
    }
    if (url.endsWith("/research/academic-options")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ programs: [], terms: [] }),
      });
    }
    if (url.includes("/research/participant-candidates")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    if (url.endsWith("/research/projects") && method === "POST") {
      const p = {
        id: PROJ_ID,
        tenant_id: TENANT_ID,
        project_code: "RES-2026-000001",
        title: "Clean Energy Microgrid",
        abstract: "Smart campus grid optimization research initiative.",
        research_area: "Power Systems",
        research_category: "applied_research",
        department_id: DEPT_CS_ID,
        department_code: "CS",
        department_name: "Computer Science",
        pi_user_id: COORD_ID,
        pi_name: "Dr. Kavita Research Coordinator",
        pi_membership_id: "mem-1",
        start_date: "2026-07-01",
        planned_end_date: "2027-06-30",
        status: "draft",
        confidentiality_level: "internal",
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      };
      projects.push(p);
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({ project: p, team_members: [], status_history: [] }),
      });
    }
    if (url.endsWith(`/research/projects/${PROJ_ID}`)) {
      const p = projects[0];
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ project: p, team_members: [], status_history: [] }),
      });
    }
    if (url.includes("/research/projects")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: projects, total: projects.length, limit: 100, offset: 0 }),
      });
    }
    if (url.endsWith("/research/reports")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          summary: {
            total_projects: projects.length,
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
          department_breakdown: [
            {
              department_id: DEPT_CS_ID,
              department_code: "CS",
              department_name: "Computer Science",
              project_count: projects.length,
              active_project_count: 0,
              proposal_count: 0,
              verified_publication_count: 0,
            },
          ],
        }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], total: 0, limit: 100, offset: 0 }),
    });
  });

  await page.goto("/workspace/research");
  await expect(page.getByRole("heading", { name: /Research & Institutional Development/i }).first()).toBeVisible();

  await page.getByRole("tab", { name: /^Projects$/i }).click();
  await page.getByRole("button", { name: /Register Research Project/i }).click();
  await page.getByLabel(/Project Title/i).fill("Clean Energy Microgrid");
  await page.getByLabel(/Research Area/i).fill("Power Systems");
  await page.getByLabel(/Abstract/i).fill("Smart campus grid optimization research initiative.");
  await page.getByRole("button", { name: /Save Draft Project/i }).click();

  await expect(page.getByText(/Research project saved as draft\./i)).toBeVisible();

  const axeResults = await new AxeBuilder({ page }).analyze();
  expect(axeResults.violations).toEqual([]);
});
