import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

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
  await page.goto("about:blank");
  const cookies = await page.context().cookies();
  const csrf = readCookie(cookies, "campusos_csrf");
  await page.request.post("http://127.0.0.1:8000/api/v1/auth/logout", {
    headers: { "X-CSRF-Token": csrf },
  });
}

async function openFacilitiesApp(page: Page, mobile: boolean) {
  if (mobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    const tile = page
      .getByRole("button", { name: /Campus Facilities & Maintenance/i })
      .first();
    await expect(tile).toBeVisible();
    await tile.click();
  } else {
    const dockBtn = page.getByRole("button", {
      name: /^Open Campus Facilities & Maintenance$/i,
    });
    await expect(dockBtn).toBeVisible();
    await dockBtn.click();
  }
  await expect(
    page.getByRole("heading", { name: /Campus Facilities & Maintenance/i }).first()
  ).toBeVisible();
}

test.describe.serial("Campus Facilities Live E2E (FastAPI + PostgreSQL 16)", () => {
  test("admin setup -> student reports issue -> assign -> maintenance blocks & resolves room -> hr denied & a11y", async ({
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
    const suffix = `${Date.now().toString().slice(-4)}${isMobile ? "M" : "D"}`;
    const campusCode = `CMP${suffix}`;
    const bldgCode = `BLD${suffix}`;
    const roomCode = `RM${suffix}`;
    const reqTitle = `AC Cooling Failure ${suffix}`;

    // 1. University Admin sets up Campus, Building, Floor, Linked Academic Room, Asset
    await loginViaUi(page, "admin@alpha.edu", isMobile);
    await openFacilitiesApp(page, isMobile);
    await expect(page.getByText(/Campus Infrastructure Breakdown/i)).toBeVisible();

    await page.getByRole("button", { name: /^Campuses$/i }).click();
    await page.locator("#fac-campus-code").fill(campusCode);
    await page.locator("#fac-campus-name").fill(`North Campus ${suffix}`);
    await page.locator("#fac-campus-city").fill("Bengaluru");
    await page.getByRole("button", { name: /^Create Campus$/i }).click();
    await expect(page.getByText(/Campus created successfully\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Buildings & Floors$/i }).click();
    await page.locator("#fac-bldg-campus").selectOption({ label: `${campusCode} — North Campus ${suffix}` });
    await page.locator("#fac-bldg-code").fill(bldgCode);
    await page.locator("#fac-bldg-name").fill(`Engineering Block ${suffix}`);
    await page.getByRole("button", { name: /^Create Building$/i }).click();
    await expect(page.getByText(new RegExp(`Building ${bldgCode} created`, "i"))).toBeVisible();

    await page.locator("#fac-floor-code").fill("G");
    await page.locator("#fac-floor-name").fill("Ground Floor");
    await page.getByRole("button", { name: /^Add Floor$/i }).click();
    await expect(page.getByText(/Floor added to building\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Rooms & Scheduling$/i }).click();
    await page.locator("#fac-rm-bldg").selectOption({ label: `${bldgCode} — Engineering Block ${suffix}` });
    await expect(page.locator("#fac-rm-floor")).toContainText(/G — Ground Floor/i);
    await page.locator("#fac-rm-code").fill(roomCode);
    await page.locator("#fac-rm-name").fill(`Systems Lecture Hall ${suffix}`);
    await page.getByRole("button", { name: /^Create Facility Room$/i }).click();
    await expect(page.getByText(new RegExp(`Room ${roomCode} created`, "i"))).toBeVisible();
    await expect(page.getByText(/Scheduling Available/i)).toBeVisible();

    await page.getByRole("button", { name: /^Assets & Equipment$/i }).click();
    await page.locator("#fac-ast-campus").selectOption({ label: `${campusCode} — North Campus ${suffix}` });
    await page.locator("#fac-ast-name").fill(`Smart Projector ${suffix}`);
    await page.getByRole("button", { name: /^Register Asset$/i }).click();
    await expect(page.getByText(/Asset AST-\d{4}-.* registered\./i)).toBeVisible();
    await logoutViaApi(page);

    // 2. Student submits maintenance request on the campus & room
    await loginViaUi(page, "student@alpha.edu", isMobile);
    await openFacilitiesApp(page, isMobile);
    await page.getByRole("button", { name: /^Maintenance$/i }).click();
    await page.locator("#fac-req-campus").selectOption({ label: `${campusCode} — North Campus ${suffix}` });
    await page.locator("#fac-req-bldg").selectOption({ label: `${bldgCode} — Engineering Block ${suffix}` });
    await page.locator("#fac-req-room").selectOption({ label: `${roomCode} — Systems Lecture Hall ${suffix}` });
    await page.locator("#fac-req-title").fill(reqTitle);
    await page.locator("#fac-req-desc").fill("Air conditioning unit blowing warm air continuously");
    await page.getByRole("button", { name: /^Submit Maintenance Request$/i }).click();
    await expect(page.getByText(/Maintenance request MNT-\d{4}-.* submitted\./i)).toBeVisible();
    await logoutViaApi(page);

    // 3. Admin assigns request -> Maintenance Staff resolves with linked room toggle + a11y
    await loginViaUi(page, "admin@alpha.edu", isMobile);
    await openFacilitiesApp(page, isMobile);
    await page.getByRole("button", { name: /^Maintenance$/i }).click();
    await page.getByText(new RegExp(`— ${reqTitle}`, "i")).click();
    await page.locator("#fac-tr-assignee").selectOption({
      label: "Maintenance Staff Alpha (maint@alpha.edu)",
    });
    await page.getByRole("button", { name: /^Assign Technician$/i }).click();
    await expect(page.getByText(/Work order assigned\./i)).toBeVisible();
    await logoutViaApi(page);

    await loginViaUi(page, "maint@alpha.edu", isMobile);
    await openFacilitiesApp(page, isMobile);
    await page.getByRole("button", { name: /^Maintenance$/i }).click();
    await page.getByText(new RegExp(`— ${reqTitle}`, "i")).click();
    await page.getByRole("checkbox", { name: /Put linked room into Maintenance/i }).check();
    await page.getByRole("button", { name: /^Start Work$/i }).click();
    await expect(page.getByText(/Work order started\./i)).toBeVisible();

    await page.getByRole("checkbox", { name: /Put linked room into Maintenance/i }).check();
    await page.locator("#fac-tr-notes").fill("Recharged refrigerant and cleaned condenser coils");
    await page.getByRole("button", { name: /^Resolve Work Order$/i }).click();
    await expect(page.getByText(/Work order resolved\./i)).toBeVisible();

    await page.getByRole("button", { name: /^Close Ticket$/i }).click();
    await expect(page.getByRole("alertdialog")).toBeVisible();
    await page.getByRole("button", { name: /^Confirm Action$/i }).click();
    await expect(page.getByText(/Work order closed\./i)).toBeVisible();

    const axeRes = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
    expect(axeRes.violations).toEqual([]);
    await logoutViaApi(page);

    // 4. HR staff is denied access to /workspace/facilities cleanly
    await loginViaUi(page, "hr@alpha.edu", isMobile);
    await page.goto("/workspace/facilities");
    await expect(page.getByText(/Campus Facilities Access Restricted/i)).toBeVisible();

    expect(consoleErrors).toEqual([]);
    expect(serverErrors).toEqual([]);
  });
});
