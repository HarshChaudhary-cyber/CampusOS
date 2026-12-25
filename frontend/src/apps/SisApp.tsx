"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Compass, GraduationCap, RefreshCw, Users } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import { fetchAcademicYears, fetchPrograms } from "@/lib/academics-client";
import { fetchStudents, formatSisApiError } from "@/lib/sis-client";
import {
  AcademicYearItem,
  ProgramItem,
  StudentStatus,
  StudentSummaryItem,
} from "@/types/api";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import { PendingSisConfirmation } from "@/apps/sis/sis-helpers";
import { SisOverviewMetrics, SisOverviewTab } from "@/apps/sis/SisOverviewTab";
import { SisDirectoryTab } from "@/apps/sis/SisDirectoryTab";

type SisTabId = "overview" | "directory";

const EMPTY_OVERVIEW: SisOverviewMetrics = {
  totalStudents: null,
  byStatus: {
    enrolled: null,
    on_leave: null,
    graduated: null,
    suspended: null,
    withdrawn: null,
  },
  recentStudents: [],
};

const PAGE_SIZE = 10;

export function SisApp() {
  const { user, hasPermission, refreshAuth } = useAuth();

  const canViewStudents = hasPermission("sis.student.view");
  const canManageStudents = hasPermission("sis.student.manage");
  const canViewAcademic = hasPermission("sis.academic.view");
  const canManageAcademic = hasPermission("sis.academic.manage");
  const canViewPrograms = hasPermission("academic.program.view");
  const canViewStructure = hasPermission("academic.structure.view");

  const hasAnySisAccess = canViewStudents || canViewAcademic;

  const availableTabs = useMemo(
    () =>
      [
        {
          id: "overview" as const,
          label: "Overview",
          icon: Compass,
          allowed: hasAnySisAccess,
        },
        {
          id: "directory" as const,
          label: "Student Directory",
          icon: Users,
          allowed: canViewStudents,
        },
      ].filter((t) => t.allowed),
    [hasAnySisAccess, canViewStudents]
  );

  const [activeTab, setActiveTab] = useState<SisTabId>("overview");
  const resolvedTab: SisTabId = availableTabs.some((t) => t.id === activeTab)
    ? activeTab
    : (availableTabs[0]?.id ?? "overview");

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [pendingConfirm, setPendingConfirm] = useState<PendingSisConfirmation | null>(null);

  const [overviewMetrics, setOverviewMetrics] = useState<SisOverviewMetrics>(EMPTY_OVERVIEW);
  const [students, setStudents] = useState<StudentSummaryItem[]>([]);
  const [studentsTotal, setStudentsTotal] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [programFilter, setProgramFilter] = useState("");
  const [yearFilter, setYearFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [page, setPage] = useState(0);
  const [selectedStudentId, setSelectedStudentId] = useState<string | null>(null);

  const [programsCatalog, setProgramsCatalog] = useState<ProgramItem[]>([]);
  const [academicYears, setAcademicYears] = useState<AcademicYearItem[]>([]);

  const requestSeqRef = useRef(0);
  const contextKey = `${user?.id ?? "anon"}:${user?.tenant_id ?? "none"}:${user?.active_membership_id ?? "none"}`;

  const resetContextState = useCallback(() => {
    setOverviewMetrics(EMPTY_OVERVIEW);
    setStudents([]);
    setStudentsTotal(0);
    setSelectedStudentId(null);
    setProgramsCatalog([]);
    setAcademicYears([]);
    setLoadError(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setPendingConfirm(null);
    setSessionExpired(false);
  }, []);

  const handleChildError = useCallback((msg: string) => {
    setStatusMsg(null);
    setErrorMsg(msg);
  }, []);

  const handleChildSuccess = useCallback((msg: string) => {
    setErrorMsg(null);
    setStatusMsg(msg);
  }, []);

  const handleSessionExpired = useCallback(() => {
    requestSeqRef.current += 1;
    resetContextState();
    setSessionExpired(true);
    setErrorMsg("Your session expired or was revoked. Please sign in again.");
    void refreshAuth();
  }, [refreshAuth, resetContextState]);

  const loadSisData = useCallback(async () => {
    if (!user?.tenant_id || !hasAnySisAccess) {
      resetContextState();
      return;
    }
    const reqId = ++requestSeqRef.current;
    setLoading(true);
    setLoadError(null);

    try {
      const statuses: StudentStatus[] = [
        "enrolled",
        "on_leave",
        "graduated",
        "suspended",
        "withdrawn",
      ];
      const [
        directoryRes,
        recentRes,
        programsRes,
        yearsRes,
        ...statusCountsRes
      ] = await Promise.all([
        canViewStudents
          ? fetchStudents({
              q: searchQuery || undefined,
              program_id: programFilter || undefined,
              academic_year_id: yearFilter || undefined,
              status: statusFilter || undefined,
              limit: PAGE_SIZE,
              offset: page * PAGE_SIZE,
            })
          : Promise.resolve(null),
        canViewStudents ? fetchStudents({ limit: 5 }) : Promise.resolve(null),
        canViewPrograms ? fetchPrograms({ limit: 100 }).catch(() => null) : Promise.resolve(null),
        canViewStructure
          ? fetchAcademicYears({ limit: 100 }).catch(() => null)
          : Promise.resolve(null),
        ...statuses.map((st) =>
          canViewStudents ? fetchStudents({ status: st, limit: 1 }) : Promise.resolve(null)
        ),
      ]);

      if (reqId !== requestSeqRef.current) return;

      if (directoryRes) {
        setStudents(directoryRes.items);
        setStudentsTotal(directoryRes.total);
      }
      if (programsRes) setProgramsCatalog(programsRes.items);
      if (yearsRes) setAcademicYears(yearsRes.items);

      const byStatus: Record<StudentStatus, number | null> = {
        enrolled: null,
        on_leave: null,
        graduated: null,
        suspended: null,
        withdrawn: null,
      };
      statuses.forEach((st, idx) => {
        const res = statusCountsRes[idx];
        byStatus[st] = res ? res.total : null;
      });
      setOverviewMetrics({
        totalStudents: recentRes ? recentRes.total : null,
        byStatus,
        recentStudents: recentRes ? recentRes.items : [],
      });
    } catch (err) {
      if (reqId !== requestSeqRef.current) return;
      const errStatus = (err as { status?: number })?.status;
      if (errStatus === 401) {
        handleSessionExpired();
        return;
      }
      setLoadError(formatSisApiError(err, "Failed to load Student Information System data."));
    } finally {
      if (reqId === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    user?.tenant_id,
    hasAnySisAccess,
    canViewStudents,
    canViewPrograms,
    canViewStructure,
    searchQuery,
    programFilter,
    yearFilter,
    statusFilter,
    page,
    handleSessionExpired,
    resetContextState,
  ]);

  useEffect(() => {
    requestSeqRef.current += 1;
    resetContextState();
  }, [contextKey, resetContextState]);

  useEffect(() => {
    void loadSisData();
  }, [loadSisData]);

  const executeConfirmedAction = async () => {
    if (!pendingConfirm) return;
    const action = pendingConfirm;
    setPendingConfirm(null);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await action.run();
    } catch (err) {
      const errStatus = (err as { status?: number })?.status;
      if (errStatus === 401) {
        handleSessionExpired();
        return;
      }
      setErrorMsg(formatSisApiError(err, "SIS operation failed."));
    }
  };

  if (!user) {
    return (
      <EmptyState
        title="Sign In Required"
        description="Authenticate with a verified university account to open the Student Information System."
      />
    );
  }

  if (!user.tenant_id) {
    return (
      <EmptyState
        title="No Active University Selected"
        description="Student records are strictly isolated per university via PostgreSQL RLS. Select an active institution first."
      />
    );
  }

  if (!hasAnySisAccess) {
    return (
      <AccessDeniedState
        detail="Your active institutional role does not hold SIS directory or academic association permissions (students cannot view other students' records)."
        requiredPermission="sis.student.view"
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[var(--campus-border)]">
        <div className="flex items-center gap-2">
          <span className="p-2 rounded-xl bg-[#2864E8]/15 text-[#2864E8]">
            <GraduationCap className="w-4 h-4" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-sm font-bold">Student Information System (Module 2)</h2>
            <p className="text-xs text-[var(--campus-muted)]">
              {user.tenant_name ?? "Active Institution"} · Student directory, profiles, and academic
              cohort associations
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void loadSisData()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {sessionExpired && (
        <div
          role="alert"
          className="p-3 rounded-xl border border-rose-500/40 bg-rose-500/10 text-xs flex flex-wrap items-center justify-between gap-2"
        >
          <span className="text-rose-700 dark:text-rose-300 font-semibold">
            Session expired. Sign in again to continue managing student records.
          </span>
          <Link
            href="/login"
            className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white font-semibold"
          >
            Sign In
          </Link>
        </div>
      )}

      {statusMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 text-xs text-emerald-700 dark:text-emerald-300 font-medium"
        >
          {statusMsg}
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          className="p-3 rounded-xl border border-rose-500/40 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300 font-medium"
        >
          {errorMsg}
        </div>
      )}

      <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="SIS Workspace Tabs">
        {availableTabs.map((t) => {
          const Icon = t.icon;
          const selected = resolvedTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => {
                setActiveTab(t.id);
                setErrorMsg(null);
                setStatusMsg(null);
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                selected
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-muted)] hover:text-[var(--campus-text)]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {pendingConfirm && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="sis-confirm-title"
          className="p-4 rounded-xl border border-amber-500/40 bg-amber-500/10 space-y-2.5"
        >
          <h3 id="sis-confirm-title" className="text-xs font-bold">
            {pendingConfirm.title}
          </h3>
          <p className="text-xs text-[var(--campus-muted)]">{pendingConfirm.detail}</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void executeConfirmedAction()}
              className={`px-3 py-1.5 rounded-lg text-white text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                pendingConfirm.destructive ? "bg-rose-600" : "bg-[#2864E8]"
              }`}
            >
              {pendingConfirm.confirmLabel}
            </button>
            <button
              type="button"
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
          title="Unable to Load SIS Workspace"
          detail={loadError}
          onRetry={() => void loadSisData()}
        />
      ) : loading && students.length === 0 && overviewMetrics.totalStudents === null ? (
        <LoadingState label="Loading institutional student directory..." />
      ) : (
        <>
          {resolvedTab === "overview" && (
            <SisOverviewTab
              metrics={overviewMetrics}
              canViewStudents={canViewStudents}
              onOpenDirectory={() => setActiveTab("directory")}
              onInspectStudent={(studentId) => {
                setSelectedStudentId(studentId);
                setActiveTab("directory");
              }}
            />
          )}

          {resolvedTab === "directory" && canViewStudents && (
            <SisDirectoryTab
              students={students}
              total={studentsTotal}
              page={page}
              pageSize={PAGE_SIZE}
              searchQuery={searchQuery}
              programFilterId={programFilter}
              yearFilterId={yearFilter}
              statusFilter={statusFilter}
              programsCatalog={programsCatalog}
              academicYears={academicYears}
              selectedStudentId={selectedStudentId}
              canManageStudents={canManageStudents}
              canManageAcademic={canManageAcademic}
              busy={busy}
              onSearchChange={setSearchQuery}
              onProgramFilterChange={setProgramFilter}
              onYearFilterChange={setYearFilter}
              onStatusFilterChange={setStatusFilter}
              onPageChange={setPage}
              onSelectStudentId={setSelectedStudentId}
              onBusyChange={setBusy}
              onError={handleChildError}
              onSuccess={handleChildSuccess}
              onSessionExpired={handleSessionExpired}
              onConfirm={setPendingConfirm}
              onReload={loadSisData}
            />
          )}
        </>
      )}
    </div>
  );
}
