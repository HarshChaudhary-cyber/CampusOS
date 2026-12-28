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

async function openPlacementApp(page: Page, isMobile: boolean) {
  if (isMobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    await page.getByRole("button", { name: /Placement & Career Management/i }).click();
  } else {
    await page.getByRole("button", { name: /Open Placement & Career Management/i }).click();
  }
  await expect(
    page.getByRole("heading", { name: /Placement & Career Management/i }).first()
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

test.describe.serial("Placement & Career Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("full placement lifecycle: employer -> opp & drive -> eligible apply -> ineligible blocked -> shortlist -> interview -> offer -> verify outcome & cross-tenant + a11y", async ({
    page,
  }, testInfo) => {
    test.setTimeout(150_000);
    const isMobile = testInfo.project.name.includes("mobile");
    const suffix = `${Date.now().toString().slice(-4)}${isMobile ? "M" : "D"}`;

    const serverErrors: string[] = [];
    page.on("response", (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    // Setup CS & ME students via Registrar API if not yet converted
    let currentReg = await apiLogin(page, "reg@alpha.edu");

    const ensureStudent = async (email: string, name: string, progCode: string) => {
      await apiLogin(page, email);
      const meCheck = await page.request.get(`${API_BASE}/placement/me/applications`);
      currentReg = await apiLogin(page, "reg@alpha.edu");
      if (meCheck.ok()) return;

      const hdrs = { "X-CSRF-Token": currentReg.csrf };
      const years = await (await page.request.get(`${API_BASE}/academics/years?limit=20`)).json();
      let ayId = years.items[0]?.id;
      if (!ayId) {
        const yResp = await page.request.post(`${API_BASE}/academics/years`, {
          headers: hdrs,
          data: {
            name: `AY Placement ${suffix}`,
            code: `AYP${suffix}`.slice(0, 12),
            start_date: "2026-07-01",
            end_date: "2027-06-30",
          },
        });
        expect(yResp.ok(), `years POST: ${await yResp.text()}`).toBeTruthy();
        ayId = (await yResp.json()).id;
        const ysResp = await page.request.post(`${API_BASE}/academics/years/${ayId}/status`, {
          headers: hdrs,
          data: { target_status: "active" },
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
          name: `PLC Intake ${progCode} ${suffix}`,
          code: `P${progCode.slice(0, 3)}${suffix}`.slice(0, 16),
          start_date: "2026-01-01",
          end_date: "2027-12-31",
          application_open_date: "2026-01-01",
          application_close_date: "2027-12-31",
          programs: [{ program_id: prog.id }],
        },
      });
      expect(cycResp.ok(), `cycles POST: ${await cycResp.text()}`).toBeTruthy();
      const cyc = await cycResp.json();
      const csResp = await page.request.post(`${API_BASE}/admissions/cycles/${cyc.id}/status`, {
        headers: hdrs,
        data: { status: "open" },
      });
      expect(csResp.ok(), `cycles status: ${await csResp.text()}`).toBeTruthy();
      const apltResp = await page.request.post(`${API_BASE}/admissions/applicants`, {
        headers: hdrs,
        data: { full_name: name, email: `aplt.${progCode.toLowerCase()}.${suffix}@example.org` },
      });
      expect(apltResp.ok(), `applicants POST: ${await apltResp.text()}`).toBeTruthy();
      const aplt = await apltResp.json();
      const applResp = await page.request.post(`${API_BASE}/admissions/applications`, {
        headers: hdrs,
        data: { cycle_id: cyc.id, program_id: prog.id, applicant_id: aplt.id },
      });
      expect(applResp.ok(), `applications POST: ${await applResp.text()}`).toBeTruthy();
      const appl = await applResp.json();
      const subResp = await page.request.post(`${API_BASE}/admissions/applications/${appl.id}/submit`, {
        headers: hdrs,
      });
      expect(subResp.ok(), `submit POST: ${await subResp.text()}`).toBeTruthy();

      // Approve as Admin (maker-checker separation from Registrar)
      const { csrf: adminCsrf } = await apiLogin(page, "admin@alpha.edu");
      const revResp = await page.request.post(`${API_BASE}/admissions/applications/${appl.id}/review`, {
        headers: { "X-CSRF-Token": adminCsrf },
        data: { notes: "Ready for conversion" },
      });
      expect(revResp.ok(), `review POST: ${await revResp.text()}`).toBeTruthy();
      const decResp = await page.request.post(
        `${API_BASE}/admissions/applications/${appl.id}/decision`,
        {
          headers: { "X-CSRF-Token": adminCsrf },
          data: { decision: "approved", notes: "Approved for SIS placement setup" },
        }
      );
      expect(decResp.ok(), `decision POST: ${await decResp.text()}`).toBeTruthy();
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
      // Re-login registrar if next student also needs setup
      currentReg = await apiLogin(page, "reg@alpha.edu");
    };

    await ensureStudent("student@alpha.edu", "Student Alpha", "BTCSE");
    await ensureStudent("student.me@alpha.edu", "Mechanical Student Alpha", "BTME");
    await page.context().clearCookies();

    // 1. Placement Officer creates Employer, CS-only Opportunity, Drive, and Interview Stage
    await loginViaUi(page, "placement@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);

    const empName = `Orion Cloud ${suffix}`;
    await page.getByRole("tab", { name: /^Employers$/i }).click();
    await page.getByLabel(/Employer name/i).fill(empName);
    await page.getByLabel(/Employer business email/i).fill(`talent.${suffix}@orion.example`);
    await page.getByRole("button", { name: /^Create Employer$/i }).click();
    await expect(page.getByText(new RegExp(empName, "i")).first()).toBeVisible();

    const oppTitle = `Cloud Platform Engineer ${suffix}`;
    await page.getByRole("tab", { name: /^Opportunities$/i }).click();
    await page.getByLabel("Opportunity employer").selectOption({ label: empName });
    await page.getByLabel("Opportunity title").fill(oppTitle);
    await page
      .getByLabel("Eligible program restriction")
      .selectOption({ label: "BTCSE — B.Tech Computer Science" });
    await page.getByRole("button", { name: /Create Draft Opportunity/i }).click();
    await expect(page.getByText(oppTitle, { exact: true })).toBeVisible();

    await page
      .locator("div.rounded-xl", { hasText: oppTitle })
      .filter({ has: page.getByRole("button", { name: /^Open Opportunity$/i }) })
      .first()
      .getByRole("button", { name: /^Open Opportunity$/i })
      .click();
    await expect(page.getByText(/is now open/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Drives$/i }).click();
    const drvName = `Orion Campus Drive ${suffix}`;
    await page.getByLabel("Drive name").fill(drvName);
    const drvOppSelect = page.getByLabel("Link opportunity to drive");
    const drvOppVal = await drvOppSelect
      .locator("option", { hasText: oppTitle })
      .getAttribute("value");
    await drvOppSelect.selectOption(drvOppVal!);
    await page.getByRole("button", { name: /Create Draft Drive/i }).click();
    await expect(page.getByText(drvName, { exact: true })).toBeVisible();
    await page
      .locator("div.rounded-xl", { hasText: drvName })
      .filter({ has: page.getByRole("button", { name: /^Open Drive$/i }) })
      .first()
      .getByRole("button", { name: /^Open Drive$/i })
      .click();
    await expect(page.getByText(/is now open/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Interviews$/i }).click();
    const stgSelect = page.getByLabel("Opportunity for interview stage");
    await stgSelect.selectOption(drvOppVal!);
    await page.getByLabel("Stage name").fill("Architecture Round");
    await page.getByRole("button", { name: /^Add Interview Stage$/i }).click();
    await expect(page.getByText(/Added interview stage Architecture Round/i)).toBeVisible();

    const staffA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(staffA11y.violations).toEqual([]);

    // 2. Unauthorized role (HR Staff) cannot view or access Placement
    await signOutViaUi(page);
    await loginViaUi(page, "hr@alpha.edu", "Alpha University", isMobile);
    await page.goto("/workspace/placement");
    await expect(page.getByText(/Placement Workspace Access Restricted/i)).toBeVisible();

    // 3. Ineligible ME Student sees explanation & cannot submit
    await page.goto("/");
    await signOutViaUi(page);
    await loginViaUi(page, "student.me@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);
    await page
      .locator("div.rounded-xl", { hasText: oppTitle })
      .getByRole("button", { name: /Check Eligibility & Apply/i })
      .first()
      .click();
    await expect(page.getByText(/Eligibility Result: Not Eligible/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /^Submit Application$/i })).toHaveCount(0);

    // 4. Eligible CS Student inspects preliminary eligibility and submits application (pending staff verification)
    await signOutViaUi(page);
    await loginViaUi(page, "student@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);
    await page
      .getByRole("button", { name: new RegExp(`Check Drive Role: ${oppTitle}`, "i") })
      .click();
    await expect(
      page.getByText(/Preliminary Check Passed — Pending Staff Verification/i)
    ).toBeVisible();
    await page.getByRole("button", { name: /^Submit Application$/i }).click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: /^Submit Application$/i })
      .click();
    await expect(page.getByText(/Application PLC-.*submitted/i)).toBeVisible();
    await expect(page.getByText(/Pending Staff Verification/i).first()).toBeVisible();

    // 5. Placement Officer verifies manual eligibility -> shortlists -> schedules interview -> marks passed & selected -> issues offer
    await signOutViaUi(page);
    await loginViaUi(page, "placement@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    const appCard = page
      .locator("div.rounded-xl", { hasText: oppTitle })
      .filter({ hasText: "Student Alpha" })
      .first();
    await appCard.getByRole("button", { name: /^Approve Manual Eligibility$/i }).click();
    await expect(page.getByText(/eligibility to eligible/i)).toBeVisible();
    await expect(appCard.getByText(/Eligibility: Verified Eligible/i)).toBeVisible();
    await appCard.getByRole("button", { name: /^Shortlist$/i }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: /Confirm shortlisted/i }).click();
    await expect(page.getByText(/marked shortlisted/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Interviews$/i }).click();
    const ivAppSelect = page.getByLabel("Shortlisted application");
    const ivAppOpt = await ivAppSelect.locator("option", { hasText: oppTitle }).getAttribute("value");
    await ivAppSelect.selectOption(ivAppOpt!);
    const ivStgSelect = page.getByLabel("Interview stage", { exact: true });
    await expect(ivStgSelect.locator("option", { hasText: "Architecture Round" })).toHaveCount(1);
    const ivStgVal = await ivStgSelect
      .locator("option", { hasText: "Architecture Round" })
      .getAttribute("value");
    await ivStgSelect.selectOption(ivStgVal!);
    await page.getByLabel("Staff-only interview notes").fill("CONFIDENTIAL_STAFF_FEEDBACK");
    await page.getByRole("button", { name: /^Schedule Interview$/i }).click();
    await expect(page.getByText(/Scheduled Stage 1 interview/i)).toBeVisible();
    await page.getByRole("button", { name: /^Mark Passed$/i }).first().click();
    await expect(page.getByText(/Updated interview outcome to passed/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Applications$/i }).click();
    await appCard.getByRole("button", { name: /Mark Selected/i }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: /Confirm selected/i }).click();
    await expect(page.getByText(/marked selected/i)).toBeVisible();

    await page.getByRole("tab", { name: /Offers & Outcomes/i }).click();
    const offAppSelect = page.getByLabel("Selected application for offer");
    const offAppVal = await offAppSelect.locator("option", { hasText: oppTitle }).getAttribute("value");
    await offAppSelect.selectOption(offAppVal!);
    await page.getByRole("button", { name: /^Record Offer$/i }).click();
    await expect(page.getByText(/Issued offer OFR-/i)).toBeVisible();

    // 6. CS Student sees interview (without staff notes!), accepts offer
    await signOutViaUi(page);
    await loginViaUi(page, "student@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);

    await page.getByRole("tab", { name: /My Interviews/i }).click();
    await expect(page.getByText(/Architecture Round/i).first()).toBeVisible();
    await expect(page.getByText("CONFIDENTIAL_STAFF_FEEDBACK")).toHaveCount(0);

    await page.getByRole("tab", { name: /Offers & Outcomes/i }).click();
    await page.getByRole("button", { name: /^Accept Offer$/i }).first().click();
    await page.getByRole("alertdialog").getByRole("button", { name: /^Accept Offer$/i }).click();
    await expect(page.getByText(/marked as accepted/i)).toBeVisible();

    const studentA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(studentA11y.violations).toEqual([]);

    // 7. Placement Officer verifies final placement outcome & checks Beta tenant isolation
    await signOutViaUi(page);
    await loginViaUi(page, "placement@alpha.edu", "Alpha University", isMobile);
    await openPlacementApp(page, isMobile);
    await page.getByRole("tab", { name: /Offers & Outcomes/i }).click();
    await page.getByRole("button", { name: /Verify Final Placement Outcome/i }).first().click();
    await page
      .getByRole("alertdialog")
      .getByRole("button", { name: /Confirm Verified Outcome/i })
      .click();
    await expect(page.getByText(/Verified outcome OUT-/i)).toBeVisible();

    await page.getByRole("tab", { name: /^Reports$/i }).click();
    await expect(page.getByText(/Department Placement Breakdown/i)).toBeVisible();

    // Registrar in Beta University has ZERO access to Alpha records
    await signOutViaUi(page);
    await loginViaUi(page, "reg@alpha.edu", "Beta University", isMobile);
    await page.goto("/workspace/placement");
    await expect(page.getByText(oppTitle)).toHaveCount(0);

    expect(serverErrors).toEqual([]);
  });
});
