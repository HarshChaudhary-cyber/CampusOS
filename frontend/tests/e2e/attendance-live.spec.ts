import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

const WEEKDAY_NAMES = [
  "sunday",
  "monday",
  "tuesday",
  "wednesday",
  "thursday",
  "friday",
  "saturday",
] as const;

function todayLocalIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function isoDateOffset(daysOffset: number): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + daysOffset);
  const y = target.getFullYear();
  const m = String(target.getMonth() + 1).padStart(2, "0");
  const d = String(target.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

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
  const cookies = await page.context().cookies();
  const csrf = readCookie(cookies, "campusos_csrf");
  await page.request.post("http://127.0.0.1:8000/api/v1/auth/logout", {
    headers: { "X-CSRF-Token": csrf },
  });
}

test.describe.serial("Attendance Management Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("faculty opens occurrence -> marks/submits -> HOD locks -> blocks ordinary edits -> audited correction -> summaries & a11y", async ({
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
          (txt.includes("status of 409") ||
            txt.includes("status of 403") ||
            txt.includes("status of 422"))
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

    // 1. Setup real prerequisite data via Alpha Registrar session APIs
    await loginViaUi(page, "reg@alpha.edu", isMobile);
    const cookies = await page.context().cookies();
    const csrf = readCookie(cookies, "campusos_csrf");
    const apiBase = "http://127.0.0.1:8000/api/v1";

    const apiJson = async <T>(method: "GET" | "POST" | "PATCH", path: string, body?: unknown): Promise<T> => {
      const res = await page.request.fetch(`${apiBase}${path}`, {
        method,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrf,
        },
        data: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok()) {
        throw new Error(`Setup API ${method} ${path} failed (${res.status()}): ${await res.text()}`);
      }
      return (await res.json()) as T;
    };

    const todayStr = todayLocalIso();
    const tomorrowStr = isoDateOffset(1);
    const yStart = isoDateOffset(-30);
    const yEnd = isoDateOffset(120);

    type YearSummary = {
      id: string;
      code: string;
      start_date: string;
      end_date: string;
      status: string;
    };
    type TermSummary = {
      id: string;
      start_date: string;
      end_date: string;
      status: string;
    };

    const existingYears = await apiJson<{ items: YearSummary[] }>("GET", "/academics/years");

    let resolvedYear = existingYears.items.find(
      (y) => y.status !== "archived" && y.start_date <= todayStr && y.end_date >= tomorrowStr
    );

    if (!resolvedYear) {
      for (const yr of existingYears.items.filter((y) => y.status === "active")) {
        const yTerms = await apiJson<{ items: TermSummary[] }>(
          "GET",
          `/academics/terms?academic_year_id=${yr.id}`
        );
        for (const tm of yTerms.items.filter((t) => t.status === "active")) {
          await apiJson("POST", `/academics/terms/${tm.id}/status`, { status: "completed" });
        }
        await apiJson("POST", `/academics/years/${yr.id}/status`, { status: "completed" });
      }
      resolvedYear = await apiJson<YearSummary>("POST", "/academics/years", {
        name: `AY Attendance ${suffix}`,
        code: `AYA${suffix}`,
        start_date: yStart,
        end_date: yEnd,
      });
    } else if (resolvedYear.status !== "active") {
      for (const yr of existingYears.items.filter(
        (y) => y.status === "active" && y.id !== resolvedYear?.id
      )) {
        const yTerms = await apiJson<{ items: TermSummary[] }>(
          "GET",
          `/academics/terms?academic_year_id=${yr.id}`
        );
        for (const tm of yTerms.items.filter((t) => t.status === "active")) {
          await apiJson("POST", `/academics/terms/${tm.id}/status`, { status: "completed" });
        }
        await apiJson("POST", `/academics/years/${yr.id}/status`, { status: "completed" });
      }
    }
    if (resolvedYear.status === "draft") {
      resolvedYear = await apiJson<YearSummary>("POST", `/academics/years/${resolvedYear.id}/status`, {
        status: "active",
      });
    }
    const year: YearSummary = resolvedYear;

    const existingTerms = await apiJson<{ items: TermSummary[] }>(
      "GET",
      `/academics/terms?academic_year_id=${year.id}`
    );
    let resolvedTerm = existingTerms.items.find(
      (t) => t.status !== "archived" && t.start_date <= todayStr && t.end_date >= tomorrowStr
    );
    if (!resolvedTerm) {
      resolvedTerm = await apiJson<TermSummary>("POST", "/academics/terms", {
        academic_year_id: year.id,
        name: `Term Attendance ${suffix}`,
        code: `TMA${suffix}`,
        start_date: todayStr,
        end_date: tomorrowStr,
      });
    }
    if (resolvedTerm.status === "draft") {
      resolvedTerm = await apiJson<TermSummary>("POST", `/academics/terms/${resolvedTerm.id}/status`, {
        status: "active",
      });
    }
    const term: TermSummary = resolvedTerm;

    const cycleOpenDate = term.start_date;
    const cycleCloseDate = term.end_date;

    const depts = await apiJson<{ items: Array<{ id: string; code: string }> }>(
      "GET",
      "/departments"
    );
    const csDept = depts.items.find((d) => d.code === "CS")!;
    const progName = `B.Tech Attendance ${suffix}`;
    const csProg = await apiJson<{ id: string }>("POST", "/academics/programs", {
      department_id: csDept.id,
      name: progName,
      code: `PA${suffix}`,
      degree_type: "undergraduate",
      duration_semesters: 8,
    });
    await apiJson("PATCH", `/academics/programs/${csProg.id}`, { status: "active" });

    const course = await apiJson<{ id: string }>("POST", "/academics/courses", {
      department_id: csDept.id,
      code: `ATT${suffix}`,
      title: `Distributed Attendance Lab ${suffix}`,
      credits: 4,
      course_type: "core",
    });
    await apiJson("PATCH", `/academics/courses/${course.id}`, { status: "active" });

    await apiJson("POST", "/academics/curricula", {
      program_id: csProg.id,
      course_id: course.id,
      curriculum_version: 1,
      academic_year_id: year.id,
      semester_number: 1,
      course_category: "core",
      is_mandatory: true,
    });

    // Convert an approved application into a live enrolled student (Registrar creates+submits, HOD reviews+approves+converts for maker-checker)
    const cycle = await apiJson<{ id: string }>("POST", "/admissions/cycles", {
      name: `Cycle Att ${suffix}`,
      code: `CYA${suffix}`,
      academic_year_id: year.id,
      start_date: cycleOpenDate,
      end_date: cycleCloseDate,
      application_open_date: cycleOpenDate,
      application_close_date: cycleCloseDate,
      form_schema: { fields: [] },
      programs: [{ program_id: csProg.id, intake_capacity: 50 }],
    });
    await apiJson("POST", `/admissions/cycles/${cycle.id}/status`, { status: "open" });

    const applicant = await apiJson<{ id: string }>("POST", "/admissions/applicants", {
      full_name: `Rohan Attendance ${suffix}`,
      email: `rohan.${suffix.toLowerCase()}@alpha.edu`,
    });
    const appRec = await apiJson<{ id: string }>("POST", "/admissions/applications", {
      cycle_id: cycle.id,
      applicant_id: applicant.id,
      program_id: csProg.id,
      submitted_data: {},
    });
    await apiJson("POST", `/admissions/applications/${appRec.id}/submit`, {});

    await logoutViaApi(page);

    // HOD CS reviews, approves (maker-checker!), and converts into Student
    await loginViaUi(page, "hod.cs@alpha.edu", isMobile);
    const hodSetupCookies = await page.context().cookies();
    const hodSetupCsrf = readCookie(hodSetupCookies, "campusos_csrf");
    const hodApiJson = async <T>(
      method: "GET" | "POST" | "PATCH",
      path: string,
      body?: unknown
    ): Promise<T> => {
      const res = await page.request.fetch(`${apiBase}${path}`, {
        method,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": hodSetupCsrf,
        },
        data: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok()) {
        throw new Error(
          `HOD setup API ${method} ${path} failed (${res.status()}): ${await res.text()}`
        );
      }
      return (await res.json()) as T;
    };
    await hodApiJson("POST", `/admissions/applications/${appRec.id}/review`, {
      notes: "Verified eligibility for attendance E2E",
    });
    await hodApiJson("POST", `/admissions/applications/${appRec.id}/decision`, {
      decision: "approved",
      notes: "Approved for attendance E2E",
    });
    const student = await hodApiJson<{ id: string; student_number: string }>(
      "POST",
      "/sis/students/convert",
      {
        application_id: appRec.id,
        academic_year_id: year.id,
        academic_term_id: term.id,
        notes: "Converted for attendance E2E",
      }
    );

    const offering = await hodApiJson<{ id: string }>("POST", "/academics/offerings", {
      academic_term_id: term.id,
      course_id: course.id,
      program_id: csProg.id,
    });
    await hodApiJson("POST", `/academics/offerings/${offering.id}/status`, { status: "open" });

    const section = await hodApiJson<{ id: string }>(
      "POST",
      `/academics/offerings/${offering.id}/sections`,
      {
        section_code: "SEC-A",
        section_name: "Morning Batch",
        max_capacity: 50,
      }
    );

    await hodApiJson("POST", "/academics/registrations", {
      student_id: student.id,
      section_id: section.id,
    });

    const facList = await hodApiJson<{ items: Array<{ user_id: string; email: string }> }>(
      "GET",
      `/academics/timetables/eligible-faculty?department_id=${csDept.id}`
    );
    const priyaFac = facList.items.find((f) => f.email === "faculty@alpha.edu")!;

    const room = await hodApiJson<{ id: string }>("POST", "/academics/rooms", {
      department_id: csDept.id,
      room_code: `RM${suffix}`,
      room_name: `Lecture Hall ${suffix}`,
      capacity: 80,
      room_type: "lecture_hall",
    });

    const tt = await hodApiJson<{ id: string }>("POST", "/academics/timetables", {
      academic_term_id: term.id,
      department_id: csDept.id,
      program_id: csProg.id,
      name: `TT Attendance ${suffix}`,
      timezone: "Asia/Kolkata",
      effective_start_date: term.start_date,
      effective_end_date: term.end_date,
    });

    const startTime = isMobile ? "11:00" : "09:00";
    const endTime = isMobile ? "12:00" : "10:00";
    const todayWd = WEEKDAY_NAMES[new Date().getDay()] ?? "monday";
    await hodApiJson("POST", `/academics/timetables/${tt.id}/sessions`, {
      course_section_id: section.id,
      room_id: room.id,
      faculty_user_id: priyaFac.user_id,
      day_of_week: todayWd,
      start_time: startTime,
      end_time: endTime,
      effective_start_date: term.start_date,
      effective_end_date: term.end_date,
      session_type: "lecture",
    });
    await hodApiJson("POST", `/academics/timetables/${tt.id}/submit-review`, {});
    await hodApiJson("POST", `/academics/timetables/${tt.id}/approve`, {});
    await logoutViaApi(page);

    // Registrar publishes approved timetable
    await loginViaUi(page, "reg@alpha.edu", isMobile);
    const pubCookies = await page.context().cookies();
    const pubCsrf = readCookie(pubCookies, "campusos_csrf");
    const pubRes = await page.request.post(`${apiBase}/academics/timetables/${tt.id}/publish`, {
      headers: { "X-CSRF-Token": pubCsrf },
    });
    if (!pubRes.ok()) {
      throw new Error(`Publish timetable failed (${pubRes.status()}): ${await pubRes.text()}`);
    }

    await logoutViaApi(page);

    // 2. Log in as assigned CS Faculty -> open Attendance workspace -> verify scheduled class
    await loginViaUi(page, "faculty@alpha.edu", isMobile);
    if (isMobile) {
      await page.getByRole("button", { name: /^Modules$/i }).click();
      await page.getByRole("button", { name: /Attendance Management/i }).click();
      await expect(page.getByRole("heading", { name: /Attendance Management/i })).toBeVisible();
    } else {
      await page.goto("/workspace/attendance");
      await expect(page.getByRole("heading", { name: /Attendance Management/i })).toBeVisible();
    }
    const targetOccRow = page
      .locator("div")
      .filter({ hasText: `ATT${suffix} · SEC-A` })
      .filter({ has: page.getByRole("button", { name: /^Open Attendance$/i }) })
      .last();
    await expect(targetOccRow).toBeVisible();

    if (browserName === "chromium") {
      const a11yResults = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
        .analyze();
      expect(a11yResults.violations).toEqual([]);
    }

    // Open attendance session for today's scheduled occurrence
    await targetOccRow.getByRole("button", { name: /^Open Attendance$/i }).click();
    await expect(page.getByText(new RegExp(`Rohan Attendance ${suffix}`)).first()).toBeVisible();
    await expect(page.locator("span", { hasText: /^Unmarked$/ }).first()).toBeVisible();

    // Mark student Present, save, and submit
    const presentBtn = page.getByRole("button", { name: /^Present$/i });
    await expect(presentBtn).toBeEnabled();
    await presentBtn.click();
    await page.getByRole("button", { name: /Save Attendance Marks/i }).click();
    await expect(page.getByText(/Saved attendance marks/i)).toBeVisible();

    await page.getByRole("button", { name: /Submit Attendance Session/i }).click();
    await expect(page.getByText(/Submitted attendance session/i)).toBeVisible();

    // Faculty cannot lock or correct
    await expect(page.getByRole("button", { name: /^Lock Session$/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Apply Audited Correction/i })).toHaveCount(0);

    await logoutViaApi(page);

    // 3. Log in as HOD CS -> inspect session -> lock -> verify ordinary edit blocked -> apply audited correction
    await loginViaUi(page, "hod.cs@alpha.edu", isMobile);
    await page.goto("/workspace/attendance");
    const hodOccRow = page
      .locator("div")
      .filter({ hasText: `ATT${suffix} · SEC-A` })
      .filter({ has: page.getByRole("button", { name: /Inspect Session/i }) })
      .last();
    await expect(hodOccRow).toBeVisible();
    await hodOccRow.getByRole("button", { name: /Inspect Session/i }).click();

    await expect(page.getByRole("button", { name: /^Lock Session$/i })).toBeVisible();
    await page.getByRole("button", { name: /^Lock Session$/i }).click();
    await page.getByRole("button", { name: /Confirm Lock/i }).click();
    await expect(page.getByText(/Locked attendance session/i)).toBeVisible();

    // Ordinary marking buttons are removed once locked
    await expect(page.getByRole("button", { name: /Save Attendance Marks/i })).toHaveCount(0);

    // Apply authorized audited correction (Present -> Late) with reason
    await page.getByLabel(/Corrected Status/i).selectOption("late");
    await page
      .getByLabel(/Mandatory Correction Reason/i)
      .fill("Student checked in late with lab pass");
    await page.getByRole("button", { name: /Apply Audited Correction/i }).click();
    await expect(page.getByText(/Audited attendance correction saved/i)).toBeVisible();
    await expect(page.getByText(/record_corrected/i)).toBeVisible();

    // Check History & Summaries tab reflects real DB aggregates
    await page.getByRole("tab", { name: /History & Summaries/i }).click();
    await expect(page.getByText(`ATT${suffix} · SEC-A`).first()).toBeVisible();
    await expect(page.getByText(`Rohan Attendance ${suffix}`).first()).toBeVisible();

    // Also verify direct API 403 block on registrar/faculty trying unauthorized action doesn't happen unexpectedly
    allowExpected4xx = true;
    const postAuthCookies = await page.context().cookies();
    const hodCsrf = readCookie(postAuthCookies, "campusos_csrf");
    const lockedSessResp = await page.request.get(`${apiBase}/attendance/sessions?from_date=${todayStr}`);
    expect(lockedSessResp.status()).toBe(200);
    const lockedSessList = (await lockedSessResp.json()) as { items: Array<{ id: string }> };
    const firstLockedSession = lockedSessList.items[0];
    expect(firstLockedSession).toBeTruthy();
    const ordMarkAttempt = await page.request.put(
      `${apiBase}/attendance/sessions/${firstLockedSession!.id}/records`,
      {
        headers: { "Content-Type": "application/json", "X-CSRF-Token": hodCsrf },
        data: JSON.stringify({ records: [{ student_id: student.id, status: "absent" }] }),
      }
    );
    expect(ordMarkAttempt.status()).toBe(409);

    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
