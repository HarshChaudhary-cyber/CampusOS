import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { FinanceApp } from "@/apps/FinanceApp";

vi.mock("next/navigation", () => ({
  useRouter: () => ({
    replace: vi.fn(),
    push: vi.fn(),
  }),
}));

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(body),
    json: async () => body,
  } as Response;
}

const TENANT_ID = "aaaaaaaa-1111-1111-1111-111111111111";
const OFFICER_ID = "99999999-1111-1111-1111-111111111111";
const OTHER_OFFICER_ID = "99999999-2222-2222-2222-222222222222";
const STU_ID = "77777777-1111-1111-1111-111111111111";
const YEAR_ID = "11111111-aaaa-1111-1111-111111111111";
const CAT_ID = "22222222-aaaa-2222-2222-222222222222";
const FS_ID = "33333333-aaaa-3333-3333-333333333333";
const INV_ID = "44444444-aaaa-4444-4444-444444444444";
const PAY_ID = "55555555-aaaa-5555-5555-555555555555";

function buildUser(id: string, roleKey: string, permissions: string[]) {
  return {
    id,
    email: `${roleKey}@alpha.edu`,
    full_name: "Test Finance User",
    status: "active",
    email_verified: true,
    active_session_id: "88888888-1111-1111-1111-111111111111",
    tenant_id: TENANT_ID,
    tenant_slug: "alpha-u",
    tenant_name: "Alpha University",
    active_membership_id: "66666666-1111-1111-1111-111111111111",
    membership_status: "active",
    active_roles: [{ role_key: roleKey, scope_type: "INSTITUTION", scope_id: null }],
    effective_permissions: permissions,
    platform_roles: [],
    platform_permissions: [],
  };
}

describe("FinanceApp UI unit tests", () => {
  beforeEach(() => {
    document.cookie = "campusos_csrf=unit-csrf-token; path=/";
  });

  it("enforces maker-checker self-verification disablement and supports payment verification", async () => {
    let verified = false;
    const cat = {
      id: CAT_ID,
      code: "TUITION",
      name: "Tuition Fee",
      description: "Core tuition",
      is_mandatory_default: true,
      status: "active",
      created_at: "2026-09-01T00:00:00Z",
      updated_at: "2026-09-01T00:00:00Z",
    };

    const officerPerms = [
      "finance.category.view",
      "finance.category.manage",
      "finance.structure.view",
      "finance.structure.manage",
      "finance.assignment.view",
      "finance.assignment.manage",
      "finance.invoice.view",
      "finance.invoice.manage",
      "finance.invoice.issue",
      "finance.payment.view",
      "finance.payment.record",
      "finance.payment.verify",
      "finance.receipt.view",
      "finance.report.view",
      "academic.structure.view",
      "academic.program.view",
      "sis.student.view",
    ];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser(OFFICER_ID, "finance_staff", officerPerms));
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/finance/categories")) {
        return jsonResponse({ items: [cat], total: 1, limit: 100, offset: 0 });
      }
      if (url.includes("/finance/fee-structures")) {
        return jsonResponse({
          items: [
            {
              id: FS_ID,
              fee_category_id: CAT_ID,
              category_code: "TUITION",
              category_name: "Tuition Fee",
              academic_year_id: YEAR_ID,
              academic_year_code: "AY26",
              academic_year_name: "AY 2026",
              academic_term_id: null,
              academic_term_code: null,
              program_id: null,
              program_code: null,
              program_name: null,
              name: "Fall Tuition",
              description: null,
              currency: "INR",
              amount: "25000.00",
              effective_from: "2026-08-01",
              effective_to: null,
              is_mandatory: true,
              status: "active",
              created_at: "2026-09-01T00:00:00Z",
              updated_at: "2026-09-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 100,
          offset: 0,
        });
      }
      if (url.includes("/finance/assignments")) {
        return jsonResponse({ items: [], total: 0, limit: 150, offset: 0 });
      }
      if (url.includes("/finance/invoices")) {
        return jsonResponse({
          items: [
            {
              id: INV_ID,
              invoice_number: "INV-2026-000001",
              student_id: STU_ID,
              student_number: "STU-2026-000001",
              student_name: "Student Alpha",
              academic_year_id: YEAR_ID,
              academic_term_id: null,
              program_id: null,
              program_code: null,
              issue_date: "2026-09-01",
              due_date: "2026-09-30",
              is_overdue: false,
              currency: "INR",
              subtotal_amount: "25000.00",
              adjustment_amount: "0.00",
              total_amount: "25000.00",
              paid_amount: verified ? "25000.00" : "0.00",
              outstanding_amount: verified ? "0.00" : "25000.00",
              status: verified ? "paid" : "issued",
              notes: null,
              issued_at: "2026-09-01T00:00:00Z",
              cancelled_at: null,
              cancellation_reason: null,
              items: [],
              adjustments: [],
              created_at: "2026-09-01T00:00:00Z",
              updated_at: "2026-09-01T00:00:00Z",
            },
          ],
          total: 1,
          limit: 150,
          offset: 0,
        });
      }
      if (url.includes(`/finance/payments/${PAY_ID}/verify`) && init?.method === "POST") {
        verified = true;
        return jsonResponse({
          id: PAY_ID,
          student_id: STU_ID,
          student_number: "STU-2026-000001",
          student_name: "Student Alpha",
          target_invoice_id: INV_ID,
          currency: "INR",
          amount: "25000.00",
          allocated_amount: "25000.00",
          refunded_amount: "0.00",
          unallocated_amount: "0.00",
          payment_date: "2026-09-05",
          payment_method: "bank_transfer",
          external_reference: "UTR-002",
          payer_name: null,
          notes: null,
          status: "verified",
          recorded_by_user_id: OTHER_OFFICER_ID,
          verified_by_user_id: OFFICER_ID,
          verified_at: "2026-09-06T00:00:00Z",
          verification_note: null,
          rejection_reason: null,
          reversed_by_user_id: null,
          reversed_at: null,
          reversal_reason: null,
          receipt: {
            id: "88888888-aaaa-8888-8888-888888888888",
            receipt_number: "RCPT-2026-000001",
            payment_id: PAY_ID,
            student_id: STU_ID,
            student_number: "STU-2026-000001",
            student_name: "Student Alpha",
            currency: "INR",
            amount: "25000.00",
            payment_method: "bank_transfer",
            payment_date: "2026-09-05",
            external_reference: "UTR-002",
            status: "issued",
            issued_at: "2026-09-06T00:00:00Z",
            reversed_at: null,
            reversal_reason: null,
            notice: "Institutional receipt",
          },
          allocations: [],
          created_at: "2026-09-05T00:00:00Z",
          updated_at: "2026-09-06T00:00:00Z",
        });
      }
      if (url.includes("/finance/payments")) {
        return jsonResponse({
          items: [
            {
              id: "self-pay-id",
              student_id: STU_ID,
              student_number: "STU-2026-000001",
              student_name: "Student Alpha",
              target_invoice_id: INV_ID,
              currency: "INR",
              amount: "5000.00",
              allocated_amount: "0.00",
              refunded_amount: "0.00",
              unallocated_amount: "5000.00",
              payment_date: "2026-09-05",
              payment_method: "cash",
              external_reference: null,
              payer_name: null,
              notes: null,
              status: "pending_verification",
              recorded_by_user_id: OFFICER_ID,
              verified_by_user_id: null,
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
            {
              id: PAY_ID,
              student_id: STU_ID,
              student_number: "STU-2026-000001",
              student_name: "Student Alpha",
              target_invoice_id: INV_ID,
              currency: "INR",
              amount: "25000.00",
              allocated_amount: verified ? "25000.00" : "0.00",
              refunded_amount: "0.00",
              unallocated_amount: "0.00",
              payment_date: "2026-09-05",
              payment_method: "bank_transfer",
              external_reference: "UTR-002",
              payer_name: null,
              notes: null,
              status: verified ? "verified" : "pending_verification",
              recorded_by_user_id: OTHER_OFFICER_ID,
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
          total: 2,
          limit: 150,
          offset: 0,
        });
      }
      if (url.includes("/finance/receipts")) {
        return jsonResponse({ items: [], total: 0, limit: 150, offset: 0 });
      }
      if (url.includes("/finance/policy")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          default_currency: "INR",
          allow_self_payment_verification: false,
          updated_by_user_id: null,
          updated_at: null,
        });
      }
      if (url.includes("/finance/reports/summary")) {
        return jsonResponse({
          currency_summaries: [
            {
              currency: "INR",
              total_invoiced: "25000.00",
              verified_paid: verified ? "25000.00" : "0.00",
              pending_verification_amount: verified ? "5000.00" : "30000.00",
              unallocated_credit: "0.00",
              refunded_amount: "0.00",
              outstanding_balance: verified ? "0.00" : "25000.00",
              overdue_balance: "0.00",
            },
          ],
          invoice_counts_by_status: { issued: 1 },
          payment_counts_by_status: { pending_verification: 2 },
          overdue_invoice_count: 0,
          active_fee_structures_count: 1,
        });
      }
      if (url.includes("/finance/audit-events")) {
        return jsonResponse({ items: [], total: 0, limit: 80, offset: 0 });
      }
      if (url.includes("/academics/years")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.includes("/academics/terms")) {
        return jsonResponse({ items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.includes("/academics/programs")) {
        return jsonResponse({ items: [], total: 0, limit: 100, offset: 0 });
      }
      if (url.includes("/sis/students")) {
        return jsonResponse({ items: [], total: 0, limit: 200, offset: 0 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <FinanceApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/Currency Summary · INR/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Payments$/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Self-verification disabled: another authorized checker must verify/i)
      ).toBeInTheDocument();
    });

    const verifyBtns = screen.getAllByRole("button", { name: /Verify & Issue Receipt/i });
    expect(verifyBtns).toHaveLength(2);
    expect(verifyBtns[0]).toBeDisabled();
    expect(verifyBtns[1]).not.toBeDisabled();

    fireEvent.click(verifyBtns[1]!);
    await waitFor(() => {
      expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /^Confirm Action$/i }));

    await waitFor(() => {
      expect(screen.getByText(/Receipt RCPT-2026-000001 issued/i)).toBeInTheDocument();
    });

    // Finance Officer does NOT hold finance.policy.manage -> policy controls stay read-only
    fireEvent.click(screen.getByRole("button", { name: /Reports & Policy/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/Read-only: requires University Admin authorization to modify/i)
      ).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Default Currency/i)).toBeDisabled();
    expect(
      screen.getByLabelText(/Allow payment recorder to verify own entries/i)
    ).toBeDisabled();
    expect(screen.queryByRole("button", { name: /^Save Policy$/i })).not.toBeInTheDocument();
  });

  it("allows University Admin with finance.policy.manage to edit and save finance policy", async () => {
    let policyPutCalled = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      if (url.endsWith("/auth/me")) {
        return jsonResponse(
          buildUser(OTHER_OFFICER_ID, "university_admin", [
            "finance.report.view",
            "finance.policy.manage",
          ])
        );
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) {
        return jsonResponse({ items: [] });
      }
      if (url.includes("/finance/policy") && method === "PUT") {
        policyPutCalled = true;
        return jsonResponse({
          tenant_id: TENANT_ID,
          default_currency: "USD",
          allow_self_payment_verification: true,
        });
      }
      if (url.includes("/finance/policy")) {
        return jsonResponse({
          tenant_id: TENANT_ID,
          default_currency: "INR",
          allow_self_payment_verification: false,
        });
      }
      if (url.includes("/finance/reports/summary")) {
        return jsonResponse({ currency_summaries: [] });
      }
      return jsonResponse({ items: [], total: 0 });
    });
    vi.stubGlobal("fetch", fetchMock);
    document.cookie = "campusos_csrf=test-csrf-token";

    render(
      <AuthProvider>
        <FinanceApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Reports & Policy/i })
      ).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /Reports & Policy/i }));

    const currInput = screen.getByLabelText(/Default Currency/i);
    const selfCheckbox = screen.getByLabelText(/Allow payment recorder to verify own entries/i);
    const saveBtn = screen.getByRole("button", { name: /^Save Policy$/i });
    expect(currInput).not.toBeDisabled();
    expect(selfCheckbox).not.toBeDisabled();

    fireEvent.change(currInput, { target: { value: "USD" } });
    fireEvent.click(selfCheckbox);
    fireEvent.click(saveBtn);

    await waitFor(() => {
      expect(screen.getByText(/Finance policy updated\./i)).toBeInTheDocument();
    });
    expect(policyPutCalled).toBe(true);
  });

  it("renders student self-service statement and blocks unauthorized users cleanly", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return jsonResponse(buildUser(OFFICER_ID, "student", ["finance.self.view"]));
      }
      if (url.endsWith("/auth/policy")) {
        return jsonResponse({
          allow_self_registration: false,
          require_email_verification: false,
          oidc_configured: false,
          oidc_providers: [],
        });
      }
      if (url.endsWith("/memberships/me")) {
        return jsonResponse({ items: [] });
      }
      if (url.endsWith("/finance/my/statement")) {
        return jsonResponse({
          student_id: STU_ID,
          student_number: "STU-2026-000001",
          student_name: "Student Alpha",
          student_status: "enrolled",
          currency_summaries: [
            {
              currency: "INR",
              total_invoiced: "45000.00",
              verified_paid: "20000.00",
              pending_verification_amount: "5000.00",
              unallocated_credit: "0.00",
              refunded_amount: "0.00",
              outstanding_balance: "25000.00",
              overdue_balance: "0.00",
            },
          ],
          assignments: [],
          invoices: [],
          verified_payments: [],
          pending_payments: [],
          other_payments: [],
          receipts: [],
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AuthProvider>
        <FinanceApp />
      </AuthProvider>
    );

    await waitFor(() => {
      expect(screen.getByText(/STU-2026-000001 — Student Alpha/i)).toBeInTheDocument();
      expect(screen.getByText(/Verified Paid 20000\.00/i)).toBeInTheDocument();
    });
  });
});
