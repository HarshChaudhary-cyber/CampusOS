import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

async function mockAuthAndAccessBackend(page: Page) {
  let signedIn = false;
  let activeMembershipId: string | null = null;

  const memberships = [
    {
      membership_id: "mmmmmmmm-1111-1111-1111-111111111111",
      tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
      tenant_slug: "alpha-u",
      tenant_name: "Alpha University",
      status: "active",
      starts_at: null,
      ends_at: null,
    },
    {
      membership_id: "mmmmmmmm-2222-2222-2222-222222222222",
      tenant_id: "bbbbbbbb-2222-2222-2222-222222222222",
      tenant_slug: "beta-u",
      tenant_name: "Beta University",
      status: "active",
      starts_at: null,
      ends_at: null,
    },
  ];

  function currentUserPayload() {
    const active = memberships.find((m) => m.membership_id === activeMembershipId) ?? null;
    const isAdmin = active?.tenant_slug === "alpha-u";
    return {
      id: "11111111-1111-1111-1111-111111111111",
      email: "alice@campus.edu",
      full_name: "Alice Tester",
      status: "active",
      email_verified: false,
      active_session_id: "22222222-2222-2222-2222-222222222222",
      tenant_id: active ? active.tenant_id : null,
      tenant_slug: active ? active.tenant_slug : null,
      tenant_name: active ? active.tenant_name : null,
      active_membership_id: active ? active.membership_id : null,
      membership_status: active ? "active" : "none_selected",
      active_roles: active
        ? [
            isAdmin
              ? { role_key: "university_admin", scope_type: "INSTITUTION", scope_id: null }
              : { role_key: "student", scope_type: "SELF", scope_id: "11111111-1111-1111-1111-111111111111" },
          ]
        : [],
      effective_permissions: active
        ? isAdmin
          ? [
              "institution.view",
              "institution.manage",
              "membership.view",
              "membership.invite",
              "role.view",
              "role.assign",
              "department.view",
              "department.manage",
              "audit.view",
              "academic.structure.view",
              "academic.year.manage",
              "academic.term.manage",
              "academic.program.view",
              "academic.program.manage",
              "academic.course.view",
              "academic.course.manage",
              "academic.curriculum.view",
              "academic.curriculum.manage",
            ]
          : ["institution.view", "student.self.view", "attendance.self.view"]
        : [],
      platform_roles: [],
      platform_permissions: [],
    };
  }

  const academicYears: Array<Record<string, unknown>> = [
    {
      id: "11111111-aaaa-1111-1111-111111111111",
      tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
      name: "Academic Year 2027-2028",
      code: "AY-2027-28",
      start_date: "2027-08-01",
      end_date: "2028-05-31",
      status: "active",
      created_at: "2027-01-01T00:00:00Z",
      updated_at: "2027-01-01T00:00:00Z",
    },
  ];
  const programs: Array<Record<string, unknown>> = [];
  const courses: Array<Record<string, unknown>> = [];
  const curricula: Array<Record<string, unknown>> = [];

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
        body: JSON.stringify(currentUserPayload()),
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
        body: JSON.stringify(currentUserPayload()),
      });
    }

    if (url.endsWith("/memberships")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: memberships.map((m) => ({
            ...m,
            is_active_context: m.membership_id === activeMembershipId,
          })),
        }),
      });
    }

    if (url.endsWith("/memberships/select-context")) {
      const payload = req.postDataJSON() as { membership_id: string };
      activeMembershipId = payload.membership_id;
      const u = currentUserPayload();
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: u.tenant_id,
          tenant_slug: u.tenant_slug,
          tenant_name: u.tenant_name,
          membership_id: u.active_membership_id,
          membership_status: u.membership_status,
          roles: [],
          effective_permissions: u.effective_permissions,
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }

    if (url.endsWith("/tenants/current/memberships")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ tenant_id: currentUserPayload().tenant_id, items: [] }),
      });
    }

    if (url.endsWith("/attendance/self/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          student_id: null,
          student_number: null,
          student_name: null,
          course_summaries: [],
          recent_records: [],
        }),
      });
    }

    if (url.endsWith("/roles")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [] }),
      });
    }

    if (url.endsWith("/departments")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "dddddddd-1111-1111-1111-111111111111",
              tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
              code: "CSE",
              name: "Computer Science",
              status: "active",
            },
          ],
        }),
      });
    }

    if (url.endsWith("/tenants/current/audit-events")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: [] }),
      });
    }

    if (url.includes("/academics/years")) {
      if (req.method() === "POST") {
        const body = req.postDataJSON() as Record<string, string>;
        const nextYear = {
          id: "11111111-aaaa-1111-1111-222222222222",
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          name: body.name ?? "",
          code: (body.code ?? "").toUpperCase(),
          start_date: body.start_date ?? "",
          end_date: body.end_date ?? "",
          status: "draft",
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        };
        academicYears.push(nextYear);
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(nextYear) });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          items: academicYears,
          total: academicYears.length,
          limit: 100,
          offset: 0,
        }),
      });
    }

    if (url.includes("/academics/terms")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          items: [],
          total: 0,
          limit: 100,
          offset: 0,
        }),
      });
    }

    if (url.includes("/academics/programs")) {
      if (req.method() === "POST") {
        const body = req.postDataJSON() as Record<string, unknown>;
        const nextProg = {
          id: "22222222-bbbb-2222-2222-222222222222",
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          department_id: "dddddddd-1111-1111-1111-111111111111",
          department_code: "CSE",
          department_name: "Computer Science",
          name: body.name,
          code: String(body.code).toUpperCase(),
          description: body.description ?? null,
          degree_type: body.degree_type,
          duration_semesters: body.duration_semesters,
          status: body.status ?? "active",
          created_at: "2027-01-01T00:00:00Z",
          updated_at: "2027-01-01T00:00:00Z",
        };
        programs.push(nextProg);
        return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(nextProg) });
      }
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          items: programs,
          total: programs.length,
          limit: 100,
          offset: 0,
        }),
      });
    }

    if (url.includes("/academics/courses")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          items: courses,
          total: courses.length,
          limit: 100,
          offset: 0,
        }),
      });
    }

    if (url.includes("/academics/curricula")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: "aaaaaaaa-1111-1111-1111-111111111111",
          items: curricula,
          total: curricula.length,
          limit: 100,
          offset: 0,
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
      activeMembershipId = null;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ status: "logged_out", detail: "Signed out." }),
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

test("unauthenticated redirect, login, multi-institution selection, RBAC UI, a11y, and logout", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(err.message));

  await mockAuthAndAccessBackend(page);

  // 1. Visiting protected entry route unauthenticated redirects to /login
  await page.goto("/");
  await expect(page).toHaveURL(/\/login$/);

  const loginA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(loginA11y.violations).toEqual([]);

  // 2. Invalid credentials produce generic error
  await page.getByLabel("Institutional or Personal Email").fill("alice@campus.edu");
  await page.getByLabel(/^Password$/i).fill("WrongPassword123!");
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page.getByText(/Invalid email or password\./i)).toBeVisible();

  // 3. Valid sign-in enters protected DesktopShell (multiple memberships, none selected yet)
  await page.getByLabel(/^Password$/i).fill("AliceSecurePass2026!");
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);

  await expect(page.getByRole("banner", { name: /CampusOS System Bar/i })).toBeVisible();
  await expect(page.getByText(/Demo Student Workspace/i)).toHaveCount(0);
  await expect(page.getByText(/Module Preview Data/i)).toHaveCount(0);
  await expect(page.getByLabel("Select Demonstration Workspace Layout")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /Current institutional context and role/i })).toContainText(
    /Select Institution/i
  );

  // 4. Switch to Alpha University (university_admin role) via SystemBar switcher
  await page
    .getByLabel("Select Active Institution")
    .selectOption("mmmmmmmm-1111-1111-1111-111111111111");
  await expect(page.getByRole("button", { name: /Current institutional context and role/i })).toContainText(
    /Alpha University · university_admin/i
  );

  // 5. Role-aware nav & Academic Management (M3) workflow as Alpha University Admin (mocked backend)
  await page.getByRole("button", { name: /Open Application Launcher/i }).click();
  await expect(page.getByRole("dialog", { name: /Application Launcher/i })).toBeVisible();
  await page.getByRole("dialog", { name: /Application Launcher/i }).getByRole("button", { name: /Academic Management \(M3\)/i }).click();
  await expect(page.getByText(/Institutional Academic Foundation/i)).toBeVisible();
  await expect(page.getByText("AY-2027-28")).toBeVisible();

  // Create a Program from the Programs tab
  await page.getByRole("tab", { name: /^Programs$/i }).click();
  await page.getByLabel("Program code").fill("BTECH-CSE");
  await page.getByLabel("Program name").fill("B.Tech Computer Science");
  await page.getByRole("button", { name: /^Create Program$/i }).click();
  await expect(page.getByText("BTECH-CSE")).toBeVisible();

  // 6. Switch to Beta University (student role) & verify AccessDeniedState AND hidden Academics nav
  await page
    .getByLabel("Select Active Institution")
    .selectOption("mmmmmmmm-2222-2222-2222-222222222222");
  await expect(page.getByRole("button", { name: /Current institutional context and role/i })).toContainText(
    /Beta University · student/i
  );
  await expect(page.getByRole("button", { name: /Open Academic Management \(M3\)/i })).toHaveCount(0);

  await page.getByRole("button", { name: /Current institutional context and role/i }).click();
  await page.getByRole("tab", { name: /Members & Roles/i }).click();
  await expect(page.getByText(/Institutional Access Denied/i)).toBeVisible();

  // 7. Keyboard Search Shortcut (Ctrl+K) hides Academics for student & shows Attendance
  await page.keyboard.press("Control+k");
  const searchDialog = page.getByRole("dialog", { name: /Universal Search/i });
  await expect(searchDialog).toBeVisible();
  await expect(searchDialog.getByText(/Academic Management \(M3\)/i)).toHaveCount(0);
  await page.getByLabel("Universal search query").fill("Attendance");
  await page.keyboard.press("Enter");
  await expect(searchDialog).toBeHidden();

  await page.getByRole("button", { name: /Open Control Centre/i }).click();
  await page.getByRole("button", { name: /Theme Appearance/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.keyboard.press("Escape");

  // 8. Direct navigation to /workspace/academics fails closed without misleading demo banner
  await page.goto("/workspace/academics");
  await expect(page.getByText(/Academic Catalog Access Denied/i)).toBeVisible();
  await expect(page.getByText(/Module Preview Data/i)).toHaveCount(0);
  await page.goto("/");

  // 9. Accessibility scan (axe-core) on authenticated DesktopShell
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);

  // 10. Sign Out revokes session via CSRF-protected endpoint and redirects to /login
  await page.getByRole("button", { name: /^Sign Out$/i }).click();
  await expect(page).toHaveURL(/\/login$/);

  const unexpectedErrors = consoleErrors.filter(
    (e) => !e.includes("status of 401 (Unauthorized)")
  );
  expect(unexpectedErrors).toEqual([]);
});
