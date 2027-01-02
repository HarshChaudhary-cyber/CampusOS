"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import {
  assignServiceRequest,
  createMyServiceRequest,
  createServiceCategory,
  fetchMyServiceRequestDetail,
  fetchMyServiceRequests,
  fetchServiceAssignees,
  fetchServiceCategories,
  fetchServiceDepartments,
  fetchStaffServiceRequestDetail,
  fetchStaffServiceRequests,
  fetchStudentServicesAuditEvents,
  fetchStudentServicesSummary,
  formatStudentServicesApiError,
  postMyServiceMessage,
  postStaffServiceMessage,
  reopenMyServiceRequest,
  transitionServiceRequest,
  updateServiceCategory,
  withdrawMyServiceRequest,
} from "@/lib/student-services-client";
import { StaffSupportViews } from "@/apps/student-services/StaffSupportViews";
import { StudentSupportViews } from "@/apps/student-services/StudentSupportViews";
import {
  ServiceAssigneeCandidateItem,
  ServiceAuditEventItem,
  ServiceCategoryItem,
  ServiceDepartmentOptionItem,
  ServiceRequestDetailResponse,
  ServiceRequestItem,
  ServiceRequestStatus,
  StudentServicesSummaryResponse,
} from "@/types/api";

type StudentServicesTab =
  | "my_requests"
  | "submit"
  | "overview"
  | "queue"
  | "categories"
  | "audit";

export function StudentServicesApp() {
  const { user, hasPermission } = useAuth();

  const canSelfView = hasPermission("student_service.self.view");
  const canSelfCreate = hasPermission("student_service.self.create");
  const canSelfUpdate = hasPermission("student_service.self.update");
  const canViewCategories = hasPermission("student_service.category.view");
  const canManageCategories = hasPermission("student_service.category.manage");
  const canViewQueue = hasPermission("student_service.request.view");
  const canAssign = hasPermission("student_service.request.assign");
  const canManageRequests = hasPermission("student_service.request.manage");
  const canRespond = hasPermission("student_service.request.respond");
  const canInternalNote = hasPermission("student_service.request.internal_note");
  const canViewReport = hasPermission("student_service.report.view");
  const canViewAudit = canViewReport && hasPermission("audit.view");

  const isStaffMode = canViewQueue || canViewReport || canManageCategories;
  const hasAnyAccess = canSelfView || isStaffMode;

  const availableTabs = useMemo(() => {
    const tabs: Array<{ id: StudentServicesTab; label: string }> = [];
    if (isStaffMode) {
      if (canViewReport) tabs.push({ id: "overview", label: "Workload Overview" });
      if (canViewQueue) tabs.push({ id: "queue", label: "Support Queue" });
      if (canViewCategories || canManageCategories) {
        tabs.push({ id: "categories", label: "Service Categories" });
      }
      if (canViewAudit) tabs.push({ id: "audit", label: "Audit Trail" });
    }
    if (canSelfView) {
      tabs.push({ id: "my_requests", label: "My Requests" });
      if (canSelfCreate) {
        tabs.push({ id: "submit", label: "Submit Request" });
      }
    }
    return tabs;
  }, [
    isStaffMode,
    canViewReport,
    canViewAudit,
    canViewQueue,
    canViewCategories,
    canManageCategories,
    canSelfView,
    canSelfCreate,
  ]);

  const [activeTab, setActiveTab] = useState<StudentServicesTab>(
    isStaffMode ? (canViewQueue ? "queue" : "overview") : "my_requests"
  );

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [departments, setDepartments] = useState<ServiceDepartmentOptionItem[]>([]);
  const [categories, setCategories] = useState<ServiceCategoryItem[]>([]);
  const [myRequests, setMyRequests] = useState<ServiceRequestItem[]>([]);
  const [myStatusFilter, setMyStatusFilter] = useState("");
  const [myDetail, setMyDetail] = useState<ServiceRequestDetailResponse | null>(null);

  const [staffRequests, setStaffRequests] = useState<ServiceRequestItem[]>([]);
  const [staffDetail, setStaffDetail] = useState<ServiceRequestDetailResponse | null>(null);
  const [assignees, setAssignees] = useState<ServiceAssigneeCandidateItem[]>([]);
  const [summary, setSummary] = useState<StudentServicesSummaryResponse | null>(null);
  const [auditEvents, setAuditEvents] = useState<ServiceAuditEventItem[]>([]);
  const [staffFilters, setStaffFilters] = useState({
    status: "",
    category_id: "",
    priority: "",
    unassigned_only: false,
    search: "",
  });

  const contextKey = getInstitutionScopeKey(user);
  const prevContextKeyRef = useRef(contextKey);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const hasInstitution = Boolean(user?.tenant_id);
  const refreshSeq = useRef(0);
  const myDetailIdRef = useRef<string | null>(null);
  const staffDetailIdRef = useRef<string | null>(null);
  const staffDeptIdRef = useRef<string | undefined>(undefined);
  myDetailIdRef.current = myDetail?.request.id ?? null;
  staffDetailIdRef.current = staffDetail?.request.id ?? null;
  staffDeptIdRef.current = staffDetail?.request.department_id ?? undefined;

  useEffect(() => {
    if (prevContextKeyRef.current === contextKey) return;
    const hadInstitution = !prevContextKeyRef.current.endsWith(":none:none");
    prevContextKeyRef.current = contextKey;
    if (!hadInstitution) return;
    refreshSeq.current += 1;
    setBusy(false);
    setErrorMsg(null);
    setStatusMsg(null);
    setDepartments([]);
    setCategories([]);
    setMyRequests([]);
    setMyStatusFilter("");
    setMyDetail(null);
    setStaffRequests([]);
    setStaffDetail(null);
    setAssignees([]);
    setSummary(null);
    setAuditEvents([]);
    setStaffFilters({
      status: "",
      category_id: "",
      priority: "",
      unassigned_only: false,
      search: "",
    });
    myDetailIdRef.current = null;
    staffDetailIdRef.current = null;
    staffDeptIdRef.current = undefined;
  }, [contextKey]);

  useEffect(() => {
    const firstTab = availableTabs[0];
    if (firstTab && !availableTabs.some((t) => t.id === activeTab)) {
      setActiveTab(firstTab.id);
    }
  }, [availableTabs, activeTab]);

  const loadWorkspace = useCallback(async () => {
    const seq = ++refreshSeq.current;
    const expectedScope = contextKey;
    if (!hasInstitution || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const tasks: Promise<void>[] = [];
      if (canViewCategories || canSelfView) {
        tasks.push(
          fetchServiceCategories({ include_inactive: isStaffMode, limit: 100 }).then((res) => {
            if (seq === refreshSeq.current && scopeKeyRef.current === expectedScope) setCategories(res.items);
          })
        );
      }
      if (canSelfView) {
        tasks.push(
          fetchMyServiceRequests({
            status: (myStatusFilter || undefined) as ServiceRequestStatus | undefined,
            limit: 100,
          }).then(async (res) => {
            if (seq !== refreshSeq.current) return;
            setMyRequests(res.items);
            const currentId = myDetailIdRef.current;
            const firstItem = res.items[0];
            if (currentId && res.items.some((r) => r.id === currentId)) {
              const updated = await fetchMyServiceRequestDetail(currentId);
              if (seq === refreshSeq.current) setMyDetail(updated);
            } else if (firstItem && !currentId) {
              const first = await fetchMyServiceRequestDetail(firstItem.id);
              if (seq === refreshSeq.current) setMyDetail(first);
            } else if (res.items.length === 0) {
              if (seq === refreshSeq.current) setMyDetail(null);
            }
          })
        );
      }
      if (isStaffMode) {
        tasks.push(
          fetchServiceDepartments().then((depts) => {
            if (seq === refreshSeq.current) setDepartments(depts);
          })
        );
      }
      if (canViewQueue) {
        tasks.push(
          fetchStaffServiceRequests({
            status: (staffFilters.status || undefined) as ServiceRequestStatus | undefined,
            category_id: staffFilters.category_id || undefined,
            priority: (staffFilters.priority || undefined) as
              | "low"
              | "normal"
              | "high"
              | "urgent"
              | undefined,
            unassigned_only: staffFilters.unassigned_only || undefined,
            search: staffFilters.search || undefined,
            limit: 100,
          }).then(async (res) => {
            if (seq !== refreshSeq.current) return;
            setStaffRequests(res.items);
            const currentId = staffDetailIdRef.current;
            const firstItem = res.items[0];
            if (currentId && res.items.some((r) => r.id === currentId)) {
              const updated = await fetchStaffServiceRequestDetail(currentId);
              if (seq === refreshSeq.current) setStaffDetail(updated);
            } else if (firstItem && !currentId) {
              const first = await fetchStaffServiceRequestDetail(firstItem.id);
              if (seq === refreshSeq.current) setStaffDetail(first);
            } else if (res.items.length === 0) {
              if (seq === refreshSeq.current) setStaffDetail(null);
            }
          })
        );
      }
      if (canAssign) {
        tasks.push(
          fetchServiceAssignees(staffDeptIdRef.current).then((cands) => {
            if (seq === refreshSeq.current) setAssignees(cands);
          })
        );
      }
      if (canViewReport) {
        tasks.push(
          fetchStudentServicesSummary().then((s) => {
            if (seq === refreshSeq.current) setSummary(s);
          })
        );
      }
      if (canViewAudit) {
        tasks.push(
          fetchStudentServicesAuditEvents({ limit: 50 }).then((a) => {
            if (seq === refreshSeq.current) setAuditEvents(a.items);
          })
        );
      }
      await Promise.all(tasks);
    } catch (err) {
      if (seq === refreshSeq.current) {
        setErrorMsg(formatStudentServicesApiError(err, "Unable to load Student Services data."));
      }
    } finally {
      if (seq === refreshSeq.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    hasInstitution,
    hasAnyAccess,
    canViewCategories,
    canSelfView,
    isStaffMode,
    myStatusFilter,
    canViewQueue,
    staffFilters.status,
    staffFilters.category_id,
    staffFilters.priority,
    staffFilters.unassigned_only,
    staffFilters.search,
    canAssign,
    canViewReport,
    canViewAudit,
  ]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  const executeMutation = async (fallbackMsg: string, action: () => Promise<string>) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const msg = await action();
      setStatusMsg(msg);
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatStudentServicesApiError(err, fallbackMsg));
    } finally {
      setBusy(false);
    }
  };

  if (!user) {
    return (
      <AccessDeniedState
        title="Sign in required"
        detail="Authenticate with your university account to access Student Services & Support."
      />
    );
  }

  if (!hasInstitution) {
    return (
      <EmptyState
        title="No Active Institution Selected"
        description="Select an active university in the System Bar to access Student Services & Support."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Student Services access not granted"
        detail="Your active institutional role does not hold student service permissions."
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-base font-bold text-slate-900 dark:text-slate-100">
            Student Services & Support
          </h1>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Tenant-isolated student helpdesk, triage routing, and auditable resolution workflows
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadWorkspace()}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white/80 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-white disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {availableTabs.length > 0 ? (
        <div className="flex flex-wrap gap-1.5 border-b border-slate-200/70 pb-2 dark:border-slate-800">
          {availableTabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                activeTab === tab.id
                  ? "bg-slate-900 text-white dark:bg-sky-500 dark:text-slate-950"
                  : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      ) : (
        <EmptyState
          title="No workspace sections available"
          description="Your account has no Student Services workspace sections enabled."
        />
      )}

      {errorMsg ? <ErrorState title="Action could not be completed" detail={errorMsg} /> : null}
      {statusMsg ? (
        <div
          role="status"
          className="rounded-xl border border-emerald-200 bg-emerald-50/90 px-3.5 py-2 text-xs font-medium text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950/60 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      ) : null}

      {loading && categories.length === 0 && myRequests.length === 0 && staffRequests.length === 0 ? (
        <LoadingState label="Loading Student Services workspace..." />
      ) : activeTab === "my_requests" || activeTab === "submit" ? (
        <StudentSupportViews
          section={activeTab}
          canCreate={canSelfCreate}
          canUpdate={canSelfUpdate}
          busy={busy}
          categories={categories}
          myRequests={myRequests}
          selectedDetail={myDetail}
          statusFilter={myStatusFilter}
          onStatusFilterChange={setMyStatusFilter}
          onSelectRequest={(reqId) => {
            void fetchMyServiceRequestDetail(reqId)
              .then(setMyDetail)
              .catch((err) =>
                setErrorMsg(formatStudentServicesApiError(err, "Unable to load request detail."))
              );
          }}
          onCreateRequest={(payload) =>
            void executeMutation("Unable to submit request.", async () => {
              const created = await createMyServiceRequest(payload);
              const detail = await fetchMyServiceRequestDetail(created.id);
              setMyDetail(detail);
              setActiveTab("my_requests");
              return `Submitted support request ${created.request_number}.`;
            })
          }
          onSendMessage={(requestId, body) =>
            void executeMutation("Unable to post reply.", async () => {
              const detail = await postMyServiceMessage(requestId, { body });
              setMyDetail(detail);
              return `Posted reply on ${detail.request.request_number}.`;
            })
          }
          onWithdrawRequest={(requestId, requestNumber, reason) =>
            void executeMutation("Unable to withdraw request.", async () => {
              await withdrawMyServiceRequest(requestId, { reason: reason || null });
              const detail = await fetchMyServiceRequestDetail(requestId);
              setMyDetail(detail);
              return `Withdrew request ${requestNumber}.`;
            })
          }
          onReopenRequest={(requestId, requestNumber, reason) =>
            void executeMutation("Unable to reopen request.", async () => {
              await reopenMyServiceRequest(requestId, { reason });
              const detail = await fetchMyServiceRequestDetail(requestId);
              setMyDetail(detail);
              return `Reopened request ${requestNumber}.`;
            })
          }
        />
      ) : (
        <StaffSupportViews
          section={
            activeTab === "overview"
              ? "overview"
              : activeTab === "categories"
                ? "categories"
                : activeTab === "audit"
                  ? "audit"
                  : "queue"
          }
          busy={busy}
          canManageCategories={canManageCategories}
          canAssign={canAssign}
          canManageRequests={canManageRequests}
          canRespond={canRespond}
          canInternalNote={canInternalNote}
          departments={departments}
          categories={categories}
          requests={staffRequests}
          selectedDetail={staffDetail}
          assignees={assignees}
          summary={summary}
          auditEvents={auditEvents}
          filters={staffFilters}
          onFiltersChange={setStaffFilters}
          onSelectRequest={(reqId) => {
            void fetchStaffServiceRequestDetail(reqId)
              .then((detail) => {
                setStaffDetail(detail);
                if (canAssign) {
                  void fetchServiceAssignees(detail.request.department_id ?? undefined).then(
                    setAssignees
                  );
                }
              })
              .catch((err) =>
                setErrorMsg(formatStudentServicesApiError(err, "Unable to load request detail."))
              );
          }}
          onLoadAssignees={(deptId) => {
            if (!canAssign) return;
            void fetchServiceAssignees(deptId ?? undefined)
              .then(setAssignees)
              .catch((err) =>
                setErrorMsg(formatStudentServicesApiError(err, "Unable to load eligible staff."))
              );
          }}
          onAssignRequest={(requestId, payload) =>
            void executeMutation("Unable to assign request.", async () => {
              const updated = await assignServiceRequest(requestId, payload);
              const detail = await fetchStaffServiceRequestDetail(requestId);
              setStaffDetail(detail);
              return `Updated assignment for ${updated.request_number}.`;
            })
          }
          onTransitionRequest={(requestId, requestNumber, payload) =>
            void executeMutation("Unable to update request status.", async () => {
              const updated = await transitionServiceRequest(requestId, payload);
              const detail = await fetchStaffServiceRequestDetail(requestId);
              setStaffDetail(detail);
              return `Request ${requestNumber} transitioned to ${updated.status}.`;
            })
          }
          onPostMessage={(requestId, visibility, body) =>
            void executeMutation("Unable to post staff message.", async () => {
              const detail = await postStaffServiceMessage(requestId, { visibility, body });
              setStaffDetail(detail);
              return visibility === "internal_note"
                ? `Added internal staff note to ${detail.request.request_number}.`
                : `Posted public response to ${detail.request.request_number}.`;
            })
          }
          onCreateCategory={(payload) =>
            void executeMutation("Unable to create category.", async () => {
              const created = await createServiceCategory(payload);
              return `Created category ${created.name} (${created.code}).`;
            })
          }
          onToggleCategoryStatus={(cat) =>
            void executeMutation("Unable to update category.", async () => {
              const nextStatus = cat.status === "active" ? "inactive" : "active";
              await updateServiceCategory(cat.id, { status: nextStatus });
              return `Updated category ${cat.code} to ${nextStatus}.`;
            })
          }
        />
      )}
    </div>
  );
}
