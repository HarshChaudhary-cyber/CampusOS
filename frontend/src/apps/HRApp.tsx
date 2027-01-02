"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRightLeft,
  BadgeCheck,
  BarChart3,
  Briefcase,
  GraduationCap,
  History,
  RefreshCw,
  ShieldCheck,
  UserCheck,
  Users,
} from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import { fetchDepartments } from "@/lib/access-client";
import {
  createHrEmployee,
  createHrFacultyProfile,
  fetchHrAuditEvents,
  fetchHrEmployeeDetail,
  fetchHrEmployeeHistory,
  fetchHrEmployees,
  fetchHrFaculty,
  fetchHrLinkableUsers,
  fetchHrSummaryReport,
  fetchMyHrProfile,
  formatHrApiError,
  transferHrEmployeeDepartment,
  transitionHrEmployeeStatus,
  updateHrEmployee,
  updateHrFacultyProfile,
} from "@/lib/hr-client";
import {
  AcademicRank,
  DepartmentItem,
  EmployeeDetailItem,
  EmployeeItem,
  EmployeeType,
  EmploymentHistoryItem,
  EmploymentStatus,
  EmploymentType,
  FacultyProfileItem,
  FacultyStatus,
  HrAuditEventItem,
  HrReportSummaryResponse,
  LinkableUserItem,
  MyHrProfileResponse,
} from "@/types/api";

type HrTab = "overview" | "employees" | "faculty" | "self";

type ConfirmActionState = {
  title: string;
  description: string;
  action: () => Promise<void>;
};

function todayIsoDate(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function HrBadge({
  label,
  tone = "neutral",
}: {
  label: string;
  tone?: "neutral" | "info" | "success" | "warn" | "danger";
}) {
  const toneCls = {
    neutral: "border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)]",
    info: "border-sky-700/35 bg-sky-500/15 text-sky-900 dark:text-sky-200",
    success: "border-emerald-700/35 bg-emerald-500/15 text-emerald-900 dark:text-emerald-200",
    warn: "border-amber-700/35 bg-amber-500/15 text-amber-900 dark:text-amber-200",
    danger: "border-rose-700/35 bg-rose-500/15 text-rose-900 dark:text-rose-200",
  }[tone];
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border ${toneCls}`}
    >
      {label}
    </span>
  );
}

function employmentTone(statusVal: EmploymentStatus) {
  if (statusVal === "active") return "success";
  if (statusVal === "on_leave" || statusVal === "draft") return "warn";
  if (statusVal === "suspended" || statusVal === "terminated") return "danger";
  return "neutral";
}

function facultyTone(statusVal: FacultyStatus) {
  if (statusVal === "active") return "success";
  if (statusVal === "on_leave") return "warn";
  if (statusVal === "inactive" || statusVal === "retired") return "danger";
  return "neutral";
}

export function HRApp() {
  const { user, hasPermission } = useAuth();
  const activeTenantId = user?.tenant_id ?? null;

  const canViewEmps = hasPermission("hr.employee.view");
  const canCreateEmp = hasPermission("hr.employee.create");
  const canManageEmp = hasPermission("hr.employee.manage");
  const canManageStatus = hasPermission("hr.employee.status.manage");
  const canViewHistory = hasPermission("hr.employee.history.view");
  const canViewFac = hasPermission("hr.faculty.view");
  const canManageFac = hasPermission("hr.faculty.manage");
  const canTransferDept = hasPermission("hr.department.assignment.manage");
  const canViewReports = hasPermission("hr.report.view");
  const canViewSelf = hasPermission("hr.self.view");

  const hasDirectoryAccess = canViewEmps || canViewFac || canViewReports;
  const hasAnyAccess = hasDirectoryAccess || canViewSelf;

  const tabs = useMemo(
    () =>
      [
        { id: "overview" as const, label: "Overview", icon: BarChart3, allowed: canViewReports },
        {
          id: "employees" as const,
          label: "Employee Directory",
          icon: Users,
          allowed: canViewEmps,
        },
        {
          id: "faculty" as const,
          label: "Faculty Profiles",
          icon: GraduationCap,
          allowed: canViewFac,
        },
        {
          id: "self" as const,
          label: "My HR Profile",
          icon: UserCheck,
          allowed: canViewSelf,
        },
      ].filter((t) => t.allowed),
    [canViewReports, canViewEmps, canViewFac, canViewSelf]
  );

  const [activeTab, setActiveTab] = useState<HrTab>("overview");
  const [loading, setLoading] = useState<boolean>(true);
  const [busy, setBusy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);
  const [confirmState, setConfirmState] = useState<ConfirmActionState | null>(null);

  // Loaded datasets
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [employees, setEmployees] = useState<EmployeeItem[]>([]);
  const [employeesTotal, setEmployeesTotal] = useState<number>(0);
  const [selectedEmployee, setSelectedEmployee] = useState<EmployeeDetailItem | null>(null);
  const [selectedEmpHistory, setSelectedEmpHistory] = useState<EmploymentHistoryItem[]>([]);
  const [facultyList, setFacultyList] = useState<FacultyProfileItem[]>([]);
  const [linkableUsers, setLinkableUsers] = useState<LinkableUserItem[]>([]);
  const [summaryReport, setSummaryReport] = useState<HrReportSummaryResponse | null>(null);
  const [auditEvents, setAuditEvents] = useState<HrAuditEventItem[]>([]);
  const [myProfile, setMyProfile] = useState<MyHrProfileResponse | null>(null);

  // Directory filters
  const [empSearch, setEmpSearch] = useState<string>("");
  const [empDeptFilter, setEmpDeptFilter] = useState<string>("");
  const [empTypeFilter, setEmpTypeFilter] = useState<EmployeeType | "">("");
  const [empStatusFilter, setEmpStatusFilter] = useState<EmploymentStatus | "">("");
  const [empSort, setEmpSort] = useState<
    "full_name_asc" | "employee_number_asc" | "joining_date_desc"
  >("full_name_asc");
  const [empOffset, setEmpOffset] = useState<number>(0);

  // Faculty filters
  const [facSearch, setFacSearch] = useState<string>("");
  const [facDeptFilter, setFacDeptFilter] = useState<string>("");
  const [facStatusFilter, setFacStatusFilter] = useState<FacultyStatus | "">("");

  // Create Employee form
  const [newEmpFullName, setNewEmpFullName] = useState<string>("");
  const [newEmpType, setNewEmpType] = useState<EmployeeType>("faculty");
  const [newEmpEmploymentType, setNewEmpEmploymentType] = useState<EmploymentType>("permanent");
  const [newEmpStatus, setNewEmpStatus] = useState<"active" | "draft">("active");
  const [newEmpDeptId, setNewEmpDeptId] = useState<string>("");
  const [newEmpUserId, setNewEmpUserId] = useState<string>("");
  const [newEmpManagerId, setNewEmpManagerId] = useState<string>("");
  const [newEmpDesignation, setNewEmpDesignation] = useState<string>("Assistant Professor");
  const [newEmpJobTitle, setNewEmpJobTitle] = useState<string>("Faculty Member");
  const [newEmpEmail, setNewEmpEmail] = useState<string>("");
  const [newEmpPhone, setNewEmpPhone] = useState<string>("");
  const [newEmpOffice, setNewEmpOffice] = useState<string>("");
  const [newEmpJoiningDate, setNewEmpJoiningDate] = useState<string>(todayIsoDate());
  const [newEmpNotes, setNewEmpNotes] = useState<string>("");
  const [createWithFacProfile, setCreateWithFacProfile] = useState<boolean>(true);
  const [newFacRank, setNewFacRank] = useState<AcademicRank>("assistant_professor");
  const [newFacQual, setNewFacQual] = useState<string>("");
  const [newFacSpec, setNewFacSpec] = useState<string>("");

  // Edit / Transition / Transfer forms on Selected Employee
  const [editDesignation, setEditDesignation] = useState<string>("");
  const [editJobTitle, setEditJobTitle] = useState<string>("");
  const [editEmail, setEditEmail] = useState<string>("");
  const [editOffice, setEditOffice] = useState<string>("");
  const [editEmploymentType, setEditEmploymentType] = useState<EmploymentType>("permanent");
  const [editReason, setEditReason] = useState<string>("");
  const [statusTarget, setStatusTarget] = useState<EmploymentStatus>("on_leave");
  const [statusEffDate, setStatusEffDate] = useState<string>(todayIsoDate());
  const [statusReason, setStatusReason] = useState<string>("");
  const [transferDeptId, setTransferDeptId] = useState<string>("");
  const [transferEffDate, setTransferEffDate] = useState<string>(todayIsoDate());
  const [transferReason, setTransferReason] = useState<string>("");

  // Standalone Faculty Profile Create / Edit form
  const [fpEmpId, setFpEmpId] = useState<string>("");
  const [fpEditingId, setFpEditingId] = useState<string | null>(null);
  const [fpRank, setFpRank] = useState<AcademicRank>("assistant_professor");
  const [fpQual, setFpQual] = useState<string>("");
  const [fpSpec, setFpSpec] = useState<string>("");
  const [fpResearch, setFpResearch] = useState<string>("");
  const [fpBio, setFpBio] = useState<string>("");
  const [fpStatus, setFpStatus] = useState<FacultyStatus>("active");
  const [fpEligibleTeaching, setFpEligibleTeaching] = useState<boolean>(true);

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const loadSeqRef = useRef(0);
  const empDetailSeqRef = useRef(0);

  const resetAllState = useCallback(() => {
    loadSeqRef.current += 1;
    empDetailSeqRef.current += 1;
    setDepartments([]);
    setEmployees([]);
    setEmployeesTotal(0);
    setSelectedEmployee(null);
    setSelectedEmpHistory([]);
    setFacultyList([]);
    setLinkableUsers([]);
    setSummaryReport(null);
    setAuditEvents([]);
    setMyProfile(null);
    setEmpSearch("");
    setEmpDeptFilter("");
    setEmpTypeFilter("");
    setEmpStatusFilter("");
    setEmpOffset(0);
    setFacSearch("");
    setFacDeptFilter("");
    setFacStatusFilter("");
    setNewEmpDeptId("");
    setNewEmpUserId("");
    setNewEmpManagerId("");
    setTransferDeptId("");
    setFpEmpId("");
    setFpEditingId(null);
    setErrorMsg(null);
    setFeedbackMsg(null);
    setConfirmState(null);
  }, []);

  const syncSelectedForms = useCallback((emp: EmployeeDetailItem) => {
    setEditDesignation(emp.designation);
    setEditJobTitle(emp.job_title);
    setEditEmail(emp.work_email ?? "");
    setEditOffice(emp.office_location ?? "");
    setEditEmploymentType(emp.employment_type);
    setEditReason("");
    setTransferDeptId(emp.department_id);
    setStatusTarget(emp.employment_status === "active" ? "on_leave" : "active");
    setStatusReason("");
    setTransferReason("");
  }, []);

  const loadAll = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    const expectedScope = contextKey;
    if (!activeTenantId || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const tasks: Promise<unknown>[] = [];
      if (hasDirectoryAccess && hasPermission("department.view")) {
        tasks.push(
          fetchDepartments().then((items) => {
            if (seq !== loadSeqRef.current || scopeKeyRef.current !== expectedScope) return;
            setDepartments(items);
            if (!newEmpDeptId && items[0]) setNewEmpDeptId(items[0].id);
          })
        );
      }
      if (canViewEmps) {
        tasks.push(
          fetchHrEmployees({
            q: empSearch,
            department_id: empDeptFilter || undefined,
            employee_type: empTypeFilter,
            employment_status: empStatusFilter,
            sort: empSort,
            limit: 25,
            offset: empOffset,
          }).then((res) => {
            if (seq !== loadSeqRef.current) return;
            setEmployees(res.items);
            setEmployeesTotal(res.total);
          })
        );
        if (canCreateEmp || canManageEmp) {
          tasks.push(
            fetchHrLinkableUsers().then((res) => {
              if (seq === loadSeqRef.current) setLinkableUsers(res.items);
            })
          );
        }
      }
      if (canViewFac) {
        tasks.push(
          fetchHrFaculty({
            q: facSearch,
            department_id: facDeptFilter || undefined,
            faculty_status: facStatusFilter,
            limit: 100,
          }).then((res) => {
            if (seq === loadSeqRef.current) setFacultyList(res.items);
          })
        );
      }
      if (canViewReports) {
        tasks.push(
          fetchHrSummaryReport().then((res) => {
            if (seq === loadSeqRef.current) setSummaryReport(res);
          })
        );
      }
      if (canViewHistory) {
        tasks.push(
          fetchHrAuditEvents({ limit: 40 }).then((res) => {
            if (seq === loadSeqRef.current) setAuditEvents(res.items);
          })
        );
      }
      if (canViewSelf) {
        tasks.push(
          fetchMyHrProfile().then((res) => {
            if (seq === loadSeqRef.current) setMyProfile(res);
          })
        );
      }
      await Promise.all(tasks);
    } catch (err) {
      if (seq === loadSeqRef.current) {
        setErrorMsg(formatHrApiError(err, "Failed to load HR workspace."));
      }
    } finally {
      if (seq === loadSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    activeTenantId,
    canCreateEmp,
    canManageEmp,
    canViewEmps,
    canViewFac,
    canViewHistory,
    canViewReports,
    canViewSelf,
    empDeptFilter,
    empOffset,
    empSearch,
    empSort,
    empStatusFilter,
    empTypeFilter,
    facDeptFilter,
    facSearch,
    facStatusFilter,
    hasAnyAccess,
    hasDirectoryAccess,
    hasPermission,
    newEmpDeptId,
  ]);

  useEffect(() => {
    resetAllState();
  }, [contextKey, resetAllState]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadSelectedEmployee = useCallback(
    async (employeeId: string) => {
      const seq = ++empDetailSeqRef.current;
      try {
        const detail = await fetchHrEmployeeDetail(employeeId);
        if (seq !== empDetailSeqRef.current) return;
        setSelectedEmployee(detail);
        syncSelectedForms(detail);
        if (canViewHistory) {
          const hist = await fetchHrEmployeeHistory(employeeId);
          if (seq === empDetailSeqRef.current) {
            setSelectedEmpHistory(hist.items);
          }
        } else {
          setSelectedEmpHistory([]);
        }
      } catch (err) {
        if (seq === empDetailSeqRef.current) {
          setErrorMsg(formatHrApiError(err, "Unable to inspect employee record."));
        }
      }
    },
    [canViewHistory, syncSelectedForms]
  );

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusy(true);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await fn();
      await loadAll();
    } catch (err) {
      setErrorMsg(formatHrApiError(err, `${label} failed.`));
    } finally {
      setBusy(false);
    }
  };

  if (!activeTenantId) {
    return (
      <EmptyState
        title="No Active University Selected"
        description="Select an institutional membership from the top bar before managing HR and faculty records."
      />
    );
  }

  if (!hasAnyAccess || tabs.length === 0) {
    return (
      <AccessDeniedState
        title="HR Access Restricted"
        detail="Your institutional role does not grant access to employee directories, faculty profiles, or personal HR records."
      />
    );
  }

  const resolvedTab: HrTab = tabs.some((t) => t.id === activeTab) ? activeTab : tabs[0]!.id;

  const employeesWithoutFacultyProfile = employees.filter(
    (e) => e.employee_type === "faculty" && !e.has_faculty_profile
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-bold flex items-center gap-2">
            <Briefcase className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            <span>Faculty &amp; HR Management</span>
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Institutional employee lifecycle, department assignments, academic faculty readiness,
            and append-only employment history. Payroll and biometric attendance remain out of scope.
          </p>
        </div>
        <button
          type="button"
          onClick={() => loadAll()}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold hover:bg-slate-500/10 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {/* Navigation Tabs */}
      <nav aria-label="HR workspace sections" className="flex flex-wrap gap-1.5 border-b border-[var(--campus-border)] pb-2">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const active = resolvedTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setActiveTab(tab.id);
                setFeedbackMsg(null);
                setErrorMsg(null);
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition-colors ${
                active
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)] hover:bg-slate-500/10"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              {tab.label}
            </button>
          );
        })}
      </nav>

      {errorMsg && <ErrorState title="HR Action Error" detail={errorMsg} />}

      {feedbackMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-700/35 bg-emerald-500/15 text-emerald-950 dark:text-emerald-100 text-xs font-medium flex items-center gap-2"
        >
          <BadgeCheck className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{feedbackMsg}</span>
        </div>
      )}

      {confirmState && (
        <div
          role="alertdialog"
          aria-labelledby="hr-confirm-title"
          aria-describedby="hr-confirm-desc"
          className="p-4 rounded-xl border border-amber-700/40 bg-amber-500/15 space-y-2"
        >
          <div id="hr-confirm-title" className="flex items-center gap-2 text-xs font-bold text-amber-950 dark:text-amber-100">
            <AlertTriangle className="w-4 h-4 shrink-0" aria-hidden="true" />
            <span>{confirmState.title}</span>
          </div>
          <p id="hr-confirm-desc" className="text-xs text-[var(--campus-text)]">
            {confirmState.description}
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const fn = confirmState.action;
                setConfirmState(null);
                await fn();
              }}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
            >
              Confirm Action
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmState(null)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {loading && <LoadingState label="Loading HR and faculty records..." />}

      {/* TAB 1: Overview & Headcount Summary */}
      {!loading && resolvedTab === "overview" && summaryReport && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            {[
              { label: "Total Employees", val: summaryReport.total_employees, tone: "info" as const },
              { label: "Active Employees", val: summaryReport.active_employees, tone: "success" as const },
              { label: "Active Faculty", val: summaryReport.active_faculty_profiles, tone: "success" as const },
              { label: "On Leave", val: summaryReport.on_leave_employees, tone: "warn" as const },
              { label: "Suspended", val: summaryReport.suspended_employees, tone: "danger" as const },
              { label: "Terminated", val: summaryReport.terminated_employees, tone: "danger" as const },
              { label: "Draft Onboarding", val: summaryReport.draft_employees, tone: "neutral" as const },
              { label: "Unlinked Staff", val: summaryReport.unlinked_staff_count, tone: "info" as const },
            ].map((kpi) => (
              <div
                key={kpi.label}
                className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
              >
                <div className="text-[11px] font-semibold text-[var(--campus-muted)]">{kpi.label}</div>
                <div className="text-lg font-bold mt-1">{kpi.val}</div>
              </div>
            ))}
          </div>

          <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
            <h3 className="text-xs font-bold">Department Headcount Breakdown</h3>
            {summaryReport.department_breakdown.length === 0 ? (
              <EmptyState
                title="No Departmental Workforce Yet"
                description="Create employees in the Employee Directory tab to populate headcount metrics."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left">
                  <thead className="border-b border-[var(--campus-border)] text-[var(--campus-muted)]">
                    <tr>
                      <th className="py-2 pr-3 font-semibold">Department</th>
                      <th className="py-2 pr-3 font-semibold">Total Employees</th>
                      <th className="py-2 pr-3 font-semibold">Active Staff</th>
                      <th className="py-2 font-semibold">Active Teaching Faculty</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summaryReport.department_breakdown.map((d) => (
                      <tr key={d.department_id} className="border-b border-[var(--campus-border)] last:border-none">
                        <td className="py-2 pr-3 font-medium">
                          {d.department_code} — {d.department_name}
                        </td>
                        <td className="py-2 pr-3">{d.total_employees}</td>
                        <td className="py-2 pr-3">{d.active_employees}</td>
                        <td className="py-2">{d.active_faculty}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {canViewHistory && (
            <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
              <div className="flex items-center gap-2 text-xs font-bold">
                <History className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Immutable HR Audit Trail ({auditEvents.length})</span>
              </div>
              <div className="space-y-1.5 max-h-60 overflow-auto">
                {auditEvents.map((ev) => (
                  <div
                    key={ev.id}
                    className="flex flex-wrap items-center justify-between gap-2 text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <HrBadge label={ev.entity_type} tone="info" />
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
          )}
        </div>
      )}

      {/* TAB 2: Employee Directory & Detail */}
      {!loading && resolvedTab === "employees" && (
        <div className="space-y-4">
          {canCreateEmp && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Create employee", async () => {
                  const created = await createHrEmployee({
                    department_id: newEmpDeptId,
                    user_id: newEmpUserId || null,
                    reporting_manager_employee_id: newEmpManagerId || null,
                    full_name: newEmpFullName,
                    employee_type: newEmpType,
                    employment_status: newEmpStatus,
                    employment_type: newEmpEmploymentType,
                    designation: newEmpDesignation,
                    job_title: newEmpJobTitle,
                    work_email: newEmpEmail || undefined,
                    work_phone: newEmpPhone || undefined,
                    office_location: newEmpOffice || undefined,
                    joining_date: newEmpJoiningDate,
                    notes: newEmpNotes || undefined,
                    faculty_profile:
                      newEmpType === "faculty" && createWithFacProfile
                        ? {
                            academic_rank: newFacRank,
                            highest_qualification: newFacQual || undefined,
                            specialization: newFacSpec || undefined,
                            faculty_status: newEmpStatus === "active" ? "active" : "inactive",
                            is_eligible_for_teaching: newEmpStatus === "active",
                          }
                        : undefined,
                  });
                  setNewEmpFullName("");
                  setNewEmpEmail("");
                  setNewEmpPhone("");
                  setNewEmpOffice("");
                  setNewEmpNotes("");
                  setNewEmpUserId("");
                  setNewFacQual("");
                  setNewFacSpec("");
                  setSelectedEmployee(created);
                  syncSelectedForms(created);
                  setFeedbackMsg(
                    `Created employee ${created.employee_number} (${created.full_name}).`
                  );
                });
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="text-xs font-bold">Onboard Institutional Employee</div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="hr-emp-name" className="block text-[11px] font-semibold mb-1">
                    Full Name
                  </label>
                  <input
                    id="hr-emp-name"
                    required
                    value={newEmpFullName}
                    onChange={(e) => setNewEmpFullName(e.target.value)}
                    placeholder="Dr. Kavita Rao"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="hr-emp-dept" className="block text-[11px] font-semibold mb-1">
                    Department
                  </label>
                  <select
                    id="hr-emp-dept"
                    required
                    value={newEmpDeptId}
                    onChange={(e) => setNewEmpDeptId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select department...</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-type" className="block text-[11px] font-semibold mb-1">
                    Employee Category
                  </label>
                  <select
                    id="hr-emp-type"
                    value={newEmpType}
                    onChange={(e) => setNewEmpType(e.target.value as EmployeeType)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="faculty">Faculty</option>
                    <option value="administrative">Administrative</option>
                    <option value="technical">Technical</option>
                    <option value="support">Support</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-desig" className="block text-[11px] font-semibold mb-1">
                    Designation
                  </label>
                  <input
                    id="hr-emp-desig"
                    required
                    value={newEmpDesignation}
                    onChange={(e) => setNewEmpDesignation(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="hr-emp-title" className="block text-[11px] font-semibold mb-1">
                    Job Title
                  </label>
                  <input
                    id="hr-emp-title"
                    required
                    value={newEmpJobTitle}
                    onChange={(e) => setNewEmpJobTitle(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="hr-emp-etype" className="block text-[11px] font-semibold mb-1">
                    Employment Type
                  </label>
                  <select
                    id="hr-emp-etype"
                    value={newEmpEmploymentType}
                    onChange={(e) => setNewEmpEmploymentType(e.target.value as EmploymentType)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="permanent">Permanent</option>
                    <option value="contract">Contract</option>
                    <option value="visiting">Visiting</option>
                    <option value="temporary">Temporary</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-email" className="block text-[11px] font-semibold mb-1">
                    Work Email (Optional)
                  </label>
                  <input
                    id="hr-emp-email"
                    type="email"
                    value={newEmpEmail}
                    onChange={(e) => setNewEmpEmail(e.target.value)}
                    placeholder="kavita.rao@alpha.edu"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="hr-emp-join" className="block text-[11px] font-semibold mb-1">
                    Joining Date
                  </label>
                  <input
                    id="hr-emp-join"
                    type="date"
                    required
                    value={newEmpJoiningDate}
                    onChange={(e) => setNewEmpJoiningDate(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="hr-emp-user" className="block text-[11px] font-semibold mb-1">
                    Linked Login Account (Optional)
                  </label>
                  <select
                    id="hr-emp-user"
                    value={newEmpUserId}
                    onChange={(e) => setNewEmpUserId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Unlinked staff record (no login)</option>
                    {linkableUsers
                      .filter((u) => !u.already_linked_employee_id)
                      .map((u) => (
                        <option key={u.user_id} value={u.user_id}>
                          {u.full_name} ({u.email}) [{u.role_keys.join(", ") || "member"}]
                        </option>
                      ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-status-init" className="block text-[11px] font-semibold mb-1">
                    Initial Status
                  </label>
                  <select
                    id="hr-emp-status-init"
                    value={newEmpStatus}
                    onChange={(e) => setNewEmpStatus(e.target.value as "active" | "draft")}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="active">Active</option>
                    <option value="draft">Draft</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-mgr" className="block text-[11px] font-semibold mb-1">
                    Reporting Manager (Optional)
                  </label>
                  <select
                    id="hr-emp-mgr"
                    value={newEmpManagerId}
                    onChange={(e) => setNewEmpManagerId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">None assigned</option>
                    {employees
                      .filter((e) => e.employment_status !== "terminated")
                      .map((e) => (
                        <option key={e.id} value={e.id}>
                          {e.employee_number} — {e.full_name}
                        </option>
                      ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="hr-emp-office" className="block text-[11px] font-semibold mb-1">
                    Office / Location (Optional)
                  </label>
                  <input
                    id="hr-emp-office"
                    value={newEmpOffice}
                    onChange={(e) => setNewEmpOffice(e.target.value)}
                    placeholder="Academic Block B-204"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
              </div>

              {newEmpType === "faculty" && (
                <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
                  <label className="inline-flex items-center gap-2 text-xs font-semibold cursor-pointer">
                    <input
                      type="checkbox"
                      checked={createWithFacProfile}
                      onChange={(e) => setCreateWithFacProfile(e.target.checked)}
                    />
                    Initialize Faculty Academic Profile simultaneously
                  </label>
                  {createWithFacProfile && (
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <div>
                        <label htmlFor="hr-new-fac-rank" className="block text-[11px] font-semibold mb-1">
                          Academic Rank
                        </label>
                        <select
                          id="hr-new-fac-rank"
                          value={newFacRank}
                          onChange={(e) => setNewFacRank(e.target.value as AcademicRank)}
                          className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                        >
                          <option value="professor">Professor</option>
                          <option value="associate_professor">Associate Professor</option>
                          <option value="assistant_professor">Assistant Professor</option>
                          <option value="lecturer">Lecturer</option>
                          <option value="visiting_faculty">Visiting Faculty</option>
                          <option value="emeritus">Emeritus</option>
                          <option value="other">Other</option>
                        </select>
                      </div>
                      <div>
                        <label htmlFor="hr-new-fac-qual" className="block text-[11px] font-semibold mb-1">
                          Highest Qualification
                        </label>
                        <input
                          id="hr-new-fac-qual"
                          value={newFacQual}
                          onChange={(e) => setNewFacQual(e.target.value)}
                          placeholder="Ph.D. Computer Science"
                          className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                        />
                      </div>
                      <div>
                        <label htmlFor="hr-new-fac-spec" className="block text-[11px] font-semibold mb-1">
                          Specialization
                        </label>
                        <input
                          id="hr-new-fac-spec"
                          value={newFacSpec}
                          onChange={(e) => setNewFacSpec(e.target.value)}
                          placeholder="Artificial Intelligence"
                          className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                        />
                      </div>
                    </div>
                  )}
                </div>
              )}

              <button
                type="submit"
                disabled={busy || !newEmpDeptId}
                className="px-3.5 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
              >
                Create Employee Record
              </button>
            </form>
          )}

          {/* Filter Bar */}
          <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-5 gap-2">
            <div>
              <label htmlFor="hr-filter-search" className="block text-[11px] font-semibold mb-1">
                Search Directory
              </label>
              <input
                id="hr-filter-search"
                value={empSearch}
                onChange={(e) => {
                  setEmpSearch(e.target.value);
                  setEmpOffset(0);
                }}
                placeholder="Name, EMP code, designation..."
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="hr-filter-dept" className="block text-[11px] font-semibold mb-1">
                Department
              </label>
              <select
                id="hr-filter-dept"
                value={empDeptFilter}
                onChange={(e) => {
                  setEmpDeptFilter(e.target.value);
                  setEmpOffset(0);
                }}
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All accessible departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="hr-filter-type" className="block text-[11px] font-semibold mb-1">
                Category
              </label>
              <select
                id="hr-filter-type"
                value={empTypeFilter}
                onChange={(e) => {
                  setEmpTypeFilter(e.target.value as EmployeeType | "");
                  setEmpOffset(0);
                }}
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All types</option>
                <option value="faculty">Faculty</option>
                <option value="administrative">Administrative</option>
                <option value="technical">Technical</option>
                <option value="support">Support</option>
                <option value="other">Other</option>
              </select>
            </div>
            <div>
              <label htmlFor="hr-filter-status" className="block text-[11px] font-semibold mb-1">
                Status
              </label>
              <select
                id="hr-filter-status"
                value={empStatusFilter}
                onChange={(e) => {
                  setEmpStatusFilter(e.target.value as EmploymentStatus | "");
                  setEmpOffset(0);
                }}
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All statuses</option>
                <option value="active">Active</option>
                <option value="on_leave">On Leave</option>
                <option value="suspended">Suspended</option>
                <option value="terminated">Terminated</option>
                <option value="draft">Draft</option>
              </select>
            </div>
            <div>
              <label htmlFor="hr-filter-sort" className="block text-[11px] font-semibold mb-1">
                Sort Order
              </label>
              <select
                id="hr-filter-sort"
                value={empSort}
                onChange={(e) =>
                  setEmpSort(
                    e.target.value as
                      | "full_name_asc"
                      | "employee_number_asc"
                      | "joining_date_desc"
                  )
                }
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="full_name_asc">Name (A-Z)</option>
                <option value="employee_number_asc">Employee Number</option>
                <option value="joining_date_desc">Newest Joiners</option>
              </select>
            </div>
          </div>

          {employees.length === 0 ? (
            <EmptyState
              title="No Employee Records Match"
              description="Adjust filters or create a new employee record above."
            />
          ) : (
            <div className="space-y-2">
              {employees.map((emp) => (
                <div
                  key={emp.id}
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-3"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono font-bold">{emp.employee_number}</span>
                      <span className="font-bold">{emp.full_name}</span>
                      <HrBadge label={emp.employment_status} tone={employmentTone(emp.employment_status)} />
                      <HrBadge label={emp.employee_type} tone="info" />
                      {emp.user_id ? (
                        <HrBadge label="Identity Linked" tone="success" />
                      ) : (
                        <HrBadge label="Unlinked Staff" tone="neutral" />
                      )}
                    </div>
                    <div className="text-[11px] text-[var(--campus-muted)]">
                      {emp.designation} · {emp.department_code} ({emp.department_name}) ·{" "}
                      {emp.employment_type} · Joined {emp.joining_date}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => loadSelectedEmployee(emp.id)}
                    className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold hover:bg-slate-500/10 cursor-pointer"
                  >
                    Inspect Profile
                  </button>
                </div>
              ))}
              {employeesTotal > 25 && (
                <div className="flex items-center justify-between text-xs pt-1">
                  <span className="text-[var(--campus-muted)]">
                    Showing {empOffset + 1}–{Math.min(empOffset + employees.length, employeesTotal)} of{" "}
                    {employeesTotal}
                  </span>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={empOffset === 0}
                      onClick={() => setEmpOffset(Math.max(0, empOffset - 25))}
                      className="px-2.5 py-1 rounded border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={empOffset + 25 >= employeesTotal}
                      onClick={() => setEmpOffset(empOffset + 25)}
                      className="px-2.5 py-1 rounded border border-[var(--campus-border)] disabled:opacity-40 cursor-pointer"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Selected Employee Detail Drawer */}
          {selectedEmployee && (
            <div className="p-4 rounded-xl border-2 border-[#2864E8]/35 bg-[var(--campus-surface)] space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-2 text-sm font-bold">
                    <span className="font-mono">{selectedEmployee.employee_number}</span>
                    <span>{selectedEmployee.full_name}</span>
                    <HrBadge
                      label={selectedEmployee.employment_status}
                      tone={employmentTone(selectedEmployee.employment_status)}
                    />
                  </div>
                  <p className="text-xs text-[var(--campus-muted)]">
                    {selectedEmployee.designation} · {selectedEmployee.job_title} ·{" "}
                    {selectedEmployee.department_code} — {selectedEmployee.department_name}
                    {selectedEmployee.employment_end_date
                      ? ` · Ended ${selectedEmployee.employment_end_date}`
                      : ""}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedEmployee(null)}
                  className="px-2.5 py-1 rounded border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                >
                  Close Profile
                </button>
              </div>

              {canManageEmp && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    runAction("Update employee", async () => {
                      const updated = await updateHrEmployee(selectedEmployee.id, {
                        designation: editDesignation,
                        job_title: editJobTitle,
                        employment_type: editEmploymentType,
                        work_email: editEmail || null,
                        office_location: editOffice || null,
                        reason: editReason || undefined,
                      });
                      setSelectedEmployee(updated);
                      syncSelectedForms(updated);
                      if (canViewHistory) {
                        const hist = await fetchHrEmployeeHistory(updated.id);
                        setSelectedEmpHistory(hist.items);
                      }
                      setFeedbackMsg(`Updated ${updated.employee_number} profile.`);
                    });
                  }}
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
                >
                  <div className="text-xs font-bold">Update Designation &amp; Institutional Details</div>
                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                    <div>
                      <label htmlFor="hr-edit-desig" className="block text-[11px] font-semibold mb-1">
                        Designation
                      </label>
                      <input
                        id="hr-edit-desig"
                        required
                        value={editDesignation}
                        onChange={(e) => setEditDesignation(e.target.value)}
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="hr-edit-title" className="block text-[11px] font-semibold mb-1">
                        Job Title
                      </label>
                      <input
                        id="hr-edit-title"
                        required
                        value={editJobTitle}
                        onChange={(e) => setEditJobTitle(e.target.value)}
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="hr-edit-etype" className="block text-[11px] font-semibold mb-1">
                        Employment Type
                      </label>
                      <select
                        id="hr-edit-etype"
                        value={editEmploymentType}
                        onChange={(e) => setEditEmploymentType(e.target.value as EmploymentType)}
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="permanent">Permanent</option>
                        <option value="contract">Contract</option>
                        <option value="visiting">Visiting</option>
                        <option value="temporary">Temporary</option>
                        <option value="other">Other</option>
                      </select>
                    </div>
                    <div>
                      <label htmlFor="hr-edit-email" className="block text-[11px] font-semibold mb-1">
                        Work Email
                      </label>
                      <input
                        id="hr-edit-email"
                        type="email"
                        value={editEmail}
                        onChange={(e) => setEditEmail(e.target.value)}
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="hr-edit-office" className="block text-[11px] font-semibold mb-1">
                        Office Location
                      </label>
                      <input
                        id="hr-edit-office"
                        value={editOffice}
                        onChange={(e) => setEditOffice(e.target.value)}
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <div>
                      <label htmlFor="hr-edit-reason" className="block text-[11px] font-semibold mb-1">
                        Update Note (Optional)
                      </label>
                      <input
                        id="hr-edit-reason"
                        value={editReason}
                        onChange={(e) => setEditReason(e.target.value)}
                        placeholder="Annual promotion..."
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                  </div>
                  <button
                    type="submit"
                    disabled={busy}
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
                  >
                    Save Profile Changes
                  </button>
                </form>
              )}

              <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                {canManageStatus && selectedEmployee.employment_status !== "terminated" && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      setConfirmState({
                        title: `Confirm Employment Status Change (${selectedEmployee.employee_number})`,
                        description: `Transition ${selectedEmployee.full_name} from '${selectedEmployee.employment_status}' to '${statusTarget}'? Terminated or suspended faculty lose teaching eligibility while preserving historical academic records.`,
                        action: async () => {
                          await runAction("Status transition", async () => {
                            const updated = await transitionHrEmployeeStatus(selectedEmployee.id, {
                              target_status: statusTarget,
                              effective_date: statusEffDate,
                              reason: statusReason,
                            });
                            setSelectedEmployee(updated);
                            syncSelectedForms(updated);
                            if (canViewHistory) {
                              const hist = await fetchHrEmployeeHistory(updated.id);
                              setSelectedEmpHistory(hist.items);
                            }
                            setFeedbackMsg(
                              `Updated ${updated.employee_number} status to ${updated.employment_status}.`
                            );
                          });
                        },
                      });
                    }}
                    className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
                  >
                    <div className="flex items-center gap-1.5 text-xs font-bold">
                      <ShieldCheck className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Employment Status Transition</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="hr-st-target" className="block text-[11px] font-semibold mb-1">
                          New Status
                        </label>
                        <select
                          id="hr-st-target"
                          value={statusTarget}
                          onChange={(e) => setStatusTarget(e.target.value as EmploymentStatus)}
                          className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        >
                          <option value="active">Active</option>
                          <option value="on_leave">On Leave</option>
                          <option value="suspended">Suspended</option>
                          <option value="terminated">Terminated</option>
                        </select>
                      </div>
                      <div>
                        <label htmlFor="hr-st-date" className="block text-[11px] font-semibold mb-1">
                          Effective Date
                        </label>
                        <input
                          id="hr-st-date"
                          type="date"
                          required
                          value={statusEffDate}
                          onChange={(e) => setStatusEffDate(e.target.value)}
                          className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        />
                      </div>
                    </div>
                    <div>
                      <label htmlFor="hr-st-reason" className="block text-[11px] font-semibold mb-1">
                        Transition Reason (min 5 chars)
                      </label>
                      <input
                        id="hr-st-reason"
                        required
                        minLength={5}
                        value={statusReason}
                        onChange={(e) => setStatusReason(e.target.value)}
                        placeholder="Approved sabbatical / disciplinary action..."
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={busy || statusReason.trim().length < 5}
                      className="px-3 py-1.5 rounded-lg border border-amber-700/40 bg-amber-500/15 text-amber-950 dark:text-amber-100 text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Apply Status Transition
                    </button>
                  </form>
                )}

                {canTransferDept && selectedEmployee.employment_status !== "terminated" && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      runAction("Department transfer", async () => {
                        const updated = await transferHrEmployeeDepartment(selectedEmployee.id, {
                          department_id: transferDeptId,
                          effective_date: transferEffDate,
                          reason: transferReason,
                        });
                        setSelectedEmployee(updated);
                        syncSelectedForms(updated);
                        if (canViewHistory) {
                          const hist = await fetchHrEmployeeHistory(updated.id);
                          setSelectedEmpHistory(hist.items);
                        }
                        setFeedbackMsg(
                          `Transferred ${updated.employee_number} to ${updated.department_code}.`
                        );
                      });
                    }}
                    className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
                  >
                    <div className="flex items-center gap-1.5 text-xs font-bold">
                      <ArrowRightLeft className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Department Assignment Transfer</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="hr-tr-dept" className="block text-[11px] font-semibold mb-1">
                          Target Department
                        </label>
                        <select
                          id="hr-tr-dept"
                          required
                          value={transferDeptId}
                          onChange={(e) => setTransferDeptId(e.target.value)}
                          className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        >
                          {departments.map((d) => (
                            <option key={d.id} value={d.id}>
                              {d.code} — {d.name}
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label htmlFor="hr-tr-date" className="block text-[11px] font-semibold mb-1">
                          Effective Date
                        </label>
                        <input
                          id="hr-tr-date"
                          type="date"
                          required
                          value={transferEffDate}
                          onChange={(e) => setTransferEffDate(e.target.value)}
                          className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        />
                      </div>
                    </div>
                    <div>
                      <label htmlFor="hr-tr-reason" className="block text-[11px] font-semibold mb-1">
                        Transfer Reason (min 5 chars)
                      </label>
                      <input
                        id="hr-tr-reason"
                        required
                        minLength={5}
                        value={transferReason}
                        onChange={(e) => setTransferReason(e.target.value)}
                        placeholder="Inter-departmental faculty transfer..."
                        className="w-full px-2 py-1.5 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </div>
                    <button
                      type="submit"
                      disabled={busy || transferReason.trim().length < 5}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
                    >
                      Transfer Department
                    </button>
                  </form>
                )}
              </div>

              {canViewHistory && (
                <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
                  <div className="flex items-center gap-1.5 text-xs font-bold">
                    <History className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Append-Only Employment History ({selectedEmpHistory.length})</span>
                  </div>
                  <div className="space-y-1.5">
                    {selectedEmpHistory.map((h) => (
                      <div
                        key={h.id}
                        className="flex flex-wrap items-center justify-between gap-2 text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none"
                      >
                        <div>
                          <HrBadge label={h.event_type} tone="info" />{" "}
                          <span className="font-semibold">Effective {h.effective_date}</span>
                          {h.reason && <span className="text-[var(--campus-muted)]"> — {h.reason}</span>}
                        </div>
                        <span className="text-[11px] text-[var(--campus-muted)]">
                          {h.actor_name ?? "System"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: Faculty Profiles */}
      {!loading && resolvedTab === "faculty" && (
        <div className="space-y-4">
          {canManageFac && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                runAction("Save faculty profile", async () => {
                  if (fpEditingId) {
                    const updated = await updateHrFacultyProfile(fpEditingId, {
                      academic_rank: fpRank,
                      highest_qualification: fpQual || null,
                      specialization: fpSpec || null,
                      research_interests: fpResearch || null,
                      professional_bio: fpBio || null,
                      faculty_status: fpStatus,
                      is_eligible_for_teaching: fpEligibleTeaching,
                    });
                    setFpEditingId(null);
                    setFeedbackMsg(`Updated faculty profile for ${updated.full_name}.`);
                  } else {
                    const created = await createHrFacultyProfile({
                      employee_id: fpEmpId,
                      academic_rank: fpRank,
                      highest_qualification: fpQual || undefined,
                      specialization: fpSpec || undefined,
                      research_interests: fpResearch || undefined,
                      professional_bio: fpBio || undefined,
                      faculty_status: fpStatus,
                      is_eligible_for_teaching: fpEligibleTeaching,
                    });
                    setFpEmpId("");
                    setFeedbackMsg(`Created faculty profile for ${created.full_name}.`);
                  }
                  setFpQual("");
                  setFpSpec("");
                  setFpResearch("");
                  setFpBio("");
                });
              }}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <div className="flex items-center justify-between">
                <div className="text-xs font-bold">
                  {fpEditingId ? "Edit Faculty Academic Profile" : "Create Faculty Profile"}
                </div>
                {fpEditingId && (
                  <button
                    type="button"
                    onClick={() => {
                      setFpEditingId(null);
                      setFpQual("");
                      setFpSpec("");
                      setFpResearch("");
                      setFpBio("");
                    }}
                    className="text-xs underline cursor-pointer"
                  >
                    Switch to Create
                  </button>
                )}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                {!fpEditingId && (
                  <div>
                    <label htmlFor="fp-emp-sel" className="block text-[11px] font-semibold mb-1">
                      Faculty Employee
                    </label>
                    <select
                      id="fp-emp-sel"
                      required
                      value={fpEmpId}
                      onChange={(e) => setFpEmpId(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select faculty employee...</option>
                      {employeesWithoutFacultyProfile.map((e) => (
                        <option key={e.id} value={e.id}>
                          {e.employee_number} — {e.full_name} ({e.department_code})
                        </option>
                      ))}
                    </select>
                  </div>
                )}
                <div>
                  <label htmlFor="fp-rank" className="block text-[11px] font-semibold mb-1">
                    Academic Rank
                  </label>
                  <select
                    id="fp-rank"
                    value={fpRank}
                    onChange={(e) => setFpRank(e.target.value as AcademicRank)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="professor">Professor</option>
                    <option value="associate_professor">Associate Professor</option>
                    <option value="assistant_professor">Assistant Professor</option>
                    <option value="lecturer">Lecturer</option>
                    <option value="visiting_faculty">Visiting Faculty</option>
                    <option value="emeritus">Emeritus</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="fp-status" className="block text-[11px] font-semibold mb-1">
                    Faculty Status
                  </label>
                  <select
                    id="fp-status"
                    value={fpStatus}
                    onChange={(e) => setFpStatus(e.target.value as FacultyStatus)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="active">Active</option>
                    <option value="on_leave">On Leave</option>
                    <option value="inactive">Inactive</option>
                    <option value="retired">Retired</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="fp-qual" className="block text-[11px] font-semibold mb-1">
                    Highest Qualification
                  </label>
                  <input
                    id="fp-qual"
                    value={fpQual}
                    onChange={(e) => setFpQual(e.target.value)}
                    placeholder="Ph.D. Computer Science"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fp-spec" className="block text-[11px] font-semibold mb-1">
                    Specialization
                  </label>
                  <input
                    id="fp-spec"
                    value={fpSpec}
                    onChange={(e) => setFpSpec(e.target.value)}
                    placeholder="Distributed Systems & Databases"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
                <div>
                  <label htmlFor="fp-res" className="block text-[11px] font-semibold mb-1">
                    Research Interests
                  </label>
                  <input
                    id="fp-res"
                    value={fpResearch}
                    onChange={(e) => setFpResearch(e.target.value)}
                    placeholder="Fault-tolerant systems, ML"
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </div>
              </div>
              <div>
                <label htmlFor="fp-bio" className="block text-[11px] font-semibold mb-1">
                  Professional Biography
                </label>
                <textarea
                  id="fp-bio"
                  rows={2}
                  value={fpBio}
                  onChange={(e) => setFpBio(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="inline-flex items-center gap-2 text-xs font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={fpEligibleTeaching}
                    onChange={(e) => setFpEligibleTeaching(e.target.checked)}
                  />
                  Eligible for academic teaching &amp; exam invigilation assignments
                </label>
                <button
                  type="submit"
                  disabled={busy || (!fpEditingId && !fpEmpId)}
                  className="px-3.5 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1E52C8] cursor-pointer disabled:opacity-50"
                >
                  {fpEditingId ? "Update Faculty Profile" : "Save Faculty Profile"}
                </button>
              </div>
            </form>
          )}

          {/* Faculty Filter Bar */}
          <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-3 gap-2">
            <div>
              <label htmlFor="fp-filter-search" className="block text-[11px] font-semibold mb-1">
                Search Faculty
              </label>
              <input
                id="fp-filter-search"
                value={facSearch}
                onChange={(e) => setFacSearch(e.target.value)}
                placeholder="Name, EMP code, specialization..."
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="fp-filter-dept" className="block text-[11px] font-semibold mb-1">
                Department
              </label>
              <select
                id="fp-filter-dept"
                value={facDeptFilter}
                onChange={(e) => setFacDeptFilter(e.target.value)}
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All accessible departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="fp-filter-status" className="block text-[11px] font-semibold mb-1">
                Faculty Status
              </label>
              <select
                id="fp-filter-status"
                value={facStatusFilter}
                onChange={(e) => setFacStatusFilter(e.target.value as FacultyStatus | "")}
                className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All statuses</option>
                <option value="active">Active</option>
                <option value="on_leave">On Leave</option>
                <option value="inactive">Inactive</option>
                <option value="retired">Retired</option>
              </select>
            </div>
          </div>

          {facultyList.length === 0 ? (
            <EmptyState
              title="No Faculty Profiles Found"
              description="Faculty profiles appear here once faculty employees are onboarded."
            />
          ) : (
            <div className="space-y-2">
              {facultyList.map((fp) => (
                <div
                  key={fp.id}
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-start justify-between gap-3"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className="font-mono font-bold">{fp.employee_number}</span>
                      <span className="font-bold">{fp.full_name}</span>
                      <HrBadge label={fp.faculty_status} tone={facultyTone(fp.faculty_status)} />
                      <HrBadge label={fp.academic_rank.replace(/_/g, " ")} tone="info" />
                      {fp.is_eligible_for_teaching &&
                      fp.faculty_status === "active" &&
                      fp.employment_status === "active" ? (
                        <HrBadge label="Teaching Eligible" tone="success" />
                      ) : (
                        <HrBadge label="Not Teaching Eligible" tone="warn" />
                      )}
                    </div>
                    <div className="text-[11px] text-[var(--campus-muted)]">
                      {fp.department_code} — {fp.department_name}
                      {fp.highest_qualification ? ` · ${fp.highest_qualification}` : ""}
                      {fp.specialization ? ` · Specialization: ${fp.specialization}` : ""}
                    </div>
                  </div>
                  {canManageFac && (
                    <button
                      type="button"
                      onClick={() => {
                        setFpEditingId(fp.id);
                        setFpRank(fp.academic_rank);
                        setFpStatus(fp.faculty_status);
                        setFpQual(fp.highest_qualification ?? "");
                        setFpSpec(fp.specialization ?? "");
                        setFpResearch(fp.research_interests ?? "");
                        setFpBio(fp.professional_bio ?? "");
                        setFpEligibleTeaching(fp.is_eligible_for_teaching);
                      }}
                      className="px-2.5 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold cursor-pointer"
                    >
                      Edit Faculty Profile
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 4: Faculty Self-Service Profile (`hr.self.view`) */}
      {!loading && resolvedTab === "self" && (
        <div className="space-y-4">
          {!myProfile?.employee ? (
            <EmptyState
              title="No Linked Employee Record"
              description="Your university account is not yet linked to an HR employee profile. Contact HR Administration if this is unexpected."
            />
          ) : (
            <div className="space-y-3">
              <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
                <div className="flex flex-wrap items-center gap-2 text-sm font-bold">
                  <span className="font-mono">{myProfile.employee.employee_number}</span>
                  <span>{myProfile.employee.full_name}</span>
                  <HrBadge
                    label={myProfile.employee.employment_status}
                    tone={employmentTone(myProfile.employee.employment_status)}
                  />
                </div>
                <div className="text-xs text-[var(--campus-muted)]">
                  {myProfile.employee.designation} · {myProfile.employee.job_title} ·{" "}
                  {myProfile.employee.department_code} ({myProfile.employee.department_name}) · Joined{" "}
                  {myProfile.employee.joining_date}
                </div>
                {myProfile.employee.faculty_profile && (
                  <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs space-y-1">
                    <div className="font-bold">
                      Academic Rank: {myProfile.employee.faculty_profile.academic_rank.replace(/_/g, " ")}
                    </div>
                    {myProfile.employee.faculty_profile.highest_qualification && (
                      <div>Qualification: {myProfile.employee.faculty_profile.highest_qualification}</div>
                    )}
                    {myProfile.employee.faculty_profile.specialization && (
                      <div>Specialization: {myProfile.employee.faculty_profile.specialization}</div>
                    )}
                  </div>
                )}
              </div>

              <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
                <h3 className="text-xs font-bold">My Employment History ({myProfile.history.length})</h3>
                {myProfile.history.map((h) => (
                  <div
                    key={h.id}
                    className="flex flex-wrap items-center justify-between gap-2 text-xs py-1.5 border-b border-[var(--campus-border)] last:border-none"
                  >
                    <div>
                      <HrBadge label={h.event_type} tone="info" />{" "}
                      <span className="font-semibold">Effective {h.effective_date}</span>
                      {h.reason && <span className="text-[var(--campus-muted)]"> — {h.reason}</span>}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
