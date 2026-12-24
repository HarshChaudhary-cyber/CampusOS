"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CalendarDays, Compass, FileText, RefreshCw, Users } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import { fetchAcademicYears, fetchPrograms } from "@/lib/academics-client";
import {
  fetchAdmissionCycles,
  fetchApplicants,
  fetchApplications,
  formatAdmissionsApiError,
} from "@/lib/admissions-client";
import {
  AcademicYearItem,
  AdmissionCycleSummaryItem,
  ApplicantSummaryItem,
  ApplicationStatus,
  ApplicationSummaryItem,
  ProgramItem,
} from "@/types/api";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import { PendingConfirmation } from "@/apps/admissions/admissions-helpers";
import {
  AdmissionsOverviewMetrics,
  AdmissionsOverviewTab,
} from "@/apps/admissions/AdmissionsOverviewTab";
import { AdmissionsCyclesTab } from "@/apps/admissions/AdmissionsCyclesTab";
import { AdmissionsApplicantsTab } from "@/apps/admissions/AdmissionsApplicantsTab";
import { AdmissionsApplicationsTab } from "@/apps/admissions/AdmissionsApplicationsTab";

type AdmissionsTabId = "overview" | "cycles" | "applicants" | "applications";

const EMPTY_OVERVIEW: AdmissionsOverviewMetrics = {
  cyclesTotal: null,
  cyclesDraft: null,
  cyclesScheduled: null,
  cyclesOpen: null,
  applicantsTotal: null,
  applicationsTotal: null,
  applicationsByStatus: {
    draft: null,
    submitted: null,
    under_review: null,
    approved: null,
    rejected: null,
    withdrawn: null,
  },
  recentApplications: [],
};

const PAGE_SIZE = 10;

export function AdmissionsApp() {
  const { user, hasPermission, refreshAuth } = useAuth();

  const canViewCycles = hasPermission("admissions.cycle.view");
  const canManageCycles = hasPermission("admissions.cycle.manage");
  const canViewApplicants = hasPermission("admissions.applicant.view");
  const canManageApplicants = hasPermission("admissions.applicant.manage");
  const canViewApplications = hasPermission("admissions.application.view");
  const canCreateApplications = hasPermission("admissions.application.create");
  const canReviewApplications = hasPermission("admissions.application.review");
  const canDecideApplications = hasPermission("admissions.application.decide");
  const canViewPrograms = hasPermission("academic.program.view");
  const canViewStructure = hasPermission("academic.structure.view");

  const hasAnyAdmissionsAccess = canViewCycles || canViewApplicants || canViewApplications;

  const availableTabs = useMemo(
    () =>
      [
        {
          id: "overview" as const,
          label: "Overview",
          icon: Compass,
          allowed: hasAnyAdmissionsAccess,
        },
        {
          id: "cycles" as const,
          label: "Admission Cycles",
          icon: CalendarDays,
          allowed: canViewCycles,
        },
        {
          id: "applicants" as const,
          label: "Applicants",
          icon: Users,
          allowed: canViewApplicants,
        },
        {
          id: "applications" as const,
          label: "Applications",
          icon: FileText,
          allowed: canViewApplications,
        },
      ].filter((t) => t.allowed),
    [hasAnyAdmissionsAccess, canViewCycles, canViewApplicants, canViewApplications]
  );

  const [activeTab, setActiveTab] = useState<AdmissionsTabId>("overview");
  const resolvedTab: AdmissionsTabId = useMemo(() => {
    if (availableTabs.some((t) => t.id === activeTab)) {
      return activeTab;
    }
    return availableTabs[0]?.id ?? "overview";
  }, [activeTab, availableTabs]);

  // Tenant/context generation counter prevents late async responses from prior institutions
  // from overwriting newly selected institutional state.
  const requestSeqRef = useRef(0);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmation | null>(null);

  // Domain state
  const [overviewMetrics, setOverviewMetrics] = useState<AdmissionsOverviewMetrics>(EMPTY_OVERVIEW);
  const [cycles, setCycles] = useState<AdmissionCycleSummaryItem[]>([]);
  const [cyclesTotal, setCyclesTotal] = useState(0);
  const [allCyclesForSelect, setAllCyclesForSelect] = useState<AdmissionCycleSummaryItem[]>([]);
  const [applicants, setApplicants] = useState<ApplicantSummaryItem[]>([]);
  const [applicantsTotal, setApplicantsTotal] = useState(0);
  const [allApplicantsForSelect, setAllApplicantsForSelect] = useState<ApplicantSummaryItem[]>([]);
  const [applications, setApplications] = useState<ApplicationSummaryItem[]>([]);
  const [applicationsTotal, setApplicationsTotal] = useState(0);
  const [programsCatalog, setProgramsCatalog] = useState<ProgramItem[]>([]);
  const [academicYears, setAcademicYears] = useState<AcademicYearItem[]>([]);

  // Pagination & Filters
  const [cycleQuery, setCycleQuery] = useState("");
  const [cycleStatusFilter, setCycleStatusFilter] = useState("");
  const [cyclePage, setCyclePage] = useState(0);

  const [applicantQuery, setApplicantQuery] = useState("");
  const [applicantStatusFilter, setApplicantStatusFilter] = useState("");
  const [applicantPage, setApplicantPage] = useState(0);

  const [appQuery, setAppQuery] = useState("");
  const [appCycleFilter, setAppCycleFilter] = useState("");
  const [appProgramFilter, setAppProgramFilter] = useState("");
  const [appStatusFilter, setAppStatusFilter] = useState("");
  const [appPage, setAppPage] = useState(0);
  const [selectedApplicationId, setSelectedApplicationId] = useState<string | null>(null);

  const handleSessionExpired = useCallback(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const resetContextState = useCallback(() => {
    requestSeqRef.current += 1;
    setOverviewMetrics(EMPTY_OVERVIEW);
    setCycles([]);
    setCyclesTotal(0);
    setAllCyclesForSelect([]);
    setApplicants([]);
    setApplicantsTotal(0);
    setAllApplicantsForSelect([]);
    setApplications([]);
    setApplicationsTotal(0);
    setProgramsCatalog([]);
    setAcademicYears([]);
    setSelectedApplicationId(null);
    setPendingConfirm(null);
    setLoadError(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setCycleQuery("");
    setCycleStatusFilter("");
    setCyclePage(0);
    setApplicantQuery("");
    setApplicantStatusFilter("");
    setApplicantPage(0);
    setAppQuery("");
    setAppCycleFilter("");
    setAppProgramFilter("");
    setAppStatusFilter("");
    setAppPage(0);
  }, []);

  const tenantContextKey = `${user?.tenant_id ?? ""}:${user?.active_membership_id ?? ""}`;

  useEffect(() => {
    resetContextState();
  }, [tenantContextKey, resetContextState]);

  const loadAdmissionsData = useCallback(async () => {
    if (!user?.tenant_id || !hasAnyAdmissionsAccess) {
      return;
    }
    const reqId = ++requestSeqRef.current;
    setLoading(true);
    setLoadError(null);

    try {
      const appStatuses: ApplicationStatus[] = [
        "draft",
        "submitted",
        "under_review",
        "approved",
        "rejected",
        "withdrawn",
      ];

      const [
        cyclesPageRes,
        cyclesAllRes,
        cyclesDraftRes,
        cyclesSchedRes,
        cyclesOpenRes,
        applicantsPageRes,
        applicantsAllRes,
        appsPageRes,
        recentAppsRes,
        programsRes,
        yearsRes,
        ...statusCountRes
      ] = await Promise.all([
        canViewCycles
          ? fetchAdmissionCycles({
              q: cycleQuery || undefined,
              status: cycleStatusFilter || undefined,
              limit: PAGE_SIZE,
              offset: cyclePage * PAGE_SIZE,
            })
          : Promise.resolve(null),
        canViewCycles ? fetchAdmissionCycles({ limit: 100 }) : Promise.resolve(null),
        canViewCycles ? fetchAdmissionCycles({ status: "draft", limit: 1 }) : Promise.resolve(null),
        canViewCycles
          ? fetchAdmissionCycles({ status: "scheduled", limit: 1 })
          : Promise.resolve(null),
        canViewCycles ? fetchAdmissionCycles({ status: "open", limit: 1 }) : Promise.resolve(null),
        canViewApplicants
          ? fetchApplicants({
              q: applicantQuery || undefined,
              status: applicantStatusFilter || undefined,
              limit: PAGE_SIZE,
              offset: applicantPage * PAGE_SIZE,
            })
          : Promise.resolve(null),
        canViewApplicants && canCreateApplications
          ? fetchApplicants({ status: "active", limit: 100 })
          : Promise.resolve(null),
        canViewApplications
          ? fetchApplications({
              cycle_id: appCycleFilter || undefined,
              program_id: appProgramFilter || undefined,
              status: appStatusFilter || undefined,
              q: appQuery || undefined,
              limit: PAGE_SIZE,
              offset: appPage * PAGE_SIZE,
            })
          : Promise.resolve(null),
        canViewApplications ? fetchApplications({ limit: 5 }) : Promise.resolve(null),
        canViewPrograms ? fetchPrograms({ limit: 100 }).catch(() => null) : Promise.resolve(null),
        canViewStructure
          ? fetchAcademicYears({ limit: 100 }).catch(() => null)
          : Promise.resolve(null),
        ...appStatuses.map((st) =>
          canViewApplications
            ? fetchApplications({ status: st, limit: 1 })
            : Promise.resolve(null)
        ),
      ]);

      if (reqId !== requestSeqRef.current) {
        return;
      }

      if (cyclesPageRes) {
        setCycles(cyclesPageRes.items);
        setCyclesTotal(cyclesPageRes.total);
      }
      if (cyclesAllRes) {
        setAllCyclesForSelect(cyclesAllRes.items);
      }
      if (applicantsPageRes) {
        setApplicants(applicantsPageRes.items);
        setApplicantsTotal(applicantsPageRes.total);
      }
      if (applicantsAllRes) {
        setAllApplicantsForSelect(applicantsAllRes.items);
      }
      if (appsPageRes) {
        setApplications(appsPageRes.items);
        setApplicationsTotal(appsPageRes.total);
      }
      if (programsRes) {
        setProgramsCatalog(programsRes.items);
      }
      if (yearsRes) {
        setAcademicYears(yearsRes.items);
      }

      const byStatus: Record<ApplicationStatus, number | null> = {
        draft: null,
        submitted: null,
        under_review: null,
        approved: null,
        rejected: null,
        withdrawn: null,
      };
      appStatuses.forEach((st, idx) => {
        const res = statusCountRes[idx];
        byStatus[st] = res ? res.total : null;
      });

      setOverviewMetrics({
        cyclesTotal: cyclesAllRes ? cyclesAllRes.total : null,
        cyclesDraft: cyclesDraftRes ? cyclesDraftRes.total : null,
        cyclesScheduled: cyclesSchedRes ? cyclesSchedRes.total : null,
        cyclesOpen: cyclesOpenRes ? cyclesOpenRes.total : null,
        applicantsTotal: applicantsPageRes
          ? applicantsPageRes.total
          : null,
        applicationsTotal: recentAppsRes ? recentAppsRes.total : null,
        applicationsByStatus: byStatus,
        recentApplications: recentAppsRes ? recentAppsRes.items : [],
      });

      if (canViewApplicants && !applicantQuery && !applicantStatusFilter && applicantsPageRes) {
        setOverviewMetrics((prev) => ({
          ...prev,
          applicantsTotal: applicantsPageRes.total,
        }));
      } else if (canViewApplicants) {
        const totalResp = await fetchApplicants({ limit: 1 }).catch(() => null);
        if (reqId === requestSeqRef.current && totalResp) {
          setOverviewMetrics((prev) => ({
            ...prev,
            applicantsTotal: totalResp.total,
          }));
        }
      }
    } catch (err) {
      if (reqId !== requestSeqRef.current) return;
      const parsed = formatAdmissionsApiError(err, "Failed to load Admissions workspace data.");
      if (parsed.isSessionExpired) {
        handleSessionExpired();
      }
      setLoadError(parsed.message);
    } finally {
      if (reqId === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    user?.tenant_id,
    hasAnyAdmissionsAccess,
    canViewCycles,
    canViewApplicants,
    canCreateApplications,
    canViewApplications,
    canViewPrograms,
    canViewStructure,
    cycleQuery,
    cycleStatusFilter,
    cyclePage,
    applicantQuery,
    applicantStatusFilter,
    applicantPage,
    appCycleFilter,
    appProgramFilter,
    appStatusFilter,
    appQuery,
    appPage,
    handleSessionExpired,
  ]);

  useEffect(() => {
    void loadAdmissionsData();
  }, [loadAdmissionsData]);

  const runConfirmedAction = async () => {
    if (!pendingConfirm) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await pendingConfirm.run();
      setPendingConfirm(null);
    } catch (err) {
      const parsed = formatAdmissionsApiError(err, "Action failed.");
      if (parsed.isSessionExpired) {
        handleSessionExpired();
      }
      setErrorMsg(parsed.message);
      setPendingConfirm(null);
    } finally {
      setBusy(false);
    }
  };

  if (!user?.tenant_id) {
    return (
      <EmptyState
        title="No Active University Selected"
        description="Admissions records are tenant-isolated via PostgreSQL RLS. Select an active institutional membership in Institutions & Access first."
      />
    );
  }

  if (!hasAnyAdmissionsAccess) {
    return (
      <AccessDeniedState
        requiredPermission="admissions.cycle.view / admissions.applicant.view / admissions.application.view"
        detail="Your active institutional role does not include Admissions access. Requests are verified and audited by backend RBAC."
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wider text-[#2864E8]">
            Admissions &amp; Enrollment (Module 1)
          </p>
          <h2 className="text-sm font-bold">
            {user.tenant_name} ({user.tenant_slug})
          </h2>
          <p className="text-[11px] text-[var(--campus-muted)]">
            Tenant-isolated via PostgreSQL RLS · Scoped to{" "}
            {user.active_roles.map((r) => `${r.role_key} (${r.scope_type})`).join(", ") || "member"}
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadAdmissionsData()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      <div
        role="tablist"
        aria-label="Admissions Sections"
        className="flex flex-wrap gap-1.5 border-b border-[var(--campus-border)] pb-2"
      >
        {availableTabs.map((tab) => {
          const Icon = tab.icon;
          const active = resolvedTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                setErrorMsg(null);
                setStatusMsg(null);
                setActiveTab(tab.id);
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition ${
                active
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      {statusMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-500/35 bg-emerald-500/10 text-xs text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}

      {errorMsg && (
        <ErrorState
          title="Admissions Request Error"
          detail={errorMsg}
          onRetry={() => setErrorMsg(null)}
        />
      )}

      {pendingConfirm && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-label={pendingConfirm.title}
          className="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 space-y-2.5"
        >
          <p className="text-xs font-bold">{pendingConfirm.title}</p>
          <p className="text-xs text-[var(--campus-muted)]">{pendingConfirm.detail}</p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void runConfirmedAction()}
              className={`px-3 py-1.5 rounded-lg text-white text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                pendingConfirm.destructive ? "bg-rose-600" : "bg-[#2864E8]"
              }`}
            >
              {pendingConfirm.confirmLabel}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setPendingConfirm(null)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {loadError ? (
        <ErrorState
          title="Unable to Load Admissions Data"
          detail={loadError}
          onRetry={() => void loadAdmissionsData()}
        />
      ) : loading && cycles.length === 0 && applicants.length === 0 && applications.length === 0 ? (
        <LoadingState label="Loading institutional admissions workspace..." />
      ) : (
        <>
          {resolvedTab === "overview" && (
            <AdmissionsOverviewTab
              metrics={overviewMetrics}
              canViewCycles={canViewCycles}
              canManageCycles={canManageCycles}
              canViewApplicants={canViewApplicants}
              canViewApplications={canViewApplications}
              onNavigateTab={(t) => setActiveTab(t)}
              onInspectApplication={(appId) => {
                setSelectedApplicationId(appId);
                setActiveTab("applications");
              }}
            />
          )}

          {resolvedTab === "cycles" && canViewCycles && (
            <AdmissionsCyclesTab
              cycles={cycles}
              total={cyclesTotal}
              page={cyclePage}
              pageSize={PAGE_SIZE}
              searchQuery={cycleQuery}
              statusFilter={cycleStatusFilter}
              programsCatalog={programsCatalog}
              academicYears={academicYears}
              canManageCycles={canManageCycles}
              busy={busy}
              onSearchChange={setCycleQuery}
              onStatusFilterChange={setCycleStatusFilter}
              onPageChange={setCyclePage}
              onBusyChange={setBusy}
              onError={(msg) => {
                setStatusMsg(null);
                setErrorMsg(msg);
              }}
              onSuccess={(msg) => {
                setErrorMsg(null);
                setStatusMsg(msg);
              }}
              onSessionExpired={handleSessionExpired}
              onConfirm={setPendingConfirm}
              onReload={loadAdmissionsData}
            />
          )}

          {resolvedTab === "applicants" && canViewApplicants && (
            <AdmissionsApplicantsTab
              applicants={applicants}
              total={applicantsTotal}
              page={applicantPage}
              pageSize={PAGE_SIZE}
              searchQuery={applicantQuery}
              statusFilter={applicantStatusFilter}
              canManageApplicants={canManageApplicants}
              busy={busy}
              onSearchChange={setApplicantQuery}
              onStatusFilterChange={setApplicantStatusFilter}
              onPageChange={setApplicantPage}
              onBusyChange={setBusy}
              onError={(msg) => {
                setStatusMsg(null);
                setErrorMsg(msg);
              }}
              onSuccess={(msg) => {
                setErrorMsg(null);
                setStatusMsg(msg);
              }}
              onSessionExpired={handleSessionExpired}
              onReload={loadAdmissionsData}
            />
          )}

          {resolvedTab === "applications" && canViewApplications && (
            <AdmissionsApplicationsTab
              currentUserId={user.id}
              applications={applications}
              total={applicationsTotal}
              page={appPage}
              pageSize={PAGE_SIZE}
              searchQuery={appQuery}
              cycleFilterId={appCycleFilter}
              programFilterId={appProgramFilter}
              statusFilter={appStatusFilter}
              cycles={allCyclesForSelect}
              applicants={allApplicantsForSelect}
              programsCatalog={programsCatalog}
              selectedApplicationId={selectedApplicationId}
              canCreateApplications={canCreateApplications}
              canReviewApplications={canReviewApplications}
              canDecideApplications={canDecideApplications}
              busy={busy}
              onSearchChange={setAppQuery}
              onCycleFilterChange={setAppCycleFilter}
              onProgramFilterChange={setAppProgramFilter}
              onStatusFilterChange={setAppStatusFilter}
              onPageChange={setAppPage}
              onSelectApplicationId={setSelectedApplicationId}
              onBusyChange={setBusy}
              onError={(msg) => {
                setStatusMsg(null);
                setErrorMsg(msg);
              }}
              onSuccess={(msg) => {
                setErrorMsg(null);
                setStatusMsg(msg);
              }}
              onSessionExpired={handleSessionExpired}
              onConfirm={setPendingConfirm}
              onReload={loadAdmissionsData}
            />
          )}
        </>
      )}
    </div>
  );
}
