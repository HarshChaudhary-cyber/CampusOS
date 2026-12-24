import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("mobile shell redirects when unauthenticated, signs in cleanly, navigates, and signs out", async ({
  page,
}) => {
  let signedIn = false;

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
          tenant_id: null,
          membership_status: "none_assigned",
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
          membership_status: "none_assigned",
        }),
      });
    }
    if (url.endsWith("/auth/logout")) {
      signedIn = false;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ message: "Signed out." }),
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

  // Navigate to Modules tab and open Academics module
  await page.getByRole("button", { name: /^Modules$/i }).click();
  await page.getByRole("button", { name: /Academic Management/i }).click();
  await expect(page.getByText(/Academic Management \(M3\)/i)).toBeVisible();

  // Toggle theme on mobile
  await page.getByRole("button", { name: /Toggle Light or Dark Theme/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);

  // Accessibility scan (axe-core) on mobile viewport
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);

  // Sign out on mobile
  await page.getByRole("button", { name: /^Sign Out$/i }).click();
  await expect(page).toHaveURL(/\/login$/);
});
