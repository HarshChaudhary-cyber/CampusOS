"use client";

import React from "react";
import Link from "next/link";
import { Activity, ArrowRight, Building2, ShieldAlert } from "lucide-react";
import { ApiProbeState, AuthUserResponse } from "@/types/api";
import { DemoPersonaConfig, ModuleKey } from "@/types/desktop";
import { AUTH_BOUNDARY_NOTICE } from "@/lib/demo-workspaces";
import { getModuleByKey } from "@/apps/registry";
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
  const boundaryMessage = user
    ? user.tenant_id
      ? `Signed in as ${user.full_name} (${user.email}) · Active Institution: ${user.tenant_name} · Roles: ${
          user.active_roles.map((r) => `${r.role_key} (${r.scope_type})`).join(", ") || "None"
        }.`
      : `Signed in as ${user.full_name} (${user.email}) · ${
          user.membership_status === "none_selected"
            ? "Select an active university membership to enter institutional context."
            : "No university membership assigned yet. Global login never grants automatic university access."
        }`
    : AUTH_BOUNDARY_NOTICE.note;

  return (
    <div className="space-y-4">
      <DemoBoundaryBanner message={boundaryMessage} />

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

      {/* Backend Foundation Live Probe */}
      <section
        aria-label="Backend API Foundation Status"
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Activity className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            <h3 className="text-xs font-bold">FastAPI Backend Foundation Probe</h3>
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
              <div className="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">
                {apiProbe.health?.status.toUpperCase()} · {apiProbe.health?.service}
              </div>
            </div>
            <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Readiness (/api/v1/ready)</div>
              <div
                className={`font-bold mt-0.5 ${
                  apiProbe.state === "connected"
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-amber-600 dark:text-amber-400"
                }`}
              >
                {apiProbe.readiness?.checks.database?.status ?? "unknown"} —{" "}
                {apiProbe.readiness?.checks.database?.detail}
              </div>
            </div>
          </div>
        )}
      </section>

      {/* Module Route Links */}
      <section aria-label="Module Foundation Routes" className="space-y-2">
        <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--campus-muted)]">
          Foundation Module Boundaries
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

      <div className="flex items-center gap-2 text-[11px] text-[var(--campus-muted)] pt-1">
        <ShieldAlert className="w-3.5 h-3.5 text-amber-500 shrink-0" aria-hidden="true" />
        <span>
          PostgreSQL RLS tenant isolation, Argon2id session authentication, and scope-aware
          institutional RBAC are active. Domain modules (M1–M12), OIDC SSO, and MFA remain
          scheduled for subsequent milestones.
        </span>
      </div>
    </div>
  );
}
