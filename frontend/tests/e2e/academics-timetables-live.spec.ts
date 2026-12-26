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

test.describe.serial("Academics Timetables & Scheduling (FastAPI + PostgreSQL 16)", () => {
  test("rooms -> draft timetable -> room/faculty/student conflicts -> resolve -> review/approve/publish -> immutability -> v2 & mobile", async ({
    page,
    browserName,
  }, testInfo) => {
    test.setTimeout(90_000);
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];
    let allowExpected4xx = false;

    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const txt = msg.text();
        if (
          txt.includes("status of 401") &&
          (page.url().includes("/login") || msg.location().url.endsWith("/auth/me"))
        ) {
          return;
        }
        if (
          allowExpected4xx &&
          (txt.includes("status of 409") || txt.includes("status of 403") || txt.includes("status of 422"))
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

      await page.getByRole("tab", { name: /^Timetables & Rooms$/i }).click();
      await page.getByRole("tab", { name: /Schedule Builder/i }).click();
      await expect(page.getByText("CS401 (SEC-A)").last()).toBeVisible();
      await expect(page.getByText("CS402 (SEC-A)").last()).toBeVisible();

      const mobileA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
      expect(mobileA11y.violations).toEqual([]);
      expect(serverErrors).toEqual([]);
      expect(consoleErrors).toEqual([]);
      return;
    }

    // 1. Registrar prepares AY30 + active FALL30 + CS401/CS402/ME201 + student Kabir Sen registered in CS401 & CS402
    await loginAndSelectAlpha(page, "reg@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();
    await expect(page.getByText(/Institutional Academic Foundation/i)).toBeVisible();

    // Create AY30 in draft status and wait for AY30 card (proves loadAcademicData has completed)
    await page.getByLabel("Academic year code").fill("AY30");
    await page.getByLabel("Academic year name").fill("2030-2031");
    await page.getByLabel("Academic year start date").fill("2030-07-01");
    await page.getByLabel("Academic year end date").fill("2031-06-30");
    await page.getByRole("button", { name: /Create Year/i }).click();
    await expect(page.getByText(/Academic year created in draft status/i)).toBeVisible();
    await expect(page.getByText("AY30")).toBeVisible();

    // Complete any previously active academic year (after completing its active terms) before activating AY30
    const yearCompleteBtn = page.getByRole("button", { name: /^Complete$/i }).first();
    if (await yearCompleteBtn.isVisible()) {
      await page.getByRole("tab", { name: /^Terms$/i }).click();
      while (true) {
        const termCompleteBtn = page.getByRole("button", { name: /^Complete$/i }).first();
        if (!(await termCompleteBtn.isVisible().catch(() => false))) break;
        await termCompleteBtn.click();
        await page
          .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
          .getByRole("button", { name: /^Confirm Action$/i })
          .click();
        await expect(page.getByText(/transitioned to completed/i)).toBeVisible();
      }
      await page.getByRole("tab", { name: /^Academic Years$/i }).click();
      await page.getByRole("button", { name: /^Complete$/i }).first().click();
      await page
        .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
        .getByRole("button", { name: /^Confirm Action$/i })
        .click();
      await expect(page.getByText(/transitioned to completed/i)).toBeVisible();
    }

    const ayCard = page
      .locator("div", { hasText: "AY30" })
      .filter({ has: page.getByRole("button", { name: /^Activate$/i }) })
      .last();
    await ayCard.getByRole("button", { name: /^Activate$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Academic year AY30 transitioned to active/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Terms$/i }).click();
    await selectOptionByRegex(page.getByLabel("Term parent academic year"), /AY30/);
    await page.getByLabel("Academic term code").fill("FALL30");
    await page.getByLabel("Academic term name").fill("Fall 2030");
    await page.getByLabel("Academic term start date").fill("2030-08-01");
    await page.getByLabel("Academic term end date").fill("2030-12-15");
    await page.getByRole("button", { name: /Create Term/i }).click();
    await expect(page.getByText(/Academic term created in draft status/i)).toBeVisible();

    const termCard = page
      .locator("div", { hasText: "FALL30" })
      .filter({ has: page.getByRole("button", { name: /^Activate$/i }) })
      .first();
    await termCard.getByRole("button", { name: /^Activate$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm academic lifecycle action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Academic term FALL30 transitioned to active/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Course Catalog$/i }).click();
    for (const [deptPat, code, title] of [
      [/^CS —/, "CS401", "Distributed Systems"],
      [/^CS —/, "CS402", "Compiler Design"],
      [/^ME —/, "ME201", "Fluid Mechanics"],
    ] as const) {
      await selectOptionByRegex(page.getByLabel("Course department"), deptPat);
      await page.getByLabel("Course code").fill(code);
      await page.getByLabel("Course title").fill(title);
      await page.getByLabel("Course credits").fill("4");
      await page.getByRole("button", { name: /Create Course/i }).click();
      await expect(page.locator("span", { hasText: code }).first()).toBeVisible();
    }

    await page.getByRole("tab", { name: /^Curriculum$/i }).click();
    await selectOptionByRegex(page.getByLabel("Select program for curriculum"), /^BTCSE —/);
    for (const coursePat of [/^CS401 —/, /^CS402 —/]) {
      await selectOptionByRegex(page.getByLabel("Curriculum course"), coursePat);
      await page.getByLabel("Curriculum semester number").fill("6");
      await page.getByRole("button", { name: /Add to Curriculum/i }).click();
      await expect(page.getByText(/Course linked to program curriculum/i)).toBeVisible();
    }

    // Create Offerings + Sections + Open CS401 & CS402
    await page.getByRole("tab", { name: /Offerings & Sections/i }).click();
    for (const code of ["CS401", "CS402"] as const) {
      await selectOptionByRegex(page.getByLabel("Offering Course"), new RegExp(`^${code}`));
      await selectOptionByRegex(page.getByLabel("Offering Academic Term"), /^FALL30/);
      await selectOptionByRegex(page.getByLabel("Offering Program Restriction"), /^BTCSE/);
      await page.getByRole("button", { name: /Create Offering/i }).click();
      await expect(page.getByText(/Course offering created/i)).toBeVisible();

      await page.getByPlaceholder("SEC-A").fill("SEC-A");
      await page.getByPlaceholder("Lecture Section A").fill(`${code} Section A`);
      await page.getByLabel("Max Capacity").fill("40");
      await page.getByRole("button", { name: /Create Section/i }).click();
      await expect(page.getByText(/Course section created/i)).toBeVisible();

      const card = page
        .locator("div", { hasText: code })
        .filter({ has: page.getByRole("button", { name: /^Open$/i }) })
        .first();
      await card.getByRole("button", { name: /^Open$/i }).click();
      await page
        .getByRole("alertdialog", { name: /Confirm offering or registration action/i })
        .getByRole("button", { name: /^Confirm Action$/i })
        .click();
      await expect(page.getByText(new RegExp(`Course offering ${code} transitioned to open`))).toBeVisible();
    }

    // Register student Kabir Sen via Admissions -> Approve -> Convert -> Register in BOTH CS401 & CS402
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })
      .click();
    await page.getByRole("tab", { name: /^Admission Cycles$/i }).click();
    await page.getByRole("button", { name: /Create admission cycle/i }).click();
    await page.getByLabel("Cycle Code").fill("TT30");
    await page.getByLabel("Cycle Name").fill("Timetable Intake 2030");
    await page.getByLabel("Cycle Start Date").fill(isoDateOffset(0));
    await page.getByLabel("Cycle End Date").fill(isoDateOffset(60));
    await page.getByLabel("Application Open Date (Inclusive)").fill(isoDateOffset(0));
    await page.getByLabel("Application Close Date (Inclusive)").fill(isoDateOffset(14));
    await page.getByLabel(/BTCSE — B\.Tech Computer Science/i).check();
    await page.getByLabel("Intake capacity for BTCSE").fill("50");
    await page.getByRole("button", { name: /^Create Cycle$/i }).click();
    await expect(page.getByText(/Admission cycle TT30 created/i)).toBeVisible();

    await page.getByLabel("Search admission cycles").fill("TT30");
    await page.getByRole("button", { name: /^Open$/i }).click();
    await page
      .getByRole("alertdialog", { name: /Transition TT30 to Open/i })
      .getByRole("button", { name: /^Mark Open$/i })
      .click();
    await expect(page.getByText(/Admission cycle TT30 transitioned to Open/i)).toBeVisible();
    await page.getByLabel("Search admission cycles").fill("");

    await page.getByRole("tab", { name: /^Applicants$/i }).click();
    await page.getByRole("button", { name: /Register Applicant/i }).click();
    await page.getByLabel("Full Legal Name").fill("Kabir Sen");
    await page.getByLabel("Email Address").fill("kabir.sen@example.org");
    await page.getByRole("button", { name: /^Register Applicant$/i }).last().click();
    await expect(page.getByText(/Applicant Kabir Sen registered/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await page.getByRole("button", { name: /New Application/i }).click();
    await page.getByLabel("Open Admission Cycle").selectOption({ label: "TT30 — Timetable Intake 2030" });
    await expect(page.getByLabel("Program in Cycle")).toHaveValue(/.+/);
    await page
      .getByLabel("Existing Applicant")
      .selectOption({ label: "Kabir Sen (kabir.sen@example.org)" });
    await page.getByRole("button", { name: /Create Draft Application/i }).click();
    await expect(page.getByText(/Created draft application ADM-TT30-000001/i)).toBeVisible();

    await page.getByRole("button", { name: /Submit Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Submit ADM-TT30-000001/i })
      .getByRole("button", { name: /^Submit Application$/i })
      .click();
    await expect(page.getByText(/ADM-TT30-000001 submitted for review/i)).toBeVisible();

    // Sign out -> HOD CS approves & converts Kabir Sen (maker-checker separation) -> registers Kabir Sen -> signs back in as Registrar
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "hod.cs@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Admissions & Enrollment \(M1\)/i })
      .click();
    await page.getByRole("tab", { name: /^Applications$/i }).click();

    await page.locator("tr", { hasText: "ADM-TT30-000001" }).getByRole("button", { name: /^Inspect$/i }).click();
    await page.getByRole("button", { name: /Move to Under Review/i }).click();
    await page
      .getByRole("alertdialog", { name: /Begin Review/i })
      .getByRole("button", { name: /Move to Under Review/i })
      .click();
    await expect(page.getByText(/ADM-TT30-000001 is now Under Review/i)).toBeVisible();
    await page.getByLabel(/Decision Notes/i).fill("Approved for TT30");
    await page.getByRole("button", { name: /Approve Application/i }).click();
    await page
      .getByRole("alertdialog", { name: /Approve ADM-TT30-000001/i })
      .getByRole("button", { name: /Approve Application/i })
      .click();
    await expect(page.getByText(/ADM-TT30-000001 approved/i)).toBeVisible();

    await page.getByRole("button", { name: /Convert to Student Record/i }).click();
    await page
      .getByRole("alertdialog", { name: /Convert ADM-TT30-000001 to Student Record/i })
      .getByRole("button", { name: /^Create Student Record$/i })
      .click();
    await expect(page.getByRole("status").filter({ hasText: /Created student record STU-/i })).toBeVisible();

    // Register Kabir Sen in BOTH CS401 & CS402
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();
    await page.getByRole("tab", { name: /Student Registration/i }).click();

    for (const offPat of [/^CS401.*FALL30/, /^CS402.*FALL30/]) {
      await selectOptionByRegex(page.getByLabel("Registration Offering"), offPat);
      await selectOptionByRegex(page.getByLabel("Registration Section"), /^SEC-A/);
      await selectOptionByRegex(page.getByLabel("Registration Student"), /Kabir Sen.*BTCSE.*enrolled/i);
      await page.getByRole("button", { name: /Register Student/i }).click();
      await expect(page.getByText(/Student successfully registered in course section/i)).toBeVisible();
    }

    // Sign back in as Registrar for Institution-wide Rooms, Cross-Dept Timetables, and Publication
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "reg@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();

    // 2. Timetables & Rooms workflow
    await page.getByRole("tab", { name: /^Timetables & Rooms$/i }).click();
    await page.getByRole("tab", { name: /^Rooms \(/i }).click();

    await page.getByPlaceholder("AB-101").fill("CS-101");
    await page.getByPlaceholder("Smart Lecture Hall 101").fill("CS Lecture Hall 101");
    await page.getByLabel("Capacity").fill("60");
    await selectOptionByRegex(page.getByLabel("Room Department"), /^CS —/);
    await page.getByRole("button", { name: /Create Room/i }).click();
    await expect(page.getByText(/Academic room created/i)).toBeVisible();

    await page.getByPlaceholder("AB-101").fill("AUD-1");
    await page.getByPlaceholder("Smart Lecture Hall 101").fill("Central Auditorium");
    await page.getByLabel("Capacity").fill("200");
    await page.getByLabel("Room Department").selectOption("");
    await page.getByRole("button", { name: /Create Room/i }).click();
    await expect(page.locator("span", { hasText: "AUD-1" }).first()).toBeVisible();

    // Create ME timetable (for cross-department HOD boundary test later) + BTCSE Fall 2030 draft timetable
    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    await selectOptionByRegex(page.getByLabel("Timetable Academic Term"), /^FALL30/);
    await selectOptionByRegex(page.getByLabel("Timetable Department"), /^ME —/);
    await page.getByPlaceholder("CS Fall 2029 Schedule").fill("ME Fall 2030");
    await page.getByRole("button", { name: /Create Timetable/i }).click();
    await expect(page.getByText(/Draft timetable created/i)).toBeVisible();

    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    await selectOptionByRegex(page.getByLabel("Timetable Academic Term"), /^FALL30/);
    await selectOptionByRegex(page.getByLabel("Timetable Department"), /^CS —/);
    await selectOptionByRegex(page.getByLabel("Timetable Program"), /^BTCSE —/);
    await page.getByPlaceholder("CS Fall 2029 Schedule").fill("BTCSE Fall 2030");
    await page.getByRole("button", { name: /Create Timetable/i }).click();
    await expect(page.getByText(/Add Session to Draft/i)).toBeVisible();

    // Schedule CS401 on Mon 09:00-10:00 in CS-101 with Dr. Priya CS Faculty
    await selectOptionByRegex(page.getByLabel("Session Course Offering"), /^CS401/);
    await selectOptionByRegex(page.getByLabel("Session Course Section"), /^SEC-A/);
    await selectOptionByRegex(page.getByLabel("Session Faculty"), /Dr\. Priya CS Faculty/);
    await selectOptionByRegex(page.getByLabel("Session Room"), /^CS-101/);
    await page.getByLabel("Session Day of Week").selectOption("monday");
    await page.getByLabel("Session Start Time").fill("09:00");
    await page.getByLabel("Session End Time").fill("10:00");
    await page.getByRole("button", { name: /Add Session/i }).click();
    await expect(page.getByText(/Session scheduled cleanly with zero conflicts/i)).toBeVisible();

    // Schedule CS402 on Mon 09:30-10:30 in CS-101 with SAME faculty -> ROOM + FACULTY + STUDENT conflict
    await selectOptionByRegex(page.getByLabel("Session Course Offering"), /^CS402/);
    await selectOptionByRegex(page.getByLabel("Session Course Section"), /^SEC-A/);
    await selectOptionByRegex(page.getByLabel("Session Faculty"), /Dr\. Priya CS Faculty/);
    await selectOptionByRegex(page.getByLabel("Session Room"), /^CS-101/);
    await page.getByLabel("Session Day of Week").selectOption("monday");
    await page.getByLabel("Session Start Time").fill("09:30");
    await page.getByLabel("Session End Time").fill("10:30");
    await page.getByRole("button", { name: /Add Session/i }).click();
    await expect(page.getByText(/Session saved to draft with 3 blocking conflict/i)).toBeVisible();

    // Submitting with conflicts must be rejected with HTTP 409
    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    const btcseCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /Submit for Review/i }) })
      .last();
    await btcseCard.getByRole("button", { name: /Submit for Review/i }).click();
    allowExpected4xx = true;
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByRole("alert").filter({ hasText: /blocking conflict/i })).toBeVisible();
    await page.waitForTimeout(100);
    allowExpected4xx = false;

    // Inspect Conflict Review: verify ROOM_CONFLICT, FACULTY_CONFLICT & STUDENT_CONFLICT -> Fix Draft Session
    await page.getByRole("tab", { name: /Conflict Review/i }).click();
    await expect(page.getByText("ROOM_CONFLICT")).toBeVisible();
    await expect(page.getByText("FACULTY_CONFLICT")).toBeVisible();
    await expect(page.getByText("STUDENT_CONFLICT")).toBeVisible();

    // Edit CS402 session -> move to AUD-1 & TBA at 09:30-10:30 -> still leaves STUDENT_CONFLICT!
    await page.getByRole("tab", { name: /Schedule Builder/i }).click();
    await page.getByRole("button", { name: /Edit session CS402 SEC-A monday/i }).click();
    await page.getByLabel("Session Faculty").selectOption("");
    await selectOptionByRegex(page.getByLabel("Session Room"), /^AUD-1/);
    await page.getByRole("button", { name: /Save Session/i }).click();
    await expect(page.getByText(/Session saved to draft with 1 blocking conflict/i)).toBeVisible();

    // Resolve remaining STUDENT_CONFLICT by moving CS402 to adjacent slot 10:00-11:00
    await page.getByRole("tab", { name: /Conflict Review/i }).click();
    await expect(page.getByText("STUDENT_CONFLICT")).toBeVisible();
    await expect(page.getByText("ROOM_CONFLICT")).not.toBeVisible();
    await page.getByRole("button", { name: /Fix Draft Session/i }).first().click();
    await page.getByLabel("Session Start Time").fill("11:00");
    await page.getByLabel("Session End Time").fill("12:00");
    await page.getByRole("button", { name: /Save Session/i }).click();
    await expect(page.getByText(/Draft session updated cleanly with zero conflicts/i)).toBeVisible();

    const builderA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(builderA11y.violations).toEqual([]);

    // Submit -> Approve -> Publish -> Verify immutable & fork v2
    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    const btcseCleanCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /Submit for Review/i }) })
      .last();
    await btcseCleanCard.getByRole("button", { name: /Submit for Review/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Submitted "BTCSE Fall 2030" v1 for review/i)).toBeVisible();

    await page.getByRole("button", { name: /Approve Timetable/i }).first().click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Approved "BTCSE Fall 2030" v1/i)).toBeVisible();

    await page.getByRole("button", { name: /Publish Timetable/i }).first().click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Published "BTCSE Fall 2030" v1 \(immutable\)/i)).toBeVisible();

    // Verify published timetable view shows immutability banner & cannot be edited
    await page.getByRole("button", { name: /View Schedule/i }).first().click();
    await expect(page.getByText(/Published timetable version is immutable/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /Edit session CS401/i })).toHaveCount(0);

    // Fork new draft version v2 from v1
    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    await page.getByRole("button", { name: /New Draft Version/i }).first().click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Created new draft version from v1/i)).toBeVisible();
    await expect(page.getByText(/BTCSE Fall 2030 · v2/i)).toBeVisible();

    // 3. HOD CS does NOT see ME Fall 2030 (department scope enforced)
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "hod.cs@alpha.edu");
    await page.getByRole("button", { name: /Open Application Launcher/i }).click();
    await page
      .getByRole("dialog", { name: /Application Launcher/i })
      .getByRole("button", { name: /Academic Management \(M3\)/i })
      .click();
    await page.getByRole("tab", { name: /^Timetables & Rooms$/i }).click();
    await expect(page.getByText("BTCSE Fall 2030").first()).toBeVisible();
    await expect(page.getByText("ME Fall 2030")).toHaveCount(0);

    // 4. Student denied fail-closed on /workspace/academics
    await page.getByRole("button", { name: /Sign Out/i }).click();
    await expect(page).toHaveURL(/\/login$/);
    await loginAndSelectAlpha(page, "student@alpha.edu");
    await page.goto("/workspace/academics");
    await expect(page.getByText(/Academic Catalog Access Denied/i)).toBeVisible();

    expect(serverErrors).toEqual([]);
    expect(consoleErrors, `Browser errors on ${browserName}`).toEqual([]);
  });
});
