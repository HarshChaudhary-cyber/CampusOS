"use client";

import React, { useState } from "react";
import { BarChart3, CheckSquare, GitBranch, Lock, ShieldAlert } from "lucide-react";
import {
  AnalyticsDashboardResponse,
  CwfContextOptionsResponse,
  WorkflowAssignmentType,
  WorkflowDefinitionItem,
  WorkflowDomain,
  WorkflowInstanceItem,
  WorkflowTaskItem,
} from "@/types/api";

interface TasksTabProps {
  currentUserId: string | undefined;
  tasks: WorkflowTaskItem[];
  instances: WorkflowInstanceItem[];
  canAct: boolean;
  busy: boolean;
  onActTask: (
    taskId: string,
    action: "approve" | "reject" | "return_for_correction",
    comment: string
  ) => Promise<void>;
  onResubmitInstance: (instanceId: string, comment: string) => Promise<void>;
  onCancelInstance: (instanceId: string, reason: string) => Promise<void>;
  onReconcileDomainAction: (instanceId: string, action: "approve" | "reject") => Promise<void>;
}

export function MyTasksTabView({
  currentUserId,
  tasks,
  instances,
  canAct,
  busy,
  onActTask,
  onResubmitInstance,
  onCancelInstance,
  onReconcileDomainAction,
}: TasksTabProps) {
  const [comments, setComments] = useState<Record<string, string>>({});

  return (
    <div className="space-y-4">
      <div className="space-y-2">
        <h2 className="text-sm font-bold flex items-center gap-1.5">
          <CheckSquare className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
          Assigned Approval Tasks
        </h2>
        {tasks.length === 0 ? (
          <div className="p-6 rounded-xl border border-dashed border-[var(--campus-border)] text-center text-xs text-[var(--campus-muted)]">
            No workflow tasks match your role or assignment queue.
          </div>
        ) : (
          <div className="space-y-2">
            {tasks.map((task) => {
              const isOpen = task.status === "pending" || task.status === "escalated";
              const isRequester =
                currentUserId !== undefined && task.requester_user_id === currentUserId;
              return (
                <div
                  key={task.id}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-bold uppercase">
                        <span className="px-1.5 py-0.5 rounded bg-slate-500/15">
                          {task.instance_code ?? "WORKFLOW"}
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8]">
                          Step {task.step_order} · {task.status}
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-600 dark:text-purple-300">
                          {task.target_domain} ·{" "}
                          {task.assigned_role_key ?? task.assignment_type}
                        </span>
                      </div>
                      <div className="text-xs font-bold mt-1">
                        {task.instance_title ?? "Approval Task"}
                      </div>
                    </div>
                    {isRequester && isOpen && (
                      <span className="text-[11px] font-semibold text-amber-600 inline-flex items-center gap-1">
                        <ShieldAlert className="w-3.5 h-3.5" aria-hidden="true" />
                        Maker-Checker: Own Request
                      </span>
                    )}
                  </div>

                  {canAct && isOpen && (
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        aria-label={`Decision comment for task ${task.id}`}
                        value={comments[task.id] ?? ""}
                        onChange={(e) =>
                          setComments((p) => ({ ...p, [task.id]: e.target.value }))
                        }
                        placeholder="Approval comment or rejection reason"
                        className="flex-1 min-w-[200px] px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                      <button
                        type="button"
                        disabled={busy || isRequester}
                        onClick={() => onActTask(task.id, "approve", comments[task.id] ?? "")}
                        className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Approve Task
                      </button>
                      <button
                        type="button"
                        disabled={busy || isRequester}
                        onClick={() =>
                          onActTask(task.id, "return_for_correction", comments[task.id] ?? "")
                        }
                        className="px-2.5 py-1 rounded-lg bg-amber-600 text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Return
                      </button>
                      <button
                        type="button"
                        disabled={busy || isRequester}
                        onClick={() => onActTask(task.id, "reject", comments[task.id] ?? "")}
                        className="px-2.5 py-1 rounded-lg bg-rose-600 text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                      >
                        Reject Task
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {instances.length > 0 && (
        <div className="space-y-2 pt-2">
          <h2 className="text-sm font-bold">Workflow Instances & Audit History</h2>
          {instances.map((inst) => (
            <div
              key={inst.id}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="text-[11px] font-bold">
                    {inst.instance_code} · v{inst.definition_version}
                  </span>{" "}
                  <span className="text-xs font-semibold">— {inst.title}</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {inst.domain_action_status &&
                    inst.domain_action_status !== "not_required" && (
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                          inst.domain_action_status === "failed_retryable"
                            ? "bg-rose-500/15 text-rose-800 dark:text-rose-300"
                            : inst.domain_action_status === "succeeded" ||
                                inst.domain_action_status === "reconciled"
                              ? "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300"
                              : "bg-amber-500/15 text-amber-800 dark:text-amber-300"
                        }`}
                      >
                        Domain: {inst.domain_action_status.replaceAll("_", " ")}
                      </span>
                    )}
                  <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase bg-slate-500/15">
                    {inst.status}
                  </span>
                </div>
              </div>

              {inst.domain_action_status === "failed_retryable" &&
                inst.domain_action_last_error &&
                currentUserId !== inst.requester_user_id && (
                  <div className="p-2 rounded-lg bg-rose-500/10 border border-rose-500/30 text-[11px] text-rose-800 dark:text-rose-300">
                    Domain action blocked (attempt {inst.domain_action_attempt_count ?? 1}):{" "}
                    {inst.domain_action_last_error}
                  </div>
                )}

              {inst.history.length > 0 && (
                <ul className="space-y-1 text-[11px] text-[var(--campus-muted)] pl-3 border-l border-[var(--campus-border)]">
                  {inst.history.map((h) => (
                    <li key={h.id}>
                      <strong>{h.event_type}</strong> (Step {h.step_order} → {h.to_status})
                      {h.comment ? `: ${h.comment}` : h.reason ? `: ${h.reason}` : ""}
                    </li>
                  ))}
                </ul>
              )}

              {canAct &&
                inst.status === "in_progress" &&
                inst.domain_action_status === "failed_retryable" &&
                currentUserId !== inst.requester_user_id && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onReconcileDomainAction(inst.id, "approve")}
                      className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer disabled:opacity-50"
                    >
                      Retry / Reconcile Domain Action
                    </button>
                  </div>
                )}

              {(inst.status === "returned_for_correction" || inst.status === "in_progress") &&
                currentUserId === inst.requester_user_id && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    {inst.status === "returned_for_correction" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onResubmitInstance(inst.id, "Resubmitted after correction")}
                        className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer"
                      >
                        Resubmit Workflow
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onCancelInstance(inst.id, "Withdrawn by requester")}
                      className="px-2.5 py-1 rounded-lg border border-rose-500/40 text-rose-500 text-[11px] font-semibold cursor-pointer"
                    >
                      Cancel Request
                    </button>
                  </div>
                )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

interface WorkflowAdminProps {
  definitions: WorkflowDefinitionItem[];
  contextOptions: CwfContextOptionsResponse | null;
  canManageDefinitions: boolean;
  busy: boolean;
  onCreateDefinition: (payload: {
    definition_key: string;
    name: string;
    description?: string | null;
    target_domain: WorkflowDomain;
    require_maker_checker: boolean;
    sla_hours: number;
    steps: Array<{
      step_order: number;
      step_key: string;
      name: string;
      assignment_type: WorkflowAssignmentType;
      assigned_role_key?: string | null;
      assigned_department_id?: string | null;
      allow_return_for_correction?: boolean;
    }>;
  }) => Promise<boolean>;
  onActivateDefinition: (id: string) => Promise<void>;
  onDeprecateDefinition: (id: string) => Promise<void>;
}

export function WorkflowAdminTabView({
  definitions,
  contextOptions,
  canManageDefinitions,
  busy,
  onCreateDefinition,
  onActivateDefinition,
  onDeprecateDefinition,
}: WorkflowAdminProps) {
  const [defKey, setDefKey] = useState("");
  const [name, setName] = useState("");
  const [domain, setDomain] = useState<WorkflowDomain>("general");
  const [roleKey, setRoleKey] = useState("registrar");
  const [assignType, setAssignType] = useState<WorkflowAssignmentType>("role");
  const [deptId, setDeptId] = useState("");
  const [makerChecker, setMakerChecker] = useState(true);
  const [slaHours, setSlaHours] = useState(48);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    const ok = await onCreateDefinition({
      definition_key: defKey.trim().toLowerCase(),
      name: name.trim(),
      target_domain: domain,
      require_maker_checker: makerChecker,
      sla_hours: slaHours,
      steps: [
        {
          step_order: 1,
          step_key: "primary-review",
          name: "Primary Governance Approval",
          assignment_type: assignType,
          assigned_role_key: roleKey,
          assigned_department_id: assignType === "department_role" && deptId ? deptId : null,
          allow_return_for_correction: true,
        },
      ],
    });
    if (ok) {
      setDefKey("");
      setName("");
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold flex items-center gap-1.5">
            <GitBranch className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Versioned Workflow Definitions
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Configure maker-checker institutional approval workflows and SLA policies.
          </p>
        </div>
      </div>

      {canManageDefinitions && (
        <form
          onSubmit={handleCreate}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label htmlFor="wf-def-key" className="block text-[11px] font-semibold mb-1">
                Definition Key
              </label>
              <input
                id="wf-def-key"
                required
                pattern="^[a-z0-9_.-]+$"
                value={defKey}
                onChange={(e) => setDefKey(e.target.value)}
                placeholder="e.g., announcement-approval"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="wf-def-name" className="block text-[11px] font-semibold mb-1">
                Workflow Name
              </label>
              <input
                id="wf-def-name"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Announcement Governance"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="wf-def-domain" className="block text-[11px] font-semibold mb-1">
                Target Domain
              </label>
              <select
                id="wf-def-domain"
                value={domain}
                onChange={(e) => setDomain(e.target.value as WorkflowDomain)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="general">General</option>
                <option value="announcement">Announcement</option>
                <option value="admissions">Admissions</option>
                <option value="examinations">Examinations</option>
                <option value="finance">Finance</option>
                <option value="research">Research</option>
              </select>
            </div>
            <div>
              <label htmlFor="wf-assign-type" className="block text-[11px] font-semibold mb-1">
                Step 1 Assignment Type
              </label>
              <select
                id="wf-assign-type"
                value={assignType}
                onChange={(e) => setAssignType(e.target.value as WorkflowAssignmentType)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="role">Role (Institution)</option>
                <option value="department_role">Department Role</option>
              </select>
            </div>
            <div>
              <label htmlFor="wf-role-key" className="block text-[11px] font-semibold mb-1">
                Approver Role
              </label>
              <select
                id="wf-role-key"
                value={roleKey}
                onChange={(e) => setRoleKey(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {(contextOptions?.roles ?? ["registrar", "university_admin", "department_head"]).map(
                  (r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  )
                )}
              </select>
            </div>
            {assignType === "department_role" && (
              <div>
                <label htmlFor="wf-dept-id" className="block text-[11px] font-semibold mb-1">
                  Assigned Department
                </label>
                <select
                  id="wf-dept-id"
                  value={deptId}
                  onChange={(e) => setDeptId(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                >
                  <option value="">Use Request Department</option>
                  {contextOptions?.departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.code} — {d.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-4">
              <label className="inline-flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={makerChecker}
                  onChange={(e) => setMakerChecker(e.target.checked)}
                />
                Enforce Maker-Checker Separation
              </label>
              <label className="inline-flex items-center gap-1.5">
                SLA (hrs):
                <input
                  type="number"
                  min={1}
                  max={8760}
                  value={slaHours}
                  onChange={(e) => setSlaHours(Number(e.target.value) || 48)}
                  className="w-20 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                />
              </label>
            </div>
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
            >
              Create Workflow Version
            </button>
          </div>
        </form>
      )}

      {definitions.length === 0 ? (
        <div className="p-6 rounded-xl border border-dashed border-[var(--campus-border)] text-center text-xs text-[var(--campus-muted)]">
          No workflow definitions configured yet.
        </div>
      ) : (
        <div className="space-y-2">
          {definitions.map((d) => (
            <div
              key={d.id}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-3"
            >
              <div>
                <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-bold uppercase">
                  <span className="px-1.5 py-0.5 rounded bg-slate-500/15">
                    {d.definition_key} v{d.version_number}
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8]">
                    {d.status}
                  </span>
                  <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-600 dark:text-purple-300">
                    {d.target_domain} · SLA {d.sla_hours}h
                  </span>
                </div>
                <div className="text-xs font-bold mt-1">{d.name}</div>
                <div className="text-[11px] text-[var(--campus-muted)]">
                  Steps: {d.steps.map((s) => `${s.step_order}. ${s.name}`).join(" → ")}
                </div>
              </div>
              {canManageDefinitions && (
                <div className="flex gap-2">
                  {d.status === "draft" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onActivateDefinition(d.id)}
                      className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Activate Version
                    </button>
                  )}
                  {d.status === "active" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onDeprecateDefinition(d.id)}
                      className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                    >
                      Deprecate
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

interface AnalyticsTabProps {
  dashboard: AnalyticsDashboardResponse | null;
  contextOptions: CwfContextOptionsResponse | null;
  selectedDepartmentId: string;
  windowDays: number;
  onChangeFilter: (departmentId: string, windowDays: number) => void;
}

export function AnalyticsTabView({
  dashboard,
  contextOptions,
  selectedDepartmentId,
  windowDays,
  onChangeFilter,
}: AnalyticsTabProps) {
  if (!dashboard) {
    return (
      <div className="p-6 rounded-xl border border-dashed border-[var(--campus-border)] text-center text-xs text-[var(--campus-muted)]">
        Analytics data unavailable for current permissions.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold flex items-center gap-1.5">
            <BarChart3 className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Role-Authorized Institutional Analytics ({dashboard.scope_mode.toUpperCase()} Scope)
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Live SQL-pushed metrics bounded to last {dashboard.window_days} days. Unavailable sections reflect missing domain permissions—never fabricated zeros.
          </p>
        </div>

        {dashboard.scope_mode !== "self" && (
          <div className="flex flex-wrap items-center gap-2">
            {contextOptions && contextOptions.departments.length > 0 && (
              <select
                aria-label="Filter Analytics Department"
                value={selectedDepartmentId}
                onChange={(e) => onChangeFilter(e.target.value, windowDays)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {dashboard.scope_mode === "institution" && (
                  <option value="">All Departments</option>
                )}
                {contextOptions.departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            )}
            <select
              aria-label="Analytics Window Days"
              value={String(windowDays)}
              onChange={(e) => onChangeFilter(selectedDepartmentId, Number(e.target.value))}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            >
              <option value="30">Last 30 days</option>
              <option value="90">Last 90 days</option>
              <option value="365">Last 365 days</option>
            </select>
          </div>
        )}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
        {dashboard.sections.map((sec) => (
          <div
            key={sec.category}
            className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
          >
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-bold">{sec.title}</h3>
              <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-500/15 uppercase font-semibold">
                {sec.scope}
              </span>
            </div>
            {!sec.available ? (
              <div className="flex items-start gap-1.5 text-[11px] text-[var(--campus-muted)] py-2">
                <Lock className="w-3.5 h-3.5 shrink-0 mt-0.5" aria-hidden="true" />
                <span>{sec.unavailable_reason ?? "Restricted by RBAC scope."}</span>
              </div>
            ) : (
              <dl className="grid grid-cols-2 gap-2">
                {Object.entries(sec.metrics).map(([k, v]) => (
                  <div
                    key={k}
                    className="p-2 rounded-lg bg-[var(--campus-surface)] border border-[var(--campus-border)]"
                  >
                    <dt className="text-[10px] text-[var(--campus-muted)] truncate">
                      {k.replaceAll("_", " ")}
                    </dt>
                    <dd className="text-sm font-bold mt-0.5">
                      {v === null ? "N/A" : String(v)}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
