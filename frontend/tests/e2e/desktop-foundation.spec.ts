import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("desktop shell loading, navigation, launcher, Ctrl+K search, theme switch, and a11y", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(err.message));

  await page.goto("/");

  // 1. Desktop shell renders with clear unauthenticated demo indicator
  await expect(page.getByRole("banner", { name: /CampusOS System Bar/i })).toBeVisible();
  await expect(page.getByText(/Demo Preview · Unauthenticated/i)).toBeVisible();
  await expect(page.getByRole("navigation", { name: /Application Dock/i })).toBeVisible();

  // 2. Navigation: switch workspace & persona
  await page.getByLabel("Select Demonstration Workspace Layout").selectOption("admin");
  await expect(
    page.getByRole("heading", { level: 1, name: /Demo University Admin Workspace/i })
  ).toBeVisible();

  await page
    .getByRole("navigation", { name: "Workspaces" })
    .getByRole("button", { name: /^Academics/i })
    .click();
  await expect(page.getByLabel("Academics Workspace Desktop")).toBeVisible();

  // 3. Application Launcher interaction
  await page.getByRole("button", { name: /Open Application Launcher/i }).click();
  await expect(page.getByRole("dialog", { name: /Application Launcher/i })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: /Application Launcher/i })).toBeHidden();

  // 4. Keyboard Search Shortcut (Ctrl+K)
  await page.keyboard.press("Control+k");
  const searchDialog = page.getByRole("dialog", { name: /Universal Search/i });
  await expect(searchDialog).toBeVisible();
  await page.getByLabel("Universal search query").fill("Attendance");
  await page.keyboard.press("Enter");
  await expect(searchDialog).toBeHidden();
  await expect(
    page.getByRole("heading", { level: 2, name: /Attendance \(M4\)/i })
  ).toBeVisible();

  // 5. Theme switching via Control Centre
  await page.getByRole("button", { name: /Open Control Centre/i }).click();
  await page.getByRole("button", { name: /Theme Appearance/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.keyboard.press("Escape");

  // 6. Accessibility scan (axe-core)
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);

  // Ignore expected network failure when backend API isn't started in standalone FE E2E
  const nonNetworkErrors = consoleErrors.filter(
    (e) => !e.includes("ERR_CONNECTION_REFUSED") && !e.includes("Failed to fetch")
  );
  expect(nonNetworkErrors).toEqual([]);
});
