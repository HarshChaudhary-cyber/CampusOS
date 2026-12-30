import { test, expect, Page, Locator } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const API_BASE = "http://127.0.0.1:8000/api/v1";
const E2E_PASSWORD = process.env.CAMPUSOS_E2E_PASSWORD || "CampusOSLive2026!";

async function selectOptionByText(selectLocator: Locator, text: string) {
  const val = await selectLocator.locator("option", { hasText: text }).first().getAttribute("value");
  expect(val).toBeTruthy();
  await selectLocator.selectOption(val!);
}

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

async function openResearchApp(page: Page, isMobile: boolean) {
  if (isMobile) {
    await page.getByRole("button", { name: /^Modules$/i }).click();
    await page.getByRole("button", { name: /Research & Institutional Development/i }).click();
  } else {
    await page.getByRole("button", { name: /Open Research & Institutional Development/i }).click();
  }
  await expect(
    page.getByRole("heading", { name: /Research & Institutional Development/i }).first()
  ).toBeVisible();
}

test("Research live E2E workflow: projects, team, proposals, funding, milestones, outputs, scope & RBAC", async ({
  page,
  isMobile,
}) => {
  const uniq = `${Date.now().toString().slice(-6)}`;
  const csTitle = `Quantum Grid E2E ${uniq}`;
  const meTitle = `Thermal Turbine ME ${uniq}`;
  const propTitle = `Grant Proposal ${uniq}`;
  const pubTitle = `Distributed Paper ${uniq}`;
  const doi = `10.1109/CAMPUS.${uniq}.101`;

  // 1. Authorized Research Coordinator creates CS project (with Dr. Priya Faculty as PI) and ME project
  await loginViaUi(page, "research@alpha.edu", "Alpha University", isMobile);
  await openResearchApp(page, isMobile);

  await page.getByRole("tab", { name: /^Projects$/i }).click();
  await page.getByRole("button", { name: /Register Research Project/i }).click();
  await page.getByLabel(/Project Title/i).fill(csTitle);
  await page.getByLabel(/Research Area/i).fill("Distributed Systems");
  await page.getByLabel(/Owning Department/i).selectOption({ label: "CS — Computer Science" });
  const piSelect = page.getByLabel(/Principal Investigator/i);
  const facOpt = await piSelect.locator("option", { hasText: "Dr. Priya CS Faculty" }).getAttribute("value");
  expect(facOpt).toBeTruthy();
  await piSelect.selectOption(facOpt!);
  await page.getByLabel(/Abstract/i).fill("Live end-to-end research workflow verification project.");
  await page.getByRole("button", { name: /Save Draft Project/i }).click();
  await expect(page.getByText(/Research project saved as draft\./i)).toBeVisible();

  // Transition CS project: draft -> submitted -> approved -> active
  for (const [btnLabel, confirmLabel] of [
    ["Submit for Review", "Confirm Submit for Review"],
    ["Approve Project", "Confirm Approve Project"],
    ["Activate Project", "Confirm Activate Project"],
  ]) {
    await page.getByRole("button", { name: btnLabel }).click();
    await page.getByRole("button", { name: confirmLabel }).click();
    await expect(page.getByText(/Project transitioned to/i)).toBeVisible();
  }

  // Create a second project in ME department to prove HOD CS department scope isolation later
  await page.getByRole("button", { name: /Register Research Project/i }).click();
  await page.getByLabel(/Project Title/i).fill(meTitle);
  await page.getByLabel(/Research Area/i).fill("Thermodynamics");
  await page.getByLabel(/Owning Department/i).selectOption({ label: "ME — Mechanical Engineering" });
  await page.getByLabel(/Abstract/i).fill("Mechanical department isolated research project.");
  await page.getByRole("button", { name: /Save Draft Project/i }).click();
  await expect(page.getByText(/Research project saved as draft\./i)).toBeVisible();

  // 2. Add external collaborator team member to CS project
  await page.getByRole("tab", { name: /^Research Team$/i }).click();
  await selectOptionByText(page.getByLabel(/Select Research Project/i), csTitle);
  await page.getByLabel(/Participant Type/i).selectOption("external_collaborator");
  await page.getByLabel(/External Name/i).fill("Dr. External Partner");
  await page.getByLabel(/External Affiliation/i).fill("IIT Kanpur");
  await page.getByRole("button", { name: /Add Team Member/i }).click();
  await expect(page.getByText(/Team member added to research project\./i)).toBeVisible();

  // 3. Create Funding Award & Allocation on CS project
  await page.getByRole("tab", { name: /^Funding$/i }).click();
  await page.getByRole("button", { name: /Record Funding Award/i }).click();
  await selectOptionByText(page.getByLabel(/Linked Project/i), csTitle);
  await page.getByLabel(/Funding Source/i).fill("DST Institutional Grant");
  await page.getByLabel(/Sponsor Name/i).fill("Department of Science");
  await page.getByLabel(/Award Reference Number/i).fill(`DST-E2E-${uniq}`);
  await page.getByRole("button", { name: /Create Funding Award/i }).click();
  await expect(page.getByText(/Funding award recorded\./i)).toBeVisible();

  await page.getByRole("button", { name: /Add Allocation/i }).click();
  await expect(page.getByText(/Budget head allocated\./i)).toBeVisible();

  // 4. Create Milestone on CS project
  await page.getByRole("tab", { name: /^Milestones$/i }).click();
  await selectOptionByText(page.getByLabel(/^Project$/i), csTitle);
  await page.getByLabel(/Milestone Title/i).fill(`Benchmark Milestone ${uniq}`);
  await page.getByRole("button", { name: /Add Milestone/i }).click();
  await expect(page.getByText(/Project milestone created\./i)).toBeVisible();

  // Axe accessibility scan on live Research coordinator UI
  const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(axe.violations).toEqual([]);

  // 5. Switch to Faculty: submit proposal, submit milestone deliverable, register publication output
  await signOutViaUi(page);
  await loginViaUi(page, "faculty@alpha.edu", "Alpha University", isMobile);
  await openResearchApp(page, isMobile);

  // Faculty submits proposal
  await page.getByRole("tab", { name: /^Proposals & Reviews$/i }).click();
  await page.getByRole("button", { name: /New Research Proposal/i }).click();
  await page.getByLabel(/Proposal Title/i).fill(propTitle);
  await page.getByLabel(/Research Area/i).fill("Distributed Systems");
  await page.getByLabel(/Abstract/i).fill("Detailed faculty proposal for campus microgrid phase.");
  await page.getByRole("button", { name: /Create Draft Proposal/i }).click();
  await expect(page.getByText(/Draft proposal created\./i)).toBeVisible();
  await page.getByRole("button", { name: /Submit Proposal v1/i }).click();
  await expect(page.getByText(/Proposal submitted for review\./i)).toBeVisible();

  // Faculty submits milestone deliverable
  await page.getByRole("tab", { name: /^Milestones$/i }).click();
  await page.getByRole("button", { name: /Submit Deliverable/i }).first().click();
  await page.getByLabel(/Deliverable Summary/i).fill("Submitted benchmark dataset evaluation report.");
  await page.getByLabel(/Institutional Reference Code/i).fill(`DOC-E2E-${uniq}`);
  await page.getByRole("button", { name: /^Submit$/i }).click();
  await expect(page.getByText(/Deliverable submitted for review\./i)).toBeVisible();

  // Faculty registers publication with DOI (starts pending_verification, not verified)
  await page.getByRole("tab", { name: /^Publications$/i }).click();
  await page.getByRole("button", { name: /Register Output/i }).click();
  await page.getByLabel(/Output Title/i).fill(pubTitle);
  await page.getByLabel(/Corresponding Author Name/i).fill("Dr. Priya CS Faculty");
  await page.getByLabel(/DOI \(Optional\)/i).fill(doi);
  await page.getByRole("button", { name: /Register & Submit for Verification/i }).click();
  await expect(page.getByText(/Research output registered for verification\./i)).toBeVisible();
  await expect(page.getByText(/pending_verification/i).first()).toBeVisible();

  // 6. Research Coordinator reviews & approves proposal (with private internal notes), approves milestone, verifies publication
  await signOutViaUi(page);
  await loginViaUi(page, "research@alpha.edu", "Alpha University", isMobile);
  await openResearchApp(page, isMobile);

  await page.getByRole("tab", { name: /^Proposals & Reviews$/i }).click();
  await page.getByRole("button", { name: new RegExp(propTitle) }).click();
  await page.getByLabel(/Applicant-Visible Feedback/i).fill("Strong methodology approved.");
  await page.getByLabel(/Internal Reviewer Notes/i).fill("COMMITTEE CONFIDENTIAL NOTE");
  await page.getByLabel(/Decision Rationale/i).fill("Approved by institutional board.");
  await page.getByRole("button", { name: /Approve Proposal/i }).click();
  await page.getByRole("button", { name: /Confirm Decision/i }).click();
  await expect(page.getByText(/Proposal marked approved\./i)).toBeVisible();

  await page.getByRole("tab", { name: /^Milestones$/i }).click();
  await page.getByRole("button", { name: /Review Deliverable/i }).first().click();
  await page.getByRole("button", { name: /Approve & Complete/i }).click();
  await expect(page.getByText(/Milestone deliverable approved\./i)).toBeVisible();

  await page.getByRole("tab", { name: /^Publications$/i }).click();
  await page.getByRole("button", { name: /Verify Output/i }).first().click();
  await page.getByRole("button", { name: /Confirm Verified/i }).click();
  await expect(page.getByText(/Output marked verified\./i)).toBeVisible();

  await page.getByRole("tab", { name: /^Reports$/i }).click();
  await expect(page.getByText(/Department Research Breakdown/i)).toBeVisible();

  // Verify Faculty sees applicant feedback but NEVER internal committee notes
  await signOutViaUi(page);
  await loginViaUi(page, "faculty@alpha.edu", "Alpha University", isMobile);
  await openResearchApp(page, isMobile);
  await page.getByRole("tab", { name: /^Proposals & Reviews$/i }).click();
  await page.getByRole("button", { name: new RegExp(propTitle) }).click();
  await expect(page.getByText(/Strong methodology approved\./i).first()).toBeVisible();
  await expect(page.getByText(/COMMITTEE CONFIDENTIAL NOTE/i)).toHaveCount(0);

  // 7. Department scope isolation: HOD CS sees CS project, NOT ME project
  await signOutViaUi(page);
  await loginViaUi(page, "hod.cs@alpha.edu", "Alpha University", isMobile);
  await openResearchApp(page, isMobile);
  await page.getByRole("tab", { name: /^Projects$/i }).click();
  await expect(page.getByText(csTitle).first()).toBeVisible();
  await expect(page.getByText(meTitle)).toHaveCount(0);

  // 8. Unauthorized role denial: Registrar has no Research access
  await signOutViaUi(page);
  await loginViaUi(page, "reg@alpha.edu", "Alpha University", isMobile);
  await page.goto("/workspace/research");
  await expect(page.getByText(/Research Workspace Access Not Granted/i)).toBeVisible();
  const regResp = await page.request.get(`${API_BASE}/research/projects`);
  expect(regResp.status()).toBe(403);
  const csrf = readCookie(await page.context().cookies(), "campusos_csrf");
  const regPost = await page.request.post(`${API_BASE}/research/projects`, {
    headers: { "X-CSRF-Token": csrf },
    data: { title: "Denied" },
  });
  expect(regPost.status()).toBe(403);
});
