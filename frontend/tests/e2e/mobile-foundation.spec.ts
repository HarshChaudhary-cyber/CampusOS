import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("mobile shell activates cleanly on narrow viewports with accessible navigation", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("navigation", { name: /Mobile Navigation/i })).toBeVisible();
  await expect(page.getByText("CampusOS Mobile")).toBeVisible();

  // Navigate to Modules tab and open Academics module
  await page.getByRole("button", { name: /^Modules$/i }).click();
  await page.getByRole("button", { name: /Academic Management/i }).click();
  await expect(page.getByText(/Academic Management \(M3\)/i)).toBeVisible();

  // Toggle theme on mobile
  await page.getByRole("button", { name: /Toggle Light or Dark Theme/i }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);

  // Accessibility scan (axe-core) on mobile viewport
  const a11yResults = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa"])
    .analyze();
  expect(a11yResults.violations).toEqual([]);
});
