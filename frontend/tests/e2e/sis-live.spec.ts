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

async function loginAndSelectAlpha(page: Page, email: string, mobile = false) {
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
  if (!mobile) {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University/i);
  }
}

test.describe.serial("SIS Real Full-Stack Integration (FastAPI + PostgreSQL 16)", () => {
  test("approved application -> SIS conversion -> directory/profile management -> RBAC & mobile", async ({
    page,
    browserName,
  }, testInfo) => {
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const txt = msg.text();
        if (page.url().includes("/login") && txt.includes("status of 401")) {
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

    if (isMobile) {
      // Runs AFTER desktop converts ADM-SIS27-000001 into an enrolled student in real Postgres
      await loginAndSelectAlpha(page, "hod.cs@alpha.edu", true);
      await expect(page.getByText(/Alpha University \(department_head\)/i)).toBeVisible();
      await page.getByRole("button", { name: /^Modules$/i }).click();
      await page.getByRole("button", { name: /Student Information System \(M2\)/i }).click();
      await expect(page.getByText(/Student Information System \(Module 2\)/i)).toBeVisible();
      await page.getByRole("tab", { name: /Student Directory/i }).click();
      await expect(page.getByText("Rohan Mehta", { exact: true })).toBeVisible();
      await expect(page.getByText("Preferred: Rohan Mehta CSE")).toBeVisible();

      const mobileA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
      expect(mobileA11y.violations).toEqual([]);
      expect(serverErrors).toEqual([]);
      expect(consoleErrors).toEqual([]);
      return;
    }

    // 1. Registrar creates cycle SIS27, registers applicant Rohan Mehta, creates & submits ADM-SIS27-000001
    await loginAndSelectAlpha(page, "reg@alpha.edu");

    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    const launcher = page.getByRole("dialog", { name: /Application Launcher/i });
    await launcher.getByRole("button", { name: /Admissions & Enrollment \(M1\)/i }).click();
    await expect(page.getByText(/Admissions & Enrollment \(Module 1\)/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Admission Cycles$/i }).click();
    await page.getByRole("button", { name: /Create admission cycle/i }).click();

    await page.getByLabel("Cycle Code").fill("SIS27");
    await page.getByLabel("Cycle Name").fill("SIS Conversion Intake 2027");
    await page.getByLabel("Cycle Start Date").fill(isoDateOffset(0));
    await page.getByLabel("Cycle End Date").fill(isoDateOffset(60));
    await page.getByLabel("Application Open Date (Inclusive)").fill(isoDateOffset(0));
    await page.getByLabel("Application Close Date (Inclusive)").fill(isoDateOffset(14));
    await page.getByLabel(/BTCSE — B\.Tech Computer Science/i).check();
    await page.getByLabel("Intake capacity for BTCSE").fill("60");
    await page.getByRole("button", { name: /^Create Cycle$/i }).click();
    await expect(page.getByText(/Admission cycle SIS27 created in Draft status/i)).toBeVisible();

    await page.getByLabel("Search admission cycles").fill("SIS27");
    await page.getByRole("button", { name: /^Open$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Transition SIS27 to Open/i })
      .getByRole("button", { name: /^Mark Open$/i })
      .click();
    await expect(page.getByText(/Admission cycle SIS27 transitioned to Open/i)).toBeVisible();
    await page.getByLabel("Search admission cycles").fill("");

    await page.getByRole("tab", { name: /^Applicants$/i }).click();
    await page.getByRole("button", { name: /Register Applicant/i }).click();
    await page.getByLabel("Full Legal Name").fill("Rohan Mehta");
    await page.getByLabel("Email Address").fill("rohan.mehta@example.org");
    await page.getByLabel("Phone Number (Optional)").fill("+91 98111-44556");
    await page.getByRole("button", { name: /^Register Applicant$/i }).last().click();
    await expect(page.getByText(/Applicant Rohan Mehta registered/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await page.getByRole("button", { name: /New Application/i }).click();
    await page.getByLabel("Open Admission Cycle").selectOption({ label: "SIS27 — SIS Conversion Intake 2027" });
    await expect(page.getByLabel("Program in Cycle")).toHaveValue(/.+/);
    await page
      .getByLabel("Existing Applicant")
      .selectOption({ label: "Rohan Mehta (rohan.mehta@example.org)" });
    await page.getByRole("button", { name: /Create Draft Application/i }).click();
    await expect(page.getByText(/Created draft application ADM-SIS27-000001/i)).toBeVisible();

    await page.getByRole("button", { name: /Submit Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Submit ADM-SIS27-000001/i })
      .getByRole("button", { name: /^Submit Application$/i })
      .click();
    await expect(page.getByText(/ADM-SIS27-000001 submitted for review/i)).toBeVisible();

    // Sign out -> HOD CS logs in, reviews, approves, and converts ADM-SIS27-000001 -> STU-YYYY-NNNNNN
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await loginAndSelectAlpha(page, "hod.cs@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })
      .click();
    await page.getByRole("tab", { name: /^Applications$/i }).click();

    const appRow = page.locator("tr", { hasText: "ADM-SIS27-000001" });
    await appRow.getByRole("button", { name: /^Inspect$/i }).click();

    await page.getByRole("button", { name: /Move to Under Review/i }).click();
    await page
      .getByRole("alertdialog", { name: /Begin Review/i })
      .getByRole("button", { name: /Move to Under Review/i })
      .click();
    await expect(page.getByText(/ADM-SIS27-000001 is now Under Review/i)).toBeVisible();

    await page.getByLabel(/Decision Notes/i).fill("Approved for CS admission.");
    await page.getByRole("button", { name: /Approve Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Approve ADM-SIS27-000001/i })
      .getByRole("button", { name: /Approve Application/i })
      .click();
    await expect(page.getByText(/ADM-SIS27-000001 approved/i)).toBeVisible();

    // Conversion action appears ONLY after approval & converts with confirmation dialog
    await page.getByLabel("Institutional Email (Optional)").fill("rohan.mehta@alpha.edu");
    await page.getByLabel("Preferred Name (Optional)").fill("Rohan M.");
    await page.getByRole("button", { name: /Convert to Student Record/i }).click();
    const convertDialog = page.getByRole("alertdialog", {
      name: /Convert ADM-SIS27-000001 to Student Record/i,
    });
    await expect(convertDialog).toBeVisible();
    await convertDialog.getByRole("button", { name: /^Create Student Record$/i }).click();

    const conversionStatus = page.getByRole("status").filter({ hasText: /Created student record STU-/i });
    await expect(conversionStatus).toBeVisible();
    const statusText = (await conversionStatus.textContent()) ?? "";
    const match = statusText.match(/STU-\d{4}-\d{6}/);
    expect(match).toBeTruthy();
    const allocatedStudentNumber = match![0];

    await expect(page.getByText(`Enrolled Student Record: ${allocatedStudentNumber}`)).toBeVisible();
    await expect(page.getByRole("button", { name: /Convert to Student Record/i })).toHaveCount(0);

    // 2. Open SIS module in DesktopShell & verify directory, profile, and permitted edits
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Student Information System \(M2\)/i })
      .click();
    await expect(page.getByText(/Student Information System \(Module 2\)/i)).toBeVisible();
    await expect(page.getByText(allocatedStudentNumber).first()).toBeVisible();

    await page.getByRole("tab", { name: /Student Directory/i }).click();
    await page.getByLabel("Search students").fill(allocatedStudentNumber);
    await expect(page.locator("tr", { hasText: allocatedStudentNumber })).toBeVisible();
    await page.locator("tr", { hasText: allocatedStudentNumber }).getByRole("button", { name: /^Profile$/i }).click();

    const profileRegion = page.getByRole("region", {
      name: new RegExp(`Student Profile ${allocatedStudentNumber}`),
    });
    await expect(profileRegion.getByText("ADM-SIS27-000001")).toBeVisible();
    await expect(profileRegion.getByText("rohan.mehta@alpha.edu")).toBeVisible();

    await page.getByLabel("Preferred Name").fill("Rohan Mehta CSE");
    await page.getByRole("button", { name: /Save Student Profile/i }).click();
    await page
      .getByRole("alertdialog", { name: new RegExp(`Save Profile for ${allocatedStudentNumber}`) })
      .getByRole("button", { name: /^Save Student Profile$/i })
      .click();
    await expect(page.getByText(`Updated student profile ${allocatedStudentNumber}`)).toBeVisible();

    const sisA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(sisA11y.violations).toEqual([]);

    // 3. Registrar switches Alpha -> Beta (student role) & confirms SIS access denied + zero Alpha leakage
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "reg@alpha.edu");

    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Student Information System \(M2\)/i })
      .click();
    await expect(page.getByText(allocatedStudentNumber).first()).toBeVisible();
    await expect(page.getByText("Students by Institutional Status")).toBeVisible();

    const betaVal = await page
      .getByLabel("Select Active Institution")
      .locator("option", { hasText: "Beta University" })
      .getAttribute("value");
    await page.getByLabel("Select Active Institution").selectOption(betaVal!);
    await expect(page.getByText(/Institutional Access Denied/i)).toBeVisible();
    await expect(page.getByText(allocatedStudentNumber)).not.toBeVisible();

    // 4. Student account denied on standalone /workspace/sis
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "student@alpha.edu");
    await page.goto("/workspace/sis");
    await expect(page.getByText(/Institutional Access Denied/i)).toBeVisible();

    expect(serverErrors).toEqual([]);
    expect(consoleErrors, `Browser errors on ${browserName}`).toEqual([]);
  });
});
