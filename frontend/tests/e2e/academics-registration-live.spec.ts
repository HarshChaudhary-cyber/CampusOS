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

async function selectOptionByRegex(selectLocator: ReturnType<Page["locator"]>, pattern: RegExp) {
  await expect(selectLocator).toBeVisible();
  let matchedValue: string | null = null;
  await expect(async () => {
    const options = await selectLocator.locator("option").all();
    for (const opt of options) {
      const txt = ((await opt.textContent()) ?? "").trim();
      if (pattern.test(txt)) {
        const val = await opt.getAttribute("value");
        if (val) {
          matchedValue = val;
          return;
        }
      }
    }
    throw new Error(`No matching option found for pattern ${pattern}`);
  }).toPass({ timeout: 15_000 });
  if (matchedValue) {
    await selectLocator.selectOption(matchedValue);
  }
}

test.describe.serial("Academics Offerings, Sections & Registration (FastAPI + PostgreSQL 16)", () => {
  test("academic setup -> offering -> section -> curriculum check -> register -> capacity -> drop -> mobile", async ({
    page,
    browserName,
  }, testInfo) => {
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    let allowExpected4xx = false;

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const txt = msg.text();
        if (page.url().includes("/login") && txt.includes("status of 401")) {
          return;
        }
        if (
          allowExpected4xx &&
          (txt.includes("status of 422") || txt.includes("status of 409"))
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

    if (isMobile) {
      await loginAndSelectAlpha(page, "hod.cs@alpha.edu", true);
      await expect(page.getByText(/Alpha University \(department_head\)/i)).toBeVisible();
      await page.getByRole("button", { name: /^Modules$/i }).click();
      await page.getByRole("button", { name: /Academic Management \(M3\)/i }).click();

      await page.getByRole("tab", { name: /Offerings & Sections/i }).click();
      await expect(page.locator("span", { hasText: "CS301" }).first()).toBeVisible();
      await expect(page.getByText(/1 \/ 1 seats enrolled/i)).toBeVisible();

      await page.getByRole("tab", { name: /Student Registration/i }).click();
      await expect(page.getByText("Meera Nair", { exact: true }).first()).toBeVisible();
      await expect(page.getByText(/CS301 \(Operating Systems/i).first()).toBeVisible();

      const mobileA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
      expect(mobileA11y.violations).toEqual([]);
      expect(serverErrors).toEqual([]);
      expect(consoleErrors).toEqual([]);
      return;
    }

    // 1. Registrar prepares AY29 + active FALL29 + CS301 (in curriculum) & CS399 (not in curriculum)
    await loginAndSelectAlpha(page, "reg@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();
    await expect(page.getByText(/Institutional Academic Foundation/i)).toBeVisible();

    await page.getByLabel("Academic year code").fill("AY29");
    await page.getByLabel("Academic year name").fill("2029-2030");
    await page.getByLabel("Academic year start date").fill("2029-07-01");
    await page.getByLabel("Academic year end date").fill("2030-06-30");
    await page.getByRole("button", { name: /Create Year/i }).click();
    await expect(page.getByText(/Academic year created in draft status/i)).toBeVisible();

    // Activate AY29
    const ayCard = page.locator("div", { hasText: "AY29" }).filter({
      has: page.getByRole("button", { name: /^Activate$/i }),
    }).first();
    await ayCard.getByRole("button", { name: /^Activate$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Academic year AY29 transitioned to active/i)).toBeVisible();

    // Create & activate FALL29 term
    await page.getByRole("tab", { name: /^Terms$/i }).click();
    await selectOptionByRegex(page.getByLabel("Term parent academic year"), /AY29/);
    await page.getByLabel("Academic term code").fill("FALL29");
    await page.getByLabel("Academic term name").fill("Fall 2029");
    await page.getByLabel("Academic term start date").fill("2029-08-01");
    await page.getByLabel("Academic term end date").fill("2029-12-15");
    await page.getByRole("button", { name: /Create Term/i }).click();
    await expect(page.getByText(/Academic term created in draft status/i)).toBeVisible();

    const termCard = page.locator("div", { hasText: "FALL29" }).filter({
      has: page.getByRole("button", { name: /^Activate$/i }),
    }).first();
    await termCard.getByRole("button", { name: /^Activate$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Academic term FALL29 transitioned to active/i)).toBeVisible();

    // Create CS301 & CS399 courses
    await page.getByRole("tab", { name: /^Course Catalog$/i }).click();
    await selectOptionByRegex(page.getByLabel("Course department"), /^CS —/);
    await page.getByLabel("Course code").fill("CS301");
    await page.getByLabel("Course title").fill("Operating Systems");
    await page.getByLabel("Course credits").fill("4");
    await page.getByRole("button", { name: /Create Course/i }).click();
    await expect(page.getByText(/Course added to institutional catalog/i)).toBeVisible();

    await selectOptionByRegex(page.getByLabel("Course department"), /^CS —/);
    await page.getByLabel("Course code").fill("CS399");
    await page.getByLabel("Course title").fill("Unlisted Seminar");
    await page.getByLabel("Course credits").fill("2");
    await page.getByLabel("Course type").selectOption("seminar");
    await page.getByRole("button", { name: /Create Course/i }).click();
    await expect(page.locator("span", { hasText: "CS399" }).first()).toBeVisible();

    // Map CS301 (not CS399) to BTCSE Curriculum
    await page.getByRole("tab", { name: /^Curriculum$/i }).click();
    await selectOptionByRegex(page.getByLabel("Select program for curriculum"), /^BTCSE —/);
    await selectOptionByRegex(page.getByLabel("Curriculum course"), /^CS301 —/);
    await page.getByLabel("Curriculum semester number").fill("5");
    await page.getByRole("button", { name: /Add to Curriculum/i }).click();
    await expect(page.getByText(/Course linked to program curriculum/i)).toBeVisible();

    // 2. Registrar creates cycle REG29 & submits Meera Nair -> HOD approves & converts to Student
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })
      .click();
    await page.getByRole("tab", { name: /^Admission Cycles$/i }).click();
    await page.getByRole("button", { name: /Create admission cycle/i }).click();
    await page.getByLabel("Cycle Code").fill("REG29");
    await page.getByLabel("Cycle Name").fill("Registration Intake 2029");
    await page.getByLabel("Cycle Start Date").fill(isoDateOffset(0));
    await page.getByLabel("Cycle End Date").fill(isoDateOffset(60));
    await page.getByLabel("Application Open Date (Inclusive)").fill(isoDateOffset(0));
    await page.getByLabel("Application Close Date (Inclusive)").fill(isoDateOffset(14));
    await page.getByLabel(/BTCSE — B\.Tech Computer Science/i).check();
    await page.getByLabel("Intake capacity for BTCSE").fill("50");
    await page.getByRole("button", { name: /^Create Cycle$/i }).click();
    await expect(page.getByText(/Admission cycle REG29 created/i)).toBeVisible();

    await page.getByLabel("Search admission cycles").fill("REG29");
    await page.getByRole("button", { name: /^Open$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Transition REG29 to Open/i })
      .getByRole("button", { name: /^Mark Open$/i })
      .click();
    await expect(page.getByText(/Admission cycle REG29 transitioned to Open/i)).toBeVisible();
    await page.getByLabel("Search admission cycles").fill("");

    await page.getByRole("tab", { name: /^Applicants$/i }).click();
    await page.getByRole("button", { name: /Register Applicant/i }).click();
    await page.getByLabel("Full Legal Name").fill("Meera Nair");
    await page.getByLabel("Email Address").fill("meera.nair@example.org");
    await page.getByRole("button", { name: /^Register Applicant$/i }).last().click();
    await expect(page.getByText(/Applicant Meera Nair registered/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await page.getByRole("button", { name: /New Application/i }).click();
    await page.getByLabel("Open Admission Cycle").selectOption({ label: "REG29 — Registration Intake 2029" });
    await expect(page.getByLabel("Program in Cycle")).toHaveValue(/.+/);
    await page
      .getByLabel("Existing Applicant")
      .selectOption({ label: "Meera Nair (meera.nair@example.org)" });
    await page.getByRole("button", { name: /Create Draft Application/i }).click();
    await expect(page.getByText(/Created draft application ADM-REG29-000001/i)).toBeVisible();

    await page.getByRole("button", { name: /Submit Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Submit ADM-REG29-000001/i })
      .getByRole("button", { name: /^Submit Application$/i })
      .click();
    await expect(page.getByText(/ADM-REG29-000001 submitted for review/i)).toBeVisible();

    // Sign out -> HOD approves & converts to Student -> manages Offerings, Sections & Registration
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);

    await loginAndSelectAlpha(page, "hod.cs@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })
      .click();
    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await page.locator("tr", { hasText: "ADM-REG29-000001" }).getByRole("button", { name: /^Inspect$/i }).click();
    await page.getByRole("button", { name: /Move to Under Review/i }).click();
    await page
      .getByRole("alertdialog", { name: /Begin Review/i })
      .getByRole("button", { name: /Move to Under Review/i })
      .click();
    await expect(page.getByText(/ADM-REG29-000001 is now Under Review/i)).toBeVisible();

    await page.getByLabel(/Decision Notes/i).fill("Eligible for B.Tech CSE");
    await page.getByRole("button", { name: /Approve Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Approve ADM-REG29-000001/i })
      .getByRole("button", { name: /Approve Application/i })
      .click();
    await expect(page.getByText(/ADM-REG29-000001 approved/i)).toBeVisible();

    await page.getByRole("button", { name: /Convert to Student Record/i }).click();
    await page
      .getByRole("alertdialog", { name: /Convert ADM-REG29-000001 to Student Record/i })
      .getByRole("button", { name: /^Create Student Record$/i })
      .click();
    await expect(page.getByRole("status").filter({ hasText: /Created student record STU-/i })).toBeVisible();

    // 3. Open Academic Management (M3) -> Offerings & Sections
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();
    await page.getByRole("tab", { name: /Offerings & Sections/i }).click();
    await expect(page.getByText(/Create Course Offering/i)).toBeVisible();

    // Create CS301 offering -> add SEC-A (cap 1) -> Open CS301 offering
    await selectOptionByRegex(page.getByLabel("Offering Course"), /^CS301/);
    await selectOptionByRegex(page.getByLabel("Offering Academic Term"), /^FALL29/);
    await selectOptionByRegex(page.getByLabel("Offering Program Restriction"), /^BTCSE/);
    await page.getByRole("button", { name: /Create Offering/i }).click();
    await expect(page.getByText(/Course offering created/i)).toBeVisible();

    await page.getByPlaceholder("SEC-A").fill("SEC-A");
    await page.getByPlaceholder("Lecture Section A").fill("OS Lecture A");
    await page.getByLabel("Max Capacity").fill("1");
    await page.getByPlaceholder("AB-104").fill("CS-201");
    await page.getByRole("button", { name: /Create Section/i }).click();
    await expect(page.getByText(/Course section created/i)).toBeVisible();

    const cs301Card = page.locator("div", { hasText: "CS301" }).filter({
      has: page.getByRole("button", { name: /^Open$/i }),
    }).first();
    await cs301Card.getByRole("button", { name: /^Open$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm offering or registration action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Course offering CS301 transitioned to open/i)).toBeVisible();

    // Create CS399 offering -> add SEC-X -> Open CS399 offering (to test curriculum rejection)
    await selectOptionByRegex(page.getByLabel("Offering Course"), /^CS399/);
    await selectOptionByRegex(page.getByLabel("Offering Academic Term"), /^FALL29/);
    await page.getByLabel("Offering Program Restriction").selectOption("");
    await page.getByRole("button", { name: /Create Offering/i }).click();
    await expect(page.locator("span", { hasText: "CS399" }).first()).toBeVisible();

    await page.getByPlaceholder("SEC-A").fill("SEC-X");
    await page.getByPlaceholder("Lecture Section A").fill("Seminar X");
    await page.getByLabel("Max Capacity").fill("2");
    await page.getByRole("button", { name: /Create Section/i }).click();
    await expect(page.getByText(/SEC-X/)).toBeVisible();

    const cs399Card = page.locator("div", { hasText: "CS399" }).filter({
      has: page.getByRole("button", { name: /^Open$/i }),
    }).first();
    await cs399Card.getByRole("button", { name: /^Open$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm offering or registration action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Course offering CS399 transitioned to open/i)).toBeVisible();

    const offeringsA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(offeringsA11y.violations).toEqual([]);

    // 4. Student Registration tab: reject non-curriculum CS399 -> register CS301 -> verify capacity -> drop -> verify restored -> re-register for mobile
    await page.getByRole("tab", { name: /Student Registration/i }).click();
    await expect(page.getByText(/Register Eligible Student into Course Section/i)).toBeVisible();

    // Select Meera Nair & CS399 -> verify 422 curriculum error
    await selectOptionByRegex(page.getByLabel("Registration Offering"), /^CS399/);
    await expect(page.getByLabel("Registration Section")).toHaveValue(/.+/);
    await selectOptionByRegex(page.getByLabel("Registration Student"), /Meera Nair.*BTCSE.*enrolled/i);

    allowExpected4xx = true;
    await Promise.all([
      page.waitForResponse(
        (res) =>
          res.url().includes("/academics/registrations") && res.request().method() === "POST"
      ),
      page.getByRole("button", { name: /Register Student/i }).click(),
    ]);
    await expect(
      page.getByRole("alert").filter({ hasText: /not mapped in the student's academic program curriculum/i })
    ).toBeVisible();
    await page.waitForTimeout(100);
    allowExpected4xx = false;

    // Register Meera Nair into CS301 SEC-A
    await selectOptionByRegex(page.getByLabel("Registration Offering"), /^CS301/);
    await expect(page.getByLabel("Registration Section")).toContainText(/SEC-A/i);
    await selectOptionByRegex(page.getByLabel("Registration Student"), /Meera Nair.*BTCSE.*enrolled/i);
    await page.getByRole("button", { name: /Register Student/i }).click();
    await expect(
      page.getByText(/Student successfully registered in course section/i)
    ).toBeVisible();

    // Switch to Offerings filter for CS301 to verify registration item & full capacity
    await selectOptionByRegex(page.getByLabel("Filter registrations by offering"), /^CS301/);
    const regRow = page.locator("div", { hasText: "Meera Nair" }).filter({
      has: page.getByRole("button", { name: /Drop Registration/i }),
    }).first();
    await expect(regRow).toBeVisible();

    // Duplicate/full attempt rejected
    allowExpected4xx = true;
    await Promise.all([
      page.waitForResponse(
        (res) =>
          res.url().includes("/academics/registrations") && res.request().method() === "POST"
      ),
      page.getByRole("button", { name: /Register Student/i }).click(),
    ]);
    await expect(
      page.getByRole("alert").filter({ hasText: /already holds an active registration/i })
    ).toBeVisible();
    await page.waitForTimeout(100);
    allowExpected4xx = false;

    const regA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(regA11y.violations).toEqual([]);

    // Drop registration & verify capacity restored
    await regRow.getByRole("button", { name: /Drop Registration/i }).click();
    const dropDialog = page.getByRole("alertdialog", {
      name: /Confirm offering or registration action/i,
    });
    await dropDialog.getByLabel(/Drop Reason/i).fill("Schedule adjustment");
    await dropDialog.getByRole("button", { name: /^Confirm Action$/i }).click();
    await expect(page.getByText(/Drop reason: Schedule adjustment/i)).toBeVisible();

    await page.getByRole("tab", { name: /Offerings & Sections/i }).click();
    await expect(page.getByText(/0 \/ 1 seats enrolled/i)).toBeVisible();

    // Re-register Meera Nair in CS301 SEC-A so mobile test observes active 1/1 enrollment
    await page.getByRole("tab", { name: /Student Registration/i }).click();
    await selectOptionByRegex(page.getByLabel("Registration Offering"), /^CS301/);
    await expect(page.getByLabel("Registration Section")).toContainText(/SEC-A/i);
    await selectOptionByRegex(page.getByLabel("Registration Student"), /Meera Nair.*BTCSE.*enrolled/i);
    await page.getByRole("button", { name: /Register Student/i }).click();
    await expect(
      page.getByText(/Student successfully registered in course section/i)
    ).toBeVisible();

    // 5. Verify Student role fails closed on Academic Management (M3)
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "student@alpha.edu");
    await page.goto("/workspace/academics");
    await expect(page.getByText(/Academic Catalog Access Denied/i)).toBeVisible();

    expect(serverErrors).toEqual([]);
    expect(consoleErrors, `Browser errors on ${browserName}`).toEqual([]);
  });
});
