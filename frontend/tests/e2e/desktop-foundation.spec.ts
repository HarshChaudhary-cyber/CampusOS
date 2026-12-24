import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

async function mockAuthBackend(page: Page) {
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
          oidc_providers: [
            { id: "google", name: "Google Workspace SSO", status: "not_configured" },
          ],
        }),
      });
    }

    if (url.endsWith("/auth/me")) {
      if (!signedIn) {
        return route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Authentication required." }),
        });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "11111111-1111-1111-1111-111111111111",
          email: "alice@campus.edu",
          full_name: "Alice Tester",
          status: "active",
          email_verified: false,
          active_session_id: "22222222-2222-2222-2222-222222222222",
          tenant_id: null,
          membership_status: "none_assigned",
        }),
      });
    }

    if (url.endsWith("/auth/login")) {
      const payload = req.postDataJSON() as { email?: string; password?: string };
      if (payload.password !== "AliceSecurePass2026!") {
        return route.fulfill({
          status: 401,
          contentType: "application/json",
          body: JSON.stringify({ detail: "Invalid email or password." }),
        });
      }
      signedIn = true;
      await page.context().addCookies([
        {
          name: "campusos_csrf",
          value: "pw-e2e-csrf-token",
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
          full_name: "Alice Tester",
          status: "active",
          email_verified: false,
          active_session_id: "22222222-2222-2222-2222-222222222222",
          tenant_id: null,
          membership_status: "none_assigned",
        }),
      });
    }

    if (url.endsWith("/auth/logout")) {
      const csrfHeader = req.headers()["x-csrf-token"];
      if (csrfHeader !== "pw-e2e-csrf-token") {
        return route.fulfill({
          status: 403,
          contentType: "application/json",
          body: JSON.stringify({ detail: "CSRF validation failed." }),
        });
      }
      signedIn = false;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ message: "Signed out." }),
      });
    }

    if (url.endsWith("/auth/sessions")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "22222222-2222-2222-2222-222222222222",
              created_at: new Date().toISOString(),
              last_seen_at: new Date().toISOString(),
              expires_at: new Date(Date.now() + 86_400_000).toISOString(),
              ip_prefix: "127.0.0.0/24",
              user_agent_summary: "Playwright Chrome",
              is_current: true,
            },
          ],
        }),
      });
    }

    if (url.endsWith("/health")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ok",
          service: "CampusOS API",
          version: "0.1.0",
          environment: "test",
        }),
      });
    }

    if (url.endsWith("/ready")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ready",
          checks: { database: { status: "ready", detail: "PostgreSQL reachable" } },
        }),
      });
    }

    return route.fulfill({ status: 404, body: "{}" });
  });
}

test("unauthenticated redirect, login flow, desktop shell, theme, a11y, and logout", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(err.message));

  await mockAuthBackend(page);

  // 1. Visiting protected entry route unauthenticated redirects to /login
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { level: 1, name: /Sign in to CampusOS/i })).toBeVisible();

  const loginA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(loginA11y.violations).toEqual([]);

  // 2. Invalid credentials produce readable generic error
  await page.getByLabel("Institutional or Personal Email").fill("alice@campus.edu");
  await page.getByLabel(/^Password$/i).fill("WrongPassword123!");
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page.getByText(/Invalid email or password\./i)).toBeVisible();

  // 3. Valid sign-in enters protected DesktopShell
  await page.getByLabel(/^Password$/i).fill("AliceSecurePass2026!");
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);

  await expect(page.getByRole("banner", { name: /CampusOS System Bar/i })).toBeVisible();
  await expect(page.getByRole("button", { name: /Current signed-in user Alice Tester/i })).toBeVisible();
  await expect(page.getByRole("navigation", { name: /Application Dock/i })).toBeVisible();

  // 4. Switch preview layout & workspace
  await page.getByLabel("Select Demonstration Workspace Layout").selectOption("admin");
  await expect(
    page.getByRole("heading", { level: 1, name: /Demo University Admin Workspace/i })
  ).toBeVisible();

  await page
    .getByRole("navigation", { name: "Workspaces" })
    .getByRole("button", { name: /^Academics/i })
    .click();
  await expect(page.getByLabel("Academics Workspace Desktop")).toBeVisible();

  // 5. Application Launcher interaction
  await page.getByRole("button", { name: /Open Application Launcher/i }).click();
  await expect(page.getByRole("dialog", { name: /Application Launcher/i })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: /Application Launcher/i })).toBeHidden();

  // 6. Keyboard Search Shortcut (Ctrl+K)
  await page.keyboard.press("Control+k");
  const searchDialog = page.getByRole("dialog", { name: /Universal Search/i });
  await expect(searchDialog).toBeVisible();
  await page.getByLabel("Universal search query").fill("Attendance");
  await page.keyboard.press("Enter");
  await expect(searchDialog).toBeHidden();
  await expect(
    page.getByRole("heading", { level: 2, name: /Attendance \(M4\)/i })
  ).toBeVisible();

  // 7. Theme switching via Control Centre
  await page.getByRole("button", { name: /Open Control Centre/i }).click();
  await page.getByRole("button", { name: /Theme Appearance/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.keyboard.press("Escape");

  // 8. Accessibility scan (axe-core) on authenticated DesktopShell
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);

  // Sign Out revokes session via CSRF-protected endpoint and redirects to /login
  await page.getByRole("button", { name: /^Sign Out$/i }).click();
  await expect(page).toHaveURL(/\/login$/);

  // Exclude expected 401 browser network logs from deliberate unauthenticated /auth/me & wrong-password checks
  const unexpectedErrors = consoleErrors.filter(
    (e) => !e.includes("status of 401 (Unauthorized)")
  );
  expect(unexpectedErrors).toEqual([]);
});
