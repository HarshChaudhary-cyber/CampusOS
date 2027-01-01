import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const API_BASE = "http://127.0.0.1:8000/api/v1";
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
  if (mobile) {
    await expect(page.getByText(/Alpha University \(/i)).toBeVisible();
  } else {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Alpha University/i);
  }
}

async function ensureMobileTimetableFixtures(page: Page): Promise<{
  timetableName: string;
  course1Code: string;
  course2Code: string;
}> {
  await loginAndSelectAlpha(page, "reg@alpha.edu", true);
  const cookies = await page.context().cookies();
  const csrf = readCookie(cookies, "campusos_csrf");
  const apiJson = async <T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> => {
    const res = await page.request.fetch(`${API_BASE}${path}`, {
      method,
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      data: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok()) {
      throw new Error(`Mobile fixture API ${method} ${path} failed (${res.status()}): ${await res.text()}`);
    }
    return (await res.json()) as T;
  };

  type Dept = { id: string; code: string };
  type Prog = { id: string; code: string };
  type Yr = { id: string; code: string; name: string; start_date: string; end_date: string; status: string };
  type Tm = {
    id: string;
    academic_year_id: string;
    code: string;
    name: string;
    start_date: string;
    end_date: string;
    status: string;
  };
  type Crs = { id: string; code: string };
  type Off = { id: string; course_code: string; academic_term_id: string; status: string };
  type Sec = { id: string; section_code: string };
  type Rm = { id: string; room_code: string };
  type Tt = {
    id: string;
    academic_term_id: string;
    department_id: string;
    program_id: string | null;
    name: string;
    version_number: number;
    status: string;
    session_count: number;
  };
  type TtSession = {
    id: string;
    course_section_id: string;
    course_code: string;
    section_code: string;
  };

  const parseIsoDay = (isoDate: string): number => {
    const [yStr, mStr, dStr] = isoDate.split("-");
    if (!yStr || !mStr || !dStr) {
      throw new Error(`Invalid ISO date '${isoDate}'.`);
    }
    const y = Number(yStr);
    const m = Number(mStr);
    const d = Number(dStr);
    return Math.floor(Date.UTC(y, m - 1, d) / 86_400_000);
  };
  const formatIsoDay = (epochDay: number): string =>
    new Date(epochDay * 86_400_000).toISOString().slice(0, 10);
  const findNonOverlappingTermWindow = (
    year: Yr,
    existingTerms: Tm[]
  ): { start_date: string; end_date: string } => {
    const yearStart = parseIsoDay(year.start_date);
    const yearEnd = parseIsoDay(year.end_date);
    const occupied = existingTerms
      .filter((t) => t.status !== "archived")
      .map((t) => ({ start: parseIsoDay(t.start_date), end: parseIsoDay(t.end_date) }))
      .sort((a, b) => a.start - b.start);

    let cursor = yearStart;
    for (const slot of occupied) {
      if (slot.start - cursor >= 2) {
        const end = Math.min(cursor + 30, slot.start - 1);
        return { start_date: formatIsoDay(cursor), end_date: formatIsoDay(end) };
      }
      cursor = Math.max(cursor, slot.end + 1);
    }
    if (yearEnd - cursor >= 1) {
      const end = Math.min(cursor + 30, yearEnd);
      return { start_date: formatIsoDay(cursor), end_date: formatIsoDay(end) };
    }
    throw new Error(
      `Fixture precondition failed: active academic year '${year.code}' has no non-overlapping term window available for mobile timetable fixtures.`
    );
  };

  const timetableName = "BTCSE Mobile Fall 2031";
  const course1Code = "MCS401";
  const course2Code = "MCS402";

  const depts = await apiJson<{ items: Dept[] }>("GET", "/departments");
  const csDept = depts.items.find((d) => d.code === "CS");
  if (!csDept) throw new Error("CS department missing");
  const progs = await apiJson<{ items: Prog[] }>("GET", "/academics/programs?limit=100");
  const btcse = progs.items.find((p) => p.code === "BTCSE");
  if (!btcse) throw new Error("BTCSE program missing");

  const verifyExactTwoSessions = (
    sessions: TtSession[],
    expectedSecIds: readonly [string, string] | null,
    contextLabel: string
  ) => {
    if (expectedSecIds) {
      const sec1Matches = sessions.filter((s) => s.course_section_id === expectedSecIds[0]);
      const sec2Matches = sessions.filter((s) => s.course_section_id === expectedSecIds[1]);
      const unexpected = sessions.filter(
        (s) => s.course_section_id !== expectedSecIds[0] && s.course_section_id !== expectedSecIds[1]
      );
      if (sec1Matches.length !== 1 || sec2Matches.length !== 1 || unexpected.length > 0) {
        throw new Error(
          `${contextLabel}: expected exact unique sessions for ${course1Code} SEC-A and ${course2Code} SEC-A, found ${sessions.length} total.`
        );
      }
      return;
    }

    const c1Matches = sessions.filter(
      (s) => s.course_code === course1Code && s.section_code === "SEC-A"
    );
    const c2Matches = sessions.filter(
      (s) => s.course_code === course2Code && s.section_code === "SEC-A"
    );
    if (sessions.length !== 2 || c1Matches.length !== 1 || c2Matches.length !== 1) {
      throw new Error(
        `${contextLabel}: expected exact unique sessions for ${course1Code} SEC-A and ${course2Code} SEC-A, found ${sessions.length} total.`
      );
    }
  };

  const ensureTermOfferingsAndRoom = async (termId: string) => {
    const courses = await apiJson<{ items: Crs[] }>("GET", "/academics/courses?limit=100");
    const c1 =
      courses.items.find((c) => c.code === course1Code) ??
      (await apiJson<Crs>("POST", "/academics/courses", {
        department_id: csDept.id,
        code: course1Code,
        title: "Mobile Distributed Systems",
        credits: 4,
        course_type: "core",
      }));
    const c2 =
      courses.items.find((c) => c.code === course2Code) ??
      (await apiJson<Crs>("POST", "/academics/courses", {
        department_id: csDept.id,
        code: course2Code,
        title: "Mobile Compiler Design",
        credits: 4,
        course_type: "core",
      }));

    const rooms = await apiJson<{ items: Rm[] }>("GET", "/academics/rooms?limit=100");
    const rm =
      rooms.items.find((r) => r.room_code === "MCS-101") ??
      (await apiJson<Rm>("POST", "/academics/rooms", {
        room_code: "MCS-101",
        room_name: "Mobile CS Hall 101",
        building: "CS Block",
        capacity: 60,
        room_type: "lecture_hall",
        department_id: csDept.id,
      }));

    const offs = await apiJson<{ items: Off[] }>(
      "GET",
      `/academics/offerings?academic_term_id=${termId}&limit=100`
    );
    const secIds: string[] = [];
    for (const [crs, code] of [
      [c1, course1Code],
      [c2, course2Code],
    ] as const) {
      let off = offs.items.find((o) => o.course_code === code);
      if (!off) {
        off = await apiJson<Off>("POST", "/academics/offerings", {
          course_id: crs.id,
          academic_term_id: termId,
          program_id: btcse.id,
        });
      }
      const secs = await apiJson<{ items: Sec[] }>("GET", `/academics/offerings/${off.id}/sections`);
      const sec =
        secs.items.find((s) => s.section_code === "SEC-A") ??
        (await apiJson<Sec>("POST", `/academics/offerings/${off.id}/sections`, {
          section_code: "SEC-A",
          section_name: `${code} Section A`,
          max_capacity: 40,
        }));
      if (off.status === "draft") {
        await apiJson("POST", `/academics/offerings/${off.id}/status`, { status: "open" });
      }
      secIds.push(sec.id);
    }
    const [sec1Id, sec2Id] = secIds;
    if (!sec1Id || !sec2Id) {
      throw new Error("Expected two mobile course section IDs.");
    }
    return { rm, secIds: [sec1Id, sec2Id] as const };
  };

  const resolveActiveYearAndTerm = async (existingTimetables: Tt[]): Promise<Tm> => {
    const years = await apiJson<{ items: Yr[] }>("GET", "/academics/years?limit=100");
    let activeYear = years.items.find((y) => y.status === "active");

    if (!activeYear) {
      const mobileYear = years.items.find((y) => y.code === "AY31M");
      if (mobileYear) {
        if (mobileYear.status !== "draft") {
          throw new Error(
            `Fixture precondition failed: no active academic year exists and AY31M is in '${mobileYear.status}' status.`
          );
        }
        activeYear = await apiJson<Yr>("POST", `/academics/years/${mobileYear.id}/status`, {
          status: "active",
        });
      } else {
        const overlapping = years.items.find(
          (y) =>
            y.status !== "archived" && y.start_date <= "2032-06-30" && y.end_date >= "2031-07-01"
        );
        if (overlapping) {
          throw new Error(
            `Fixture precondition failed: no active academic year exists and fallback window 2031-07-01..2032-06-30 overlaps existing year '${overlapping.code}' (${overlapping.status}).`
          );
        }
        const draftYear = await apiJson<Yr>("POST", "/academics/years", {
          name: "2031-2032 Mobile",
          code: "AY31M",
          start_date: "2031-07-01",
          end_date: "2032-06-30",
        });
        activeYear = await apiJson<Yr>("POST", `/academics/years/${draftYear.id}/status`, {
          status: "active",
        });
      }
    }

    const terms = await apiJson<{ items: Tm[] }>(
      "GET",
      `/academics/terms?academic_year_id=${activeYear.id}&limit=100`
    );
    const hasProgTimetableInTerm = (termId: string) =>
      existingTimetables.some(
        (t) =>
          t.academic_term_id === termId &&
          t.department_id === csDept.id &&
          t.program_id === btcse.id
      );

    const activeTerms = terms.items.filter((t) => t.status === "active");
    const reusableActiveTerm =
      activeTerms.find(
        (t) => (t.code === "FALL31M" || t.code.startsWith("MOB")) && !hasProgTimetableInTerm(t.id)
      ) ?? activeTerms.find((t) => !hasProgTimetableInTerm(t.id));
    if (reusableActiveTerm) {
      return reusableActiveTerm;
    }

    const reusableDraftMobileTerm = terms.items.find(
      (t) =>
        t.status === "draft" &&
        (t.code === "FALL31M" || t.code.startsWith("MOB")) &&
        !hasProgTimetableInTerm(t.id)
    );
    if (reusableDraftMobileTerm) {
      return apiJson<Tm>("POST", `/academics/terms/${reusableDraftMobileTerm.id}/status`, {
        status: "active",
      });
    }

    const window = findNonOverlappingTermWindow(activeYear, terms.items);
    const usedCodes = new Set(terms.items.map((t) => t.code.toUpperCase()));
    const baseCode = activeYear.code === "AY31M" ? "FALL31M" : "MOB31";
    let termCode = baseCode;
    let suffix = 1;
    while (usedCodes.has(termCode.toUpperCase())) {
      termCode = `${baseCode}_${suffix++}`;
    }

    const draftTerm = await apiJson<Tm>("POST", "/academics/terms", {
      academic_year_id: activeYear.id,
      name: `Mobile Timetable Term (${termCode})`,
      code: termCode,
      start_date: window.start_date,
      end_date: window.end_date,
    });
    return apiJson<Tm>("POST", `/academics/terms/${draftTerm.id}/status`, { status: "active" });
  };

  const existingTts = await apiJson<{ items: Tt[] }>("GET", "/academics/timetables?limit=100");
  const existingMobileTt = existingTts.items.find((t) => t.name === timetableName);

  if (existingMobileTt) {
    const ttDetail = await apiJson<Tt>("GET", `/academics/timetables/${existingMobileTt.id}`);
    const ttSessions = await apiJson<{ items: TtSession[] }>(
      "GET",
      `/academics/timetables/${existingMobileTt.id}/sessions`
    );

    if (ttDetail.status === "archived") {
      throw new Error(`Mobile timetable "${timetableName}" is archived and cannot be reused.`);
    }

    if (ttDetail.status === "published") {
      verifyExactTwoSessions(ttSessions.items, null, `Published timetable "${timetableName}"`);
      await page.request.post(`${API_BASE}/auth/logout`, { headers: { "X-CSRF-Token": csrf } });
      return { timetableName, course1Code, course2Code };
    }

    const { rm, secIds } = await ensureTermOfferingsAndRoom(ttDetail.academic_term_id);
    const sec1Count = ttSessions.items.filter((s) => s.course_section_id === secIds[0]).length;
    const sec2Count = ttSessions.items.filter((s) => s.course_section_id === secIds[1]).length;
    const unexpected = ttSessions.items.filter(
      (s) => s.course_section_id !== secIds[0] && s.course_section_id !== secIds[1]
    );

    if (sec1Count > 1 || sec2Count > 1 || unexpected.length > 0) {
      throw new Error(
        `Existing mobile timetable "${timetableName}" (${ttDetail.status}) contains duplicate or unexpected sessions (${ttSessions.items.length} total).`
      );
    }

    if (ttDetail.status === "draft") {
      if (sec1Count === 0) {
        await apiJson("POST", `/academics/timetables/${ttDetail.id}/sessions`, {
          course_section_id: secIds[0],
          room_id: rm.id,
          day_of_week: "tuesday",
          start_time: "09:00",
          end_time: "10:00",
          session_type: "lecture",
        });
      }
      if (sec2Count === 0) {
        await apiJson("POST", `/academics/timetables/${ttDetail.id}/sessions`, {
          course_section_id: secIds[1],
          room_id: rm.id,
          day_of_week: "tuesday",
          start_time: "11:00",
          end_time: "12:00",
          session_type: "lecture",
        });
      }
      const reconciledSessions = await apiJson<{ items: TtSession[] }>(
        "GET",
        `/academics/timetables/${ttDetail.id}/sessions`
      );
      verifyExactTwoSessions(
        reconciledSessions.items,
        secIds,
        `Reconciled draft timetable "${timetableName}"`
      );
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/submit-review`, {});
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/approve`, {});
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/publish`, {});
    } else if (ttDetail.status === "review") {
      verifyExactTwoSessions(
        ttSessions.items,
        secIds,
        `Review-stage timetable "${timetableName}"`
      );
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/approve`, {});
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/publish`, {});
    } else if (ttDetail.status === "approved") {
      verifyExactTwoSessions(
        ttSessions.items,
        secIds,
        `Approved-stage timetable "${timetableName}"`
      );
      await apiJson("POST", `/academics/timetables/${ttDetail.id}/publish`, {});
    } else {
      throw new Error(
        `Existing mobile timetable "${timetableName}" is in unsupported status '${ttDetail.status}'.`
      );
    }

    const finalDetail = await apiJson<Tt>("GET", `/academics/timetables/${ttDetail.id}`);
    const finalSessions = await apiJson<{ items: TtSession[] }>(
      "GET",
      `/academics/timetables/${ttDetail.id}/sessions`
    );
    if (finalDetail.status !== "published") {
      throw new Error(
        `Mobile timetable "${timetableName}" failed to reach published status (actual: ${finalDetail.status}).`
      );
    }
    verifyExactTwoSessions(finalSessions.items, secIds, `Finalized timetable "${timetableName}"`);
  } else {
    const term = await resolveActiveYearAndTerm(existingTts.items);
    const { rm, secIds } = await ensureTermOfferingsAndRoom(term.id);

    const tt = await apiJson<Tt>("POST", "/academics/timetables", {
      academic_term_id: term.id,
      department_id: csDept.id,
      program_id: btcse.id,
      name: timetableName,
    });
    await apiJson("POST", `/academics/timetables/${tt.id}/sessions`, {
      course_section_id: secIds[0],
      room_id: rm.id,
      day_of_week: "tuesday",
      start_time: "09:00",
      end_time: "10:00",
      session_type: "lecture",
    });
    await apiJson("POST", `/academics/timetables/${tt.id}/sessions`, {
      course_section_id: secIds[1],
      room_id: rm.id,
      day_of_week: "tuesday",
      start_time: "11:00",
      end_time: "12:00",
      session_type: "lecture",
    });
    await apiJson("POST", `/academics/timetables/${tt.id}/submit-review`, {});
    await apiJson("POST", `/academics/timetables/${tt.id}/approve`, {});
    await apiJson("POST", `/academics/timetables/${tt.id}/publish`, {});

    const finalDetail = await apiJson<Tt>("GET", `/academics/timetables/${tt.id}`);
    const finalSessions = await apiJson<{ items: TtSession[] }>(
      "GET",
      `/academics/timetables/${tt.id}/sessions`
    );
    if (finalDetail.status !== "published") {
      throw new Error(
        `Mobile timetable "${timetableName}" failed to reach published status (actual: ${finalDetail.status}).`
      );
    }
    verifyExactTwoSessions(finalSessions.items, secIds, `Published timetable "${timetableName}"`);
  }

  await page.request.post(`${API_BASE}/auth/logout`, { headers: { "X-CSRF-Token": csrf } });
  return { timetableName, course1Code, course2Code };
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

test.describe("Academics Timetables & Scheduling (FastAPI + PostgreSQL 16)", () => {
  test("rooms -> draft timetable -> room/faculty/student conflicts -> resolve -> review/approve/publish -> immutability -> v2 & mobile", async ({
    page,
    browserName,
  }, testInfo) => {
    test.setTimeout(180_000);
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
      const mobFix = await ensureMobileTimetableFixtures(page);
      await loginAndSelectAlpha(page, "hod.cs@alpha.edu", true);
      await expect(page.getByText(/Alpha University \(department_head\)/i)).toBeVisible();
      await page.getByRole("button", { name: /^Modules$/i }).click();
      await page.getByRole("button", { name: /Academic Management \(M3\)/i }).click();

      await page.getByRole("tab", { name: /^Timetables & Rooms$/i }).click();
      await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
      const mobCard = page
        .locator("div", { hasText: mobFix.timetableName })
        .filter({ has: page.getByRole("button", { name: /View Schedule|Open Builder/i }) })
        .last();
      await mobCard.getByRole("button", { name: /View Schedule|Open Builder/i }).click();
      await expect(page.getByText(`${mobFix.course1Code} (SEC-A)`).last()).toBeVisible();
      await expect(page.getByText(`${mobFix.course2Code} (SEC-A)`).last()).toBeVisible();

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
      await expect(
        page.locator("span").filter({ hasText: new RegExp(`^${code}$`) }).first()
      ).toBeVisible();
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
    await expect(page.locator("span").filter({ hasText: /^AUD-1$/ }).first()).toBeVisible();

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

    const btcseApproveCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /Approve Timetable/i }) })
      .last();
    await btcseApproveCard.getByRole("button", { name: /Approve Timetable/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Approved "BTCSE Fall 2030" v1/i)).toBeVisible();

    const btcsePublishCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /Publish Timetable/i }) })
      .last();
    await btcsePublishCard.getByRole("button", { name: /Publish Timetable/i }).click();
    await page
      .getByRole("alertdialog", { name: /Confirm timetable action/i })
      .getByRole("button", { name: /^Confirm Action$/i })
      .click();
    await expect(page.getByText(/Published "BTCSE Fall 2030" v1 \(immutable\)/i)).toBeVisible();

    // Verify published timetable view shows immutability banner & cannot be edited
    const btcsePublishedViewCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /View Schedule/i }) })
      .last();
    await btcsePublishedViewCard.getByRole("button", { name: /View Schedule/i }).click();
    await expect(page.getByText(/Published timetable version is immutable/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /Edit session CS401/i })).toHaveCount(0);

    // Fork new draft version v2 from v1
    await page.getByRole("tab", { name: /Timetables & Versions/i }).click();
    const btcseForkCard = page
      .locator("div", { hasText: "BTCSE Fall 2030" })
      .filter({ has: page.getByRole("button", { name: /New Draft Version/i }) })
      .last();
    await btcseForkCard.getByRole("button", { name: /New Draft Version/i }).click();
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
