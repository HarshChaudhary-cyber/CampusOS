"use client";

import React, { useEffect, useState } from "react";
import { FolderCog, Lock, MessageSquare, ShieldCheck, UserCheck } from "lucide-react";
import { EmptyState } from "@/components/ui/StatusStates";
import { PRIORITY_BADGE, STATUS_BADGE } from "@/apps/student-services/StudentSupportViews";
import {
  ServiceAssigneeCandidateItem,
  ServiceAuditEventItem,
  ServiceCategoryItem,
  ServiceDepartmentOptionItem,
  ServiceMessageVisibility,
  ServiceRequestDetailResponse,
  ServiceRequestItem,
  ServiceRequestPriority,
  StudentServicesSummaryResponse,
} from "@/types/api";

interface StaffSupportViewsProps {
  section: "overview" | "queue" | "categories" | "audit";
  busy: boolean;
  canManageCategories: boolean;
  canAssign: boolean;
  canManageRequests: boolean;
  canRespond: boolean;
  canInternalNote: boolean;
  departments: ServiceDepartmentOptionItem[];
  categories: ServiceCategoryItem[];
  requests: ServiceRequestItem[];
  selectedDetail: ServiceRequestDetailResponse | null;
  assignees: ServiceAssigneeCandidateItem[];
  summary: StudentServicesSummaryResponse | null;
  auditEvents: ServiceAuditEventItem[];
  filters: {
    status: string;
    category_id: string;
    priority: string;
    unassigned_only: boolean;
    search: string;
  };
  onFiltersChange: (next: {
    status: string;
    category_id: string;
    priority: string;
    unassigned_only: boolean;
    search: string;
  }) => void;
  onSelectRequest: (requestId: string) => void;
  onLoadAssignees: (departmentId?: string | null) => void;
  onAssignRequest: (
    requestId: string,
    payload: {
      department_id?: string | null;
      clear_department?: boolean;
      assigned_to_user_id?: string | null;
      unassign_staff?: boolean;
      reason: string;
    }
  ) => void;
  onTransitionRequest: (
    requestId: string,
    requestNumber: string,
    payload: {
      target_status:
        | "triaged"
        | "in_progress"
        | "waiting_for_student"
        | "resolved"
        | "closed"
        | "cancelled";
      priority?: ServiceRequestPriority;
      resolution_summary?: string | null;
      reason?: string | null;
      student_visible_reason?: string | null;
    }
  ) => void;
  onPostMessage: (requestId: string, visibility: ServiceMessageVisibility, body: string) => void;
  onCreateCategory: (payload: {
    code: string;
    name: string;
    description?: string | null;
    department_id?: string | null;
    default_priority?: ServiceRequestPriority;
    display_order?: number;
  }) => void;
  onToggleCategoryStatus: (cat: ServiceCategoryItem) => void;
}

const TARGET_STATUS_OPTIONS: Array<
  "triaged" | "in_progress" | "waiting_for_student" | "resolved" | "closed" | "cancelled"
> = ["triaged", "in_progress", "waiting_for_student", "resolved", "closed", "cancelled"];

export function StaffSupportViews({
  section,
  busy,
  canManageCategories,
  canAssign,
  canManageRequests,
  canRespond,
  canInternalNote,
  departments,
  categories,
  requests,
  selectedDetail,
  assignees,
  summary,
  auditEvents,
  filters,
  onFiltersChange,
  onSelectRequest,
  onLoadAssignees,
  onAssignRequest,
  onTransitionRequest,
  onPostMessage,
  onCreateCategory,
  onToggleCategoryStatus,
}: StaffSupportViewsProps) {
  const [assignDeptId, setAssignDeptId] = useState("");
  const [assignUserId, setAssignUserId] = useState("");
  const [assignReason, setAssignReason] = useState("");

  const [targetStatus, setTargetStatus] = useState<
    "triaged" | "in_progress" | "waiting_for_student" | "resolved" | "closed" | "cancelled"
  >("triaged");
  const [transitionPriority, setTransitionPriority] = useState<ServiceRequestPriority>("normal");
  const [resolutionSummary, setResolutionSummary] = useState("");
  const [transitionReason, setTransitionReason] = useState("");
  const [studentVisibleReason, setStudentVisibleReason] = useState("");

  const [msgVisibility, setMsgVisibility] = useState<ServiceMessageVisibility>("public");
  const [msgBody, setMsgBody] = useState("");

  const [catCode, setCatCode] = useState("");
  const [catName, setCatName] = useState("");
  const [catDesc, setCatDesc] = useState("");
  const [catDeptId, setCatDeptId] = useState("");
  const [catPriority, setCatPriority] = useState<ServiceRequestPriority>("normal");

  const activeReqId = selectedDetail?.request.id ?? "";
  const activeReqDept = selectedDetail?.request.department_id ?? "";
  const activeReqAssignee = selectedDetail?.request.assigned_to_user_id ?? "";
  const activeReqPriority = selectedDetail?.request.priority ?? "normal";

  useEffect(() => {
    setAssignDeptId(activeReqDept);
    setAssignUserId(activeReqAssignee);
    setTransitionPriority(activeReqPriority);
  }, [activeReqId, activeReqDept, activeReqAssignee, activeReqPriority]);

  if (section === "overview") {
    return (
      <div className="space-y-4">
        {!summary ? (
          <EmptyState
            title="Workload report unavailable"
            description="Your role does not have summary reporting permissions or no summary data is available yet."
          />
        ) : (
          <>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <div className="glass-panel rounded-xl p-3">
                <p className="text-[11px] text-slate-600 dark:text-slate-300">
                  Total Requests
                </p>
                <p className="mt-1 text-lg font-bold text-slate-900 dark:text-slate-100">
                  {summary.total_requests}
                </p>
              </div>
              <div className="glass-panel rounded-xl p-3">
                <p className="text-[11px] text-slate-600 dark:text-slate-300">Unassigned Active</p>
                <p className="mt-1 text-lg font-bold text-amber-600 dark:text-amber-300">
                  {summary.unassigned_active_count}
                </p>
              </div>
              <div className="glass-panel rounded-xl p-3">
                <p className="text-[11px] text-slate-600 dark:text-slate-300">Urgent Active</p>
                <p className="mt-1 text-lg font-bold text-rose-600 dark:text-rose-300">
                  {summary.urgent_active_count}
                </p>
              </div>
              <div className="glass-panel rounded-xl p-3">
                <p className="text-[11px] text-slate-600 dark:text-slate-300">Resolved / Closed</p>
                <p className="mt-1 text-lg font-bold text-emerald-600 dark:text-emerald-300">
                  {summary.resolved_count + summary.closed_count}
                </p>
              </div>
            </div>

            <div className="glass-panel rounded-xl p-4 space-y-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                Breakdown by Service Category
              </h3>
              {summary.category_breakdown.length === 0 ? (
                <p className="text-xs text-slate-600 dark:text-slate-300">
                  No category workload recorded yet.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 dark:border-slate-800 text-slate-600 dark:text-slate-300">
                        <th className="py-2 pr-3">Category</th>
                        <th className="py-2 pr-3">Total Requests</th>
                        <th className="py-2">Active Open</th>
                      </tr>
                    </thead>
                    <tbody>
                      {summary.category_breakdown.map((row) => (
                        <tr
                          key={row.category_id}
                          className="border-b border-slate-100 dark:border-slate-900"
                        >
                          <td className="py-2 pr-3 font-medium">
                            {row.category_name}{" "}
                            <span className="font-mono text-[11px] text-slate-400">
                              ({row.category_code})
                            </span>
                          </td>
                          <td className="py-2 pr-3">{row.total_requests}</td>
                          <td className="py-2">{row.open_requests}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </>
        )}
      </div>
    );
  }

  if (section === "categories") {
    return (
      <div className="space-y-4">
        {canManageCategories ? (
          <form
            className="glass-panel rounded-xl p-4 space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              onCreateCategory({
                code: catCode,
                name: catName,
                description: catDesc || null,
                department_id: catDeptId || null,
                default_priority: catPriority,
                display_order: categories.length + 1,
              });
              setCatCode("");
              setCatName("");
              setCatDesc("");
            }}
          >
            <div className="flex items-center gap-2">
              <FolderCog className="h-4 w-4 text-sky-600" aria-hidden="true" />
              <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
                Create Service Category
              </h2>
            </div>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-4">
              <input
                aria-label="Category Code"
                required
                value={catCode}
                onChange={(e) => setCatCode(e.target.value)}
                placeholder="Code (e.g. BONAFIDE)"
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
              />
              <input
                aria-label="Category Name"
                required
                value={catName}
                onChange={(e) => setCatName(e.target.value)}
                placeholder="Display Name"
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
              />
              <select
                aria-label="Responsible Department"
                value={catDeptId}
                onChange={(e) => setCatDeptId(e.target.value)}
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
              >
                <option value="">Central Student Services (No Dept)</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.code})
                  </option>
                ))}
              </select>
              <select
                aria-label="Default Priority"
                value={catPriority}
                onChange={(e) => setCatPriority(e.target.value as ServiceRequestPriority)}
                className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
              >
                <option value="low">Low</option>
                <option value="normal">Normal</option>
                <option value="high">High</option>
                <option value="urgent">Urgent</option>
              </select>
            </div>
            <input
              aria-label="Category Description"
              value={catDesc}
              onChange={(e) => setCatDesc(e.target.value)}
              placeholder="Optional description or intake guidance for students"
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
            />
            <button
              type="submit"
              disabled={busy}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950"
            >
              Add Category
            </button>
          </form>
        ) : null}

        <div className="glass-panel rounded-xl p-4 space-y-2">
          <h3 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Service Categories ({categories.length})
          </h3>
          {categories.length === 0 ? (
            <EmptyState
              title="No categories configured"
              description="Create your first service category above so students can submit structured requests."
            />
          ) : (
            <div className="space-y-2">
              {categories.map((cat) => (
                <div
                  key={cat.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200/70 bg-white/70 p-3 text-xs dark:border-slate-800 dark:bg-slate-900/60"
                >
                  <div>
                    <p className="font-semibold text-slate-900 dark:text-slate-100">
                      {cat.name}{" "}
                      <span className="font-mono text-[11px] text-slate-600 dark:text-slate-300">
                        [{cat.code}]
                      </span>
                    </p>
                    <p className="text-[11px] text-slate-600 dark:text-slate-300">
                      Team: {cat.department_name ?? "Central Student Services"} • Default priority:{" "}
                      {cat.default_priority} • Status: {cat.status}
                    </p>
                  </div>
                  {canManageCategories ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onToggleCategoryStatus(cat)}
                      className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-medium hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800"
                    >
                      {cat.status === "active" ? "Deactivate" : "Reactivate"}
                    </button>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  if (section === "audit") {
    return (
      <div className="glass-panel rounded-xl p-4 space-y-3">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Student Services Audit Trail ({auditEvents.length})
          </h2>
        </div>
        {auditEvents.length === 0 ? (
          <EmptyState
            title="No audit events found"
            description="Lifecycle actions, assignments, and category updates appear here."
          />
        ) : (
          <div className="space-y-2 max-h-96 overflow-y-auto">
            {auditEvents.map((ev) => (
              <div
                key={ev.id}
                className="rounded-lg border border-slate-200/70 bg-white/60 p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900/50"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold text-slate-800 dark:text-slate-200">
                    {ev.action}
                  </span>
                  <span className="text-[11px] text-slate-600 dark:text-slate-300">
                    {new Date(ev.created_at).toLocaleString()}
                  </span>
                </div>
                <p className="mt-0.5 text-[11px] text-slate-600 dark:text-slate-300">
                  Actor: {ev.actor_name ?? ev.actor_user_id ?? "system"}
                  {ev.reason ? ` • Reason: ${ev.reason}` : ""}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <div className="glass-panel rounded-xl p-4 space-y-3 lg:col-span-5">
        <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
          Service Queue ({requests.length})
        </h2>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <input
            aria-label="Search Queue"
            value={filters.search}
            onChange={(e) => onFiltersChange({ ...filters, search: e.target.value })}
            placeholder="Search request # or subject"
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs sm:col-span-2 dark:border-slate-700 dark:bg-slate-900"
          />
          <select
            aria-label="Queue Status Filter"
            value={filters.status}
            onChange={(e) => onFiltersChange({ ...filters, status: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">All Statuses</option>
            <option value="submitted">Submitted</option>
            <option value="triaged">Triaged</option>
            <option value="in_progress">In Progress</option>
            <option value="waiting_for_student">Waiting for Student</option>
            <option value="resolved">Resolved</option>
            <option value="closed">Closed</option>
            <option value="withdrawn">Withdrawn</option>
            <option value="cancelled">Cancelled</option>
          </select>
          <select
            aria-label="Queue Priority Filter"
            value={filters.priority}
            onChange={(e) => onFiltersChange({ ...filters, priority: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">All Priorities</option>
            <option value="low">Low</option>
            <option value="normal">Normal</option>
            <option value="high">High</option>
            <option value="urgent">Urgent</option>
          </select>
          <select
            aria-label="Queue Category Filter"
            value={filters.category_id}
            onChange={(e) => onFiltersChange({ ...filters, category_id: e.target.value })}
            className="rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">All Categories</option>
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <label className="flex items-center gap-2 text-xs text-slate-700 dark:text-slate-200">
            <input
              type="checkbox"
              checked={filters.unassigned_only}
              onChange={(e) =>
                onFiltersChange({ ...filters, unassigned_only: e.target.checked })
              }
            />
            Unassigned only
          </label>
        </div>

        {requests.length === 0 ? (
          <EmptyState
            title="No matching support requests"
            description="Adjust queue filters or wait for new student submissions."
          />
        ) : (
          <div className="space-y-2 max-h-[34rem] overflow-y-auto pr-1">
            {requests.map((req) => {
              const isSelected = selectedDetail?.request.id === req.id;
              return (
                <button
                  key={req.id}
                  type="button"
                  onClick={() => onSelectRequest(req.id)}
                  className={`w-full rounded-xl border p-3 text-left transition ${
                    isSelected
                      ? "border-sky-500 bg-sky-500/10"
                      : "border-slate-200/70 bg-white/60 hover:bg-white dark:border-slate-800 dark:bg-slate-900/50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                      {req.request_number}
                    </span>
                    <div className="flex items-center gap-1">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${PRIORITY_BADGE[req.priority]}`}
                      >
                        {req.priority}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${STATUS_BADGE[req.status]}`}
                      >
                        {req.status.replaceAll("_", " ")}
                      </span>
                    </div>
                  </div>
                  <p className="mt-1 text-xs font-semibold text-slate-900 dark:text-slate-100">
                    {req.subject}
                  </p>
                  <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-300">
                    {req.student_name} ({req.student_number}) • {req.category_name}
                  </p>
                  <p className="text-[11px] text-slate-600 dark:text-slate-300">
                    {req.assigned_service_team}
                    {req.assigned_to_name ? ` • ${req.assigned_to_name}` : " • Unassigned"}
                  </p>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="glass-panel rounded-xl p-4 space-y-4 lg:col-span-7">
        {!selectedDetail ? (
          <EmptyState
            title="Select a request from the queue"
            description="Inspect full conversation history, internal staff notes, and lifecycle actions."
          />
        ) : (
          <>
            <div className="border-b border-slate-200/70 pb-3 dark:border-slate-800">
                <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-semibold text-slate-600 dark:text-slate-300">
                  {selectedDetail.request.request_number}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${STATUS_BADGE[selectedDetail.request.status]}`}
                >
                  {selectedDetail.request.status.replaceAll("_", " ")}
                </span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${PRIORITY_BADGE[selectedDetail.request.priority]}`}
                >
                  {selectedDetail.request.priority}
                </span>
              </div>
              <h3 className="mt-1 text-sm font-bold text-slate-900 dark:text-slate-100">
                {selectedDetail.request.subject}
              </h3>
              <p className="mt-0.5 text-xs text-slate-600 dark:text-slate-300">
                Student: {selectedDetail.request.student_name} ({selectedDetail.request.student_number}) •
                Category: {selectedDetail.request.category_name} • Team:{" "}
                {selectedDetail.request.assigned_service_team}
              </p>
            </div>

            <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-700 dark:bg-slate-900/70 dark:text-slate-200">
              <p className="whitespace-pre-wrap">{selectedDetail.request.description}</p>
            </div>

            {canAssign ? (
              <form
                className="rounded-lg border border-slate-200/80 p-3 space-y-2 dark:border-slate-800"
                onSubmit={(e) => {
                  e.preventDefault();
                  onAssignRequest(selectedDetail.request.id, {
                    department_id: assignDeptId || null,
                    clear_department: !assignDeptId,
                    assigned_to_user_id: assignUserId || null,
                    unassign_staff: !assignUserId,
                    reason: assignReason,
                  });
                  setAssignReason("");
                }}
              >
                <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-800 dark:text-slate-200">
                  <UserCheck className="h-3.5 w-3.5 text-sky-600" aria-hidden="true" />
                  Department & Staff Assignment
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <select
                    aria-label="Assign Department"
                    value={assignDeptId}
                    onChange={(e) => {
                      const nextDept = e.target.value;
                      setAssignDeptId(nextDept);
                      onLoadAssignees(nextDept || null);
                    }}
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  >
                    <option value="">Central Student Services</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} ({d.code})
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="Assign Staff Member"
                    value={assignUserId}
                    onChange={(e) => setAssignUserId(e.target.value)}
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  >
                    <option value="">Unassigned</option>
                    {assignees.map((a) => (
                      <option key={a.user_id} value={a.user_id}>
                        {a.full_name} ({a.role_key})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="flex flex-wrap gap-2">
                  <input
                    aria-label="Assignment Reason"
                    required
                    minLength={3}
                    value={assignReason}
                    onChange={(e) => setAssignReason(e.target.value)}
                    placeholder="Reason for assignment or routing"
                    className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  />
                  <button
                    type="submit"
                    disabled={busy}
                    className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950"
                  >
                    Save Assignment
                  </button>
                </div>
              </form>
            ) : null}

            {canManageRequests ? (
              <form
                className="rounded-lg border border-slate-200/80 p-3 space-y-2 dark:border-slate-800"
                onSubmit={(e) => {
                  e.preventDefault();
                  onTransitionRequest(
                    selectedDetail.request.id,
                    selectedDetail.request.request_number,
                    {
                      target_status: targetStatus,
                      priority: transitionPriority,
                      resolution_summary:
                        targetStatus === "resolved" ? resolutionSummary || null : null,
                      reason: transitionReason || null,
                      student_visible_reason: studentVisibleReason || null,
                    }
                  );
                  setTransitionReason("");
                  setStudentVisibleReason("");
                }}
              >
                <p className="text-xs font-semibold text-slate-800 dark:text-slate-200">
                  Update Status & Priority
                </p>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <select
                    aria-label="Target Request Status"
                    value={targetStatus}
                    onChange={(e) =>
                      setTargetStatus(
                        e.target.value as
                          | "triaged"
                          | "in_progress"
                          | "waiting_for_student"
                          | "resolved"
                          | "closed"
                          | "cancelled"
                      )
                    }
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  >
                    {TARGET_STATUS_OPTIONS.map((st) => (
                      <option key={st} value={st}>
                        {st.replaceAll("_", " ")}
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="Staff Priority"
                    value={transitionPriority}
                    onChange={(e) => setTransitionPriority(e.target.value as ServiceRequestPriority)}
                    className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  >
                    <option value="low">Low</option>
                    <option value="normal">Normal</option>
                    <option value="high">High</option>
                    <option value="urgent">Urgent</option>
                  </select>
                </div>
                {targetStatus === "resolved" ? (
                  <textarea
                    aria-label="Resolution Summary"
                    required
                    minLength={5}
                    rows={2}
                    value={resolutionSummary}
                    onChange={(e) => setResolutionSummary(e.target.value)}
                    placeholder="Clear resolution summary visible to the student"
                    className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  />
                ) : null}
                <input
                  aria-label="Student-Visible Explanation (Optional)"
                  value={studentVisibleReason}
                  onChange={(e) => setStudentVisibleReason(e.target.value)}
                  placeholder="Optional explanation visible to student (e.g., clarification needed)"
                  className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                />
                <div className="flex flex-wrap gap-2">
                  <input
                    aria-label="Transition Reason"
                    value={transitionReason}
                    onChange={(e) => setTransitionReason(e.target.value)}
                    placeholder="Internal staff status note (hidden from student)"
                    className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                  />
                  <button
                    type="submit"
                    disabled={busy}
                    className="rounded-lg bg-emerald-700 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
                  >
                    Apply Status
                  </button>
                </div>
              </form>
            ) : null}

            <div className="space-y-2">
              <h4 className="flex items-center gap-1.5 text-xs font-semibold text-slate-700 dark:text-slate-200">
                <MessageSquare className="h-3.5 w-3.5" aria-hidden="true" />
                Conversation & Notes ({selectedDetail.messages.length})
              </h4>
              {selectedDetail.messages.length === 0 ? (
                <p className="text-xs text-slate-600 dark:text-slate-300">No messages recorded yet.</p>
              ) : (
                <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                  {selectedDetail.messages.map((msg) => {
                    const isInternal = msg.visibility === "internal_note";
                    return (
                      <div
                        key={msg.id}
                        className={`rounded-lg border p-2.5 text-xs ${
                          isInternal
                            ? "border-amber-300 bg-amber-50/70 dark:border-amber-800 dark:bg-amber-950/30"
                            : "border-slate-200/70 bg-white/70 dark:border-slate-800 dark:bg-slate-900/60"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 text-[11px]">
                          <span className="font-semibold text-slate-800 dark:text-slate-200 inline-flex items-center gap-1">
                            {isInternal ? (
                              <Lock className="h-3 w-3 text-amber-600" aria-hidden="true" />
                            ) : null}
                            {msg.author_name ?? msg.sender_role} •{" "}
                            {isInternal ? "Internal Staff Note" : "Public Reply"}
                          </span>
                          <span className="text-slate-600 dark:text-slate-300">
                            {new Date(msg.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="mt-1 whitespace-pre-wrap text-slate-700 dark:text-slate-200">
                          {msg.body}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}

              {canRespond || canInternalNote ? (
                <form
                  className="space-y-2 pt-2 border-t border-slate-200/70 dark:border-slate-800"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const effectiveVisibility =
                      canInternalNote && (!canRespond || msgVisibility === "internal_note")
                        ? "internal_note"
                        : "public";
                    onPostMessage(selectedDetail.request.id, effectiveVisibility, msgBody);
                    setMsgBody("");
                  }}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      aria-label="Message Visibility"
                      value={
                        !canInternalNote
                          ? "public"
                          : !canRespond
                            ? "internal_note"
                            : msgVisibility
                      }
                      onChange={(e) =>
                        setMsgVisibility(e.target.value as ServiceMessageVisibility)
                      }
                      className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
                    >
                      {canRespond ? <option value="public">Public Reply (Visible to Student)</option> : null}
                      {canInternalNote ? (
                        <option value="internal_note">Internal Staff Note (Hidden from Student)</option>
                      ) : null}
                    </select>
                  </div>
                  <textarea
                    aria-label="Staff Message Body"
                    required
                    rows={2}
                    value={msgBody}
                    onChange={(e) => setMsgBody(e.target.value)}
                    placeholder="Write a student-visible response or an internal triage note..."
                    className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900"
                  />
                  <button
                    type="submit"
                    disabled={busy}
                    className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950"
                  >
                    Post Message
                  </button>
                </form>
              ) : null}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
