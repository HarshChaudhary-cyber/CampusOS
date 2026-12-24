"use client";

import React from "react";
import { ArrowRight, CalendarDays, FileText, Plus, Users } from "lucide-react";
import { ApplicationSummaryItem, ApplicationStatus } from "@/types/api";
import {
  AdmissionsStatusBadge,
  APPLICATION_STATUS_LABELS,
  formatShortDateTime,
} from "@/apps/admissions/admissions-helpers";
import { EmptyState } from "@/components/ui/StatusStates";

export interface AdmissionsOverviewMetrics {
  cyclesTotal: number | null;
  cyclesDraft: number | null;
  cyclesScheduled: number | null;
  cyclesOpen: number | null;
  applicantsTotal: number | null;
  applicationsTotal: number | null;
  applicationsByStatus: Record<ApplicationStatus, number | null>;
  recentApplications: ApplicationSummaryItem[];
}

export function AdmissionsOverviewTab({
  metrics,
  canViewCycles,
  canManageCycles,
  canViewApplicants,
  canViewApplications,
  onNavigateTab,
  onInspectApplication,
}: {
  metrics: AdmissionsOverviewMetrics;
  canViewCycles: boolean;
  canManageCycles: boolean;
  canViewApplicants: boolean;
  canViewApplications: boolean;
  onNavigateTab: (tab: "cycles" | "applicants" | "applications") => void;
  onInspectApplication: (applicationId: string) => void;
}) {
  const statusKeys: ApplicationStatus[] = [
    "draft",
    "submitted",
    "under_review",
    "approved",
    "rejected",
    "withdrawn",
  ];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-1.5">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Admission Cycles</span>
            <CalendarDays className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
          </div>
          {canViewCycles ? (
            <>
              <div className="text-xl font-bold">{metrics.cyclesTotal ?? "—"}</div>
              <p className="text-[11px] text-[var(--campus-muted)]">
                Draft: {metrics.cyclesDraft ?? "—"} · Scheduled: {metrics.cyclesScheduled ?? "—"} ·
                Open: {metrics.cyclesOpen ?? "—"}
              </p>
            </>
          ) : (
            <p className="text-xs text-[var(--campus-muted)]">
              Unavailable (requires cycle view permission)
            </p>
          )}
        </div>

        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-1.5">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Applicant Directory</span>
            <Users className="w-3.5 h-3.5 text-[#8264E8]" aria-hidden="true" />
          </div>
          {canViewApplicants ? (
            <>
              <div className="text-xl font-bold">{metrics.applicantsTotal ?? "—"}</div>
              <p className="text-[11px] text-[var(--campus-muted)]">
                Institutional prospective student records
              </p>
            </>
          ) : (
            <p className="text-xs text-[var(--campus-muted)]">
              Unavailable (restricted to institutional admissions staff)
            </p>
          )}
        </div>

        <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-1.5">
          <div className="flex items-center justify-between text-[11px] font-semibold text-[var(--campus-muted)]">
            <span>Total Applications</span>
            <FileText className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
          </div>
          {canViewApplications ? (
            <>
              <div className="text-xl font-bold">{metrics.applicationsTotal ?? "—"}</div>
              <p className="text-[11px] text-[var(--campus-muted)]">
                Scoped to your authorized programs
              </p>
            </>
          ) : (
            <p className="text-xs text-[var(--campus-muted)]">
              Unavailable (requires application view permission)
            </p>
          )}
        </div>
      </div>

      {canViewApplications && (
        <section
          aria-label="Applications by Status"
          className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-bold">Applications by Status</h3>
            <button
              type="button"
              onClick={() => onNavigateTab("applications")}
              className="text-xs font-semibold text-[#2864E8] hover:underline inline-flex items-center gap-1 cursor-pointer"
            >
              <span>Manage Applications</span>
              <ArrowRight className="w-3 h-3" aria-hidden="true" />
            </button>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2">
            {statusKeys.map((st) => (
              <div
                key={st}
                className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
              >
                <div className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
                  {APPLICATION_STATUS_LABELS[st]}
                </div>
                <div className="text-sm font-bold mt-0.5">
                  {metrics.applicationsByStatus[st] ?? "—"}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {canViewCycles && metrics.cyclesTotal === 0 && (
        <div className="space-y-2">
          <EmptyState
            title="No admission cycles configured yet"
            description="Create an admission cycle with an application window, supported programs, and form schema to begin intake."
          />
          {canManageCycles && (
            <div className="flex justify-center">
              <button
                type="button"
                onClick={() => onNavigateTab("cycles")}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
              >
                <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Create admission cycle</span>
              </button>
            </div>
          )}
        </div>
      )}

      {canViewApplications && (
        <section
          aria-label="Recent Application Activity"
          className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
        >
          <h3 className="text-xs font-bold">Recent Application Activity</h3>
          {metrics.recentApplications.length === 0 ? (
            <p className="text-xs text-[var(--campus-muted)]">
              No applications recorded yet for your authorized scope.
            </p>
          ) : (
            <ul className="divide-y divide-[var(--campus-border)]">
              {metrics.recentApplications.map((app) => (
                <li key={app.id} className="py-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-bold font-mono">{app.application_number}</span>
                      <AdmissionsStatusBadge status={app.status} />
                      <span className="text-xs font-medium truncate">{app.applicant_name}</span>
                    </div>
                    <p className="text-[11px] text-[var(--campus-muted)]">
                      {app.cycle_code} · {app.program_code} — {app.program_name} · Updated{" "}
                      {formatShortDateTime(app.updated_at)}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onInspectApplication(app.id)}
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                  >
                    Open
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
