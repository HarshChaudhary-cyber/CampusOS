import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";

test("Communication, Workflows & Analytics mocked workspace renders and passes WCAG 2.1 AA", async ({
  page,
}) => {
  await page.addInitScript(() => {
    document.cookie = "campusos_csrf=mock-csrf-token; path=/";
  });

  await page.route("**/api/v1/**", async (route) => {
    const url = route.request().url();
    if (url.endsWith("/health") || url.endsWith("/ready")) {
      return route.fulfill({ json: { status: "ok", database: "ready" } });
    }
    if (url.endsWith("/auth/policy")) {
      return route.fulfill({
        json: {
          allow_self_registration: true,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        },
      });
    }
    if (url.endsWith("/auth/me")) {
      return route.fulfill({
        json: {
          id: "11111111-1111-1111-1111-111111111111",
          email: "admin@alpha.edu",
          full_name: "University Admin",
          status: "active",
          email_verified: true,
          tenant_id: TENANT_ID,
          tenant_slug: "alpha-univ",
          tenant_name: "Alpha University",
          active_membership_id: "mem-1",
          membership_status: "active",
          active_roles: [{ role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "comms.announcement.view",
            "comms.announcement.manage",
            "comms.announcement.publish",
            "comms.notification.self",
            "workflow.definition.view",
            "workflow.definition.manage",
            "workflow.task.view",
            "workflow.task.act",
            "analytics.institution.view",
          ],
          platform_roles: [],
          platform_permissions: [],
        },
      });
    }
    if (url.endsWith("/memberships")) {
      return route.fulfill({
        json: [
          {
            membership_id: "mem-1",
            tenant_id: TENANT_ID,
            tenant_name: "Alpha University",
            tenant_slug: "alpha-univ",
            status: "active",
            roles: [{ role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }],
          },
        ],
      });
    }
    if (url.endsWith("/comms-workflows/context-options")) {
      return route.fulfill({
        json: {
          departments: [{ id: "dept-1", code: "CS", name: "Computer Science" }],
          programs: [],
          academic_years: [],
          academic_terms: [],
          roles: ["registrar", "university_admin", "student"],
        },
      });
    }
    if (url.includes("/comms-workflows/announcements")) {
      return route.fulfill({ json: { items: [], total: 0, limit: 50, offset: 0 } });
    }
    if (url.endsWith("/comms-workflows/notifications")) {
      return route.fulfill({
        json: { items: [], total: 0, unread_count: 0, limit: 50, offset: 0 },
      });
    }
    if (url.endsWith("/comms-workflows/notifications/preferences")) {
      return route.fulfill({
        json: {
          id: null,
          tenant_id: TENANT_ID,
          user_id: "11111111-1111-1111-1111-111111111111",
          announcements_enabled: true,
          workflow_tasks_enabled: true,
          academics_exams_enabled: true,
          finance_enabled: true,
          placement_services_enabled: true,
          digest_mode: "immediate",
          updated_at: null,
        },
      });
    }
    if (url.includes("/comms-workflows/workflows/")) {
      return route.fulfill({ json: { items: [], total: 0, limit: 50, offset: 0 } });
    }
    if (url.includes("/comms-workflows/analytics/dashboard")) {
      return route.fulfill({
        json: {
          scope_mode: "institution",
          department_id: null,
          window_days: 90,
          generated_at: "2026-12-30T10:00:00Z",
          deferred_metrics: [],
          metric_definitions: [],
          sections: [
            {
              category: "announcements",
              title: "Announcement Engagement",
              available: true,
              scope: "institution",
              unavailable_reason: null,
              metrics: { published_count: 3, total_reads: 42 },
            },
          ],
        },
      });
    }
    return route.fulfill({ status: 404, json: { detail: "Not mocked" } });
  });

  await page.goto("/workspace/communications");
  await expect(
    page.getByRole("heading", { name: /Communication, Workflows & Analytics/i })
  ).toBeVisible();
  await page.getByRole("tab", { name: /Analytics/i }).click();
  await expect(page.getByText("Announcement Engagement")).toBeVisible();

  const a11y = await new AxeBuilder({ page }).analyze();
  expect(a11y.violations).toEqual([]);
});
