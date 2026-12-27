import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const EMP_ID = "bbbbbbbb-1111-1111-1111-111111111111";
const OPP_ID = "cccccccc-1111-1111-1111-111111111111";

test("Placement mocked workspace renders staff workflow and passes WCAG 2.1 AA", async ({
  page,
}) => {
  const employers: unknown[] = [];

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
          id: "77777777-1111-1111-1111-111111111111",
          email: "placement@alpha.edu",
          full_name: "Placement Officer",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          tenant_slug: "alpha-univ",
          tenant_name: "Alpha University",
          active_membership_id: "mem-1",
          membership_status: "active",
          active_roles: [{ role_key: "placement_staff", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "department.view",
            "academic.program.view",
            "placement.employer.view",
            "placement.employer.contact.view",
            "placement.employer.manage",
            "placement.opportunity.view",
            "placement.opportunity.manage",
            "placement.drive.view",
            "placement.drive.manage",
            "placement.application.view",
            "placement.application.review",
            "placement.interview.manage",
            "placement.offer.manage",
            "placement.outcome.verify",
            "placement.report.view",
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/memberships")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    if (url.includes("/placement/reports/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          active_employers: employers.length,
          open_opportunities: 1,
          active_drives: 0,
          total_applications: 0,
          shortlisted_applications: 0,
          offers_issued: 0,
          offers_accepted: 0,
          verified_placements: 0,
          verified_internships: 0,
          department_breakdown: [],
        }),
      });
    }
    if (url.endsWith("/placement/employers") && method === "POST") {
      const created = {
        id: EMP_ID,
        tenant_id: TENANT_ID,
        employer_code: "EMPR-2026-000001",
        name: "Nexus AI Labs",
        industry: "AI Systems",
        website: null,
        business_email: "hr@nexus.example",
        business_phone: null,
        city: "Bengaluru",
        state_region: null,
        country_code: null,
        address: null,
        description: null,
        relationship_status: "active_partner",
        status: "active",
        contacts: [],
        created_at: "2026-12-27T00:00:00Z",
        updated_at: "2026-12-27T00:00:00Z",
      };
      employers.push(created);
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(created),
      });
    }
    if (url.includes("/placement/employers")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: employers, total: employers.length, limit: 50, offset: 0 }),
      });
    }
    if (url.includes("/placement/opportunities")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: OPP_ID,
              tenant_id: TENANT_ID,
              opportunity_code: "OPP-2026-000001",
              employer_id: EMP_ID,
              employer_name: "Nexus AI Labs",
              employer_industry: "AI Systems",
              academic_year_id: null,
              department_id: null,
              title: "ML Systems Engineer",
              description: null,
              opportunity_type: "full_time",
              work_mode: "hybrid",
              location: "Bengaluru",
              required_skills: ["Python"],
              eligible_department_ids: [],
              eligible_program_ids: [],
              eligible_cohorts: [],
              min_cgpa: null,
              min_percentage_score: null,
              max_active_backlogs: null,
              compensation_amount: "1600000.00",
              compensation_currency: "INR",
              compensation_interval: "annual",
              vacancy_count: 2,
              accepted_count: 0,
              remaining_vacancies: 2,
              applications_open_at: "2026-12-01T00:00:00Z",
              applications_close_at: "2027-01-30T00:00:00Z",
              status: "open",
              criteria_version: 1,
              created_at: "2026-12-27T00:00:00Z",
              updated_at: "2026-12-27T00:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        }),
      });
    }
    if (url.includes("/placement/") || url.includes("/academics/")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }),
      });
    }
    return route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });

  await page.goto("/workspace/placement");
  await expect(page.getByText(/Placement Workflow Governance/i)).toBeVisible();

  await page.getByRole("tab", { name: /^Employers$/i }).click();
  await page.getByLabel(/Employer name/i).fill("Nexus AI Labs");
  await page.getByRole("button", { name: /Create Employer/i }).click();
  await expect(page.getByText(/Created employer EMPR-2026-000001/i)).toBeVisible();

  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(results.violations).toEqual([]);
});
