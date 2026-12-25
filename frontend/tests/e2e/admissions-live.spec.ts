import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

function isoDateOffset(daysOffset: number): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + daysOffset);
  const y = target.getFullYear();
  const m = String(target.getMonth() + 1).padStart(2, "0");
  const d = String(target.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

async function loginWithRealBackend(page: Page, email: string) {
  await page.goto("/login");
  await page.getByLabel("Institutional or Personal Email").fill(email);
  await page.getByLabel(/^Password$/i).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);
}

test.describe.serial("Admissions Real Full-Stack Integration (FastAPI + PostgreSQL 16)", () => {
  test("desktop workflow, RBAC denial, context switch cleanup, maker-checker, and mobile shell", async ({
    page,
    browserName,
  }, testInfo) => {
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const text = msg.text();
        // Initial unauthenticated /login mount probes GET /api/v1/auth/me -> 401
        if (page.url().includes("/login") && text.includes("status of 401")) {
          return;
        }
        consoleErrors.push(text);
      }
    });
    page.on("pageerror", (err) => consoleErrors.push(err.message));
    page.on("response", (res) => {
      if (res.status() >= 500) {
        serverErrors.push(`${res.status()} ${res.url()}`);
      }
    });

    const isMobile = testInfo.project.name.includes("mobile");

    if (isMobile) {
      // Mobile project executes AFTER desktop creates & approves ADM-LIVE27-000001 in real Postgres
      await loginWithRealBackend(page, "hod.cs@alpha.edu");
      await expect(page.getByText(/CampusOS Mobile/i)).toBeVisible();
      const mobileInst = page.getByLabel("Select Active Institution");
      await expect(mobileInst).toBeVisible();
      const alphaMobileOpt = await mobileInst
        .locator("option", { hasText: "Alpha University" })
        .getAttribute("value");
      expect(alphaMobileOpt).toBeTruthy();
      await mobileInst.selectOption(alphaMobileOpt!);
      await expect(page.getByText(/Alpha University \(department_head\)/i)).toBeVisible();

      await page.getByRole("button", { name: /^Modules$/i }).click();
      await page.getByRole("button", { name: /Admissions & Enrollment \(M1\)/i }).click();
      await expect(page.getByText(/Admissions & Enrollment \(Module 1\)/i)).toBeVisible();
      await page.getByRole("tab", { name: /^Applications$/i }).click();
      await expect(page.getByText("ADM-LIVE27-000001")).toBeVisible();
      await expect(page.getByText("Ananya Rao")).toBeVisible();

      const mobileA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
      expect(mobileA11y.violations).toEqual([]);
      expect(serverErrors).toEqual([]);
      expect(consoleErrors).toEqual([]);
      return;
    }

    // 1. Desktop: Registrar logs in against real FastAPI /api/v1/auth/login -> selects Alpha University
    await loginWithRealBackend(page, "reg@alpha.edu");
    await expect(page.getByRole("banner", { name: /CampusOS System Bar/i })).toBeVisible();

    const instSelect = page.getByLabel("Select Active Institution");
    await expect(instSelect).toBeVisible();
    const alphaOption = await instSelect
      .locator("option", { hasText: "Alpha University" })
      .getAttribute("value");
    const betaOption = await instSelect
      .locator("option", { hasText: "Beta University" })
      .getAttribute("value");
    expect(alphaOption).toBeTruthy();
    expect(betaOption).toBeTruthy();

    await instSelect.selectOption(alphaOption!);
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University · registrar/i);

    // 2. Open Admissions from Application Launcher (Dock/Launcher integration)
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    const launcher = page.getByRole("dialog", { name: /Application Launcher/i });
    await expect(launcher).toBeVisible();
    await launcher.getByRole("button", { name: /Admissions & Enrollment \(M1\)/i }).click();
    await expect(page.getByText(/Admissions & Enrollment \(Module 1\)/i)).toBeVisible();

    // Verify Overview empty state & accessibility
    await expect(page.getByText(/No admission cycles configured yet/i)).toBeVisible();
    const overviewA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(overviewA11y.violations).toEqual([]);

    // 3. Create Admission Cycle via guided UI + FormSchemaBuilder + Open Cycle
    await page.getByRole("button", { name: /Create admission cycle/i }).click();
    await page.getByRole("button", { name: /Create admission cycle/i }).click();

    const todayStr = isoDateOffset(0);
    const closeStr = isoDateOffset(14);
    const endStr = isoDateOffset(60);

    await page.getByLabel("Cycle Code").fill("LIVE27");
    await page.getByLabel("Cycle Name").fill("Live E2E Admissions 2027");
    await page.getByLabel("Cycle Start Date").fill(todayStr);
    await page.getByLabel("Cycle End Date").fill(endStr);
    await page.getByLabel("Application Open Date (Inclusive)").fill(todayStr);
    await page.getByLabel("Application Close Date (Inclusive)").fill(closeStr);

    // Select BTCSE program & configure seats
    await page.getByLabel(/BTCSE — B\.Tech Computer Science/i).check();
    await page.getByLabel("Intake capacity for BTCSE").fill("60");

    // Configure structured form field without raw JSON
    await page.getByRole("button", { name: /Add Form Field/i }).click();
    await page.getByLabel("Field Key").fill("sop");
    await page.getByLabel("Display Label").fill("Statement of Purpose");
    await page.getByLabel("Input Type").selectOption("textarea");
    await page.getByLabel("Required on submit").check();

    await page.getByRole("button", { name: /^Create Cycle$/i }).click();
    await expect(page.getByText(/Admission cycle LIVE27 created in Draft status/i)).toBeVisible();

    // Open cycle with confirmation dialog
    await page.getByRole("button", { name: /^Open$/i }).click();
    const openDialog = page.getByRole("alertdialog", { name: /Transition LIVE27 to Open/i });
    await expect(openDialog).toBeVisible();
    await openDialog.getByRole("button", { name: /^Mark Open$/i }).click();
    await expect(page.getByText(/Admission cycle LIVE27 transitioned to Open/i)).toBeVisible();

    // 4. Register Applicant in PostgreSQL
    await page.getByRole("tab", { name: /^Applicants$/i }).click();
    await page.getByRole("button", { name: /Register Applicant/i }).click();
    await page.getByLabel("Full Legal Name").fill("Ananya Rao");
    await page.getByLabel("Email Address").fill("Ananya.Rao@Example.ORG");
    await page.getByLabel("Phone Number (Optional)").fill("+91 98222-11223");
    await page.getByRole("button", { name: /^Register Applicant$/i }).last().click();
    await expect(page.getByText(/Applicant Ananya Rao registered/i)).toBeVisible();
    await expect(page.getByText("ananya.rao@example.org").first()).toBeVisible();

    // 5. Create & Submit Application against real backend
    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await page.getByRole("button", { name: /New Application/i }).click();
    await page.getByLabel("Existing Applicant").selectOption({ label: "Ananya Rao (ananya.rao@example.org)" });
    await page.getByLabel(/Statement of Purpose/i).fill("Real backend integration test statement of purpose.");
    await page.getByRole("button", { name: /Create Draft Application/i }).click();
    await expect(page.getByText(/Created draft application ADM-LIVE27-000001/i)).toBeVisible();

    // Submit Draft with confirmation modal
    await page.getByRole("button", { name: /Submit Application/i }).click();
    const submitDialog = page.getByRole("alertdialog", { name: /Submit ADM-LIVE27-000001/i });
    await expect(submitDialog).toBeVisible();
    await submitDialog.getByRole("button", { name: /^Submit Application$/i }).click();
    await expect(page.getByText(/ADM-LIVE27-000001 submitted for review/i)).toBeVisible();
    // Wait for post-submit table reload to finish before switching active institution context
    await expect(
      page.locator("tr", { hasText: "ADM-LIVE27-000001" }).getByText(/Submitted/i)
    ).toBeVisible();

    // 6. Switch institution from Alpha University -> Beta University (student): stale Alpha data must disappear!
    await instSelect.selectOption(betaOption!);
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Beta University · student/i);
    await expect(page.getByText(/Institutional Access Denied/i)).toBeVisible();
    await expect(page.getByText("ADM-LIVE27-000001")).not.toBeVisible();
    await expect(page.getByText("LIVE27")).not.toBeVisible();

    // 7. Sign out -> Student logs in & verifies standalone /workspace/admissions access denied
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await loginWithRealBackend(page, "student@alpha.edu");
    await page.goto("/workspace/admissions");
    await expect(page.getByText(/No Active University Selected/i)).toBeVisible();

    await page.goto("/");
    const studentInst = page.getByLabel("Select Active Institution");
    await expect(studentInst).toBeVisible();
    const studentAlpha = await studentInst
      .locator("option", { hasText: "Alpha University" })
      .getAttribute("value");
    expect(studentAlpha).toBeTruthy();
    await studentInst.selectOption(studentAlpha!);
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University · student/i);

    await page.goto("/workspace/admissions");
    await expect(page.getByText(/Institutional Access Denied/i)).toBeVisible();

    // Sign out via /account or home -> log in as CS Department Head to verify review + maker-checker approval
    await page.goto("/");
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await loginWithRealBackend(page, "hod.cs@alpha.edu");
    const hodInst = page.getByLabel("Select Active Institution");
    await expect(hodInst).toBeVisible();
    const hodAlpha = await hodInst
      .locator("option", { hasText: "Alpha University" })
      .getAttribute("value");
    expect(hodAlpha).toBeTruthy();
    await hodInst.selectOption(hodAlpha!);
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University · department_head/i);

    // Open Admissions via Universal Search (Ctrl+K)
    await page.keyboard.press("Control+k");
    await page.getByLabel("Universal search query").fill("Admissions");
    await page.keyboard.press("Enter");
    await expect(page.getByText(/Admissions & Enrollment \(Module 1\)/i)).toBeVisible();
    await expect(page.getByRole("tab", { name: /^Applicants$/i })).not.toBeVisible();

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await expect(page.getByText("ADM-LIVE27-000001")).toBeVisible();
    await page.getByRole("button", { name: /^Inspect$/i }).click();

    await page.getByLabel(/Review Notes/i).fill("CS prerequisites verified by HOD.");
    await page.getByRole("button", { name: /Move to Under Review/i }).click();
    const reviewDialog = page.getByRole("alertdialog", { name: /Begin Review/i });
    await reviewDialog.getByRole("button", { name: /Move to Under Review/i }).click();
    await expect(page.getByText(/ADM-LIVE27-000001 is now Under Review/i)).toBeVisible();

    await page.getByLabel(/Decision Notes/i).fill("Approved for B.Tech CSE intake.");
    await page.getByRole("button", { name: /Approve Application/i }).click();
    const approveDialog = page.getByRole("alertdialog", { name: /Approve ADM-LIVE27-000001/i });
    await approveDialog.getByRole("button", { name: /Approve Application/i }).click();
    await expect(page.getByText(/ADM-LIVE27-000001 approved/i)).toBeVisible();

    const fullA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(fullA11y.violations).toEqual([]);
    expect(serverErrors).toEqual([]);
    expect(consoleErrors, `Browser errors on ${browserName}`).toEqual([]);
  });
});
