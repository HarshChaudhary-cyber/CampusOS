import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const CAT_ID = "cccccccc-1111-1111-1111-111111111111";
const REQ_ID = "dddddddd-1111-1111-1111-111111111111";
const STAFF_ID = "77777777-1111-1111-1111-111111111111";

test("Student Services mocked workspace renders staff queue and passes WCAG 2.1 AA", async ({
  page,
}) => {
  const categories = [
    {
      id: CAT_ID,
      tenant_id: TENANT_ID,
      code: "BONAFIDE",
      name: "Bonafide Certificate",
      description: "Student enrollment certificates",
      department_id: null,
      department_code: null,
      department_name: null,
      default_priority: "normal",
      display_order: 1,
      status: "active",
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    },
  ];
  let requestObj = {
    id: REQ_ID,
    tenant_id: TENANT_ID,
    request_number: "SSR-2026-000001",
    category_id: CAT_ID,
    category_code: "BONAFIDE",
    category_name: "Bonafide Certificate",
    student_id: "eeeeeeee-1111-1111-1111-111111111111",
    student_number: "STU-2026-001",
    student_name: "Student Alpha",
    department_id: null,
    department_code: null,
    department_name: null,
    assigned_service_team: "Central Student Services",
    assigned_to_user_id: null as string | null,
    assigned_to_name: null as string | null,
    assigned_at: null,
    subject: "Bonafide letter for visa",
    description: "Need official certificate stamped by registrar.",
    priority: "normal",
    status: "submitted",
    resolution_summary: null,
    resolved_at: null,
    closed_at: null,
    withdrawn_at: null,
    cancelled_at: null,
    status_reason: null,
    reopen_count: 0,
    last_reopened_at: null,
    can_student_reply: true,
    can_student_withdraw: true,
    can_student_reopen: false,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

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
          id: STAFF_ID,
          email: "support@alpha.edu",
          full_name: "Support Officer",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          tenant_slug: "alpha-univ",
          tenant_name: "Alpha University",
          active_membership_id: "mem-1",
          membership_status: "active",
          active_roles: [{ role_key: "student_support_staff", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "department.view",
            "student_service.category.view",
            "student_service.category.manage",
            "student_service.request.view",
            "student_service.request.assign",
            "student_service.request.manage",
            "student_service.request.respond",
            "student_service.request.internal_note",
            "student_service.report.view",
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/memberships")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    if (url.endsWith("/student-services/departments")) {
      return route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
    }
    if (url.includes("/student-services/categories")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: categories, total: 1, limit: 100, offset: 0 }),
      });
    }
    if (url.includes("/student-services/assignees")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          {
            user_id: STAFF_ID,
            full_name: "Support Officer",
            email: "support@alpha.edu",
            role_key: "student_support_staff",
            role_name: "Student Support Staff",
            scope_type: "INSTITUTION",
            scope_id: null,
          },
        ]),
      });
    }
    if (url.includes("/student-services/requests?") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [requestObj], total: 1, limit: 100, offset: 0 }),
      });
    }
    if (url.endsWith(`/student-services/requests/${REQ_ID}`) && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          request: requestObj,
          messages: [],
          status_history: [],
          assignment_history: [],
        }),
      });
    }
    if (url.endsWith(`/student-services/requests/${REQ_ID}/transition`) && method === "POST") {
      const body = req.postDataJSON();
      requestObj = { ...requestObj, status: body.target_status };
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(requestObj),
      });
    }
    if (url.endsWith("/student-services/reports/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          total_requests: 1,
          submitted_count: 1,
          triaged_count: 0,
          in_progress_count: 0,
          waiting_for_student_count: 0,
          resolved_count: 0,
          closed_count: 0,
          withdrawn_count: 0,
          cancelled_count: 0,
          unassigned_active_count: 1,
          urgent_active_count: 0,
          active_categories_count: 1,
          category_breakdown: [],
        }),
      });
    }
    if (url.includes("/student-services/audit-events")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }),
      });
    }
    return route.fulfill({ status: 404, contentType: "application/json", body: '{"detail":"Not mocked"}' });
  });

  await page.goto("/workspace/student-services");
  await expect(
    page.getByRole("heading", { name: /Student Services & Support/i }).first()
  ).toBeVisible();

  await page.getByRole("button", { name: /^Support Queue$/i }).click();
  await expect(page.getByRole("heading", { name: /Bonafide letter for visa/i })).toBeVisible();

  await page.getByLabel("Target Request Status").selectOption("triaged");
  await page.getByRole("button", { name: /^Apply Status$/i }).click();
  await expect(page.getByText(/SSR-2026-000001 transitioned to triaged/i)).toBeVisible();

  const a11y = await new AxeBuilder({ page }).analyze();
  expect(a11y.violations).toEqual([]);
});
