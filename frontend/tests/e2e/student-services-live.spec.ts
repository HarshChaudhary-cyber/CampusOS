import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const API_BASE = "http://127.0.0.1:8000/api/v1";
const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

function readCookie(cookies: Array<{ name: string; value: string }>, name: string): string {
  const found = cookies.find((c) => c.name === name);
  if (!found) throw new Error(`Missing cookie ${name}`);
  return found.value;
}

async function signOutViaUi(page: Page) {
  await page.getByRole("button", { name: /Sign Out/i }).click();
  await expect(page).toHaveURL(/\/login$/);
}

async function loginViaUi(page: Page, email: string, instName: string, mobile = false) {
  await page.goto("/login");
  await expect(page.getByRole("button", { name: /^Sign In$/i })).toBeEnabled();
  await page.getByLabel("Institutional or Personal Email").fill(email);
  await page.getByLabel(/^Password$/i).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);

  const instSelect = page.getByLabel("Select Active Institution");
  await expect(instSelect).toBeVisible();
  const optVal = await instSelect.locator("option", { hasText: instName }).getAttribute("value");
  expect(optVal).toBeTruthy();
  await instSelect.selectOption(optVal!);
  if (mobile) {
    await expect(page.getByText(new RegExp(`${instName} \\(`, "i"))).toBeVisible();
  } else {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(new RegExp(instName, "i"));
  }
}

async function openStudentServicesApp(page: Page, isMobile: boolean) {
  if (isMobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    await page.getByRole("button", { name: /Student Services & Support/i }).click();
  } else {
    await page.getByRole("button", { name: /Open Student Services & Support/i }).click();
  }
  await expect(
    page.getByRole("heading", { name: /Student Services & Support/i }).first()
  ).toBeVisible();
}

async function apiLogin(page: Page, email: string, tenantName = "Alpha University") {
  await page.goto("/login");
  const resp = await page.request.post(`${API_BASE}/auth/login`, {
    data: { email, password: E2E_PASSWORD },
  });
  expect(resp.ok()).toBeTruthy();
  let csrf = readCookie(await page.context().cookies(), "campusos_csrf");
  const mems = await (await page.request.get(`${API_BASE}/memberships`)).json();
  const target = (mems.items ?? []).find((m: { tenant_name: string }) => m.tenant_name === tenantName);
  expect(target).toBeTruthy();
  const sel = await page.request.post(`${API_BASE}/memberships/select-context`, {
    headers: { "X-CSRF-Token": csrf },
    data: { membership_id: target.membership_id },
  });
  expect(sel.ok()).toBeTruthy();
  csrf = readCookie(await page.context().cookies(), "campusos_csrf");
  return { csrf };
}

async function ensureStudent(page: Page, email: string, name: string, progCode: string, suffix: string) {
  await apiLogin(page, email);
  const meCheck = await page.request.get(`${API_BASE}/student-services/me/requests`);
  if (meCheck.ok()) return;

  const { csrf: regCsrf } = await apiLogin(page, "reg@alpha.edu");
  const hdrs = { "X-CSRF-Token": regCsrf };
  const years = await (await page.request.get(`${API_BASE}/academics/years?limit=20`)).json();
  let ayId = years.items[0]?.id;
  if (!ayId) {
    const yResp = await page.request.post(`${API_BASE}/academics/years`, {
      headers: hdrs,
      data: {
        name: `AY Support ${suffix}`,
        code: `AYS${suffix}`.slice(0, 12),
        start_date: "2026-07-01",
        end_date: "2027-06-30",
      },
    });
    expect(yResp.ok(), `years POST: ${await yResp.text()}`).toBeTruthy();
    ayId = (await yResp.json()).id;
    const ysResp = await page.request.post(`${API_BASE}/academics/years/${ayId}/status`, {
      headers: hdrs,
      data: { status: "active" },
    });
    expect(ysResp.ok(), `years status: ${await ysResp.text()}`).toBeTruthy();
  }
  const progs = await (await page.request.get(`${API_BASE}/academics/programs?limit=20`)).json();
  const prog = progs.items.find((p: { code: string }) => p.code === progCode);
  expect(prog).toBeTruthy();

  const cycResp = await page.request.post(`${API_BASE}/admissions/cycles`, {
    headers: hdrs,
    data: {
      academic_year_id: ayId,
      name: `SSVC Intake ${progCode} ${suffix}`,
      code: `S${progCode.slice(0, 3)}${suffix}`.slice(0, 16),
      start_date: "2026-01-01",
      end_date: "2027-12-31",
      application_open_date: "2026-01-01",
      application_close_date: "2027-12-31",
      programs: [{ program_id: prog.id }],
    },
  });
  expect(cycResp.ok(), `cycles POST: ${await cycResp.text()}`).toBeTruthy();
  const cyc = await cycResp.json();
  await page.request.post(`${API_BASE}/admissions/cycles/${cyc.id}/status`, {
    headers: hdrs,
    data: { status: "open" },
  });
  const aplt = await (
    await page.request.post(`${API_BASE}/admissions/applicants`, {
      headers: hdrs,
      data: { full_name: name, email: `aplt.ssvc.${progCode.toLowerCase()}.${suffix}@example.org` },
    })
  ).json();
  const appl = await (
    await page.request.post(`${API_BASE}/admissions/applications`, {
      headers: hdrs,
      data: { cycle_id: cyc.id, program_id: prog.id, applicant_id: aplt.id },
    })
  ).json();
  await page.request.post(`${API_BASE}/admissions/applications/${appl.id}/submit`, { headers: hdrs });

  const { csrf: adminCsrf } = await apiLogin(page, "admin@alpha.edu");
  await page.request.post(`${API_BASE}/admissions/applications/${appl.id}/review`, {
    headers: { "X-CSRF-Token": adminCsrf },
    data: { notes: "Ready for conversion" },
  });
  await page.request.post(`${API_BASE}/admissions/applications/${appl.id}/decision`, {
    headers: { "X-CSRF-Token": adminCsrf },
    data: { decision: "approved", notes: "Approved for SIS setup" },
  });
  const members = await (
    await page.request.get(`${API_BASE}/tenants/current/memberships?limit=50`)
  ).json();
  const mem = members.items.find((m: { email: string }) => m.email === email);
  expect(mem).toBeTruthy();
  const convResp = await page.request.post(`${API_BASE}/sis/students/convert`, {
    headers: { "X-CSRF-Token": adminCsrf },
    data: {
      application_id: appl.id,
      academic_year_id: ayId,
      user_id: mem.user_id,
      institutional_email: email,
    },
  });
  expect(convResp.ok(), `convert POST: ${await convResp.text()}`).toBeTruthy();
}

test.describe.serial("Student Services & Support Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("category creation -> student submit -> staff assign & internal note hidden from student -> resolve & reopen -> a11y", async ({
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    const isMobile = testInfo.project.name.includes("mobile");
    const suffix = `${Date.now().toString().slice(-4)}${isMobile ? "M" : "D"}`;

    const serverErrors: string[] = [];
    page.on("response", (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    await ensureStudent(page, "student@alpha.edu", "Student Alpha", "BTCSE", suffix);
    const logoutCookies = await page.context().cookies();
    const logoutCsrf = logoutCookies.find((c) => c.name === "campusos_csrf")?.value;
    if (logoutCsrf) {
      await page.request.post(`${API_BASE}/auth/logout`, {
        headers: { "X-CSRF-Token": logoutCsrf },
      });
    }

    // 1. Support Staff logs in and creates an active CS category via UI
    await loginViaUi(page, "support@alpha.edu", "Alpha University", isMobile);
    await openStudentServicesApp(page, isMobile);

    const catCode = `CERT_${suffix}`.toUpperCase();
    const catName = `Bonafide Cert ${suffix}`;
    await page.getByRole("button", { name: /^Service Categories$/i }).click();
    await page.getByLabel("Category Code").fill(catCode);
    await page.getByLabel("Category Name").fill(catName);
    const csOpt = await page
      .getByLabel("Responsible Department")
      .locator("option", { hasText: "Computer Science" })
      .getAttribute("value");
    expect(csOpt).toBeTruthy();
    await page.getByLabel("Responsible Department").selectOption(csOpt!);
    await page.getByRole("button", { name: /^Add Category$/i }).click();
    await expect(page.getByText(new RegExp(`Created category ${catName}`, "i"))).toBeVisible();

    await signOutViaUi(page);

    // 2. Student Alpha submits a request under that category
    await loginViaUi(page, "student@alpha.edu", "Alpha University", isMobile);
    await openStudentServicesApp(page, isMobile);
    await page.getByRole("button", { name: /^Submit Request$/i }).click();
    const catSelOpt = await page
      .getByLabel("Service Category")
      .locator("option", { hasText: catName })
      .getAttribute("value");
    expect(catSelOpt).toBeTruthy();
    await page.getByLabel("Service Category").selectOption(catSelOpt!);
    const subj = `Need official enrollment certificate ${suffix}`;
    await page.getByLabel("Subject").fill(subj);
    await page.getByLabel("Description").fill("Required for bank education loan verification.");
    await page.getByRole("button", { name: /^Send Support Request$/i }).click();

    await expect(page.getByText(/Submitted support request SSR-/i)).toBeVisible();
    await expect(page.getByText(subj).first()).toBeVisible();
    await signOutViaUi(page);

    // 3. Support Staff assigns request, adds internal note + public reply, and resolves
    await loginViaUi(page, "support@alpha.edu", "Alpha University", isMobile);
    await openStudentServicesApp(page, isMobile);
    await page.getByRole("button", { name: /^Support Queue$/i }).click();
    await page.getByLabel("Search Queue").fill(subj);
    await page.getByRole("button", { name: new RegExp(subj, "i") }).first().click();

    const staffOpt = await page
      .getByLabel("Assign Staff Member")
      .locator("option", { hasText: "Support Alpha" })
      .getAttribute("value");
    expect(staffOpt).toBeTruthy();
    await page.getByLabel("Assign Staff Member").selectOption(staffOpt!);
    await page.getByLabel("Assignment Reason").fill("Assigned to central student support desk");
    await page.getByRole("button", { name: /^Save Assignment$/i }).click();
    await expect(page.getByText(/Updated assignment for SSR-/i)).toBeVisible();

    const secretInternal = `INTERNAL_AUDIT_NOTE_${suffix}`;
    await page.getByLabel("Message Visibility").selectOption("internal_note");
    await page.getByLabel("Staff Message Body").fill(secretInternal);
    await page.getByRole("button", { name: /^Post Message$/i }).click();
    await expect(page.getByText(secretInternal)).toBeVisible();

    const publicReply = `Public reply: verified registration ${suffix}`;
    await page.getByLabel("Message Visibility").selectOption("public");
    await page.getByLabel("Staff Message Body").fill(publicReply);
    await page.getByRole("button", { name: /^Post Message$/i }).click();
    await expect(page.getByText(publicReply)).toBeVisible();

    await page.getByLabel("Target Request Status").selectOption("resolved");
    await page.getByLabel("Resolution Summary").fill(`Certificate issued cleanly ${suffix}.`);
    await page.getByRole("button", { name: /^Apply Status$/i }).click();
    await expect(page.getByText(/transitioned to resolved/i)).toBeVisible();

    const staffA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(staffA11y.violations).toEqual([]);
    await signOutViaUi(page);

    // 4. Student Alpha sees public reply & resolution, MUST NOT see internal note, and can reopen once
    await loginViaUi(page, "student@alpha.edu", "Alpha University", isMobile);
    await openStudentServicesApp(page, isMobile);
    await page.getByRole("button", { name: new RegExp(subj, "i") }).first().click();

    await expect(page.getByText(publicReply)).toBeVisible();
    await expect(page.getByText(`Certificate issued cleanly ${suffix}.`)).toBeVisible();
    await expect(page.getByText(secretInternal)).toHaveCount(0);

    await page.getByLabel("Action reason").fill("Need digital stamp added as well");
    await page.getByRole("button", { name: /^Reopen Resolved Request$/i }).click();
    await expect(page.getByText(/Reopened request SSR-/i)).toBeVisible();

    const studentA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(studentA11y.violations).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
