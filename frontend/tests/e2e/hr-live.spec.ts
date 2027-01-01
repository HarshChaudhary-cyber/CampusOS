import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

function readCookie(cookies: Array<{ name: string; value: string }>, name: string): string {
  const found = cookies.find((c) => c.name === name);
  if (!found) throw new Error(`Missing cookie ${name}`);
  return found.value;
}

async function loginViaUi(page: Page, email: string, mobile = false) {
  await page.goto("/login");
  await page.getByLabel("Institutional or Personal Email").fill(email);
  await page.getByLabel(/^Password$/i).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);

  const instSelect = page.getByLabel("Select Active Institution");
  await expect(instSelect).toBeVisible();
  const alphaOpt = await instSelect
    .locator("option", { hasText: "Alpha University" })
    .getAttribute("value");
  expect(alphaOpt).toBeTruthy();
  await instSelect.selectOption(alphaOpt!);
  if (mobile) {
    await expect(page.getByText(/Alpha University \(/i)).toBeVisible();
  } else {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University/i);
  }
}

async function logoutViaApi(page: Page) {
  await page.goto("about:blank");
  const cookies = await page.context().cookies();
  const csrf = readCookie(cookies, "campusos_csrf");
  await page.request.post("http://127.0.0.1:8000/api/v1/auth/logout", {
    headers: { "X-CSRF-Token": csrf },
  });
}

async function openHrApp(page: Page, mobile: boolean) {
  if (mobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    const hrTile = page.getByRole("button", { name: /Faculty & HR Management/i }).first();
    await expect(hrTile).toBeVisible();
    await hrTile.click();
  } else {
    const dockBtn = page.getByRole("button", { name: /^Open Faculty & HR Management$/i });
    await expect(dockBtn).toBeVisible();
    await dockBtn.click();
  }
  await expect(page.getByRole("heading", { name: /Faculty & HR Management/i }).first()).toBeVisible();
}

test.describe.serial("Faculty & HR Management Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("onboard faculty & unlinked staff -> update -> transfer -> suspend -> verify faculty self view -> student blocked & a11y", async ({
    page,
  }, testInfo) => {
    test.setTimeout(120_000);
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const txt = msg.text();
        if (
          txt.includes("status of 401") &&
          (page.url().includes("/login") || msg.location().url.endsWith("/auth/me"))
        ) {
          return;
        }
        consoleErrors.push(txt);
      }
    });
    page.on("pageerror", (err) => consoleErrors.push(err.message));
    page.on("response", (res) => {
      if (res.status() >= 500) {
        serverErrors.push(`${res.status()} ${res.url()}`);
      }
    });

    const isMobile = testInfo.project.name.includes("mobile");
    const suffix = `${Date.now().toString().slice(-5)}${isMobile ? "M" : "D"}`;

    // 1. HR Officer logs in & opens HR workspace
    await loginViaUi(page, "hr@alpha.edu", isMobile);
    await openHrApp(page, isMobile);
    await expect(page.getByText(/Department Headcount Breakdown/i)).toBeVisible();

    await page.getByRole("button", { name: /^Employee Directory$/i }).click();
    await page.locator("#hr-emp-name").fill(`Dr. Kavita Rao ${suffix}`);
    await page.locator("#hr-emp-dept").selectOption({ label: "CS — Computer Science" });
    await page.locator("#hr-emp-type").selectOption("faculty");
    await page.locator("#hr-emp-desig").fill("Assistant Professor");
    await page.locator("#hr-emp-title").fill("Assistant Professor of CS");
    await page.locator("#hr-emp-email").fill(`kavita.${suffix.toLowerCase()}@alpha.edu`);
    await page.locator("#hr-new-fac-qual").fill("Ph.D. Computer Science");
    await page.locator("#hr-new-fac-spec").fill("Compiler Design");
    await page.getByRole("button", { name: /^Create Employee Record$/i }).click();

    await expect(page.getByText(/Created employee EMP-\d{4}-/i)).toBeVisible();

    // Update designation, transfer to ME department, then apply status transition (on_leave)
    await page.locator("#hr-edit-desig").fill("Associate Professor");
    await page.locator("#hr-edit-reason").fill(`Promotion ${suffix}`);
    await page.getByRole("button", { name: /^Save Profile Changes$/i }).click();
    await expect(page.getByText(/Updated EMP-\d{4}-.* profile\./i)).toBeVisible();

    await page.locator("#hr-tr-dept").selectOption({ label: "ME — Mechanical Engineering" });
    await page.locator("#hr-tr-reason").fill(`Cross-dept assignment ${suffix}`);
    await page.getByRole("button", { name: /^Transfer Department$/i }).click();
    await expect(page.getByText(/Transferred EMP-\d{4}-.* to/i)).toBeVisible();

    await page.locator("#hr-st-target").selectOption("on_leave");
    await page.locator("#hr-st-reason").fill(`Sabbatical leave ${suffix}`);
    await page.getByRole("button", { name: /^Apply Status Transition$/i }).click();
    await expect(page.getByRole("alertdialog")).toBeVisible();
    await page.getByRole("button", { name: /^Confirm Action$/i }).click();
    await expect(page.getByText(/status to on_leave\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Faculty Profiles$/i }).click();
    await expect(page.getByText(/Dr\. Priya CS Faculty/i).first()).toBeVisible();
    await logoutViaApi(page);

    // 2. Faculty user sees own HR profile (`hr.self.view`) without Employee Directory + a11y scan
    await loginViaUi(page, "faculty@alpha.edu", isMobile);
    await openHrApp(page, isMobile);
    await expect(page.getByText(/Dr\. Priya CS Faculty/i).first()).toBeVisible();
    await expect(page.getByText(/EMP-2026-000001/i).first()).toBeVisible();
    await expect(page.getByRole("button", { name: /^Employee Directory$/i })).toHaveCount(0);

    const axeRes = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    expect(axeRes.violations).toEqual([]);
    await logoutViaApi(page);

    // 3. Student is blocked cleanly from /workspace/hr
    await loginViaUi(page, "student@alpha.edu", isMobile);
    await page.goto("/workspace/hr");
    await expect(page.getByText(/HR Access Restricted/i)).toBeVisible();

    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
