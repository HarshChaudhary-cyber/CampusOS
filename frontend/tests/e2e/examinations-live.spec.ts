import { test, expect, Page, request as pwRequest } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

function readCookie(cookies: Array<{ name: string; value: string }>, name: string): string {
  const found = cookies.find((c) => c.name === name);
  if (!found) throw new Error(`Missing cookie ${name}`);
  return found.value;
}

function isoDateOffset(daysOffset: number): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth(), now.getDate() + daysOffset);
  const y = target.getFullYear();
  const m = String(target.getMonth() + 1).padStart(2, "0");
  const d = String(target.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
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

async function resolveUserIdByLogin(email: string): Promise<string> {
  const ctx = await pwRequest.newContext();
  try {
    const loginRes = await ctx.post("http://127.0.0.1:8000/api/v1/auth/login", {
      data: { email, password: E2E_PASSWORD },
    });
    if (!loginRes.ok()) {
      throw new Error(`Failed to resolve user ID for ${email}: ${loginRes.status()}`);
    }
    const meRes = await ctx.get("http://127.0.0.1:8000/api/v1/auth/me");
    if (!meRes.ok()) {
      throw new Error(`Failed to fetch /auth/me for ${email}: ${meRes.status()}`);
    }
    const me = (await meRes.json()) as { id: string };
    return me.id;
  } finally {
    await ctx.dispose();
  }
}

async function openExaminationsApp(page: Page, mobile: boolean) {
  if (mobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    const examsTile = page.getByRole("button", { name: /Examinations & Results/i }).first();
    await expect(examsTile).toBeVisible();
    await examsTile.click();
  } else {
    const dockBtn = page.getByRole("button", { name: /^Open Examinations & Results$/i });
    await expect(dockBtn).toBeVisible();
    await dockBtn.click();
  }
  await expect(page.getByText(/Examinations, Eligibility, Seating & Results/i)).toBeVisible();
}

test.describe.serial("Examination Management Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("full cycle -> exam -> room schedule -> eligibility -> seating -> faculty marks -> controller verify/approve -> student sees only after publish -> a11y", async ({
    page,
    browserName,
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

    // 1. Setup prerequisites via Registrar API
    await loginViaUi(page, "reg@alpha.edu", isMobile);
    const cookies = await page.context().cookies();
    const csrf = readCookie(cookies, "campusos_csrf");
    const apiBase = "http://127.0.0.1:8000/api/v1";

    const apiJson = async <T>(
      method: "GET" | "POST" | "PATCH",
      path: string,
      body?: unknown
    ): Promise<T> => {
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

    const yStart = isoDateOffset(-30);
    const yEnd = isoDateOffset(120);
    const examDate = isoDateOffset(isMobile ? 4 : 3);

    const existingYears = await apiJson<{
      items: Array<{ id: string; start_date: string; end_date: string; status: string }>;
    }>("GET", "/academics/years");
    const todayStr = isoDateOffset(0);
    let year = existingYears.items.find(
      (y) => y.status === "active" && y.start_date <= todayStr && y.end_date >= yStart
    );
    if (!year) {
      for (const yr of existingYears.items.filter((y) => y.status === "active")) {
        const yTerms = await apiJson<{ items: Array<{ id: string; status: string }> }>(
          "GET",
          `/academics/terms?academic_year_id=${yr.id}`
        );
        for (const tm of yTerms.items.filter((t) => t.status === "active")) {
          await apiJson("POST", `/academics/terms/${tm.id}/status`, { status: "completed" });
        }
        await apiJson("POST", `/academics/years/${yr.id}/status`, { status: "completed" });
      }
      year = await apiJson("POST", "/academics/years", {
        name: `AY Exam ${suffix}`,
        code: `AYE${suffix}`,
        start_date: yStart,
        end_date: yEnd,
      });
      year = await apiJson("POST", `/academics/years/${year!.id}/status`, { status: "active" });
    }

    const existingTerms = await apiJson<{
      items: Array<{ id: string; start_date: string; end_date: string; status: string }>;
    }>("GET", `/academics/terms?academic_year_id=${year!.id}`);
    let term = existingTerms.items.find((t) => t.status === "active");
    if (!term) {
      term = await apiJson("POST", "/academics/terms", {
        academic_year_id: year!.id,
        name: `Term Exam ${suffix}`,
        code: `TE${suffix}`,
        start_date: yStart,
        end_date: yEnd,
      });
      term = await apiJson("POST", `/academics/terms/${term!.id}/status`, { status: "active" });
    }

    const depts = await apiJson<{ items: Array<{ id: string; code: string }> }>(
      "GET",
      "/departments"
    );
    const deptCs = depts.items.find((d) => d.code === "CS")!;
    const programs = await apiJson<{ items: Array<{ id: string; code: string }> }>(
      "GET",
      "/academics/programs"
    );
    const progCs = programs.items.find((p) => p.code === "BTCSE")!;
    const users = await apiJson<{ items: Array<{ user_id: string; email: string }> }>(
      "GET",
      `/academics/timetables/eligible-faculty?department_id=${deptCs.id}`
    );
    const facultyUser = users.items.find((u) => u.email === "faculty@alpha.edu");

    const course = await apiJson<{ id: string }>("POST", "/academics/courses", {
      department_id: deptCs.id,
      code: `EX${suffix}`,
      title: `Distributed Systems ${suffix}`,
      credits: 4,
      course_type: "core",
    });
    await apiJson("PATCH", `/academics/courses/${course.id}`, { status: "active" });
    await apiJson("POST", "/academics/curricula", {
      program_id: progCs.id,
      course_id: course.id,
      curriculum_version: 1,
      academic_year_id: year!.id,
      semester_number: 1,
      course_category: "core",
      is_mandatory: true,
    });

    const stuList = await apiJson<{
      items: Array<{ id: string; preferred_name: string | null; full_name: string }>;
    }>("GET", "/sis/students?q=Student Alpha&limit=50");
    let studentId = stuList.items.find(
      (s) => s.preferred_name === "Student Alpha" || s.full_name === "Student Alpha"
    )?.id;

    if (!studentId) {
      const studentUserId = await resolveUserIdByLogin("student@alpha.edu");
      const admCycle = await apiJson<{ id: string }>("POST", "/admissions/cycles", {
        name: `Exam Adm ${suffix}`,
        code: `EA${suffix}`,
        academic_year_id: year!.id,
        start_date: todayStr,
        end_date: yEnd,
        application_open_date: todayStr,
        application_close_date: yEnd,
        form_schema: { fields: [] },
        programs: [{ program_id: progCs.id, intake_capacity: 60 }],
      });
      await apiJson("POST", `/admissions/cycles/${admCycle.id}/status`, { status: "open" });
      const applicant = await apiJson<{ id: string }>("POST", "/admissions/applicants", {
        full_name: "Student Alpha",
        email: "student@alpha.edu",
      });
      const admApp = await apiJson<{ id: string }>("POST", "/admissions/applications", {
        cycle_id: admCycle.id,
        applicant_id: applicant.id,
        program_id: progCs.id,
        submitted_data: {},
      });
      await apiJson("POST", `/admissions/applications/${admApp.id}/submit`, {});
      await logoutViaApi(page);

      // HOD reviews, approves, converts (linking student@alpha.edu user_id), and closes cycle
      await loginViaUi(page, "hod.cs@alpha.edu", isMobile);
      const hodCookies = await page.context().cookies();
      const hodCsrf = readCookie(hodCookies, "campusos_csrf");
      const hodJson = async <T>(
        method: "GET" | "POST" | "PATCH",
        path: string,
        body?: unknown
      ): Promise<T> => {
        const res = await page.request.fetch(`${apiBase}${path}`, {
          method,
          headers: { "Content-Type": "application/json", "X-CSRF-Token": hodCsrf },
          data: body ? JSON.stringify(body) : undefined,
        });
        if (!res.ok()) {
          throw new Error(`HOD Setup ${method} ${path} failed (${res.status()}): ${await res.text()}`);
        }
        return (await res.json()) as T;
      };
      await hodJson("POST", `/admissions/applications/${admApp.id}/review`, {
        notes: "Verified for Examination E2E",
      });
      await hodJson("POST", `/admissions/applications/${admApp.id}/decision`, {
        decision: "approved",
        notes: "Approved for Examination E2E",
      });
      const converted = await hodJson<{ id: string }>("POST", "/sis/students/convert", {
        application_id: admApp.id,
        academic_year_id: year!.id,
        academic_term_id: term!.id,
        user_id: studentUserId,
        preferred_name: "Student Alpha",
        institutional_email: "student@alpha.edu",
        notes: "Linked student@alpha.edu for Examinations E2E",
      });
      studentId = converted.id;

      const offering = await hodJson<{ id: string }>("POST", "/academics/offerings", {
        course_id: course.id,
        academic_term_id: term!.id,
        program_id: progCs.id,
      });
      await hodJson("POST", `/academics/offerings/${offering.id}/status`, { status: "open" });
      const section = await hodJson<{ id: string }>(
        "POST",
        `/academics/offerings/${offering.id}/sections`,
        {
          section_code: `SA${suffix.slice(-2)}`,
          section_name: "Section A",
          max_capacity: 25,
          faculty_user_id: facultyUser?.user_id ?? null,
        }
      );
      await hodJson("POST", "/academics/rooms", {
        department_id: deptCs.id,
        room_code: `EH-${suffix}`,
        room_name: `Exam Hall ${suffix}`,
        capacity: 15,
        room_type: "lecture_hall",
      });
      await hodJson("POST", "/academics/registrations", {
        student_id: studentId,
        section_id: section.id,
      });
    } else {
      const offering = await apiJson<{ id: string }>("POST", "/academics/offerings", {
        course_id: course.id,
        academic_term_id: term!.id,
        program_id: progCs.id,
      });
      await apiJson("POST", `/academics/offerings/${offering.id}/status`, { status: "open" });
      const section = await apiJson<{ id: string }>(
        "POST",
        `/academics/offerings/${offering.id}/sections`,
        {
          section_code: `SA${suffix.slice(-2)}`,
          section_name: "Section A",
          max_capacity: 25,
          faculty_user_id: facultyUser?.user_id ?? null,
        }
      );
      await apiJson("POST", "/academics/rooms", {
        department_id: deptCs.id,
        room_code: `EH-${suffix}`,
        room_name: `Exam Hall ${suffix}`,
        capacity: 15,
        room_type: "lecture_hall",
      });
      await apiJson("POST", "/academics/registrations", {
        student_id: studentId,
        section_id: section.id,
      });
    }

    await logoutViaApi(page);

    // 2. Exam Controller logs in -> Cycle -> Exam -> Schedule -> Candidates (attendance redacted) -> Auto-Seat
    await loginViaUi(page, "exam@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);

    await page.getByRole("button", { name: /^Cycles$/i }).click();
    await page.getByLabel("Cycle Code").fill(`EC${suffix}`);
    await page.getByLabel("Cycle Name").fill(`End Term ${suffix}`);
    await page.getByLabel("Start Date").fill(yStart);
    await page.getByLabel("End Date").fill(yEnd);
    await page.getByRole("button", { name: /Create Examination Cycle/i }).click();
    await expect(page.getByText(new RegExp(`EC${suffix}.*created`, "i"))).toBeVisible();

    const cycleRow = page.locator("tr", { hasText: `EC${suffix}` });
    await cycleRow.getByRole("button", { name: /Open Cycle/i }).click();
    await expect(cycleRow).toContainText(/open/i);

    await page.getByRole("button", { name: /^Examinations$/i }).click();
    const offSel = page.getByLabel("Course Offering");
    const offVal = await offSel
      .locator("option", { hasText: `EX${suffix}` })
      .getAttribute("value");
    await offSel.selectOption(offVal!);
    const secSel = page.getByLabel("Course Section");
    await expect(secSel.locator("option", { hasText: "Section A" })).toBeAttached();
    const secVal = await secSel.locator("option", { hasText: "Section A" }).getAttribute("value");
    await secSel.selectOption(secVal!);

    await page.getByLabel("Exam Code").fill(`EX${suffix}-F`);
    await page.getByLabel("Exam Title").fill(`Distributed Systems Final ${suffix}`);
    await page.getByLabel("Max Marks").fill("100");
    await page.getByLabel("Passing").fill("40");
    await page.getByRole("button", { name: /^Create Examination$/i }).click();
    await expect(page.getByText(new RegExp(`EX${suffix}-F created`, "i"))).toBeVisible();

    // Activate exam
    const examRow = page.locator("tr", { hasText: `EX${suffix}-F` });
    await examRow.getByRole("button", { name: /Activate Exam/i }).click();
    await expect(examRow).toContainText(/active/i);

    // Schedule exam session in EH-<suffix>
    await page.getByRole("button", { name: /^Schedule$/i }).click();
    const roomSel = page.getByLabel("Academic Room");
    const roomVal = await roomSel
      .locator("option", { hasText: `EH-${suffix}` })
      .getAttribute("value");
    await roomSel.selectOption(roomVal!);
    await page.getByLabel("Allocated Capacity").fill("10");
    await page.getByLabel("Session Date").fill(examDate);
    await page.getByRole("button", { name: /^Schedule Session$/i }).click();
    await expect(page.locator("tr", { hasText: `EH-${suffix}` })).toBeVisible();

    // Evaluate Candidates -> privacy boundary: Attendance shows "Not in scope"
    await page.getByRole("button", { name: /^Candidates$/i }).click();
    await page
      .getByRole("button", { name: /Evaluate Eligibility from Registrations/i })
      .click();
    await expect(page.getByText(`EX${suffix}-F-`)).toBeVisible();
    await expect(page.getByText("Not in scope").first()).toBeVisible();

    // Auto-Assign Seating
    await page.getByRole("button", { name: /^Seating$/i }).click();
    await page.getByRole("button", { name: /Auto-Assign Eligible Candidates/i }).click();
    await expect(page.getByRole("cell", { name: "S-001" })).toBeVisible();

    // WCAG 2.1 AA check on ExaminationsApp
    const axeCtrl = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
      .analyze();
    expect(axeCtrl.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);

    await logoutViaApi(page);

    // 3. Faculty logs in -> enters marks (85) -> submits for verification
    await loginViaUi(page, "faculty@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);
    const examPickFac = page.getByLabel("Exam:");
    const examFacOpt = await examPickFac
      .locator("option", { hasText: `EX${suffix}-F` })
      .getAttribute("value");
    await examPickFac.selectOption(examFacOpt!);

    await page.getByRole("button", { name: /^Marks$/i }).click();
    const markInput = page.locator("input[type='number'][aria-label*='Marks for']").first();
    await expect(markInput).toBeVisible();
    await markInput.fill("85");
    await page.getByRole("button", { name: /Submit Marks for Verification/i }).click();
    await expect(page.getByText(/Marks submitted for verification/i)).toBeVisible();

    await logoutViaApi(page);

    // 4. Exam Controller verifies marks -> calculates -> approves (still unpublished)
    await loginViaUi(page, "exam@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);
    const examPickCtrl = page.getByLabel("Exam:");
    const examCtrlOpt = await examPickCtrl
      .locator("option", { hasText: `EX${suffix}-F` })
      .getAttribute("value");
    await examPickCtrl.selectOption(examCtrlOpt!);

    await page.getByRole("button", { name: /^Marks$/i }).click();
    await page.getByRole("button", { name: /^Verify Marks$/i }).click();
    await expect(page.getByText(/Verified marks for/i)).toBeVisible();
    await expect(page.getByText(/Verifying marks/i)).toBeHidden();

    await page.getByRole("button", { name: /^Results$/i }).click();
    await page.getByRole("button", { name: /Calculate Results/i }).click();
    await expect(page.getByText(/85\.00 \/ 100\.00/)).toBeVisible();
    await page.getByRole("button", { name: /Approve Results/i }).click();
    await expect(page.getByText(/Examination results approved/i)).toBeVisible();
    await logoutViaApi(page);

    // 5. Student MUST NOT see un-published results
    await loginViaUi(page, "student@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);
    await expect(page.getByText("My Official Examination Results")).toBeVisible();
    await expect(page.getByText(`Distributed Systems Final ${suffix}`)).toHaveCount(0);
    await logoutViaApi(page);

    // 6. Exam Controller publishes results
    await loginViaUi(page, "exam@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);
    await page.getByLabel("Exam:").selectOption(examCtrlOpt!);
    await page.getByRole("button", { name: /^Results$/i }).click();
    await page.getByRole("button", { name: /Publish Results/i }).click();
    await expect(page.getByText(/Results published officially and visible to students/i)).toBeVisible();
    await logoutViaApi(page);

    // 7. Student NOW sees official published result + WCAG a11y pass
    await loginViaUi(page, "student@alpha.edu", isMobile);
    await openExaminationsApp(page, isMobile);
    const pubRow = page.locator("tr", { hasText: `Distributed Systems Final ${suffix}` });
    await expect(pubRow).toBeVisible();
    await expect(pubRow).toContainText(/85\.00 \/ 100\.00/);

    const axeStu = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
      .analyze();
    expect(axeStu.violations.filter((v) => v.impact === "critical" || v.impact === "serious")).toEqual([]);

    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
    void browserName;
  });
});
