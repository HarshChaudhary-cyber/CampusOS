import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("mobile shell enforces auth, renders institutional selector, navigates, and signs out", async ({
  page,
}) => {
  let signedIn = false;
  let activeMembershipId: string | null = null;

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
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
      if (!signedIn) {
        return route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Not authenticated" }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "11111111-1111-1111-1111-111111111111",
          email: "alice@campus.edu",
          full_name: "Alice Mobile",
          status: "active",
          email_verified: false,
          active_session_id: "22222222-2222-2222-2222-222222222222",
          tenant_id: activeMembershipId ? "aaaaaaaa-1111-1111-1111-111111111111" : null,
          tenant_slug: activeMembershipId ? "alpha-u" : null,
          tenant_name: activeMembershipId ? "Alpha University" : null,
          active_membership_id: activeMembershipId,
          membership_status: activeMembershipId ? "active" : "none_selected",
          active_roles: activeMembershipId
            ? [{ role_key: "student", scope_type: "SELF", scope_id: "11111111-1111-1111-1111-111111111111" }]
            : [],
          effective_permissions: activeMembershipId ? ["institution.view", "student.self.view"] : [],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/memberships")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              membership_id: "mmmmmmmm-1111-1111-1111-111111111111",
              tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
              tenant_slug: "alpha-u",
              tenant_name: "Alpha University",
              status: "active",
              starts_at: null,
              ends_at: null,
              is_active_context: activeMembershipId !== null,
            },
          ],
        }),
      });
    }
    if (url.endsWith("/memberships/select-context")) {
      activeMembershipId = "mmmmmmmm-1111-1111-1111-111111111111";
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          tenant_slug: "alpha-u",
          tenant_name: "Alpha University",
          membership_id: activeMembershipId,
          membership_status: "active",
          roles: [],
          effective_permissions: ["institution.view", "student.self.view"],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/auth/login")) {
      signedIn = true;
      await page.context().addCookies([
        {
          name: "campusos_csrf",
          value: "pw-mobile-csrf",
          url: "http://127.0.0.1:3000",
          sameSite: "Lax",
        },
      ]);
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "11111111-1111-1111-1111-111111111111",
          email: "alice@campus.edu",
          full_name: "Alice Mobile",
          status: "active",
          email_verified: false,
          active_session_id: "22222222-2222-2222-2222-222222222222",
          tenant_id: null,
          tenant_slug: null,
          tenant_name: null,
          active_membership_id: null,
          membership_status: "none_selected",
          active_roles: [],
          effective_permissions: [],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/auth/logout")) {
      signedIn = false;
      activeMembershipId = null;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "logged_out", detail: "Signed out." }),
      });
    }
    if (url.endsWith("/health") || url.endsWith("/ready")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "ok", checks: {} }),
      });
    }
    return route.fulfill({ status: 404, body: "{}" });
  });

  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);

  await page.getByLabel("Institutional or Personal Email").fill("alice@campus.edu");
  await page.getByLabel(/^Password$/i).fill("AliceSecurePass2026!");
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);

  await expect(page.getByRole("navigation", { name: /Mobile Navigation/i })).toBeVisible();
  await expect(page.getByText("CampusOS Mobile")).toBeVisible();
  await expect(page.getByText(/Demo Student Workspace/i)).toHaveCount(0);
  await expect(page.getByLabel(/Select Demonstration Workspace/i)).toHaveCount(0);

  await page
    .getByLabel("Select Active Institution")
    .selectOption("mmmmmmmm-1111-1111-1111-111111111111");
  await expect(page.getByText(/Alpha University \(student\)/i)).toBeVisible();

  // Navigate to Modules tab: student without academic.* permissions does not see Academics,
  // while core identity/access modules remain accessible
  await page.getByRole("button", { name: /^Modules$/i }).click();
  await expect(page.getByRole("button", { name: /Academic Management/i })).toHaveCount(0);
  await page.getByRole("button", { name: /Institutions & Access Control/i }).click();
  await expect(page.getByRole("tab", { name: /Institutions/i })).toBeVisible();
  await page.getByRole("button", { name: /^Back$/i }).click();

  // Toggle theme on mobile
  await page.getByRole("button", { name: /Toggle Light or Dark Theme/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);

  // Accessibility scan (axe-core) on mobile viewport
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);

  // Direct route navigation to restricted /workspace/academics fails closed without demo banner
  await page.goto("/workspace/academics");
  await expect(page.getByText(/Academic Catalog Access Denied/i)).toBeVisible();
  await expect(page.getByText(/Module Preview Data/i)).toHaveCount(0);
  await page.goto("/");

  // Sign out on mobile
  await page.getByRole("button", { name: /^Sign Out$/i }).click();
  await expect(page).toHaveURL(/\/login$/);
});
