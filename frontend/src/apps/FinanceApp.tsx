"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BadgeCheck,
  BarChart3,
  BookOpen,
  CreditCard,
  FileText,
  History,
  LayoutGrid,
  Receipt,
  RefreshCw,
  ShieldCheck,
  Users,
  Wallet,
} from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import { fetchAcademicTerms, fetchAcademicYears, fetchPrograms } from "@/lib/academics-client";
import {
  adjustFeeInvoice,
  bulkAssignFees,
  cancelFeeInvoice,
  createFeeAssignment,
  createFeeCategory,
  createFeeInvoice,
  createFeeStructure,
  fetchFeeAssignments,
  fetchFeeCategories,
  fetchFeeInvoices,
  fetchFeePayments,
  fetchFeeReceipts,
  fetchFeeStructures,
  fetchFinanceAuditEvents,
  fetchFinancePolicy,
  fetchFinanceSummaryReport,
  fetchMyFeeStatement,
  fetchStudentFeeStatement,
  formatFinanceApiError,
  issueFeeInvoice,
  recordFeePayment,
  refundPaymentOverpayment,
  rejectFeePayment,
  reverseFeePayment,
  updateFeeCategory,
  updateFeeStructure,
  updateFinancePolicy,
  verifyFeePayment,
} from "@/lib/finance-client";
import { fetchStudents } from "@/lib/sis-client";
import {
  AcademicTermItem,
  AcademicYearItem,
  FeeAdjustmentType,
  FeeAssignmentItem,
  FeeBulkAssignmentResponse,
  FeeCategoryItem,
  FeeInvoiceItem,
  FeePaymentItem,
  FeePaymentMethod,
  FeeReceiptSummary,
  FeeStructureItem,
  FinanceAuditEventItem,
  FinancePolicyItem,
  FinanceSummaryReportResponse,
  ProgramItem,
  StudentFeeStatementResponse,
  StudentSummaryItem,
} from "@/types/api";

type FinanceTabId =
  | "overview"
  | "categories"
  | "structures"
  | "assignments"
  | "invoices"
  | "payments"
  | "receipts"
  | "statements"
  | "reports"
  | "self";

function FinanceBadge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "info" | "success" | "warn" | "danger";
}) {
  const palette: Record<typeof tone, string> = {
    neutral: "border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)]",
    info: "border-sky-700/35 bg-sky-500/15 text-sky-900 dark:text-sky-200",
    success: "border-emerald-700/35 bg-emerald-500/15 text-emerald-900 dark:text-emerald-200",
    warn: "border-amber-700/35 bg-amber-500/15 text-amber-900 dark:text-amber-200",
    danger: "border-rose-700/35 bg-rose-500/15 text-rose-900 dark:text-rose-200",
  };
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border capitalize ${palette[tone]}`}
    >
      {label.replace(/_/g, " ")}
    </span>
  );
}

function statusTone(status: string): "neutral" | "info" | "success" | "warn" | "danger" {
  if (["active", "verified", "paid", "issued", "invoiced"].includes(status)) {
    return "success";
  }
  if (["assigned", "partially_paid"].includes(status)) {
    return "info";
  }
  if (["draft", "pending_verification", "waived"].includes(status)) {
    return "warn";
  }
  if (["rejected", "reversed", "cancelled", "overdue", "inactive", "archived"].includes(status)) {
    return "danger";
  }
  return "neutral";
}

function fmtMoney(currency: string, amount: string): string {
  return `${currency} ${amount}`;
}

export function FinanceApp() {
  const { user, hasPermission } = useAuth();
  const activeTenantId = user?.tenant_id ?? null;
  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const reqSeqRef = useRef(0);

  const canViewCats = hasPermission("finance.category.view");
  const canManageCats = hasPermission("finance.category.manage");
  const canViewStructs = hasPermission("finance.structure.view");
  const canManageStructs = hasPermission("finance.structure.manage");
  const canViewAssigns = hasPermission("finance.assignment.view");
  const canManageAssigns = hasPermission("finance.assignment.manage");
  const canViewInvoices = hasPermission("finance.invoice.view");
  const canManageInvoices = hasPermission("finance.invoice.manage");
  const canIssueInvoices = hasPermission("finance.invoice.issue");
  const canAdjustInvoices = hasPermission("finance.invoice.adjust");
  const canViewPayments = hasPermission("finance.payment.view");
  const canRecordPayments = hasPermission("finance.payment.record");
  const canVerifyPayments = hasPermission("finance.payment.verify");
  const canReversePayments = hasPermission("finance.payment.reverse");
  const canViewReceipts = hasPermission("finance.receipt.view");
  const canViewReports = hasPermission("finance.report.view");
  const canManagePolicy = hasPermission("finance.policy.manage");
  const canViewSelf = hasPermission("finance.self.view");

  const hasStaffAccess =
    canViewCats ||
    canViewStructs ||
    canViewAssigns ||
    canViewInvoices ||
    canViewPayments ||
    canViewReceipts ||
    canViewReports;
  const hasAnyAccess = hasStaffAccess || canViewSelf;

  const tabs = useMemo(
    () =>
      [
        { id: "overview" as const, label: "Overview", icon: LayoutGrid, allowed: hasStaffAccess },
        { id: "categories" as const, label: "Categories", icon: BookOpen, allowed: canViewCats },
        {
          id: "structures" as const,
          label: "Fee Structures",
          icon: Wallet,
          allowed: canViewStructs,
        },
        { id: "assignments" as const, label: "Assignments", icon: Users, allowed: canViewAssigns },
        { id: "invoices" as const, label: "Invoices", icon: FileText, allowed: canViewInvoices },
        { id: "payments" as const, label: "Payments", icon: CreditCard, allowed: canViewPayments },
        { id: "receipts" as const, label: "Receipts", icon: Receipt, allowed: canViewReceipts },
        {
          id: "statements" as const,
          label: "Student Statements",
          icon: Users,
          allowed: canViewReports,
        },
        { id: "reports" as const, label: "Reports & Policy", icon: BarChart3, allowed: canViewReports },
        { id: "self" as const, label: "My Fee Statement", icon: ShieldCheck, allowed: canViewSelf },
      ].filter((t) => t.allowed),
    [
      hasStaffAccess,
      canViewCats,
      canViewStructs,
      canViewAssigns,
      canViewInvoices,
      canViewPayments,
      canViewReceipts,
      canViewReports,
      canViewSelf,
    ]
  );

  const [activeTab, setActiveTab] = useState<FinanceTabId>(tabs[0]?.id ?? "self");
  const resolvedTab: FinanceTabId = tabs.some((t) => t.id === activeTab)
    ? activeTab
    : (tabs[0]?.id ?? "self");

  const [loading, setLoading] = useState<boolean>(true);
  const [busyMsg, setBusyMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  // Institutional & academic reference lists
  const [years, setYears] = useState<AcademicYearItem[]>([]);
  const [terms, setTerms] = useState<AcademicTermItem[]>([]);
  const [programs, setPrograms] = useState<ProgramItem[]>([]);
  const [students, setStudents] = useState<StudentSummaryItem[]>([]);

  // Core finance data
  const [policy, setPolicy] = useState<FinancePolicyItem | null>(null);
  const [categories, setCategories] = useState<FeeCategoryItem[]>([]);
  const [structures, setStructures] = useState<FeeStructureItem[]>([]);
  const [assignments, setAssignments] = useState<FeeAssignmentItem[]>([]);
  const [invoices, setInvoices] = useState<FeeInvoiceItem[]>([]);
  const [payments, setPayments] = useState<FeePaymentItem[]>([]);
  const [receipts, setReceipts] = useState<FeeReceiptSummary[]>([]);
  const [summaryReport, setSummaryReport] = useState<FinanceSummaryReportResponse | null>(null);
  const [auditEvents, setAuditEvents] = useState<FinanceAuditEventItem[]>([]);
  const [selectedStatement, setSelectedStatement] = useState<StudentFeeStatementResponse | null>(
    null
  );
  const [myStatement, setMyStatement] = useState<StudentFeeStatementResponse | null>(null);

  // Form states — Policy
  const [policyCurrency, setPolicyCurrency] = useState<string>("INR");
  const [policyAllowSelfVerify, setPolicyAllowSelfVerify] = useState<boolean>(false);

  // Form states — Category
  const [catCode, setCatCode] = useState<string>("");
  const [catName, setCatName] = useState<string>("");
  const [catDesc, setCatDesc] = useState<string>("");
  const [catMandatory, setCatMandatory] = useState<boolean>(true);

  // Form states — Fee Structure
  const [fsCategoryId, setFsCategoryId] = useState<string>("");
  const [fsYearId, setFsYearId] = useState<string>("");
  const [fsTermId, setFsTermId] = useState<string>("");
  const [fsProgramId, setFsProgramId] = useState<string>("");
  const [fsName, setFsName] = useState<string>("");
  const [fsAmount, setFsAmount] = useState<string>("");
  const [fsCurrency, setFsCurrency] = useState<string>("INR");
  const [fsEffFrom, setFsEffFrom] = useState<string>("2026-08-01");
  const [fsEffTo, setFsEffTo] = useState<string>("2027-07-31");
  const [fsMandatory, setFsMandatory] = useState<boolean>(true);
  const [fsActivate, setFsActivate] = useState<boolean>(true);

  // Form states — Assignments
  const [assignStudentId, setAssignStudentId] = useState<string>("");
  const [assignStructId, setAssignStructId] = useState<string>("");
  const [assignDueDate, setAssignDueDate] = useState<string>("2026-09-15");
  const [bulkStructId, setBulkStructId] = useState<string>("");
  const [bulkProgramId, setBulkProgramId] = useState<string>("");
  const [bulkDueDate, setBulkDueDate] = useState<string>("2026-09-15");
  const [bulkPreview, setBulkPreview] = useState<FeeBulkAssignmentResponse | null>(null);

  // Form states — Invoices
  const [invStudentId, setInvStudentId] = useState<string>("");
  const [invDueDate, setInvDueDate] = useState<string>("2026-09-30");
  const [invSelectedAssignIds, setInvSelectedAssignIds] = useState<string[]>([]);
  const [invManualCatId, setInvManualCatId] = useState<string>("");
  const [invManualDesc, setInvManualDesc] = useState<string>("");
  const [invManualAmt, setInvManualAmt] = useState<string>("");
  const [invIssueNow, setInvIssueNow] = useState<boolean>(true);

  // Invoice adjust / cancel modal-free inline drawers
  const [activeActionInvoiceId, setActiveActionInvoiceId] = useState<string>("");
  const [adjType, setAdjType] = useState<FeeAdjustmentType>("waiver");
  const [adjAmount, setAdjAmount] = useState<string>("");
  const [adjReason, setAdjReason] = useState<string>("");
  const [cancelReason, setCancelReason] = useState<string>("");

  // Form states — Payments
  const [payStudentId, setPayStudentId] = useState<string>("");
  const [payTargetInvId, setPayTargetInvId] = useState<string>("");
  const [payAmount, setPayAmount] = useState<string>("");
  const [payCurrency, setPayCurrency] = useState<string>("INR");
  const [payDate, setPayDate] = useState<string>(new Date().toISOString().slice(0, 10));
  const [payMethod, setPayMethod] = useState<FeePaymentMethod>("bank_transfer");
  const [payRef, setPayRef] = useState<string>("");
  const [payPayer, setPayPayer] = useState<string>("");

  // Payment review / reversal inline drawer
  const [activeActionPaymentId, setActiveActionPaymentId] = useState<string>("");
  const [verifyNote, setVerifyNote] = useState<string>("");
  const [rejectReason, setRejectReason] = useState<string>("");
  const [reverseReason, setReverseReason] = useState<string>("");
  const [refundAmount, setRefundAmount] = useState<string>("");
  const [refundReason, setRefundReason] = useState<string>("");

  // Statement lookup
  const [statementStudentId, setStatementStudentId] = useState<string>("");

  // Confirmation prompt state
  const [confirmAction, setConfirmAction] = useState<{
    label: string;
    detail: string;
    run: () => Promise<void>;
  } | null>(null);

  const loadWorkspaceData = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    const expectedScope = contextKey;
    if (!activeTenantId || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const tasks: Promise<unknown>[] = [];
      if (canViewCats) {
        tasks.push(
          fetchFeeCategories({ limit: 100 }).then((r) => {
            if (seq !== reqSeqRef.current || scopeKeyRef.current !== expectedScope) return;
            setCategories(r.items);
            if (!fsCategoryId && r.items[0]) setFsCategoryId(r.items[0].id);
            if (!invManualCatId && r.items[0]) setInvManualCatId(r.items[0].id);
          })
        );
      }
      if (canViewStructs) {
        tasks.push(
          fetchFeeStructures({ limit: 100 }).then((r) => {
            if (seq !== reqSeqRef.current) return;
            setStructures(r.items);
            const firstActive = r.items.find((x) => x.status === "active");
            if (!assignStructId && firstActive) setAssignStructId(firstActive.id);
            if (!bulkStructId && firstActive) setBulkStructId(firstActive.id);
          })
        );
      }
      if (canViewAssigns) {
        tasks.push(
          fetchFeeAssignments({ limit: 150 }).then((r) => {
            if (seq === reqSeqRef.current) setAssignments(r.items);
          })
        );
      }
      if (canViewInvoices) {
        tasks.push(
          fetchFeeInvoices({ limit: 150 }).then((r) => {
            if (seq === reqSeqRef.current) setInvoices(r.items);
          })
        );
      }
      if (canViewPayments) {
        tasks.push(
          fetchFeePayments({ limit: 150 }).then((r) => {
            if (seq === reqSeqRef.current) setPayments(r.items);
          })
        );
      }
      if (canViewReceipts) {
        tasks.push(
          fetchFeeReceipts({ limit: 150 }).then((r) => {
            if (seq === reqSeqRef.current) setReceipts(r.items);
          })
        );
      }
      if (canViewReports) {
        tasks.push(
          fetchFinancePolicy().then((p) => {
            if (seq !== reqSeqRef.current) return;
            setPolicy(p);
            setPolicyCurrency(p.default_currency);
            setPolicyAllowSelfVerify(p.allow_self_payment_verification);
            setFsCurrency(p.default_currency);
            setPayCurrency(p.default_currency);
          }),
          fetchFinanceSummaryReport().then((report) => {
            if (seq === reqSeqRef.current) setSummaryReport(report);
          }),
          fetchFinanceAuditEvents({ limit: 80 }).then((r) => {
            if (seq === reqSeqRef.current) setAuditEvents(r.items);
          })
        );
      }
      if (hasPermission("academic.structure.view")) {
        tasks.push(
          fetchAcademicYears({ limit: 50 }).then((r) => {
            if (seq !== reqSeqRef.current) return;
            setYears(r.items);
            const activeYr = r.items.find((y) => y.status === "active") ?? r.items[0];
            if (!fsYearId && activeYr) setFsYearId(activeYr.id);
          }),
          fetchAcademicTerms({ limit: 50 }).then((r) => {
            if (seq === reqSeqRef.current) setTerms(r.items);
          })
        );
      }
      if (hasPermission("academic.program.view")) {
        tasks.push(
          fetchPrograms({ limit: 100 }).then((r) => {
            if (seq === reqSeqRef.current) setPrograms(r.items);
          })
        );
      }
      if (hasPermission("sis.student.view")) {
        tasks.push(
          fetchStudents({ limit: 100 }).then((r) => {
            if (seq !== reqSeqRef.current) return;
            setStudents(r.items);
            if (!assignStudentId && r.items[0]) setAssignStudentId(r.items[0].id);
            if (!invStudentId && r.items[0]) setInvStudentId(r.items[0].id);
            if (!payStudentId && r.items[0]) setPayStudentId(r.items[0].id);
            if (!statementStudentId && r.items[0]) setStatementStudentId(r.items[0].id);
          })
        );
      }
      if (canViewSelf) {
        tasks.push(
          fetchMyFeeStatement()
            .then((statement) => {
              if (seq === reqSeqRef.current) setMyStatement(statement);
            })
            .catch(() => {
              if (seq === reqSeqRef.current) setMyStatement(null);
            })
        );
      }
      await Promise.all(tasks);
    } catch (err) {
      if (seq === reqSeqRef.current) {
        setErrorMsg(formatFinanceApiError(err, "Failed to load Finance workspace."));
      }
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    activeTenantId,
    hasAnyAccess,
    canViewCats,
    canViewStructs,
    canViewAssigns,
    canViewInvoices,
    canViewPayments,
    canViewReceipts,
    canViewReports,
    canViewSelf,
    hasPermission,
    fsCategoryId,
    invManualCatId,
    assignStructId,
    bulkStructId,
    fsYearId,
    assignStudentId,
    invStudentId,
    payStudentId,
    statementStudentId,
  ]);

  // Reset stale institution state on tenant/membership context switch
  useEffect(() => {
    reqSeqRef.current += 1;
    setYears([]);
    setTerms([]);
    setPrograms([]);
    setStudents([]);
    setPolicy(null);
    setCategories([]);
    setStructures([]);
    setAssignments([]);
    setInvoices([]);
    setPayments([]);
    setReceipts([]);
    setSummaryReport(null);
    setAuditEvents([]);
    setSelectedStatement(null);
    setMyStatement(null);
    setBulkPreview(null);
    setFsCategoryId("");
    setFsYearId("");
    setFsTermId("");
    setFsProgramId("");
    setAssignStudentId("");
    setAssignStructId("");
    setBulkStructId("");
    setBulkProgramId("");
    setInvStudentId("");
    setInvSelectedAssignIds([]);
    setInvManualCatId("");
    setActiveActionInvoiceId("");
    setPayStudentId("");
    setPayTargetInvId("");
    setActiveActionPaymentId("");
    setStatementStudentId("");
    setErrorMsg(null);
    setFeedbackMsg(null);
    setConfirmAction(null);
    loadWorkspaceData().catch(() => {});
  }, [contextKey]); // eslint-disable-line react-hooks/exhaustive-deps

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusyMsg(label);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await fn();
      await loadWorkspaceData();
    } catch (err) {
      setErrorMsg(formatFinanceApiError(err, `${label} failed.`));
    } finally {
      setBusyMsg(null);
    }
  };

  if (!user) {
    return (
      <AccessDeniedState
        title="Sign in required"
        detail="Sign in to access CampusOS Finance & Fees Management."
      />
    );
  }

  if (!activeTenantId) {
    return (
      <EmptyState
        title="No Active Institution Selected"
        description="Select an active university in the System Bar to access Finance & Fees."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Finance & Fees Access Required"
        detail="Your active institutional role does not hold Finance officer permissions or Student self-service fee permissions."
      />
    );
  }

  if (loading && categories.length === 0 && !myStatement && !summaryReport) {
    return <LoadingState label="Loading CampusOS Finance & Fees workspace..." />;
  }

  const unassignedForInvStudent = assignments.filter(
    (a) => a.student_id === invStudentId && a.status === "assigned"
  );
  const payableInvoicesForPayStudent = invoices.filter(
    (i) =>
      i.student_id === payStudentId &&
      ["issued", "partially_paid", "overdue"].includes(i.status)
  );

  return (
    <div className="space-y-4">
      {/* Header & Refresh */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--campus-border)]">
        <div>
          <h2 className="text-base font-bold text-[var(--campus-text)]">
            Finance &amp; Fees Management
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Structured fee schedules, student billing, maker-checker offline payment verification,
            receipts, and student statements. Payments are staff-recorded and not verified by an
            external bank gateway.
          </p>
        </div>
        <button
          type="button"
          onClick={() => loadWorkspaceData().catch(() => {})}
          disabled={Boolean(busyMsg)}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold hover:bg-[var(--campus-canvas)] cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${busyMsg ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Navigation Tabs */}
      <nav aria-label="Finance module sections" className="flex flex-wrap gap-1.5">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const selected = resolvedTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setActiveTab(tab.id);
                setErrorMsg(null);
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition cursor-pointer ${
                selected
                  ? "bg-[#2864E8] text-white border-[#2864E8]"
                  : "bg-[var(--campus-surface)] text-[var(--campus-text)] border-[var(--campus-border)] hover:bg-[var(--campus-canvas)]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              {tab.label}
            </button>
          );
        })}
      </nav>

      {/* Banners */}
      {busyMsg && <LoadingState label={busyMsg} />}
      {errorMsg && <ErrorState detail={errorMsg} />}
      {feedbackMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-700/35 bg-emerald-500/15 text-emerald-950 dark:text-emerald-100 text-xs font-medium flex items-center gap-2"
        >
          <BadgeCheck className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{feedbackMsg}</span>
        </div>
      )}

      {/* Confirmation Drawer */}
      {confirmAction && (
        <div
          role="alertdialog"
          aria-labelledby="finance-confirm-title"
          className="p-4 rounded-xl border-2 border-amber-600/50 bg-amber-500/10 space-y-2"
        >
          <div className="flex items-center gap-2 text-xs font-bold text-amber-950 dark:text-amber-100" id="finance-confirm-title">
            <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>Confirm Financial Action: {confirmAction.label}</span>
          </div>
          <p className="text-xs text-[var(--campus-text)]">{confirmAction.detail}</p>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={async () => {
                const action = confirmAction;
                setConfirmAction(null);
                await action.run();
              }}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
            >
              Confirm Action
            </button>
            <button
              type="button"
              onClick={() => setConfirmAction(null)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* TAB 1: Overview */}
      {resolvedTab === "overview" && (
        <div className="space-y-4">
          {!summaryReport || summaryReport.currency_summaries.length === 0 ? (
            <EmptyState
              title="No Financial Activity Yet"
              description="Create fee categories, activate fee structures, assign fees to enrolled students, issue invoices, and record payments."
            />
          ) : (
            <div className="space-y-3">
              {summaryReport.currency_summaries.map((cs) => (
                <div key={cs.currency} className="space-y-2">
                  <div className="text-xs font-bold text-[var(--campus-text)]">
                    Currency Summary · {cs.currency}
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                    {[
                      { label: "Total Invoiced", val: fmtMoney(cs.currency, cs.total_invoiced) },
                      { label: "Verified Payments", val: fmtMoney(cs.currency, cs.verified_paid) },
                      {
                        label: "Outstanding Balance",
                        val: fmtMoney(cs.currency, cs.outstanding_balance),
                      },
                      {
                        label: "Pending Verification",
                        val: fmtMoney(cs.currency, cs.pending_verification_amount),
                      },
                      {
                        label: "Unallocated Credit",
                        val: fmtMoney(cs.currency, cs.unallocated_credit),
                      },
                      { label: "Refunded", val: fmtMoney(cs.currency, cs.refunded_amount) },
                    ].map((card) => (
                      <div
                        key={card.label}
                        className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                      >
                        <div className="text-[11px] font-semibold text-[var(--campus-muted)]">
                          {card.label}
                        </div>
                        <div className="text-sm font-bold mt-1 text-[var(--campus-text)]">
                          {card.val}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}

          <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3 space-y-2">
            <div className="text-xs font-bold">Recent Finance Audit Activity</div>
            {auditEvents.length === 0 ? (
              <p className="text-xs text-[var(--campus-muted)]">No audit events recorded yet.</p>
            ) : (
              <div className="space-y-1.5 max-h-64 overflow-auto">
                {auditEvents.slice(0, 12).map((ev) => (
                  <div
                    key={ev.id}
                    className="flex flex-wrap items-center justify-between gap-2 text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none"
                  >
                    <div className="flex items-center gap-2">
                      <FinanceBadge label={ev.entity_type} tone="info" />
                      <span className="font-semibold">{ev.action.replace(/_/g, " ")}</span>
                      {ev.reason && (
                        <span className="text-[var(--campus-muted)]">— {ev.reason}</span>
                      )}
                    </div>
                    <span className="text-[11px] text-[var(--campus-muted)]">
                      {new Date(ev.created_at).toLocaleString()}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: Fee Categories */}
      {resolvedTab === "categories" && (
        <div className="space-y-4">
          {canManageCats && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Creating fee category...", async () => {
                  await createFeeCategory({
                    code: catCode,
                    name: catName,
                    description: catDesc || null,
                    is_mandatory_default: catMandatory,
                  });
                  setCatCode("");
                  setCatName("");
                  setCatDesc("");
                  setFeedbackMsg("Fee category created.");
                }).catch(() => {});
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="text-xs font-bold">New Fee Category</div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                <div>
                  <label htmlFor="fin-cat-code" className="block text-[11px] font-semibold mb-1">
                    Category Code
                  </label>
                  <input
                    id="fin-cat-code"
                    required
                    value={catCode}
                    onChange={(e) => setCatCode(e.target.value)}
                    placeholder="TUITION"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fin-cat-name" className="block text-[11px] font-semibold mb-1">
                    Category Name
                  </label>
                  <input
                    id="fin-cat-name"
                    required
                    value={catName}
                    onChange={(e) => setCatName(e.target.value)}
                    placeholder="Semester Tuition Fee"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fin-cat-desc" className="block text-[11px] font-semibold mb-1">
                    Description
                  </label>
                  <input
                    id="fin-cat-desc"
                    value={catDesc}
                    onChange={(e) => setCatDesc(e.target.value)}
                    placeholder="Academic program tuition"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div className="flex items-end gap-3">
                  <label className="inline-flex items-center gap-1.5 text-xs font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      checked={catMandatory}
                      onChange={(e) => setCatMandatory(e.target.checked)}
                    />
                    Mandatory default
                  </label>
                  <button
                    type="submit"
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                  >
                    Add Category
                  </button>
                </div>
              </div>
            </form>
          )}

          {categories.length === 0 ? (
            <EmptyState
              title="No Fee Categories"
              description="Define institutional fee categories (Tuition, Lab, Exam, Library, Hostel, etc.)."
            />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th className="p-2.5 font-semibold">Code</th>
                    <th className="p-2.5 font-semibold">Name</th>
                    <th className="p-2.5 font-semibold">Mandatory</th>
                    <th className="p-2.5 font-semibold">Status</th>
                    {canManageCats && <th className="p-2.5 font-semibold">Action</th>}
                  </tr>
                </thead>
                <tbody>
                  {categories.map((c) => (
                    <tr key={c.id} className="border-b border-[var(--campus-border)] last:border-none">
                      <td className="p-2.5 font-mono font-semibold">{c.code}</td>
                      <td className="p-2.5">
                        <div className="font-medium">{c.name}</div>
                        {c.description && (
                          <div className="text-[11px] text-[var(--campus-muted)]">
                            {c.description}
                          </div>
                        )}
                      </td>
                      <td className="p-2.5">{c.is_mandatory_default ? "Mandatory" : "Optional"}</td>
                      <td className="p-2.5">
                        <FinanceBadge label={c.status} tone={statusTone(c.status)} />
                      </td>
                      {canManageCats && (
                        <td className="p-2.5">
                          <button
                            type="button"
                            onClick={() =>
                              runAction("Updating category...", async () => {
                                await updateFeeCategory(c.id, {
                                  status: c.status === "active" ? "inactive" : "active",
                                });
                                setFeedbackMsg(`Updated ${c.code} status.`);
                              }).catch(() => {})
                            }
                            className="px-2.5 py-1 rounded border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:bg-[var(--campus-canvas)]"
                          >
                            {c.status === "active" ? "Deactivate" : "Reactivate"}
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 3: Fee Structures */}
      {resolvedTab === "structures" && (
        <div className="space-y-4">
          {canManageStructs && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Creating fee structure...", async () => {
                  await createFeeStructure({
                    fee_category_id: fsCategoryId,
                    academic_year_id: fsYearId,
                    academic_term_id: fsTermId || null,
                    program_id: fsProgramId || null,
                    name: fsName,
                    currency: fsCurrency,
                    amount: fsAmount,
                    effective_from: fsEffFrom,
                    effective_to: fsEffTo || null,
                    is_mandatory: fsMandatory,
                    activate: fsActivate,
                  });
                  setFsName("");
                  setFsAmount("");
                  setFeedbackMsg("Fee structure created.");
                }).catch(() => {});
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="text-xs font-bold">Configure Fee Structure</div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                <div>
                  <label htmlFor="fs-cat" className="block text-[11px] font-semibold mb-1">
                    Fee Category
                  </label>
                  <select
                    id="fs-cat"
                    required
                    value={fsCategoryId}
                    onChange={(e) => setFsCategoryId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select category...</option>
                    {categories
                      .filter((c) => c.status === "active")
                      .map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.code} — {c.name}
                        </option>
                      ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="fs-year" className="block text-[11px] font-semibold mb-1">
                    Academic Year
                  </label>
                  <select
                    id="fs-year"
                    required
                    value={fsYearId}
                    onChange={(e) => setFsYearId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select year...</option>
                    {years.map((y) => (
                      <option key={y.id} value={y.id}>
                        {y.code} — {y.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="fs-term" className="block text-[11px] font-semibold mb-1">
                    Academic Term (optional)
                  </label>
                  <select
                    id="fs-term"
                    value={fsTermId}
                    onChange={(e) => setFsTermId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All terms in year</option>
                    {terms
                      .filter((t) => !fsYearId || t.academic_year_id === fsYearId)
                      .map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.code} — {t.name}
                        </option>
                      ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="fs-prog" className="block text-[11px] font-semibold mb-1">
                    Program (optional)
                  </label>
                  <select
                    id="fs-prog"
                    value={fsProgramId}
                    onChange={(e) => setFsProgramId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All programs</option>
                    {programs.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.code} — {p.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="fs-name" className="block text-[11px] font-semibold mb-1">
                    Structure Name
                  </label>
                  <input
                    id="fs-name"
                    required
                    value={fsName}
                    onChange={(e) => setFsName(e.target.value)}
                    placeholder="B.Tech CSE Fall 2026 Tuition"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="fs-curr" className="block text-[11px] font-semibold mb-1">
                      Currency
                    </label>
                    <input
                      id="fs-curr"
                      required
                      maxLength={3}
                      value={fsCurrency}
                      onChange={(e) => setFsCurrency(e.target.value.toUpperCase())}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-mono"
                    />
                  </div>
                  <div className="col-span-2">
                    <label htmlFor="fs-amt" className="block text-[11px] font-semibold mb-1">
                      Amount
                    </label>
                    <input
                      id="fs-amt"
                      required
                      type="number"
                      step="0.01"
                      min="0"
                      value={fsAmount}
                      onChange={(e) => setFsAmount(e.target.value)}
                      placeholder="45000.00"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label htmlFor="fs-from" className="block text-[11px] font-semibold mb-1">
                      Effective From
                    </label>
                    <input
                      id="fs-from"
                      type="date"
                      required
                      value={fsEffFrom}
                      onChange={(e) => setFsEffFrom(e.target.value)}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor="fs-to" className="block text-[11px] font-semibold mb-1">
                      Effective To
                    </label>
                    <input
                      id="fs-to"
                      type="date"
                      value={fsEffTo}
                      onChange={(e) => setFsEffTo(e.target.value)}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                </div>
                <div className="flex flex-wrap items-end gap-3">
                  <label className="inline-flex items-center gap-1 text-xs cursor-pointer">
                    <input
                      type="checkbox"
                      checked={fsMandatory}
                      onChange={(e) => setFsMandatory(e.target.checked)}
                    />
                    Mandatory
                  </label>
                  <label className="inline-flex items-center gap-1 text-xs cursor-pointer">
                    <input
                      type="checkbox"
                      checked={fsActivate}
                      onChange={(e) => setFsActivate(e.target.checked)}
                    />
                    Activate now
                  </label>
                  <button
                    type="submit"
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                  >
                    Create Structure
                  </button>
                </div>
              </div>
            </form>
          )}

          {structures.length === 0 ? (
            <EmptyState
              title="No Fee Structures"
              description="Create fee schedules mapped to academic years, optional terms, and programs."
            />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th className="p-2.5 font-semibold">Structure</th>
                    <th className="p-2.5 font-semibold">Scope</th>
                    <th className="p-2.5 font-semibold">Amount</th>
                    <th className="p-2.5 font-semibold">Effective</th>
                    <th className="p-2.5 font-semibold">Status</th>
                    {canManageStructs && <th className="p-2.5 font-semibold">Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {structures.map((fs) => (
                    <tr key={fs.id} className="border-b border-[var(--campus-border)] last:border-none">
                      <td className="p-2.5">
                        <div className="font-semibold">{fs.name}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">
                          {fs.category_code} · {fs.is_mandatory ? "Mandatory" : "Optional"}
                        </div>
                      </td>
                      <td className="p-2.5">
                        {fs.academic_year_code}
                        {fs.academic_term_code ? ` / ${fs.academic_term_code}` : ""} ·{" "}
                        {fs.program_code ?? "All Programs"}
                      </td>
                      <td className="p-2.5 font-semibold">{fmtMoney(fs.currency, fs.amount)}</td>
                      <td className="p-2.5">
                        {fs.effective_from} → {fs.effective_to ?? "Open"}
                      </td>
                      <td className="p-2.5">
                        <FinanceBadge label={fs.status} tone={statusTone(fs.status)} />
                      </td>
                      {canManageStructs && (
                        <td className="p-2.5 flex gap-1.5">
                          {fs.status === "draft" && (
                            <button
                              type="button"
                              onClick={() =>
                                runAction("Activating structure...", async () => {
                                  await updateFeeStructure(fs.id, { status: "active" });
                                  setFeedbackMsg(`Activated ${fs.name}.`);
                                }).catch(() => {})
                              }
                              className="px-2 py-1 rounded bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer"
                            >
                              Activate
                            </button>
                          )}
                          {fs.status !== "archived" && (
                            <button
                              type="button"
                              onClick={() =>
                                runAction("Archiving structure...", async () => {
                                  await updateFeeStructure(fs.id, { status: "archived" });
                                  setFeedbackMsg(`Archived ${fs.name}.`);
                                }).catch(() => {})
                              }
                              className="px-2 py-1 rounded border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                            >
                              Archive
                            </button>
                          )}
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 4: Student Assignments */}
      {resolvedTab === "assignments" && (
        <div className="space-y-4">
          {canManageAssigns && (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  runAction("Assigning fee to student...", async () => {
                    await createFeeAssignment({
                      student_id: assignStudentId,
                      fee_structure_id: assignStructId,
                      due_date: assignDueDate || null,
                    });
                    setFeedbackMsg("Fee assigned to student.");
                  }).catch(() => {});
                }}
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
              >
                <div className="text-xs font-bold">Individual Fee Assignment</div>
                <div className="space-y-2">
                  <div>
                    <label htmlFor="asg-stu" className="block text-[11px] font-semibold mb-1">
                      Student
                    </label>
                    <select
                      id="asg-stu"
                      required
                      value={assignStudentId}
                      onChange={(e) => setAssignStudentId(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select student...</option>
                      {students.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.student_number} — {s.full_name} ({s.program_code ?? "No Prog"})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label htmlFor="asg-fs" className="block text-[11px] font-semibold mb-1">
                      Active Fee Structure
                    </label>
                    <select
                      id="asg-fs"
                      required
                      value={assignStructId}
                      onChange={(e) => setAssignStructId(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select active structure...</option>
                      {structures
                        .filter((fs) => fs.status === "active")
                        .map((fs) => (
                          <option key={fs.id} value={fs.id}>
                            {fs.name} ({fmtMoney(fs.currency, fs.amount)})
                          </option>
                        ))}
                    </select>
                  </div>
                  <div className="flex items-end gap-3">
                    <div className="flex-1">
                      <label htmlFor="asg-due" className="block text-[11px] font-semibold mb-1">
                        Due Date
                      </label>
                      <input
                        id="asg-due"
                        type="date"
                        value={assignDueDate}
                        onChange={(e) => setAssignDueDate(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <button
                      type="submit"
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                    >
                      Assign Fee
                    </button>
                  </div>
                </div>
              </form>

              <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3">
                <div className="text-xs font-bold">Controlled Bulk Fee Assignment</div>
                <div className="space-y-2">
                  <div>
                    <label htmlFor="bulk-fs" className="block text-[11px] font-semibold mb-1">
                      Fee Structure
                    </label>
                    <select
                      id="bulk-fs"
                      value={bulkStructId}
                      onChange={(e) => {
                        setBulkStructId(e.target.value);
                        setBulkPreview(null);
                      }}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select active structure...</option>
                      {structures
                        .filter((fs) => fs.status === "active")
                        .map((fs) => (
                          <option key={fs.id} value={fs.id}>
                            {fs.name} ({fmtMoney(fs.currency, fs.amount)})
                          </option>
                        ))}
                    </select>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <div>
                      <label htmlFor="bulk-prog" className="block text-[11px] font-semibold mb-1">
                        Filter Program (optional)
                      </label>
                      <select
                        id="bulk-prog"
                        value={bulkProgramId}
                        onChange={(e) => {
                          setBulkProgramId(e.target.value);
                          setBulkPreview(null);
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="">Match structure scope</option>
                        {programs.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.code}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="bulk-due" className="block text-[11px] font-semibold mb-1">
                        Due Date
                      </label>
                      <input
                        id="bulk-due"
                        type="date"
                        value={bulkDueDate}
                        onChange={(e) => setBulkDueDate(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={!bulkStructId}
                      onClick={() =>
                        runAction("Previewing bulk assignment eligibility...", async () => {
                          const res = await bulkAssignFees({
                            fee_structure_id: bulkStructId,
                            program_id: bulkProgramId || null,
                            due_date: bulkDueDate || null,
                            dry_run: true,
                          });
                          setBulkPreview(res);
                          setFeedbackMsg(
                            `Dry run: ${res.assigned_count} eligible, ${res.excluded_count} excluded.`
                          );
                        }).catch(() => {})
                      }
                      className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Dry-Run Preview
                    </button>
                    <button
                      type="button"
                      disabled={!bulkStructId}
                      onClick={() =>
                        setConfirmAction({
                          label: "Execute Bulk Fee Assignment",
                          detail:
                            "Eligible students matching the selected structure and academic scope will receive active fee assignments atomically.",
                          run: async () => {
                            await runAction("Running bulk fee assignment...", async () => {
                              const res = await bulkAssignFees({
                                fee_structure_id: bulkStructId,
                                program_id: bulkProgramId || null,
                                due_date: bulkDueDate || null,
                                dry_run: false,
                              });
                              setBulkPreview(res);
                              setFeedbackMsg(
                                `Bulk assignment completed: ${res.assigned_count} assigned, ${res.excluded_count} excluded.`
                              );
                            });
                          },
                        })
                      }
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
                    >
                      Run Bulk Assign
                    </button>
                  </div>
                </div>

                {bulkPreview && (
                  <div className="text-xs border-t border-[var(--campus-border)] pt-2 space-y-1">
                    <div className="font-semibold">
                      {bulkPreview.dry_run ? "Dry-Run Preview:" : "Completed:"}{" "}
                      {bulkPreview.assigned_count} eligible · {bulkPreview.excluded_count} excluded
                    </div>
                    {bulkPreview.excluded.map((ex) => (
                      <div key={ex.student_id} className="text-[11px] text-rose-800 dark:text-rose-200">
                        Excluded {ex.student_number} ({ex.student_name}): {ex.reason}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )}

          {assignments.length === 0 ? (
            <EmptyState
              title="No Student Fee Assignments"
              description="Assign an active fee structure individually or via controlled bulk assignment."
            />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th className="p-2.5 font-semibold">Student</th>
                    <th className="p-2.5 font-semibold">Fee Snapshot</th>
                    <th className="p-2.5 font-semibold">Amount</th>
                    <th className="p-2.5 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {assignments.map((a) => (
                    <tr key={a.id} className="border-b border-[var(--campus-border)] last:border-none">
                      <td className="p-2.5">
                        <div className="font-semibold">{a.student_number}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">
                          {a.student_name}
                        </div>
                      </td>
                      <td className="p-2.5">
                        <div>{a.structure_name_snapshot}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">
                          {a.category_code_snapshot}
                        </div>
                      </td>
                      <td className="p-2.5 font-semibold">
                        {fmtMoney(a.currency, a.amount_snapshot)}
                      </td>
                      <td className="p-2.5">
                        <FinanceBadge label={a.status} tone={statusTone(a.status)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 5: Invoices */}
      {resolvedTab === "invoices" && (
        <div className="space-y-4">
          {canManageInvoices && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Creating fee invoice...", async () => {
                  const manualItems =
                    invManualDesc.trim() && invManualAmt
                      ? [
                          {
                            fee_category_id: invManualCatId,
                            description: invManualDesc.trim(),
                            quantity: 1,
                            unit_amount: invManualAmt,
                          },
                        ]
                      : [];
                  const created = await createFeeInvoice({
                    student_id: invStudentId,
                    due_date: invDueDate,
                    assignment_ids: invSelectedAssignIds,
                    items: manualItems,
                    issue_immediately: invIssueNow,
                  });
                  setInvSelectedAssignIds([]);
                  setInvManualDesc("");
                  setInvManualAmt("");
                  setFeedbackMsg(
                    `Invoice ${created.invoice_number ?? "(Draft)"} ${created.status}.`
                  );
                }).catch(() => {});
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="text-xs font-bold">Generate Student Fee Invoice</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="inv-stu" className="block text-[11px] font-semibold mb-1">
                    Student
                  </label>
                  <select
                    id="inv-stu"
                    required
                    value={invStudentId}
                    onChange={(e) => {
                      setInvStudentId(e.target.value);
                      setInvSelectedAssignIds([]);
                    }}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select student...</option>
                    {students.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.student_number} — {s.full_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="inv-due" className="block text-[11px] font-semibold mb-1">
                    Due Date
                  </label>
                  <input
                    id="inv-due"
                    type="date"
                    required
                    value={invDueDate}
                    onChange={(e) => setInvDueDate(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div className="flex items-end">
                  <label className="inline-flex items-center gap-1.5 text-xs font-medium cursor-pointer">
                    <input
                      type="checkbox"
                      checked={invIssueNow}
                      disabled={!canIssueInvoices}
                      onChange={(e) => setInvIssueNow(e.target.checked)}
                    />
                    Issue immediately (allocate INV number)
                  </label>
                </div>
              </div>

              {unassignedForInvStudent.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[11px] font-semibold">
                    Pending Fee Assignments to Include
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {unassignedForInvStudent.map((a) => {
                      const checked = invSelectedAssignIds.includes(a.id);
                      return (
                        <label
                          key={a.id}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs cursor-pointer"
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={(e) =>
                              setInvSelectedAssignIds((prev) =>
                                e.target.checked ? [...prev, a.id] : prev.filter((x) => x !== a.id)
                              )
                            }
                          />
                          <span>
                            {a.structure_name_snapshot} ({fmtMoney(a.currency, a.amount_snapshot)})
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 pt-1 border-t border-[var(--campus-border)]">
                <div>
                  <label htmlFor="inv-man-cat" className="block text-[11px] font-semibold mb-1">
                    Manual Charge Category (optional)
                  </label>
                  <select
                    id="inv-man-cat"
                    value={invManualCatId}
                    onChange={(e) => setInvManualCatId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    {categories.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.code} — {c.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="sm:col-span-2">
                  <label htmlFor="inv-man-desc" className="block text-[11px] font-semibold mb-1">
                    Manual Line Description (optional)
                  </label>
                  <input
                    id="inv-man-desc"
                    value={invManualDesc}
                    onChange={(e) => setInvManualDesc(e.target.value)}
                    placeholder="Additional lab deposit"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div className="flex items-end gap-2">
                  <div className="flex-1">
                    <label htmlFor="inv-man-amt" className="block text-[11px] font-semibold mb-1">
                      Unit Amount
                    </label>
                    <input
                      id="inv-man-amt"
                      type="number"
                      step="0.01"
                      min="0"
                      value={invManualAmt}
                      onChange={(e) => setInvManualAmt(e.target.value)}
                      placeholder="500.00"
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <button
                    type="submit"
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                  >
                    Create Invoice
                  </button>
                </div>
              </div>
            </form>
          )}

          {invoices.length === 0 ? (
            <EmptyState
              title="No Invoices Generated"
              description="Generate a student invoice from fee assignments or manual charge lines."
            />
          ) : (
            <div className="space-y-2.5">
              {invoices.map((inv) => (
                <div
                  key={inv.id}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono font-bold">
                        {inv.invoice_number ?? "DRAFT (Unissued)"}
                      </span>
                      <span className="font-semibold">
                        {inv.student_number} — {inv.student_name}
                      </span>
                      <FinanceBadge label={inv.status} tone={statusTone(inv.status)} />
                      {inv.is_overdue && <FinanceBadge label="overdue" tone="danger" />}
                    </div>
                    <div className="text-xs font-bold">
                      Total: {fmtMoney(inv.currency, inv.total_amount)} · Paid:{" "}
                      {fmtMoney(inv.currency, inv.paid_amount)} · Outstanding:{" "}
                      {fmtMoney(inv.currency, inv.outstanding_amount)}
                    </div>
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    Due: {inv.due_date}
                    {inv.issue_date ? ` · Issued: ${inv.issue_date}` : ""} · Items:{" "}
                    {inv.items
                      .map((it) => `${it.description_snapshot} (${fmtMoney(it.currency, it.line_total)})`)
                      .join(", ")}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {inv.status === "draft" && canIssueInvoices && (
                      <button
                        type="button"
                        onClick={() =>
                          setConfirmAction({
                            label: "Issue Student Invoice",
                            detail: `Issuing locks line items permanently and assigns an institutional invoice number (${fmtMoney(inv.currency, inv.total_amount)}).`,
                            run: async () =>
                              runAction("Issuing invoice...", async () => {
                                const res = await issueFeeInvoice(inv.id);
                                setFeedbackMsg(`Issued invoice ${res.invoice_number}.`);
                              }),
                          })
                        }
                        className="px-2.5 py-1 rounded bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer"
                      >
                        Issue Invoice
                      </button>
                    )}
                    {["issued", "partially_paid", "overdue"].includes(inv.status) &&
                      canAdjustInvoices && (
                        <button
                          type="button"
                          onClick={() =>
                            setActiveActionInvoiceId(
                              activeActionInvoiceId === inv.id ? "" : inv.id
                            )
                          }
                          className="px-2.5 py-1 rounded border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                        >
                          Adjust / Cancel
                        </button>
                      )}
                  </div>
                  {activeActionInvoiceId === inv.id && canAdjustInvoices && (
                    <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                      <div className="space-y-2">
                        <div className="font-bold">Apply Reasoned Adjustment</div>
                        <div className="grid grid-cols-2 gap-2">
                          <select
                            aria-label="Adjustment Type"
                            value={adjType}
                            onChange={(e) => setAdjType(e.target.value as FeeAdjustmentType)}
                            className="px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                          >
                            <option value="waiver">Waiver (-)</option>
                            <option value="discount">Discount (-)</option>
                            <option value="late_fee">Late Fee (+)</option>
                            <option value="correction">Correction (+/-)</option>
                          </select>
                          <input
                            aria-label="Adjustment Amount"
                            type="number"
                            step="0.01"
                            value={adjAmount}
                            onChange={(e) => setAdjAmount(e.target.value)}
                            placeholder="-500.00"
                            className="px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                          />
                        </div>
                        <input
                          aria-label="Adjustment Reason"
                          value={adjReason}
                          onChange={(e) => setAdjReason(e.target.value)}
                          placeholder="Reason for adjustment (min 5 chars)"
                          className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            runAction("Applying adjustment...", async () => {
                              await adjustFeeInvoice(inv.id, {
                                adjustment_type: adjType,
                                amount: adjAmount,
                                reason: adjReason,
                              });
                              setActiveActionInvoiceId("");
                              setAdjAmount("");
                              setAdjReason("");
                              setFeedbackMsg("Audited adjustment applied.");
                            }).catch(() => {})
                          }
                          className="px-2.5 py-1 rounded bg-[#2864E8] text-white font-semibold cursor-pointer"
                        >
                          Apply Adjustment
                        </button>
                      </div>
                      <div className="space-y-2">
                        <div className="font-bold">Cancel Invoice</div>
                        <input
                          aria-label="Cancellation Reason"
                          value={cancelReason}
                          onChange={(e) => setCancelReason(e.target.value)}
                          placeholder="Cancellation reason (min 5 chars)"
                          className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setConfirmAction({
                              label: `Cancel Invoice ${inv.invoice_number ?? ""}`,
                              detail:
                                "Cancelled invoices retain full financial history and are blocked if active verified payments remain allocated.",
                              run: async () =>
                                runAction("Cancelling invoice...", async () => {
                                  await cancelFeeInvoice(inv.id, cancelReason);
                                  setActiveActionInvoiceId("");
                                  setCancelReason("");
                                  setFeedbackMsg("Invoice cancelled.");
                                }),
                            })
                          }
                          className="px-2.5 py-1 rounded bg-rose-700 text-white font-semibold cursor-pointer"
                        >
                          Cancel Invoice
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 6: Payments & Verification */}
      {resolvedTab === "payments" && (
        <div className="space-y-4">
          {canRecordPayments && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Recording payment...", async () => {
                  const rec = await recordFeePayment({
                    student_id: payStudentId,
                    target_invoice_id: payTargetInvId || null,
                    currency: payCurrency,
                    amount: payAmount,
                    payment_date: payDate,
                    payment_method: payMethod,
                    external_reference: payRef || null,
                    payer_name: payPayer || null,
                  });
                  setPayAmount("");
                  setPayRef("");
                  setFeedbackMsg(
                    `Recorded payment ${fmtMoney(rec.currency, rec.amount)} (Pending Verification — awaiting checker approval).`
                  );
                }).catch(() => {});
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-bold">Record Offline / Manual Student Payment</span>
                <span className="text-[11px] text-amber-900 dark:text-amber-200 font-medium">
                  Recorded payments start as Pending Verification and do not reduce invoice
                  balances until verified by an authorized checker.
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
                <div>
                  <label htmlFor="pay-stu" className="block text-[11px] font-semibold mb-1">
                    Student
                  </label>
                  <select
                    id="pay-stu"
                    required
                    value={payStudentId}
                    onChange={(e) => {
                      setPayStudentId(e.target.value);
                      setPayTargetInvId("");
                    }}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select student...</option>
                    {students.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.student_number} — {s.full_name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="pay-inv" className="block text-[11px] font-semibold mb-1">
                    Target Invoice (optional)
                  </label>
                  <select
                    id="pay-inv"
                    value={payTargetInvId}
                    onChange={(e) => setPayTargetInvId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Auto-allocate oldest due</option>
                    {payableInvoicesForPayStudent.map((inv) => (
                      <option key={inv.id} value={inv.id}>
                        {inv.invoice_number} (Due {fmtMoney(inv.currency, inv.outstanding_amount)})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="pay-curr" className="block text-[11px] font-semibold mb-1">
                      Curr
                    </label>
                    <input
                      id="pay-curr"
                      required
                      maxLength={3}
                      value={payCurrency}
                      onChange={(e) => setPayCurrency(e.target.value.toUpperCase())}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-mono"
                    />
                  </div>
                  <div className="col-span-2">
                    <label htmlFor="pay-amt" className="block text-[11px] font-semibold mb-1">
                      Payment Amount
                    </label>
                    <input
                      id="pay-amt"
                      required
                      type="number"
                      step="0.01"
                      min="0.01"
                      value={payAmount}
                      onChange={(e) => setPayAmount(e.target.value)}
                      placeholder="15000.00"
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="pay-date" className="block text-[11px] font-semibold mb-1">
                    Payment Date
                  </label>
                  <input
                    id="pay-date"
                    type="date"
                    required
                    value={payDate}
                    onChange={(e) => setPayDate(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="pay-method" className="block text-[11px] font-semibold mb-1">
                    Payment Method
                  </label>
                  <select
                    id="pay-method"
                    value={payMethod}
                    onChange={(e) => setPayMethod(e.target.value as FeePaymentMethod)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="bank_transfer">Bank Transfer (Manual)</option>
                    <option value="upi_external">UPI (Recorded Externally)</option>
                    <option value="card_external">Card (Recorded Externally)</option>
                    <option value="cheque">Cheque</option>
                    <option value="cash">Cash</option>
                    <option value="other_manual">Other Manual</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="pay-ref" className="block text-[11px] font-semibold mb-1">
                    External Reference
                  </label>
                  <input
                    id="pay-ref"
                    required={["bank_transfer", "card_external", "upi_external", "cheque"].includes(
                      payMethod
                    )}
                    value={payRef}
                    onChange={(e) => setPayRef(e.target.value)}
                    placeholder="UTR / Cheque / Ref #"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="pay-payer" className="block text-[11px] font-semibold mb-1">
                    Payer Name (optional)
                  </label>
                  <input
                    id="pay-payer"
                    value={payPayer}
                    onChange={(e) => setPayPayer(e.target.value)}
                    placeholder="Guardian / Student"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div className="flex items-end">
                  <button
                    type="submit"
                    className="w-full px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                  >
                    Record Payment
                  </button>
                </div>
              </div>
            </form>
          )}

          {payments.length === 0 ? (
            <EmptyState
              title="No Recorded Payments"
              description="Recorded offline payments will appear here for maker-checker verification and receipt issuance."
            />
          ) : (
            <div className="space-y-2.5">
              {payments.map((p) => {
                const isSelfRecorder =
                  Boolean(user?.id) &&
                  user?.id === p.recorded_by_user_id &&
                  !(policy?.allow_self_payment_verification ?? false);

                return (
                  <div
                    key={p.id}
                    className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <span className="font-semibold">
                          {p.student_number} — {p.student_name}
                        </span>
                        <FinanceBadge label={p.status} tone={statusTone(p.status)} />
                        <span className="text-[11px] text-[var(--campus-muted)] capitalize">
                          {p.payment_method.replace(/_/g, " ")}
                          {p.external_reference ? ` · Ref: ${p.external_reference}` : ""}
                        </span>
                      </div>
                      <div className="text-xs font-bold">
                        Received: {fmtMoney(p.currency, p.amount)} · Allocated:{" "}
                        {fmtMoney(p.currency, p.allocated_amount)} · Unallocated:{" "}
                        {fmtMoney(p.currency, p.unallocated_amount)}
                        {Number(p.refunded_amount) > 0
                          ? ` · Refunded: ${fmtMoney(p.currency, p.refunded_amount)}`
                          : ""}
                      </div>
                    </div>
                    <div className="text-[11px] text-[var(--campus-muted)]">
                      Payment Date: {p.payment_date}
                      {p.receipt ? ` · Receipt: ${p.receipt.receipt_number} (${p.receipt.status})` : ""}
                      {p.reversal_reason ? ` · Reversal Reason: ${p.reversal_reason}` : ""}
                      {p.rejection_reason ? ` · Rejection Reason: ${p.rejection_reason}` : ""}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {p.status === "pending_verification" && canVerifyPayments && (
                        <>
                          <button
                            type="button"
                            disabled={isSelfRecorder}
                            title={
                              isSelfRecorder
                                ? "Maker-checker separation prevents verifying a payment you recorded."
                                : "Verify and allocate payment"
                            }
                            onClick={() =>
                              setConfirmAction({
                                label: `Verify Payment (${fmtMoney(p.currency, p.amount)})`,
                                detail:
                                  "Verifying allocates funds to eligible issued invoice balance(s) and issues an immutable institutional receipt.",
                                run: async () =>
                                  runAction("Verifying payment...", async () => {
                                    const res = await verifyFeePayment(p.id, {
                                      verification_note: verifyNote || null,
                                      auto_allocate: true,
                                    });
                                    setVerifyNote("");
                                    setFeedbackMsg(
                                      `Payment verified. Receipt ${res.receipt?.receipt_number ?? ""} issued.`
                                    );
                                  }),
                              })
                            }
                            className="px-2.5 py-1 rounded bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed"
                          >
                            Verify &amp; Issue Receipt
                          </button>
                          <button
                            type="button"
                            disabled={isSelfRecorder}
                            onClick={() =>
                              setActiveActionPaymentId(
                                activeActionPaymentId === p.id ? "" : p.id
                              )
                            }
                            className="px-2.5 py-1 rounded border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer disabled:opacity-45"
                          >
                            Reject
                          </button>
                          {isSelfRecorder && (
                            <span className="text-[11px] text-amber-900 dark:text-amber-200 font-medium">
                              Self-verification disabled: another authorized checker must verify.
                            </span>
                          )}
                        </>
                      )}

                      {p.status === "verified" && canReversePayments && (
                        <button
                          type="button"
                          onClick={() =>
                            setActiveActionPaymentId(activeActionPaymentId === p.id ? "" : p.id)
                          }
                          className="px-2.5 py-1 rounded border border-rose-700/40 text-rose-900 dark:text-rose-200 text-[11px] font-semibold cursor-pointer"
                        >
                          Reverse / Refund Overpayment
                        </button>
                      )}
                    </div>

                    {activeActionPaymentId === p.id && p.status === "pending_verification" && (
                      <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center gap-2 text-xs">
                        <input
                          aria-label="Rejection Reason"
                          value={rejectReason}
                          onChange={(e) => setRejectReason(e.target.value)}
                          placeholder="Rejection reason (min 5 chars)"
                          className="flex-1 min-w-48 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            runAction("Rejecting payment...", async () => {
                              await rejectFeePayment(p.id, rejectReason);
                              setActiveActionPaymentId("");
                              setRejectReason("");
                              setFeedbackMsg("Payment rejected.");
                            }).catch(() => {})
                          }
                          className="px-2.5 py-1 rounded bg-rose-700 text-white font-semibold cursor-pointer"
                        >
                          Confirm Reject
                        </button>
                      </div>
                    )}

                    {activeActionPaymentId === p.id && p.status === "verified" && (
                      <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                        <div className="space-y-1.5">
                          <div className="font-bold">Reverse Verified Payment</div>
                          <input
                            aria-label="Reversal Reason"
                            value={reverseReason}
                            onChange={(e) => setReverseReason(e.target.value)}
                            placeholder="Reversal reason (min 5 chars)"
                            className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                          />
                          <button
                            type="button"
                            onClick={() =>
                              setConfirmAction({
                                label: "Reverse Verified Payment",
                                detail:
                                  "Reversing restores the invoice's outstanding balance and marks the original receipt as reversed while preserving audit history.",
                                run: async () =>
                                  runAction("Reversing payment...", async () => {
                                    await reverseFeePayment(p.id, reverseReason);
                                    setActiveActionPaymentId("");
                                    setReverseReason("");
                                    setFeedbackMsg("Payment reversed and invoice balance restored.");
                                  }),
                              })
                            }
                            className="px-2.5 py-1 rounded bg-rose-700 text-white font-semibold cursor-pointer"
                          >
                            Confirm Reversal
                          </button>
                        </div>

                        {Number(p.unallocated_amount) > 0 && (
                          <div className="space-y-1.5">
                            <div className="font-bold">
                              Refund Unallocated Overpayment ({fmtMoney(p.currency, p.unallocated_amount)} available)
                            </div>
                            <div className="flex gap-2">
                              <input
                                aria-label="Refund Amount"
                                type="number"
                                step="0.01"
                                value={refundAmount}
                                onChange={(e) => setRefundAmount(e.target.value)}
                                placeholder={p.unallocated_amount}
                                className="w-28 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                              />
                              <input
                                aria-label="Refund Reason"
                                value={refundReason}
                                onChange={(e) => setRefundReason(e.target.value)}
                                placeholder="Refund reason (min 5 chars)"
                                className="flex-1 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                              />
                            </div>
                            <button
                              type="button"
                              onClick={() =>
                                runAction("Recording overpayment refund...", async () => {
                                  await refundPaymentOverpayment(p.id, {
                                    amount: refundAmount || p.unallocated_amount,
                                    reason: refundReason,
                                  });
                                  setActiveActionPaymentId("");
                                  setRefundAmount("");
                                  setRefundReason("");
                                  setFeedbackMsg("Overpayment refund recorded.");
                                }).catch(() => {})
                              }
                              className="px-2.5 py-1 rounded bg-[#2864E8] text-white font-semibold cursor-pointer"
                            >
                              Record Refund
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 7: Receipts */}
      {resolvedTab === "receipts" && (
        <div className="space-y-3">
          {receipts.length === 0 ? (
            <EmptyState
              title="No Receipts Issued"
              description="Receipts are generated automatically when a pending payment is verified."
            />
          ) : (
            <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th className="p-2.5 font-semibold">Receipt #</th>
                    <th className="p-2.5 font-semibold">Student</th>
                    <th className="p-2.5 font-semibold">Amount</th>
                    <th className="p-2.5 font-semibold">Method / Date</th>
                    <th className="p-2.5 font-semibold">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {receipts.map((r) => (
                    <tr key={r.id} className="border-b border-[var(--campus-border)] last:border-none">
                      <td className="p-2.5 font-mono font-bold">{r.receipt_number}</td>
                      <td className="p-2.5">
                        {r.student_number} — {r.student_name}
                      </td>
                      <td className="p-2.5 font-semibold">{fmtMoney(r.currency, r.amount)}</td>
                      <td className="p-2.5 capitalize">
                        {r.payment_method.replace(/_/g, " ")} · {r.payment_date}
                      </td>
                      <td className="p-2.5">
                        <FinanceBadge label={r.status} tone={statusTone(r.status)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* TAB 8: Staff Student Statement Lookup */}
      {resolvedTab === "statements" && (
        <div className="space-y-4">
          <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-end gap-3">
            <div className="flex-1 min-w-52">
              <label htmlFor="stmt-stu" className="block text-[11px] font-semibold mb-1">
                Select Student
              </label>
              <select
                id="stmt-stu"
                value={statementStudentId}
                onChange={(e) => setStatementStudentId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">Choose student...</option>
                {students.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.student_number} — {s.full_name}
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              disabled={!statementStudentId}
              onClick={() =>
                runAction("Loading student fee statement...", async () => {
                  const res = await fetchStudentFeeStatement(statementStudentId);
                  setSelectedStatement(res);
                }).catch(() => {})
              }
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
            >
              Load Statement
            </button>
          </div>
          {selectedStatement ? (
            <StatementView statement={selectedStatement} />
          ) : (
            <EmptyState
              title="Select a Student Statement"
              description="Choose a student above to inspect issued invoices, verified vs pending payments, receipts, and balances."
            />
          )}
        </div>
      )}

      {/* TAB 9: Reports & Institutional Finance Policy */}
      {resolvedTab === "reports" && (
        <div className="space-y-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!canManagePolicy) return;
              runAction("Saving finance policy...", async () => {
                await updateFinancePolicy({
                  default_currency: policyCurrency,
                  allow_self_payment_verification: policyAllowSelfVerify,
                });
                setFeedbackMsg("Finance policy updated.");
              }).catch(() => {});
            }}
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-bold">
                Institutional Finance &amp; Maker-Checker Policy
              </div>
              {!canManagePolicy && (
                <span className="text-[11px] text-[var(--campus-muted)]">
                  Read-only: requires University Admin authorization to modify
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-end gap-4">
              <div>
                <label htmlFor="pol-curr" className="block text-[11px] font-semibold mb-1">
                  Default Currency (ISO-4217)
                </label>
                <input
                  id="pol-curr"
                  maxLength={3}
                  value={policyCurrency}
                  disabled={!canManagePolicy}
                  onChange={(e) => setPolicyCurrency(e.target.value.toUpperCase())}
                  className="w-24 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-mono disabled:opacity-60"
                />
              </div>
              <label className="inline-flex items-center gap-2 text-xs font-medium cursor-pointer">
                <input
                  type="checkbox"
                  checked={policyAllowSelfVerify}
                  disabled={!canManagePolicy}
                  onChange={(e) => setPolicyAllowSelfVerify(e.target.checked)}
                />
                Allow payment recorder to verify own entries (disables maker-checker)
              </label>
              {canManagePolicy && (
                <button
                  type="submit"
                  className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer"
                >
                  Save Policy
                </button>
              )}
            </div>
          </form>

          <div className="rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] p-3 space-y-2">
            <div className="flex items-center gap-2 text-xs font-bold">
              <History className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Immutable Audit Log ({auditEvents.length})</span>
            </div>
            <div className="space-y-1.5 max-h-80 overflow-auto">
              {auditEvents.map((ev) => (
                <div
                  key={ev.id}
                  className="flex flex-wrap items-center justify-between gap-2 text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <FinanceBadge label={ev.entity_type} tone="info" />
                    <span className="font-semibold">{ev.action}</span>
                    {ev.reason && <span className="text-[var(--campus-muted)]">— {ev.reason}</span>}
                  </div>
                  <span className="text-[11px] text-[var(--campus-muted)]">
                    {new Date(ev.created_at).toLocaleString()}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* TAB 10: Student Self-Service Fee Statement */}
      {resolvedTab === "self" && (
        <div className="space-y-3">
          {myStatement ? (
            <StatementView statement={myStatement} />
          ) : (
            <EmptyState
              title="Student Fee Statement Unavailable"
              description="No linked student profile or issued fee statements found for your account in this university."
            />
          )}
        </div>
      )}
    </div>
  );
}

function StatementView({ statement }: { statement: StudentFeeStatementResponse }) {
  return (
    <div className="space-y-4">
      <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-bold">
            {statement.student_number} — {statement.student_name}
          </div>
          <div className="text-xs text-[var(--campus-muted)] capitalize">
            Student Status: {statement.student_status}
          </div>
        </div>
        <div className="flex flex-wrap gap-3 text-xs">
          {statement.currency_summaries.length === 0 ? (
            <span className="text-[var(--campus-muted)]">No posted currency balances.</span>
          ) : (
            statement.currency_summaries.map((cs) => (
              <div
                key={cs.currency}
                className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
              >
                <span className="font-bold">{cs.currency}:</span> Invoiced {cs.total_invoiced} ·
                Verified Paid {cs.verified_paid} · Outstanding{" "}
                <span className="font-bold">{cs.outstanding_balance}</span>
                {Number(cs.pending_verification_amount) > 0
                  ? ` · Pending Check: ${cs.pending_verification_amount}`
                  : ""}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Invoices */}
      <div className="space-y-2">
        <div className="text-xs font-bold">Invoices ({statement.invoices.length})</div>
        {statement.invoices.length === 0 ? (
          <p className="text-xs text-[var(--campus-muted)]">No invoices found.</p>
        ) : (
          <div className="space-y-2">
            {statement.invoices.map((inv) => (
              <div
                key={inv.id}
                className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs flex flex-wrap items-center justify-between gap-2"
              >
                <div>
                  <span className="font-mono font-bold mr-2">
                    {inv.invoice_number ?? "DRAFT"}
                  </span>
                  <FinanceBadge label={inv.status} tone={statusTone(inv.status)} />
                  <div className="text-[11px] text-[var(--campus-muted)] mt-1">
                    Due {inv.due_date}
                    {inv.adjustments.length > 0
                      ? ` · Adjustments: ${inv.adjustments
                          .map((a) => `${a.adjustment_type} ${fmtMoney(a.currency, a.amount)}`)
                          .join(", ")}`
                      : ""}
                  </div>
                </div>
                <div className="text-right font-semibold">
                  <div>Total: {fmtMoney(inv.currency, inv.total_amount)}</div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    Paid: {fmtMoney(inv.currency, inv.paid_amount)} · Balance:{" "}
                    {fmtMoney(inv.currency, inv.outstanding_amount)}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Verified vs Pending Payments */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <div className="text-xs font-bold">
            Verified Payments ({statement.verified_payments.length})
          </div>
          {statement.verified_payments.length === 0 ? (
            <p className="text-xs text-[var(--campus-muted)]">No verified payments.</p>
          ) : (
            statement.verified_payments.map((p) => (
              <div
                key={p.id}
                className="text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none flex items-center justify-between"
              >
                <div>
                  <div className="font-semibold">{fmtMoney(p.currency, p.amount)}</div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {p.payment_date} · {p.receipt?.receipt_number ?? ""}
                  </div>
                </div>
                <FinanceBadge label={p.status} tone="success" />
              </div>
            ))
          )}
        </div>

        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
          <div className="text-xs font-bold">
            Pending Verification &amp; Historical ({statement.pending_payments.length + statement.other_payments.length})
          </div>
          {statement.pending_payments.length === 0 && statement.other_payments.length === 0 ? (
            <p className="text-xs text-[var(--campus-muted)]">
              No pending or reversed payments.
            </p>
          ) : (
            [...statement.pending_payments, ...statement.other_payments].map((p) => (
              <div
                key={p.id}
                className="text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none flex items-center justify-between gap-2"
              >
                <div>
                  <div className="font-semibold">{fmtMoney(p.currency, p.amount)}</div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {p.payment_date}
                    {p.reversal_reason ? ` · Reversed: ${p.reversal_reason}` : ""}
                  </div>
                </div>
                <FinanceBadge label={p.status} tone={statusTone(p.status)} />
              </div>
            ))
          )}
        </div>
      </div>

      {/* Receipts */}
      {statement.receipts.length > 0 && (
        <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-1.5">
          <div className="text-xs font-bold">Receipts ({statement.receipts.length})</div>
          {statement.receipts.map((r) => (
            <div key={r.id} className="text-xs flex flex-wrap items-center justify-between gap-2">
              <span>
                <span className="font-mono font-bold">{r.receipt_number}</span> ·{" "}
                {fmtMoney(r.currency, r.amount)} ({r.payment_date})
              </span>
              <FinanceBadge label={r.status} tone={statusTone(r.status)} />
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
