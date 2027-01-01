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

async function openFinanceApp(page: Page, mobile: boolean) {
  if (mobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    const finTile = page.getByRole("button", { name: /Finance & Fees Management/i }).first();
    await expect(finTile).toBeVisible();
    await finTile.click();
  } else {
    const dockBtn = page.getByRole("button", { name: /^Open Finance & Fees Management$/i });
    await expect(dockBtn).toBeVisible();
    await dockBtn.click();
  }
  await expect(page.getByRole("heading", { name: /Finance & Fees Management/i }).first()).toBeVisible();
}

test.describe.serial("Finance & Fees Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("fee structure -> assign -> invoice -> record payment -> self-verify blocked -> manager verify + receipt -> student statement -> reversal restores balance & a11y", async ({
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

    // 1. Setup prerequisites via Registrar API (ensure active AY + canonical SIS Student Alpha)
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
    const todayStr = isoDateOffset(0);

    const existingYears = await apiJson<{
      items: Array<{ id: string; code: string; start_date: string; end_date: string; status: string }>;
    }>("GET", "/academics/years");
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
        name: `AY Finance ${suffix}`,
        code: `AYF${suffix}`,
        start_date: yStart,
        end_date: yEnd,
      });
      year = await apiJson("POST", `/academics/years/${year!.id}/status`, { status: "active" });
    }

    const programs = await apiJson<{ items: Array<{ id: string; code: string }> }>(
      "GET",
      "/academics/programs"
    );
    const progCs = programs.items.find((p) => p.code === "BTCSE")!;

    const stuList = await apiJson<{
      items: Array<{ id: string; student_number: string; preferred_name: string | null; full_name: string }>;
    }>("GET", "/sis/students?q=Student Alpha&limit=50");
    let studentRec = stuList.items.find(
      (s) => s.preferred_name === "Student Alpha" || s.full_name === "Student Alpha"
    );

    if (!studentRec) {
      const studentUserId = await resolveUserIdByLogin("student@alpha.edu");
      const admCycle = await apiJson<{ id: string }>("POST", "/admissions/cycles", {
        name: `Fin Adm ${suffix}`,
        code: `FA${suffix}`,
        academic_year_id: year!.id,
        start_date: todayStr,
        end_date: yEnd,
        application_open_date: todayStr,
        application_close_date: yEnd,
        form_schema: { fields: [] },
        programs: [{ program_id: progCs.id, intake_capacity: 60 }],
      });
      await apiJson("POST", `/admissions/cycles/${admCycle.id}/status`, { status: "open" });
      const existingApplicants = await apiJson<{
        items: Array<{ id: string; email: string }>;
      }>("GET", "/admissions/applicants?q=student@alpha.edu&limit=50");
      let applicant = existingApplicants.items.find(
        (a) => a.email.toLowerCase() === "student@alpha.edu"
      );
      if (!applicant) {
        applicant = await apiJson<{ id: string; email: string }>("POST", "/admissions/applicants", {
          full_name: "Student Alpha",
          email: "student@alpha.edu",
        });
      }
      const admApp = await apiJson<{ id: string }>("POST", "/admissions/applications", {
        cycle_id: admCycle.id,
        applicant_id: applicant.id,
        program_id: progCs.id,
        submitted_data: {},
      });
      await apiJson("POST", `/admissions/applications/${admApp.id}/submit`, {});
      await logoutViaApi(page);

      await loginViaUi(page, "hod.cs@alpha.edu", isMobile);
      const hodCookies = await page.context().cookies();
      const hodCsrf = readCookie(hodCookies, "campusos_csrf");
      const hodPost = async (path: string, body: unknown) => {
        const res = await page.request.post(`${apiBase}${path}`, {
          headers: { "Content-Type": "application/json", "X-CSRF-Token": hodCsrf },
          data: JSON.stringify(body),
        });
        if (!res.ok()) {
          throw new Error(`HOD API ${path} failed (${res.status()}): ${await res.text()}`);
        }
        return res.json();
      };
      await hodPost(`/admissions/applications/${admApp.id}/review`, {});
      await hodPost(`/admissions/applications/${admApp.id}/decision`, {
        decision: "approved",
        notes: "Eligible for finance E2E enrollment",
      });
      studentRec = await hodPost("/sis/students/convert", {
        application_id: admApp.id,
        academic_year_id: year!.id,
        user_id: studentUserId,
        preferred_name: "Student Alpha",
        institutional_email: "student@alpha.edu",
        notes: `FIN-${suffix}`,
      });
      await logoutViaApi(page);
    } else {
      await logoutViaApi(page);
    }

    // 2. Finance Officer creates Category -> Fee Structure -> Assignment -> Invoice -> Payment
    await loginViaUi(page, "finance@alpha.edu", isMobile);
    await openFinanceApp(page, isMobile);

    await page.getByRole("button", { name: /^Categories$/i }).click();
    await page.locator("#fin-cat-code").fill(`TUI${suffix}`);
    await page.locator("#fin-cat-name").fill(`Tuition ${suffix}`);
    await page.getByRole("button", { name: /^Add Category$/i }).click();
    await expect(page.getByText(/Fee category created\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Fee Structures$/i }).click();
    await page.locator("#fs-cat").selectOption({ label: `TUI${suffix} — Tuition ${suffix}` });
    await page.locator("#fs-year").selectOption(year!.id);
    await page.locator("#fs-prog").selectOption(progCs.id);
    await page.locator("#fs-name").fill(`CS Fee ${suffix}`);
    await page.locator("#fs-amt").fill("15000.00");
    await page.locator("#fs-from").fill(yStart);
    await page.locator("#fs-to").fill(yEnd);
    await page.getByRole("button", { name: /^Create Structure$/i }).click();
    await expect(page.getByText(/Fee structure created\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Assignments$/i }).click();
    await page.locator("#asg-stu").selectOption(studentRec!.id);
    await page.locator("#asg-fs").selectOption({ label: `CS Fee ${suffix} (INR 15000.00)` });
    await page.getByRole("button", { name: /^Assign Fee$/i }).click();
    await expect(page.getByText(/Fee assigned to student\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Invoices$/i }).click();
    await page.locator("#inv-stu").selectOption(studentRec!.id);
    const assignChk = page.getByLabel(new RegExp(`CS Fee ${suffix}`, "i"));
    await expect(assignChk).toBeVisible();
    await assignChk.check();
    await page.getByRole("button", { name: /^Create Invoice$/i }).click();
    await expect(page.getByText(/Invoice INV-.* (issued|paid)/i)).toBeVisible();

    await page.getByRole("button", { name: /^Payments$/i }).click();
    await page.locator("#pay-stu").selectOption(studentRec!.id);
    const matchingInvOpt = page
      .locator("#pay-inv option", { hasText: /Due INR 15000\.00/i })
      .first();
    await expect(matchingInvOpt).toBeAttached();
    const matchedInvVal = await matchingInvOpt.getAttribute("value");
    expect(matchedInvVal).toBeTruthy();
    await page.locator("#pay-inv").selectOption(matchedInvVal!);
    await page.locator("#pay-amt").fill("15000.00");
    await page.locator("#pay-method").selectOption("bank_transfer");
    await page.locator("#pay-ref").fill(`UTR-FIN-${suffix}`);
    await page.getByRole("button", { name: /^Record Payment$/i }).click();
    await expect(page.getByText(/Pending Verification — awaiting checker approval/i)).toBeVisible();

    // Verify maker-checker disables self-verification on the UI
    await expect(
      page.getByText(/Self-verification disabled: another authorized checker must verify/i).first()
    ).toBeVisible();
    // Verify Finance Officer cannot modify institutional finance policy (read-only UI)
    await page.getByRole("button", { name: /Reports & Policy/i }).click();
    await expect(
      page.getByText(/Read-only: requires University Admin authorization to modify/i)
    ).toBeVisible();
    await expect(page.getByLabel(/Default Currency/i)).toBeDisabled();
    await expect(
      page.getByLabel(/Allow payment recorder to verify own entries/i)
    ).toBeDisabled();
    await expect(page.getByRole("button", { name: /^Save Policy$/i })).toHaveCount(0);
    await logoutViaApi(page);

    // 2b. University Admin can view & save Finance Policy (keeping maker-checker enabled)
    await loginViaUi(page, "admin@alpha.edu", isMobile);
    await openFinanceApp(page, isMobile);
    await page.getByRole("button", { name: /Reports & Policy/i }).click();
    await expect(page.getByLabel(/Default Currency/i)).toBeEnabled();
    await expect(
      page.getByLabel(/Allow payment recorder to verify own entries/i)
    ).toBeEnabled();
    const savePolicyBtn = page.getByRole("button", { name: /^Save Policy$/i });
    await expect(savePolicyBtn).toBeVisible();
    await savePolicyBtn.click();
    await expect(page.getByText(/Finance policy updated\./i)).toBeVisible();
    await logoutViaApi(page);

    // 3. Finance Manager (distinct user) verifies the payment & issues receipt
    await loginViaUi(page, "finance.manager@alpha.edu", isMobile);
    await openFinanceApp(page, isMobile);
    await page.getByRole("button", { name: /^Payments$/i }).click();

    const utRow = page.locator("div").filter({ hasText: `UTR-FIN-${suffix}` }).first();
    await expect(utRow).toBeVisible();
    await page.getByRole("button", { name: /Verify & Issue Receipt/i }).first().click();
    await expect(page.getByRole("alertdialog")).toBeVisible();
    await page.getByRole("button", { name: /^Confirm Action$/i }).click();
    await expect(page.getByText(/Payment verified\. Receipt RCPT-.* issued\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Receipts$/i }).click();
    await expect(page.getByText(/RCPT-\d{4}-/i).first()).toBeVisible();
    await logoutViaApi(page);

    // 4. Student views own updated fee statement + accessibility scan
    await loginViaUi(page, "student@alpha.edu", isMobile);
    await openFinanceApp(page, isMobile);
    await expect(page.getByText(/Student Alpha/i).first()).toBeVisible();
    await expect(page.getByText(/Verified Payments/i)).toBeVisible();
    await expect(page.getByText(/INR 15000\.00/i).first()).toBeVisible();

    const axeRes = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    expect(axeRes.violations).toEqual([]);
    await logoutViaApi(page);

    // 5. Finance Manager reverses the payment with reason & verifies balance restoration
    await loginViaUi(page, "finance.manager@alpha.edu", isMobile);
    await openFinanceApp(page, isMobile);
    await page.getByRole("button", { name: /^Payments$/i }).click();
    await page.getByRole("button", { name: /Reverse \/ Refund Overpayment/i }).first().click();
    await page.getByLabel("Reversal Reason").fill(`Returned unpaid UTR-${suffix}`);
    await page.getByRole("button", { name: /^Confirm Reversal$/i }).click();
    await expect(page.getByRole("alertdialog")).toBeVisible();
    await page.getByRole("button", { name: /^Confirm Action$/i }).click();
    await expect(page.getByText(/Payment reversed and invoice balance restored\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Invoices$/i }).click();
    await expect(page.getByText(/Outstanding: INR 15000\.00/i).first()).toBeVisible();

    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
