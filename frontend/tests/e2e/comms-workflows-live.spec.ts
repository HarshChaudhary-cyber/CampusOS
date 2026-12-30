import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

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

async function openCommsApp(page: Page, isMobile: boolean) {
  if (isMobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    await page.getByRole("button", { name: /Communication, Workflows & Analytics/i }).click();
  } else {
    await page.getByRole("button", { name: /Open Communication, Workflows & Analytics/i }).click();
  }
  await expect(
    page.getByRole("heading", { name: /Communication, Workflows & Analytics/i }).first()
  ).toBeVisible();
}

test("Communication, Workflows & Analytics Live E2E: workflow def -> announcement approval -> inbox -> analytics + a11y", async ({
  page,
  isMobile,
}) => {
  const uniq = `${Date.now().toString().slice(-6)}`;
  const wfKey = `ann-live-${uniq}`;
  const annTitle = `Campus Townhall Live ${uniq}`;

  // 1. University Admin creates & activates an announcement approval workflow + submits announcement
  await loginViaUi(page, "admin@alpha.edu", "Alpha University", isMobile);
  await openCommsApp(page, isMobile);

  await page.getByRole("tab", { name: /Workflow Admin/i }).click();
  await page.getByLabel(/Definition Key/i).fill(wfKey);
  await page.getByLabel(/Workflow Name/i).fill(`Notice Governance ${uniq}`);
  await page.getByLabel(/Target Domain/i).selectOption("announcement");
  await page.getByLabel(/Approver Role/i).selectOption("registrar");
  await page.getByRole("button", { name: /Create Workflow Version/i }).click();
  await expect(page.getByText(/Workflow definition draft version created/i)).toBeVisible();

  await page.getByRole("button", { name: /Activate Version/i }).first().click();
  await expect(page.getByText(/Workflow definition version activated/i)).toBeVisible();

  await page.getByRole("tab", { name: /^Announcements$/i }).click();
  await page.getByRole("button", { name: /New Announcement/i }).click();
  await page.getByLabel(/Announcement Title/i).fill(annTitle);
  await page.getByLabel(/Announcement Body/i).fill("Institutional governance townhall at 3 PM.");
  await page.getByLabel(/Internal Staff Notes/i).fill("INTERNAL DRAFT VERIFICATION");
  await page.getByLabel(/Requires Workflow Approval/i).check();
  await page.getByLabel(/Requires Read Acknowledgement/i).check();
  await page.getByRole("button", { name: /Create Draft Announcement/i }).click();
  await expect(page.getByText(annTitle)).toBeVisible();

  await page.getByRole("button", { name: /Submit for Approval/i }).first().click();
  await expect(page.getByText(/Announcement submitted for approval/i)).toBeVisible();

  await page.getByRole("tab", { name: /Analytics/i }).click();
  await expect(page.getByText(/Role-Authorized Institutional Analytics/i)).toBeVisible();

  const adminA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(adminA11y.violations).toEqual([]);

  await signOutViaUi(page);

  // 2. Registrar approves the workflow task and publishes the announcement
  await loginViaUi(page, "reg@alpha.edu", "Alpha University", isMobile);
  await openCommsApp(page, isMobile);

  await page.getByRole("tab", { name: /My Tasks/i }).click();
  await expect(page.getByText(new RegExp(annTitle)).first()).toBeVisible();
  await page.getByRole("button", { name: /Approve Task/i }).first().click();
  await expect(page.getByText(/Workflow task action 'approve' recorded/i)).toBeVisible();

  await page.getByRole("tab", { name: /^Announcements$/i }).click();
  await page.getByRole("button", { name: /Publish Announcement/i }).first().click();
  await expect(page.getByText(/Announcement published to targeted audience/i)).toBeVisible();

  await signOutViaUi(page);

  // 3. Student reads & acknowledges published announcement (internal notes hidden) & checks notification inbox
  await loginViaUi(page, "student@alpha.edu", "Alpha University", isMobile);
  await openCommsApp(page, isMobile);

  await page.getByRole("tab", { name: /^Announcements$/i }).click();
  await expect(page.getByText(annTitle)).toBeVisible();
  await expect(page.getByText("INTERNAL DRAFT VERIFICATION")).toHaveCount(0);
  await page.getByRole("button", { name: /Acknowledge Notice/i }).first().click();
  await expect(page.getByText(/Announcement receipt recorded/i)).toBeVisible();

  await page.getByRole("tab", { name: /Inbox/i }).click();
  await expect(page.getByText(new RegExp(annTitle)).first()).toBeVisible();
  await page.getByRole("button", { name: /^Mark Read$/i }).first().click();
  await expect(page.getByText(/Notification marked read/i)).toBeVisible();

  const stuA11y = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(stuA11y.violations).toEqual([]);
});
