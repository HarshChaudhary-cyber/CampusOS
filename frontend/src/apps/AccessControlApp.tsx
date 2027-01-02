"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Building2,
  CheckCircle2,
  KeyRound,
  Plus,
  RefreshCw,
  ShieldCheck,
  Ticket,
  Trash2,
  UserCheck,
  Users,
} from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import { AuthApiError } from "@/lib/auth-client";
import {
  approveTenantMember,
  assignRoleToMember,
  createDepartment,
  createInvitation,
  fetchDepartments,
  fetchRoleCatalog,
  fetchTenantAuditEvents,
  fetchTenantMembers,
  revokeRoleBinding,
  revokeTenantMember,
  suspendTenantMember,
} from "@/lib/access-client";
import {
  AuthzAuditEventItem,
  DepartmentItem,
  RoleCatalogItem,
  TenantMemberSummary,
} from "@/types/api";
import { AccessDeniedState, LoadingState } from "@/components/ui/StatusStates";

type TabId = "institutions" | "admin" | "departments" | "audit";

export function AccessControlApp() {
  const {
    user,
    memberships,
    refreshAuth,
    selectInstitution,
    clearInstitution,
    acceptInvitation,
    hasPermission,
  } = useAuth();

  const [tab, setTab] = useState<TabId>("institutions");
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Invitation acceptance form
  const [inviteTokenInput, setInviteTokenInput] = useState("");

  // Tenant admin state
  const [members, setMembers] = useState<TenantMemberSummary[]>([]);
  const [rolesCatalog, setRolesCatalog] = useState<RoleCatalogItem[]>([]);
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuthzAuditEventItem[]>([]);
  const [loadingAdmin, setLoadingAdmin] = useState(false);

  // Invite creation form
  const [invEmail, setInvEmail] = useState("");
  const [invRoleKey, setInvRoleKey] = useState("faculty");
  const [invScopeType, setInvScopeType] = useState<"INSTITUTION" | "DEPARTMENT">("INSTITUTION");
  const [invScopeId, setInvScopeId] = useState("");
  const [devPreviewToken, setDevPreviewToken] = useState<string | null>(null);

  // Assign role form
  const [assignMembershipId, setAssignMembershipId] = useState("");
  const [assignRoleKey, setAssignRoleKey] = useState("faculty");
  const [assignScopeType, setAssignScopeType] = useState<"INSTITUTION" | "DEPARTMENT">(
    "INSTITUTION"
  );
  const [assignScopeId, setAssignScopeId] = useState("");

  // Department creation form
  const [deptCode, setDeptCode] = useState("");
  const [deptName, setDeptName] = useState("");

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const loadSeqRef = useRef(0);

  const canViewMembers = hasPermission("membership.view");
  const canInvite = hasPermission("membership.invite");
  const canApprove = hasPermission("membership.approve");
  const canRevoke = hasPermission("membership.revoke");
  const canAssignRole = hasPermission("role.assign");
  const canViewDepts = hasPermission("department.view");
  const canManageDepts = hasPermission("department.manage");
  const canViewAudit = hasPermission("audit.view");

  useEffect(() => {
    loadSeqRef.current += 1;
    setMembers([]);
    setRolesCatalog([]);
    setDepartments([]);
    setAuditEvents([]);
    setDevPreviewToken(null);
    setAssignMembershipId("");
    setInvScopeId("");
    setAssignScopeId("");
    setErrorMsg(null);
  }, [contextKey]);

  const loadAuthorizedData = useCallback(async () => {
    const seq = ++loadSeqRef.current;
    const expectedScope = contextKey;
    if (!user?.tenant_id) {
      setMembers([]);
      setRolesCatalog([]);
      setDepartments([]);
      setAuditEvents([]);
      setLoadingAdmin(false);
      return;
    }
    setLoadingAdmin(true);
    try {
      const tasks: Promise<void>[] = [];
      if (canViewMembers) {
        tasks.push(
          fetchTenantMembers().then((m) => {
            if (seq === loadSeqRef.current && scopeKeyRef.current === expectedScope) setMembers(m);
          })
        );
      }
      if (hasPermission("role.view")) {
        tasks.push(
          fetchRoleCatalog().then((r) => {
            if (seq === loadSeqRef.current) setRolesCatalog(r);
          })
        );
      }
      if (canViewDepts) {
        tasks.push(
          fetchDepartments().then((d) => {
            if (seq === loadSeqRef.current) setDepartments(d);
          })
        );
      }
      if (canViewAudit) {
        tasks.push(
          fetchTenantAuditEvents().then((a) => {
            if (seq === loadSeqRef.current) setAuditEvents(a);
          })
        );
      }
      await Promise.allSettled(tasks);
    } finally {
      if (seq === loadSeqRef.current) {
        setLoadingAdmin(false);
      }
    }
  }, [contextKey, user?.tenant_id, canViewMembers, canViewDepts, canViewAudit, hasPermission]);

  useEffect(() => {
    void loadAuthorizedData();
  }, [loadAuthorizedData]);

  const handleSelectContext = async (membershipId: string) => {
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      await selectInstitution(membershipId);
      setStatusMsg("Active institutional context updated and verified by the backend.");
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Failed to switch institution.");
    } finally {
      setBusy(false);
    }
  };

  const handleClearContext = async () => {
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      await clearInstitution();
      setStatusMsg("Cleared active institutional context.");
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Failed to clear context.");
    } finally {
      setBusy(false);
    }
  };

  const handleAcceptInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    if (!inviteTokenInput.trim()) {
      setErrorMsg("Enter an institutional invitation token.");
      return;
    }
    setBusy(true);
    try {
      const res = await acceptInvitation(inviteTokenInput.trim());
      setInviteTokenInput("");
      setStatusMsg(`Joined ${res.tenant_name} (${res.status}). Select it below to enter context.`);
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Invitation acceptance failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    setDevPreviewToken(null);
    setBusy(true);
    try {
      const res = await createInvitation({
        email: invEmail.trim(),
        role_key: invRoleKey,
        scope_type: invScopeType,
        scope_id: invScopeType === "DEPARTMENT" ? invScopeId || null : null,
      });
      setInvEmail("");
      setDevPreviewToken(res.invitation_token_dev_preview);
      setStatusMsg(`Created single-use invitation for ${res.invited_email} (${res.role_key}).`);
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Failed to create invitation.");
    } finally {
      setBusy(false);
    }
  };

  const handleMemberTransition = async (
    membershipId: string,
    action: "approve" | "suspend" | "revoke"
  ) => {
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      if (action === "approve") await approveTenantMember(membershipId, "Approved via console");
      if (action === "suspend") await suspendTenantMember(membershipId, "Suspended via console");
      if (action === "revoke") await revokeTenantMember(membershipId, "Revoked via console");
      setStatusMsg(`Membership ${action} completed and audited.`);
      await loadAuthorizedData();
      await refreshAuth();
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : `Failed to ${action} membership.`);
    } finally {
      setBusy(false);
    }
  };

  const handleAssignRole = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    if (!assignMembershipId) {
      setErrorMsg("Select a target membership first.");
      return;
    }
    setBusy(true);
    try {
      await assignRoleToMember(assignMembershipId, {
        role_key: assignRoleKey,
        scope_type: assignScopeType,
        scope_id: assignScopeType === "DEPARTMENT" ? assignScopeId || null : null,
      });
      setStatusMsg(`Assigned ${assignRoleKey} (${assignScopeType}).`);
      await loadAuthorizedData();
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Role assignment rejected.");
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeRole = async (assignmentId: string) => {
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      await revokeRoleBinding(assignmentId);
      setStatusMsg("Role assignment revoked.");
      await loadAuthorizedData();
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Failed to revoke role.");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateDept = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const created = await createDepartment({ code: deptCode.trim(), name: deptName.trim() });
      setDeptCode("");
      setDeptName("");
      setStatusMsg(`Department ${created.code} — ${created.name} created.`);
      await loadAuthorizedData();
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Department creation rejected.");
    } finally {
      setBusy(false);
    }
  };

  if (!user) return null;

  const institutionalRoles = rolesCatalog.filter((r) => r.scope_category === "institutional");

  return (
    <div className="space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--campus-border)] pb-2">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Access & Institutions tabs">
          {[
            { id: "institutions" as TabId, label: "My Institutions" },
            { id: "admin" as TabId, label: "Members & Roles" },
            { id: "departments" as TabId, label: "Departments" },
            { id: "audit" as TabId, label: "Security Audit" },
          ].map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}
              className={`px-3 py-1.5 rounded-lg font-semibold cursor-pointer ${
                tab === item.id
                  ? "bg-[#2864E8] text-white"
                  : "bg-[var(--campus-canvas)] text-[var(--campus-muted)] hover:text-[var(--campus-text)]"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={() => {
            void refreshAuth();
            void loadAuthorizedData();
          }}
          className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#2864E8] hover:underline cursor-pointer"
        >
          <RefreshCw className="w-3 h-3" aria-hidden="true" />
          Refresh
        </button>
      </div>

      {statusMsg && (
        <div
          role="status"
          className="p-2.5 rounded-lg border border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 flex items-center gap-2"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{statusMsg}</span>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          className="p-2.5 rounded-lg border border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300"
        >
          {errorMsg}
        </div>
      )}

      {tab === "institutions" && (
        <div className="space-y-4">
          {/* Active Institutional Context & Memberships */}
          <section
            aria-label="Institutional Memberships"
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Building2 className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
                <h3 className="font-bold">Your University Memberships</h3>
              </div>
              {user.tenant_id && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleClearContext()}
                  className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] hover:border-amber-500 text-[11px] font-semibold cursor-pointer"
                >
                  Clear Active Context
                </button>
              )}
            </div>

            {memberships.length === 0 ? (
              <div className="p-4 rounded-xl border border-amber-500/35 bg-amber-500/10 space-y-1">
                <div className="font-bold text-amber-700 dark:text-amber-300">
                  No Institutional Membership Assigned
                </div>
                <p className="text-[var(--campus-muted)]">
                  Your global CampusOS account is verified, but you do not belong to any
                  university tenant yet. Global login does not grant automatic institutional access.
                </p>
              </div>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {memberships.map((m) => (
                  <div
                    key={m.membership_id}
                    className={`p-3 rounded-xl border bg-[var(--campus-surface)] space-y-2 ${
                      m.is_active_context ? "border-[#2864E8] ring-1 ring-[#2864E8]" : "border-[var(--campus-border)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="font-bold">{m.tenant_name}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">{m.tenant_slug}</div>
                      </div>
                      <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-500/15">
                        {m.status}
                      </span>
                    </div>

                    {m.is_active_context ? (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
                        <ShieldCheck className="w-3.5 h-3.5" aria-hidden="true" />
                        Active Institutional Context
                      </span>
                    ) : (
                      <button
                        type="button"
                        disabled={busy || m.status !== "active"}
                        onClick={() => void handleSelectContext(m.membership_id)}
                        className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold text-[11px] cursor-pointer disabled:opacity-50"
                      >
                        Select Active Institution
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Effective Roles & Permissions in Active Context */}
          {user.tenant_id && (
            <section
              aria-label="Current Institutional Roles and Permissions"
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
            >
              <div className="flex items-center gap-2 font-bold">
                <KeyRound className="w-4 h-4 text-[#8264E8]" aria-hidden="true" />
                <span>Active Roles &amp; Permissions ({user.tenant_name})</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {user.active_roles.map((r, i) => (
                  <span
                    key={`${r.role_key}-${i}`}
                    className="px-2 py-0.5 rounded-md bg-[#2864E8]/15 text-[#2864E8] font-semibold text-[11px]"
                  >
                    {r.role_key} · {r.scope_type}
                  </span>
                ))}
              </div>
              <div className="text-[11px] text-[var(--campus-muted)]">
                Effective Permissions:{" "}
                {user.effective_permissions.length
                  ? user.effective_permissions.join(", ")
                  : "None"}
              </div>
            </section>
          )}

          {/* Accept Single-Use Invitation */}
          <section
            aria-label="Accept Institutional Invitation"
            className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
          >
            <div className="flex items-center gap-2 font-bold">
              <Ticket className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
              <span>Accept Institutional Invitation Token</span>
            </div>
            <form onSubmit={handleAcceptInvite} className="flex flex-col sm:flex-row gap-2">
              <label htmlFor="invite-token-input" className="sr-only">
                Invitation Token
              </label>
              <input
                id="invite-token-input"
                type="text"
                value={inviteTokenInput}
                onChange={(e) => setInviteTokenInput(e.target.value)}
                placeholder="Paste single-use invitation token issued to your email"
                className="flex-1 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
              />
              <button
                type="submit"
                disabled={busy}
                className="px-3.5 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer disabled:opacity-60"
              >
                Accept Invitation
              </button>
            </form>
          </section>
        </div>
      )}

      {tab === "admin" && (
        <div className="space-y-4">
          {!user.tenant_id ? (
            <AccessDeniedState
              title="No Active University Context Selected"
              detail="Select an active university membership first before viewing institutional members."
            />
          ) : !canViewMembers ? (
            <AccessDeniedState
              detail="Your active role inside this university does not include membership administration."
              requiredPermission="membership.view"
            />
          ) : loadingAdmin ? (
            <LoadingState label="Loading institutional memberships & roles..." />
          ) : (
            <>
              {canInvite && (
                <section
                  aria-label="Invite Institutional Member"
                  className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    Invite User to {user.tenant_name}
                  </h3>
                  <form onSubmit={handleCreateInvite} className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                    <input
                      type="email"
                      required
                      value={invEmail}
                      onChange={(e) => setInvEmail(e.target.value)}
                      placeholder="user@university.edu"
                      aria-label="Invited user email"
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                    <select
                      aria-label="Invitation role"
                      value={invRoleKey}
                      onChange={(e) => setInvRoleKey(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      {(institutionalRoles.length
                        ? institutionalRoles
                        : [{ key: "faculty", name: "Faculty" }, { key: "student", name: "Student" }]
                      ).map((r) => (
                        <option key={r.key} value={r.key}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Invitation scope"
                      value={invScopeType}
                      onChange={(e) =>
                        setInvScopeType(e.target.value as "INSTITUTION" | "DEPARTMENT")
                      }
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      <option value="INSTITUTION">INSTITUTION</option>
                      <option value="DEPARTMENT">DEPARTMENT</option>
                    </select>
                    {invScopeType === "DEPARTMENT" ? (
                      <select
                        aria-label="Target department for invitation"
                        value={invScopeId}
                        onChange={(e) => setInvScopeId(e.target.value)}
                        className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      >
                        <option value="">Select department...</option>
                        {departments.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.code} — {d.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <button
                        type="submit"
                        disabled={busy}
                        className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer"
                      >
                        Generate Invite
                      </button>
                    )}
                    {invScopeType === "DEPARTMENT" && (
                      <button
                        type="submit"
                        disabled={busy}
                        className="sm:col-span-4 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer"
                      >
                        Generate Department-Scoped Invite
                      </button>
                    )}
                  </form>
                  {devPreviewToken && (
                    <div className="p-2.5 rounded-lg border border-[#8264E8]/40 bg-[#8264E8]/10 text-[11px] break-all">
                      <strong>Development Token Preview</strong> (no outbound email provider
                      configured): <code>{devPreviewToken}</code>
                    </div>
                  )}
                </section>
              )}

              <section
                aria-label="Tenant Members List"
                className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
              >
                <h3 className="font-bold flex items-center gap-1.5">
                  <Users className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                  Institutional Members ({members.length})
                </h3>
                <div className="space-y-2">
                  {members.map((m) => (
                    <div
                      key={m.membership_id}
                      className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <div className="font-bold">{m.full_name}</div>
                          <div className="text-[11px] text-[var(--campus-muted)]">
                            {m.email} · Status: {m.status}
                          </div>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {canApprove && m.status !== "active" && m.status !== "revoked" && (
                            <button
                              type="button"
                              onClick={() => void handleMemberTransition(m.membership_id, "approve")}
                              className="px-2 py-1 rounded bg-emerald-600 text-white text-[11px] cursor-pointer"
                            >
                              Approve
                            </button>
                          )}
                          {canRevoke && m.status === "active" && m.user_id !== user.id && (
                            <button
                              type="button"
                              onClick={() => void handleMemberTransition(m.membership_id, "suspend")}
                              className="px-2 py-1 rounded border border-amber-500/40 text-amber-600 text-[11px] cursor-pointer"
                            >
                              Suspend
                            </button>
                          )}
                          {canRevoke && m.status !== "revoked" && m.user_id !== user.id && (
                            <button
                              type="button"
                              onClick={() => void handleMemberTransition(m.membership_id, "revoke")}
                              className="px-2 py-1 rounded border border-rose-500/40 text-rose-600 text-[11px] cursor-pointer"
                            >
                              Revoke
                            </button>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-1.5">
                        {m.roles.map((r) => (
                          <span
                            key={r.assignment_id}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#2864E8]/10 text-[#2864E8] text-[11px]"
                          >
                            {r.role_key} ({r.scope_type})
                            {canAssignRole && m.user_id !== user.id && (
                              <button
                                type="button"
                                aria-label={`Revoke role ${r.role_key}`}
                                onClick={() => void handleRevokeRole(r.assignment_id)}
                                className="hover:text-rose-600 cursor-pointer"
                              >
                                <Trash2 className="w-3 h-3" aria-hidden="true" />
                              </button>
                            )}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </section>

              {canAssignRole && (
                <section
                  aria-label="Assign Scoped Role"
                  className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="font-bold flex items-center gap-1.5">
                    <UserCheck className="w-3.5 h-3.5 text-[#8264E8]" aria-hidden="true" />
                    Assign Scoped Role
                  </h3>
                  <form onSubmit={handleAssignRole} className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                    <select
                      aria-label="Target member for role assignment"
                      value={assignMembershipId}
                      onChange={(e) => setAssignMembershipId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      <option value="">Select member...</option>
                      {members
                        .filter((m) => m.status === "active" && m.user_id !== user.id)
                        .map((m) => (
                          <option key={m.membership_id} value={m.membership_id}>
                            {m.full_name} ({m.email})
                          </option>
                        ))}
                    </select>
                    <select
                      aria-label="Role to assign"
                      value={assignRoleKey}
                      onChange={(e) => setAssignRoleKey(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      {institutionalRoles.map((r) => (
                        <option key={r.key} value={r.key}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                    <select
                      aria-label="Scope type to assign"
                      value={assignScopeType}
                      onChange={(e) =>
                        setAssignScopeType(e.target.value as "INSTITUTION" | "DEPARTMENT")
                      }
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      <option value="INSTITUTION">INSTITUTION</option>
                      <option value="DEPARTMENT">DEPARTMENT</option>
                    </select>
                    {assignScopeType === "DEPARTMENT" ? (
                      <select
                        aria-label="Department scope target"
                        value={assignScopeId}
                        onChange={(e) => setAssignScopeId(e.target.value)}
                        className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      >
                        <option value="">Select department...</option>
                        {departments.map((d) => (
                          <option key={d.id} value={d.id}>
                            {d.code} — {d.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <button
                        type="submit"
                        disabled={busy}
                        className="px-3 py-1.5 rounded-lg bg-[#8264E8] text-white font-semibold cursor-pointer"
                      >
                        Assign Role
                      </button>
                    )}
                    {assignScopeType === "DEPARTMENT" && (
                      <button
                        type="submit"
                        disabled={busy}
                        className="sm:col-span-4 px-3 py-1.5 rounded-lg bg-[#8264E8] text-white font-semibold cursor-pointer"
                      >
                        Assign Department-Scoped Role
                      </button>
                    )}
                  </form>
                </section>
              )}
            </>
          )}
        </div>
      )}

      {tab === "departments" && (
        <div className="space-y-4">
          {!user.tenant_id ? (
            <AccessDeniedState
              title="No Active University Context Selected"
              detail="Select an active university membership to view authorized departments."
            />
          ) : !canViewDepts ? (
            <AccessDeniedState
              detail="Your active role inside this university does not permit viewing departments."
              requiredPermission="department.view"
            />
          ) : (
            <>
              {canManageDepts && (
                <form
                  onSubmit={handleCreateDept}
                  className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-3 gap-2"
                >
                  <input
                    type="text"
                    required
                    value={deptCode}
                    onChange={(e) => setDeptCode(e.target.value)}
                    placeholder="Code (e.g. CS)"
                    aria-label="Department code"
                    className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                  <input
                    type="text"
                    required
                    value={deptName}
                    onChange={(e) => setDeptName(e.target.value)}
                    placeholder="Department Name"
                    aria-label="Department name"
                    className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                  <button
                    type="submit"
                    disabled={busy}
                    className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer"
                  >
                    Create Department
                  </button>
                </form>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {departments.map((d) => (
                  <div
                    key={d.id}
                    className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                  >
                    <div className="font-bold">
                      {d.code} — {d.name}
                    </div>
                    <div className="text-[11px] text-[var(--campus-muted)]">Status: {d.status}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {tab === "audit" && (
        <div>
          {!user.tenant_id ? (
            <AccessDeniedState
              title="No Active University Context Selected"
              detail="Select an active university membership to view tenant audit events."
            />
          ) : !canViewAudit ? (
            <AccessDeniedState
              detail="Viewing tenant authorization audit logs requires the audit.view permission."
              requiredPermission="audit.view"
            />
          ) : (
            <div className="space-y-2">
              {auditEvents.map((ev) => (
                <div
                  key={ev.id}
                  className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap justify-between gap-2"
                >
                  <div>
                    <span className="font-bold">{ev.action}</span> ·{" "}
                    <span className="text-[var(--campus-muted)]">{ev.outcome}</span>
                    {ev.reason && (
                      <div className="text-[11px] text-[var(--campus-muted)]">{ev.reason}</div>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    {new Date(ev.occurred_at).toLocaleString()}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
