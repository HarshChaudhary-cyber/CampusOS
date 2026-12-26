import { test, expect, Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const TENANT_ID = "11111111-1111-1111-1111-111111111111";
const OFFICER_ID = "22222222-2222-2222-2222-222222222222";
const OTHER_ID = "33333333-3333-3333-3333-333333333333";

async function setupMockFinanceRoutes(page: Page) {
  let verified = false;

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();

    if (url.endsWith("/auth/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: OFFICER_ID,
          email: "finance@alpha.edu",
          full_name: "Finance Officer Alpha",
          status: "active",
          email_verified: true,
          active_session_id: "sess-1",
          tenant_id: TENANT_ID,
          tenant_slug: "alpha-u",
          tenant_name: "Alpha University",
          active_membership_id: "mem-1",
          membership_status: "active",
          active_roles: [{ role_key: "finance_staff", scope_type: "INSTITUTION", scope_id: null }],
          effective_permissions: [
            "institution.view",
            "finance.category.view",
            "finance.category.manage",
            "finance.structure.view",
            "finance.structure.manage",
            "finance.assignment.view",
            "finance.invoice.view",
            "finance.payment.view",
            "finance.payment.verify",
            "finance.receipt.view",
            "finance.report.view",
          ],
          platform_roles: [],
          platform_permissions: [],
        }),
      });
    }
    if (url.endsWith("/auth/policy")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        }),
      });
    }
    if (url.endsWith("/memberships/me")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              membership_id: "mem-1",
              tenant_id: TENANT_ID,
              tenant_slug: "alpha-u",
              tenant_name: "Alpha University",
              status: "active",
              starts_at: null,
              ends_at: null,
              is_active_context: true,
            },
          ],
        }),
      });
    }
    if (url.endsWith("/health") || url.endsWith("/ready")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          status: "ready",
          service: "campusos-api",
          version: "0.1.0",
          environment: "test",
          checks: { database: { status: "ready", detail: "Mocked" } },
        }),
      });
    }
    if (url.includes("/finance/policy")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          tenant_id: TENANT_ID,
          default_currency: "INR",
          allow_self_payment_verification: false,
          updated_by_user_id: null,
          updated_at: null,
        }),
      });
    }
    if (url.includes("/finance/reports/summary")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          currency_summaries: [
            {
              currency: "INR",
              total_invoiced: "40000.00",
              verified_paid: verified ? "40000.00" : "0.00",
              pending_verification_amount: verified ? "0.00" : "40000.00",
              unallocated_credit: "0.00",
              refunded_amount: "0.00",
              outstanding_balance: verified ? "0.00" : "40000.00",
              overdue_balance: "0.00",
            },
          ],
          invoice_counts_by_status: { issued: 1 },
          payment_counts_by_status: { pending_verification: verified ? 0 : 1, verified: verified ? 1 : 0 },
          overdue_invoice_count: 0,
          active_fee_structures_count: 1,
        }),
      });
    }
    if (url.includes("/finance/payments/pay-1/verify") && method === "POST") {
      verified = true;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "pay-1",
          student_id: "stu-1",
          student_number: "STU-2026-000001",
          student_name: "Student Alpha",
          target_invoice_id: "inv-1",
          currency: "INR",
          amount: "40000.00",
          allocated_amount: "40000.00",
          refunded_amount: "0.00",
          unallocated_amount: "0.00",
          payment_date: "2026-09-05",
          payment_method: "bank_transfer",
          external_reference: "UTR-MOCK-1",
          payer_name: null,
          notes: null,
          status: "verified",
          recorded_by_user_id: OTHER_ID,
          verified_by_user_id: OFFICER_ID,
          verified_at: "2026-09-06T00:00:00Z",
          verification_note: null,
          rejection_reason: null,
          reversed_by_user_id: null,
          reversed_at: null,
          reversal_reason: null,
          receipt: {
            id: "rcp-1",
            receipt_number: "RCPT-2026-000001",
            payment_id: "pay-1",
            student_id: "stu-1",
            student_number: "STU-2026-000001",
            student_name: "Student Alpha",
            currency: "INR",
            amount: "40000.00",
            payment_method: "bank_transfer",
            payment_date: "2026-09-05",
            external_reference: "UTR-MOCK-1",
            status: "issued",
            issued_at: "2026-09-06T00:00:00Z",
            reversed_at: null,
            reversal_reason: null,
            notice: "Institutional acknowledgment",
          },
          allocations: [],
          created_at: "2026-09-05T00:00:00Z",
          updated_at: "2026-09-06T00:00:00Z",
        }),
      });
    }
    if (url.includes("/finance/payments")) {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "pay-1",
              student_id: "stu-1",
              student_number: "STU-2026-000001",
              student_name: "Student Alpha",
              target_invoice_id: "inv-1",
              currency: "INR",
              amount: "40000.00",
              allocated_amount: verified ? "40000.00" : "0.00",
              refunded_amount: "0.00",
              unallocated_amount: "0.00",
              payment_date: "2026-09-05",
              payment_method: "bank_transfer",
              external_reference: "UTR-MOCK-1",
              payer_name: null,
              notes: null,
              status: verified ? "verified" : "pending_verification",
              recorded_by_user_id: OTHER_ID,
              verified_by_user_id: verified ? OFFICER_ID : null,
              verified_at: null,
              verification_note: null,
              rejection_reason: null,
              reversed_by_user_id: null,
              reversed_at: null,
              reversal_reason: null,
              receipt: null,
              allocations: [],
              created_at: "2026-09-05T00:00:00Z",
              updated_at: "2026-09-05T00:00:00Z",
            },
          ],
          total: 1,
          limit: 150,
          offset: 0,
        }),
      });
    }
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], total: 0, limit: 100, offset: 0 }),
    });
  });
}

test("finance desktop workspace renders overview, verifies pending payment, and passes WCAG 2.1 AA", async ({
  page,
}) => {
  await page.addInitScript(() => {
    document.cookie = "campusos_csrf=mock-csrf-token; path=/";
  });
  await setupMockFinanceRoutes(page);

  await page.goto("/workspace/finance");
  await expect(page.getByText(/Currency Summary · INR/i)).toBeVisible();

  await page.getByRole("button", { name: /^Payments$/i }).click();
  await expect(page.getByText(/UTR-MOCK-1/i)).toBeVisible();

  await page.getByRole("button", { name: /Verify & Issue Receipt/i }).click();
  await expect(page.getByRole("alertdialog")).toBeVisible();
  await page.getByRole("button", { name: /^Confirm Action$/i }).click();
  await expect(page.getByText(/Receipt RCPT-2026-000001 issued/i)).toBeVisible();

  await page.getByRole("button", { name: /Reports & Policy/i }).click();
  await expect(
    page.getByText(/Read-only: requires University Admin authorization to modify/i)
  ).toBeVisible();
  await expect(page.getByLabel(/Default Currency/i)).toBeDisabled();
  await expect(page.getByRole("button", { name: /^Save Policy$/i })).toHaveCount(0);

  const axeRes = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
  expect(axeRes.violations).toEqual([]);
});
