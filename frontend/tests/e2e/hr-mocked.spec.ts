import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const DEPT_CS = "dddddddd-1111-1111-1111-111111111111";
const EMP_ID = "eeeeeeee-1111-1111-1111-111111111111";

async function setupMockHrRoutes(page: Page) {
  let empStatus = "active";

  const makeEmp = () => ({
    id: EMP_ID,
    employee_number: "EMP-2026-000001",
    user_id: null,
    membership_id: null,
    department_id: DEPT_CS,
    department_code: "CS",
    department_name: "Computer Science",
    reporting_manager_employee_id: null,
    reporting_manager_name: null,
    full_name: "Dr. Kavita Rao",
    preferred_name: null,
    employee_type: "faculty",
    employment_status: empStatus,
    employment_type: "permanent",
    designation: "Professor",
    job_title: "Professor of Computer Science",
    work_email: "kavita.rao@alpha.edu",
    work_phone: null,
    office_location: "Block A",
    joining_date: "2026-07-01",
    employment_end_date: null,
    has_faculty_profile: true,
    faculty_status: empStatus === "active" ? "active" : "on_leave",
    notes: null,
    faculty_profile: null,
    created_at: "2026-07-01T00:00:00Z",
    updated_at: "2026-07-01T00:00:00Z",
  });

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();

    if (url.endsWith("/auth/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "77777777-1111-1111-1111-111111111111",
          email: "hr@alpha.edu",
          full_name: "HR Officer Alpha",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          active_membership_id: "mem-hr-1",
          membership_status: "active",
          active_roles: [{ role_key: "hr_staff", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "department.view",
            "hr.employee.view",
            "hr.employee.create",
            "hr.employee.manage",
            "hr.employee.status.manage",
            "hr.employee.history.view",
            "hr.faculty.view",
            "hr.faculty.manage",
            "hr.department.assignment.manage",
            "hr.report.view",
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/auth/policy")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        }),
      });
    }
    if (url.endsWith("/memberships/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              membership_id: "mem-hr-1",
              tenant_id: TENANT_ID,
              tenant_slug: "alpha-u",
              tenant_name: "Alpha University",
              status: "active",
              starts_at: null,
              ends_at: null,
              is_active_context: true,
            },
          ],
        }),
      });
    }
    if (url.endsWith("/health") || url.endsWith("/ready")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ready",
          service: "campusos-api",
          version: "0.1.0",
          environment: "test",
          checks: { database: { status: "ready", detail: "Mocked" } },
        }),
      });
    }
    if (url.includes("/departments")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [{ id: DEPT_CS, code: "CS", name: "Computer Science", status: "active" }],
        }),
      });
    }
    if (url.includes("/hr/reports/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total_employees: 1,
          active_employees: empStatus === "active" ? 1 : 0,
          on_leave_employees: empStatus === "on_leave" ? 1 : 0,
          suspended_employees: 0,
          terminated_employees: 0,
          draft_employees: 0,
          active_faculty_profiles: empStatus === "active" ? 1 : 0,
          unlinked_staff_count: 1,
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
        }),
      });
    }
    if (url.includes(`/hr/employees/${EMP_ID}/status`) && method === "POST") {
      empStatus = "on_leave";
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeEmp()),
      });
    }
    if (url.includes(`/hr/employees/${EMP_ID}/history`)) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 100, offset: 0 }),
      });
    }
    if (url.includes(`/hr/employees/${EMP_ID}`)) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(makeEmp()),
      });
    }
    if (url.includes("/hr/employees")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [makeEmp()], total: 1, limit: 25, offset: 0 }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], total: 0, limit: 100, offset: 0 }),
    });
  });
}

test("hr workspace renders overview, transitions employment status cleanly, and passes WCAG 2.1 AA", async ({
  page,
}) => {
  await page.addInitScript(() => {
    document.cookie = "campusos_csrf=mock-csrf-token; path=/";
  });
  await setupMockHrRoutes(page);

  await page.goto("/workspace/hr");
  await expect(page.getByText(/Department Headcount Breakdown/i)).toBeVisible();

  await page.getByRole("button", { name: /^Employee Directory$/i }).click();
  await expect(page.locator("span", { hasText: /Dr\. Kavita Rao/i }).first()).toBeVisible();
  await page.getByRole("button", { name: /^Inspect Profile$/i }).click();
  await page.getByLabel(/Transition Reason/i).fill("Approved academic leave");
  await page.getByRole("button", { name: /^Apply Status Transition$/i }).click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await page.getByRole("button", { name: /^Confirm Action$/i }).click();
  await expect(page.getByText(/Updated EMP-2026-000001 status to on_leave\./i)).toBeVisible();

  const axeRes = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(axeRes.violations).toEqual([]);
});
