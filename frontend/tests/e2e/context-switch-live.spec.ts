import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

async function loginViaUi(page: Page, email: string) {
  await page.goto("/login");
  await expect(page.getByRole("button", { name: /^Sign In$/i })).toBeEnabled();
  await page.getByLabel("Institutional or Personal Email").fill(email);
  await page.getByLabel(/^Password$/i).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: /^Sign In$/i }).click();
  await expect(page).toHaveURL(/\/$/);
}

async function selectInstitutionByName(page: Page, instName: string, isMobile: boolean) {
  if (isMobile) {
    const backBtn = page.getByRole("button", { name: /^Back$/i });
    if (await backBtn.isVisible().catch(() => false)) {
      await backBtn.click();
    }
    const homeBtn = page.getByRole("button", { name: /^Home$/i });
    if (await homeBtn.isVisible().catch(() => false)) {
      await homeBtn.click();
    }
  }
  const instSelect = page.getByLabel("Select Active Institution");
  await expect(instSelect).toBeVisible();
  const optVal = await instSelect.locator("option", { hasText: instName }).getAttribute("value");
  expect(optVal).toBeTruthy();
  await instSelect.selectOption(optVal!);
  if (isMobile) {
    await expect(page.getByText(new RegExp(`${instName} \\(`, "i")).first()).toBeVisible();
  } else {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(new RegExp(instName, "i"));
  }
}

async function openModule(page: Page, isMobile: boolean, titlePattern: RegExp) {
  if (isMobile) {
    const modulesBtn = page.getByRole("button", { name: /^Modules$/i });
    if (!(await modulesBtn.isVisible().catch(() => false))) {
      await page.getByRole("button", { name: /^Back$/i }).click();
    }
    await modulesBtn.click();
    await page.getByRole("button", { name: titlePattern }).click();
  } else {
    const dockBtn = page.getByRole("button", {
      name: new RegExp(`^Open ${titlePattern.source.replace(/^\^|\$$/g, "")}$`, "i"),
    });
    if (await dockBtn.isVisible().catch(() => false)) {
      await dockBtn.click();
    } else {
      await page.getByRole("button", { name: /Open Application Launcher/i }).click();
      const launcher = page.getByRole("dialog", { name: /Application Launcher/i });
      await launcher.getByRole("button", { name: titlePattern }).click();
    }
  }
}

test("Institution-switch isolation across Alpha University and Beta University (live Postgres)", async ({
  page,
  isMobile,
}) => {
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

  // 1. Multi-tenant user holds registrar at Alpha University and student at Beta University
  await loginViaUi(page, "reg@alpha.edu");
  await selectInstitutionByName(page, "Alpha University", isMobile);

  // Authenticated workspace must not display demo layout switchers or demo persona titles
  await expect(page.getByText(/Demo Student Workspace/i)).toHaveCount(0);
  await expect(page.getByLabel("Select Demonstration Workspace Layout")).toHaveCount(0);

  // Set user-level UI preferences before switching
  if (isMobile) {
    await page.getByRole("button", { name: /Toggle Light or Dark Theme/i }).click();
  } else {
    await page.getByRole("button", { name: /Open Control Centre/i }).click();
    await page.getByRole("button", { name: /Theme Appearance/i }).click();
    await page.getByRole("button", { name: /Reduced Motion/i }).click();
    await page.getByRole("button", { name: /Close Control Centre/i }).click();
  }
  await expect(page.locator("html")).toHaveClass(/dark/);

  // 2. Open Academic Management in Alpha University and populate a local filter + inspect Alpha program
  await openModule(page, isMobile, /Academic Management \(M3\)/i);
  await page.getByRole("tab", { name: /^Programs$/i }).click();
  await expect(page.getByText(/B\.Tech Computer Science/i).first()).toBeVisible();
  const acadSearch = page.getByLabel("Search academic records");
  await acadSearch.fill("BTCSE");
  await expect(acadSearch).toHaveValue("BTCSE");

  // 3. Switch to Beta University -> previous Alpha academic data & permissions must vanish
  await selectInstitutionByName(page, "Beta University", isMobile);

  await expect(page.getByText(/B\.Tech Computer Science/i)).toHaveCount(0);
  if (isMobile) {
    // Student on Beta has no academic.* permissions -> Academics hidden from mobile catalog;
    // direct navigation via /workspace/academics fails closed without demo banner
    const modulesBtn = page.getByRole("button", { name: /^Modules$/i });
    if (!(await modulesBtn.isVisible().catch(() => false))) {
      await page.getByRole("button", { name: /^Back$/i }).click();
    }
    await modulesBtn.click();
    await expect(page.getByRole("button", { name: /Academic Management \(M3\)/i })).toHaveCount(0);
  } else {
    await expect(page.getByText(/Academic Catalog Access Denied/i)).toBeVisible();
    await expect(page.getByRole("button", { name: /Open Academic Management \(M3\)/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /Open Admissions & Enrollment \(M1\)/i })).toHaveCount(0);
  }

  // Verify user-level preferences survive the switch
  await expect(page.locator("html")).toHaveClass(/dark/);
  if (!isMobile) {
    await page.getByRole("button", { name: /Open Control Centre/i }).click();
    await expect(page.getByRole("button", { name: /Reduced Motion/i })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    await page.getByRole("button", { name: /Close Control Centre/i }).click();
  }

  // Open Placement in Beta University -> verify Beta tenant context renders cleanly
  await openModule(page, isMobile, /Placement & Career Management/i);
  await expect(page.getByText(/Beta University \(beta-live\)/i)).toBeVisible();

  // 4. Reload browser -> backend session resolves cleanly on Beta University with zero Alpha leakage
  await page.reload();
  if (isMobile) {
    await expect(page.getByText(/Beta University \(student\)/i)).toBeVisible();
  } else {
    await expect(
      page.getByRole("button", { name: /Current institutional context and role/i })
    ).toContainText(/Beta University/i);
  }

  // 5. Switch back to Alpha University -> Academic Management opens cleanly with reset filter state
  await selectInstitutionByName(page, "Alpha University", isMobile);
  await openModule(page, isMobile, /Academic Management \(M3\)/i);
  await expect(page.getByLabel("Search academic records")).toHaveValue("");
  await page.getByRole("tab", { name: /^Programs$/i }).click();
  await expect(page.getByText(/B\.Tech Computer Science/i).first()).toBeVisible();

  const a11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(a11y.violations).toEqual([]);
  expect(serverErrors).toEqual([]);
  expect(consoleErrors).toEqual([]);
});
