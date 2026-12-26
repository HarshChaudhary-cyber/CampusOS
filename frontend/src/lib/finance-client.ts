import { AuthApiError, apiRequest } from "@/lib/auth-client";
import {
  FeeAdjustmentType,
  FeeAssignmentItem,
  FeeBulkAssignmentResponse,
  FeeCategoryItem,
  FeeInvoiceItem,
  FeeInvoiceStatus,
  FeePaymentItem,
  FeePaymentMethod,
  FeePaymentStatus,
  FeeReceiptSummary,
  FeeStructureItem,
  FeeStructureStatus,
  FinanceAuditEventItem,
  FinanceCategoryStatus,
  FinancePolicyItem,
  FinanceSummaryReportResponse,
  PaginatedResponse,
  StudentFeeStatementResponse,
} from "@/types/api";

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      sp.set(k, String(v));
    }
  });
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export function formatFinanceApiError(err: unknown, fallback: string): string {
  if (err instanceof AuthApiError) {
    return `${err.message} (${err.code})`;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

export async function fetchFinancePolicy(): Promise<FinancePolicyItem> {
  return apiRequest<FinancePolicyItem>("/finance/policy", { method: "GET" });
}

export async function updateFinancePolicy(payload: {
  default_currency: string;
  allow_self_payment_verification: boolean;
}): Promise<FinancePolicyItem> {
  return apiRequest<FinancePolicyItem>("/finance/policy", {
    method: "PUT",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchFeeCategories(params?: {
  status?: FinanceCategoryStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeeCategoryItem>> {
  return apiRequest<PaginatedResponse<FeeCategoryItem>>(
    `/finance/categories${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFeeCategory(payload: {
  code: string;
  name: string;
  description?: string | null;
  is_mandatory_default?: boolean;
}): Promise<FeeCategoryItem> {
  return apiRequest<FeeCategoryItem>("/finance/categories", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateFeeCategory(
  categoryId: string,
  payload: {
    name?: string;
    description?: string | null;
    is_mandatory_default?: boolean;
    status?: FinanceCategoryStatus;
  }
): Promise<FeeCategoryItem> {
  return apiRequest<FeeCategoryItem>(`/finance/categories/${categoryId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchFeeStructures(params?: {
  academic_year_id?: string;
  program_id?: string;
  fee_category_id?: string;
  status?: FeeStructureStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeeStructureItem>> {
  return apiRequest<PaginatedResponse<FeeStructureItem>>(
    `/finance/fee-structures${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFeeStructure(payload: {
  fee_category_id: string;
  academic_year_id: string;
  academic_term_id?: string | null;
  program_id?: string | null;
  name: string;
  description?: string | null;
  currency?: string | null;
  amount: string;
  effective_from: string;
  effective_to?: string | null;
  is_mandatory: boolean;
  activate: boolean;
}): Promise<FeeStructureItem> {
  return apiRequest<FeeStructureItem>("/finance/fee-structures", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function updateFeeStructure(
  structureId: string,
  payload: {
    name?: string;
    description?: string | null;
    amount?: string;
    status?: FeeStructureStatus;
  }
): Promise<FeeStructureItem> {
  return apiRequest<FeeStructureItem>(`/finance/fee-structures/${structureId}`, {
    method: "PATCH",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchFeeAssignments(params?: {
  student_id?: string;
  fee_structure_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeeAssignmentItem>> {
  return apiRequest<PaginatedResponse<FeeAssignmentItem>>(
    `/finance/assignments${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFeeAssignment(payload: {
  student_id: string;
  fee_structure_id: string;
  due_date?: string | null;
  notes?: string | null;
}): Promise<FeeAssignmentItem> {
  return apiRequest<FeeAssignmentItem>("/finance/assignments", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function bulkAssignFees(payload: {
  fee_structure_id: string;
  program_id?: string | null;
  academic_year_id?: string | null;
  cohort_label?: string | null;
  due_date?: string | null;
  notes?: string | null;
  dry_run?: boolean;
}): Promise<FeeBulkAssignmentResponse> {
  return apiRequest<FeeBulkAssignmentResponse>("/finance/assignments/bulk", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchFeeInvoices(params?: {
  student_id?: string;
  status?: FeeInvoiceStatus | "";
  overdue_only?: boolean;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeeInvoiceItem>> {
  return apiRequest<PaginatedResponse<FeeInvoiceItem>>(
    `/finance/invoices${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function createFeeInvoice(payload: {
  student_id: string;
  due_date: string;
  currency?: string | null;
  assignment_ids?: string[];
  items?: Array<{
    fee_category_id: string;
    description: string;
    quantity: number;
    unit_amount: string;
  }>;
  notes?: string | null;
  issue_immediately?: boolean;
}): Promise<FeeInvoiceItem> {
  return apiRequest<FeeInvoiceItem>("/finance/invoices", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function issueFeeInvoice(
  invoiceId: string,
  issueDate?: string | null
): Promise<FeeInvoiceItem> {
  return apiRequest<FeeInvoiceItem>(`/finance/invoices/${invoiceId}/issue`, {
    method: "POST",
    body: { issue_date: issueDate ?? null },
    requireCsrf: true,
  });
}

export async function adjustFeeInvoice(
  invoiceId: string,
  payload: {
    adjustment_type: FeeAdjustmentType;
    amount: string;
    reason: string;
  }
): Promise<FeeInvoiceItem> {
  return apiRequest<FeeInvoiceItem>(`/finance/invoices/${invoiceId}/adjust`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function cancelFeeInvoice(
  invoiceId: string,
  reason: string
): Promise<FeeInvoiceItem> {
  return apiRequest<FeeInvoiceItem>(`/finance/invoices/${invoiceId}/cancel`, {
    method: "POST",
    body: { reason },
    requireCsrf: true,
  });
}

export async function fetchFeePayments(params?: {
  student_id?: string;
  status?: FeePaymentStatus | "";
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeePaymentItem>> {
  return apiRequest<PaginatedResponse<FeePaymentItem>>(
    `/finance/payments${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function recordFeePayment(payload: {
  student_id: string;
  currency?: string | null;
  amount: string;
  payment_date: string;
  payment_method: FeePaymentMethod;
  external_reference?: string | null;
  target_invoice_id?: string | null;
  payer_name?: string | null;
  notes?: string | null;
}): Promise<FeePaymentItem> {
  return apiRequest<FeePaymentItem>("/finance/payments", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function verifyFeePayment(
  paymentId: string,
  payload?: {
    verification_note?: string | null;
    auto_allocate?: boolean;
    allocations?: Array<{ invoice_id: string; amount: string }> | null;
  }
): Promise<FeePaymentItem> {
  return apiRequest<FeePaymentItem>(`/finance/payments/${paymentId}/verify`, {
    method: "POST",
    body: {
      verification_note: payload?.verification_note ?? null,
      auto_allocate: payload?.auto_allocate ?? true,
      allocations: payload?.allocations ?? null,
    },
    requireCsrf: true,
  });
}

export async function rejectFeePayment(
  paymentId: string,
  reason: string
): Promise<FeePaymentItem> {
  return apiRequest<FeePaymentItem>(`/finance/payments/${paymentId}/reject`, {
    method: "POST",
    body: { reason },
    requireCsrf: true,
  });
}

export async function reverseFeePayment(
  paymentId: string,
  reason: string
): Promise<FeePaymentItem> {
  return apiRequest<FeePaymentItem>(`/finance/payments/${paymentId}/reverse`, {
    method: "POST",
    body: { reason },
    requireCsrf: true,
  });
}

export async function refundPaymentOverpayment(
  paymentId: string,
  payload: { amount: string; reason: string }
): Promise<FeePaymentItem> {
  return apiRequest<FeePaymentItem>(`/finance/payments/${paymentId}/refund-overpayment`, {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}

export async function fetchFeeReceipts(params?: {
  student_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FeeReceiptSummary>> {
  return apiRequest<PaginatedResponse<FeeReceiptSummary>>(
    `/finance/receipts${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}

export async function fetchStudentFeeStatement(
  studentId: string
): Promise<StudentFeeStatementResponse> {
  return apiRequest<StudentFeeStatementResponse>(`/finance/students/${studentId}/statement`, {
    method: "GET",
  });
}

export async function fetchMyFeeStatement(): Promise<StudentFeeStatementResponse> {
  return apiRequest<StudentFeeStatementResponse>("/finance/my/statement", {
    method: "GET",
  });
}

export async function fetchFinanceSummaryReport(): Promise<FinanceSummaryReportResponse> {
  return apiRequest<FinanceSummaryReportResponse>("/finance/reports/summary", {
    method: "GET",
  });
}

export async function fetchFinanceAuditEvents(params?: {
  entity_type?: string;
  student_id?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<FinanceAuditEventItem>> {
  return apiRequest<PaginatedResponse<FinanceAuditEventItem>>(
    `/finance/audit-events${buildQuery(params ?? {})}`,
    { method: "GET" }
  );
}
