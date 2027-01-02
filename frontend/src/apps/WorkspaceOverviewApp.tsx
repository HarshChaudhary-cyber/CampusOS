"use client";

import React from "react";
import Link from "next/link";
import { Activity, ArrowRight, Building2, ShieldAlert, ShieldCheck } from "lucide-react";
import { ApiProbeState, AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, ModuleKey } from "@/types/desktop";
import { AUTH_BOUNDARY_NOTICE } from "@/lib/demo-workspaces";
import { getModuleByKey, getVisibleModules } from "@/apps/registry";
import { DemoBoundaryBanner, ErrorState, LoadingState } from "@/components/ui/StatusStates";

interface WorkspaceOverviewAppProps {
  user: AuthUserResponse | null;
  persona: DemoPersonaConfig;
  apiProbe: ApiProbeState;
  onRefreshApi: () => void;
  onOpenModule: (moduleId: ModuleKey) => void;
}

export function WorkspaceOverviewApp({
  user,
  persona,
  apiProbe,
  onRefreshApi,
  onOpenModule,
}: WorkspaceOverviewAppProps) {
  const visibleModules = getVisibleModules({ user, persona });
  const roleSummary =
    user?.active_roles.map((r) => `${r.role_key} (${r.scope_type})`).join(", ") || "None assigned";

  const authenticatedSessionSummary = user
    ? user.tenant_id
      ? `Signed in as ${user.full_name} (${user.email}) · Active Institution: ${user.tenant_name} · Roles: ${roleSummary}.`
      : `Signed in as ${user.full_name} (${user.email}) · ${
          user.membership_status === "none_selected"
            ? "Select an active university membership to enter institutional context."
            : "No university membership assigned yet. Global login never grants automatic university access."
        }`
    : null;

  return (
    <div className="space-y-4">
      {user ? (
        <div
          role="status"
          className="flex items-start gap-2.5 px-3.5 py-2.5 rounded-xl border border-[#2864E8]/30 bg-[#2864E8]/10 text-xs"
        >
          <ShieldCheck className="w-4 h-4 text-[#2864E8] shrink-0 mt-0.5" aria-hidden="true" />
          <span>{authenticatedSessionSummary}</span>
        </div>
      ) : (
        <DemoBoundaryBanner message={AUTH_BOUNDARY_NOTICE.note} />
      )}

      {user && !user.tenant_id && (
        <div className="p-3.5 rounded-xl border border-amber-500/35 bg-amber-500/10 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span>
            {user.membership_status === "none_selected"
              ? "Multiple or active institutional memberships exist on your account."
              : "Need university access? Paste a single-use institutional invitation token."}
          </span>
          <button
            type="button"
            onClick={() => onOpenModule("access")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer"
          >
            <Building2 className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Open Institutions &amp; Access</span>
          </button>
        </div>
      )}

      {user ? (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <button
            type="button"
            onClick={() => onOpenModule("access")}
            className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-left hover:border-[#2864E8] transition-colors cursor-pointer"
          >
            <div className="text-[11px] font-medium text-[var(--campus-muted)]">
              Active Institution
            </div>
            <div className="text-sm font-bold mt-1 truncate">
              {user.tenant_name ?? "No Institution Selected"}
            </div>
            <div className="text-[11px] text-[#2864E8] mt-1">Manage institutions &amp; scope →</div>
          </button>

          <button
            type="button"
            onClick={() => onOpenModule("access")}
            className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-left hover:border-[#2864E8] transition-colors cursor-pointer"
          >
            <div className="text-[11px] font-medium text-[var(--campus-muted)]">
              Institutional Roles
            </div>
            <div className="text-sm font-bold mt-1 truncate">
              {user.tenant_id ? roleSummary : "Global Identity"}
            </div>
            <div className="text-[11px] text-[#2864E8] mt-1">Inspect RBAC permissions →</div>
          </button>

          <button
            type="button"
            onClick={() => onOpenModule(visibleModules[0]?.id ?? "account")}
            className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-left hover:border-[#2864E8] transition-colors cursor-pointer"
          >
            <div className="text-[11px] font-medium text-[var(--campus-muted)]">
              Authorized Modules
            </div>
            <div className="text-sm font-bold mt-1">{visibleModules.length} Accessible</div>
            <div className="text-[11px] text-[#2864E8] mt-1">
              Derived from active backend permissions →
            </div>
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          {persona.summaryCards.map((card) => (
            <button
              key={card.label}
              type="button"
              onClick={() => onOpenModule(card.targetModule)}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-left hover:border-[#2864E8] transition-colors cursor-pointer"
            >
              <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                {card.label}
              </div>
              <div className="text-sm font-bold mt-1">{card.value}</div>
              <div className="text-[11px] text-[#2864E8] mt-1">{card.hint} →</div>
            </button>
          ))}
        </div>
      )}

      {/* Backend API Status Probe */}
      <section
        aria-label="Backend API Status"
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            <h3 className="text-xs font-bold">FastAPI Backend Status Probe</h3>
          </div>
          <button
            type="button"
            onClick={onRefreshApi}
            className="text-xs font-semibold text-[#2864E8] hover:underline cursor-pointer"
          >
            Refresh Status
          </button>
        </div>

        {apiProbe.state === "loading" && <LoadingState label="Checking /api/v1/health and /ready..." />}

        {apiProbe.state === "unreachable" && (
          <ErrorState
            title="Backend API Not Running or Unreachable"
            detail={
              apiProbe.errorMessage ??
              "Start the FastAPI backend locally to inspect live health and database readiness."
            }
            onRetry={onRefreshApi}
          />
        )}

        {(apiProbe.state === "connected" || apiProbe.state === "degraded") && (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Liveness (/api/v1/health)</div>
              <div className="font-bold text-emerald-700 dark:text-emerald-300 mt-0.5">
                {apiProbe.health?.status.toUpperCase()} · {apiProbe.health?.service}
              </div>
            </div>
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Readiness (/api/v1/ready)</div>
              <div
                className={`font-bold mt-0.5 ${
                  apiProbe.state === "connected"
                    ? "text-emerald-700 dark:text-emerald-300"
                    : "text-amber-700 dark:text-amber-300"
                }`}
              >
                {apiProbe.readiness?.checks.database?.status ?? "unknown"} —{" "}
                {apiProbe.readiness?.checks.database?.detail}
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Module Directory */}
      {user ? (
        <section aria-label="Authorized Modules" className="space-y-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
            Authorized Workspace Modules
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {visibleModules
              .filter((mod) => mod.id !== "overview")
              .map((mod) => (
                <div
                  key={mod.id}
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-col justify-between gap-2"
                >
                  <div>
                    <div className="text-xs font-bold">{mod.title}</div>
                    <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                      {mod.description}
                    </p>
                  </div>
                  <div className="flex items-center justify-between pt-1">
                    <button
                      type="button"
                      onClick={() => onOpenModule(mod.id)}
                      className="text-xs font-semibold text-[#2864E8] hover:underline inline-flex items-center gap-1 cursor-pointer"
                    >
                      Open in Window <ArrowRight className="w-3 h-3" aria-hidden="true" />
                    </button>
                    <Link
                      href={`/workspace/${mod.routeSlug}`}
                      className="text-[11px] text-[var(--campus-muted)] hover:underline"
                    >
                      /workspace/{mod.routeSlug}
                    </Link>
                  </div>
                </div>
              ))}
          </div>
        </section>
      ) : (
        <section aria-label="Demonstration Module Previews" className="space-y-2">
          <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
            Demonstration Module Boundaries
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {persona.quickTasks.map((task) => {
              const mod = getModuleByKey(task.targetModule);
              return (
                <div
                  key={task.title}
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-col justify-between gap-2"
                >
                  <div>
                    <div className="text-xs font-bold">{task.title}</div>
                    <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">{task.detail}</p>
                  </div>
                  <div className="flex items-center justify-between pt-1">
                    <button
                      type="button"
                      onClick={() => onOpenModule(task.targetModule)}
                      className="text-xs font-semibold text-[#2864E8] hover:underline inline-flex items-center gap-1 cursor-pointer"
                    >
                      Open in Window <ArrowRight className="w-3 h-3" aria-hidden="true" />
                    </button>
                    {mod && (
                      <Link
                        href={`/workspace/${mod.routeSlug}`}
                        className="text-[11px] text-[var(--campus-muted)] hover:underline"
                      >
                        /workspace/{mod.routeSlug}
                      </Link>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      <div className="flex items-center gap-2 text-[11px] text-[var(--campus-muted)] pt-1">
        <ShieldAlert className="w-3.5 h-3.5 text-amber-500 shrink-0" aria-hidden="true" />
        <span>
          PostgreSQL RLS tenant isolation, Argon2id session authentication, and scope-aware
          institutional RBAC are enforced by the backend across active modules. OIDC SSO and MFA
          remain planned enhancements.
        </span>
      </div>
    </div>
  );
}
