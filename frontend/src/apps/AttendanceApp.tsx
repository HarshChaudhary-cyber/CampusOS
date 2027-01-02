"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  BarChart3,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  FileCheck2,
  History,
  Lock,
  MinusCircle,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  UserCheck,
  XCircle,
} from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import { fetchDepartments } from "@/lib/access-client";
import {
  correctAttendanceRecords,
  createAttendanceSession,
  fetchAttendanceSessionDetail,
  fetchAttendanceSessions,
  fetchCourseAttendanceSummaries,
  fetchScheduledOccurrences,
  fetchStudentSelfAttendance,
  formatAttendanceApiError,
  lockAttendanceSession,
  markAttendanceRecords,
  reopenAttendanceSession,
  submitAttendanceSession,
} from "@/lib/attendance-client";
import {
  AttendanceCourseSummariesResponse,
  AttendanceMarkStatus,
  AttendanceRecordMarkInput,
  AttendanceSessionDetailItem,
  AttendanceSessionItem,
  AttendanceSessionStatus,
  DepartmentItem,
  ScheduledOccurrenceItem,
  StudentSelfAttendanceResponse,
} from "@/types/api";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";

type AttendanceTabId = "schedule" | "session" | "summaries" | "self";

const MARK_OPTIONS: ReadonlyArray<{
  value: AttendanceMarkStatus;
  label: string;
  activeClass: string;
  badgeClass: string;
  icon: React.ComponentType<{ className?: string }>;
}> = [
  {
    value: "present",
    label: "Present",
    activeClass: "bg-emerald-700 text-white border-emerald-700",
    badgeClass:
      "border-emerald-700/35 bg-emerald-500/15 text-emerald-800 dark:text-emerald-300",
    icon: CheckCircle2,
  },
  {
    value: "absent",
    label: "Absent",
    activeClass: "bg-rose-700 text-white border-rose-700",
    badgeClass: "border-rose-700/35 bg-rose-500/15 text-rose-800 dark:text-rose-300",
    icon: XCircle,
  },
  {
    value: "late",
    label: "Late",
    activeClass: "bg-amber-700 text-white border-amber-700",
    badgeClass: "border-amber-700/35 bg-amber-500/15 text-amber-800 dark:text-amber-300",
    icon: Clock,
  },
  {
    value: "excused",
    label: "Excused",
    activeClass: "bg-sky-700 text-white border-sky-700",
    badgeClass: "border-sky-700/35 bg-sky-500/15 text-sky-800 dark:text-sky-300",
    icon: ShieldAlert,
  },
];

function toIsoDate(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function addDaysIso(iso: string, days: number): string {
  const parts = iso.split("-").map(Number);
  const y = parts[0] ?? 2026;
  const m = parts[1] ?? 1;
  const d = parts[2] ?? 1;
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return dt.toISOString().slice(0, 10);
}

function formatTimeRange(start: string, end: string, tz: string): string {
  return `${start.slice(0, 5)}–${end.slice(0, 5)} (${tz})`;
}

function SessionStatusBadge({ status }: { status: AttendanceSessionStatus | null }) {
  if (status === "open") {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-sky-700/35 bg-sky-500/15 text-sky-800 dark:text-sky-300">
        <ClipboardCheck className="w-3 h-3" aria-hidden="true" />
        Open
      </span>
    );
  }
  if (status === "submitted") {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-amber-700/35 bg-amber-500/15 text-amber-800 dark:text-amber-300">
        <FileCheck2 className="w-3 h-3" aria-hidden="true" />
        Submitted
      </span>
    );
  }
  if (status === "locked") {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-emerald-700/35 bg-emerald-500/15 text-emerald-800 dark:text-emerald-300">
        <Lock className="w-3 h-3" aria-hidden="true" />
        Locked
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-muted)]">
      <MinusCircle className="w-3 h-3" aria-hidden="true" />
      Not Opened
    </span>
  );
}

function MarkStatusBadge({ status }: { status: AttendanceMarkStatus | null }) {
  const opt = MARK_OPTIONS.find((o) => o.value === status);
  if (!opt) {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-muted)]">
        <MinusCircle className="w-3 h-3" aria-hidden="true" />
        Unmarked
      </span>
    );
  }
  const Icon = opt.icon;
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border ${opt.badgeClass}`}
    >
      <Icon className="w-3 h-3" aria-hidden="true" />
      {opt.label}
    </span>
  );
}

export function AttendanceApp() {
  const { user, hasPermission, refreshAuth } = useAuth();

  const canViewSessions = hasPermission("attendance.session.view");
  const canViewReports = hasPermission("attendance.report.view");
  const canViewSelf = hasPermission("attendance.self.view");
  const canViewDepartments = hasPermission("department.view");
  const hasAnyAccess = canViewSessions || canViewReports || canViewSelf;

  const [selectedSession, setSelectedSession] = useState<AttendanceSessionDetailItem | null>(null);

  const availableTabs = useMemo(
    () =>
      [
        {
          id: "schedule" as const,
          label: "Schedule & Sessions",
          icon: CalendarClock,
          allowed: canViewSessions,
        },
        {
          id: "session" as const,
          label: "Session Roster",
          icon: ClipboardCheck,
          allowed: canViewSessions && selectedSession !== null,
        },
        {
          id: "summaries" as const,
          label: "History & Summaries",
          icon: BarChart3,
          allowed: canViewReports,
        },
        {
          id: "self" as const,
          label: "My Attendance",
          icon: UserCheck,
          allowed: canViewSelf,
        },
      ].filter((t) => t.allowed),
    [canViewSessions, canViewReports, canViewSelf, selectedSession]
  );

  const [activeTab, setActiveTab] = useState<AttendanceTabId>("schedule");
  const resolvedTab: AttendanceTabId = availableTabs.some((t) => t.id === activeTab)
    ? activeTab
    : (availableTabs[0]?.id ?? "schedule");

  const todayIso = useMemo(() => toIsoDate(new Date()), []);
  const [fromDate, setFromDate] = useState<string>(todayIso);
  const [toDate, setToDate] = useState<string>(() => addDaysIso(todayIso, 6));
  const [departmentFilter, setDepartmentFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<AttendanceSessionStatus | "">("");
  const [onlyMine, setOnlyMine] = useState<boolean>(false);

  const [departments, setDepartments] = useState<DepartmentItem[]>([]);
  const [occurrences, setOccurrences] = useState<ScheduledOccurrenceItem[]>([]);
  const [sessions, setSessions] = useState<AttendanceSessionItem[]>([]);
  const [summaries, setSummaries] = useState<AttendanceCourseSummariesResponse | null>(null);
  const [selfData, setSelfData] = useState<StudentSelfAttendanceResponse | null>(null);

  // Local draft marks keyed by student_id for the active session
  const [draftMarks, setDraftMarks] = useState<
    Record<string, { status: AttendanceMarkStatus; remark: string }>
  >({});

  // Correction / Reopen UI state
  const [correctionStudentId, setCorrectionStudentId] = useState<string>("");
  const [correctionStatus, setCorrectionStatus] = useState<AttendanceMarkStatus>("present");
  const [correctionRemark, setCorrectionRemark] = useState<string>("");
  const [correctionReason, setCorrectionReason] = useState<string>("");
  const [reopenReason, setReopenReason] = useState<string>("");
  const [confirmLockPending, setConfirmLockPending] = useState(false);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const reqSeqRef = useRef(0);
  const contextKey = `${user?.id ?? "anon"}:${user?.tenant_id ?? "none"}:${user?.active_membership_id ?? "none"}`;
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;

  const syncDraftsFromSession = useCallback((detail: AttendanceSessionDetailItem) => {
    const nextDrafts: Record<string, { status: AttendanceMarkStatus; remark: string }> = {};
    for (const entry of detail.roster) {
      if (entry.attendance_status !== null) {
        nextDrafts[entry.student_id] = {
          status: entry.attendance_status,
          remark: entry.remark ?? "",
        };
      }
    }
    setDraftMarks(nextDrafts);
    const firstEntry = detail.roster[0];
    if (firstEntry) {
      setCorrectionStudentId((prev) =>
        detail.roster.some((r) => r.student_id === prev) ? prev : firstEntry.student_id
      );
    } else {
      setCorrectionStudentId("");
    }
  }, []);

  const loadWorkspace = useCallback(async () => {
    const seq = ++reqSeqRef.current;
    const expectedScope = contextKey;
    if (!hasAnyAccess || !user?.tenant_id) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setLoadError(null);
    try {
      const [deptsRes, occRes, sessRes, sumRes, selfRes] = await Promise.all([
        canViewDepartments ? fetchDepartments() : Promise.resolve([] as DepartmentItem[]),
        canViewSessions
          ? fetchScheduledOccurrences({
              from_date: fromDate,
              to_date: toDate,
              department_id: departmentFilter || undefined,
              only_mine: onlyMine || undefined,
              limit: 100,
            })
          : Promise.resolve({ items: [] as ScheduledOccurrenceItem[], total: 0, limit: 100, offset: 0 }),
        canViewSessions
          ? fetchAttendanceSessions({
              from_date: fromDate,
              to_date: toDate,
              department_id: departmentFilter || undefined,
              status: statusFilter,
              only_mine: onlyMine || undefined,
              limit: 100,
            })
          : Promise.resolve({ items: [] as AttendanceSessionItem[], total: 0, limit: 100, offset: 0 }),
        canViewReports
          ? fetchCourseAttendanceSummaries({
              department_id: departmentFilter || undefined,
              only_mine: onlyMine || undefined,
            })
          : Promise.resolve(null),
        canViewSelf ? fetchStudentSelfAttendance() : Promise.resolve(null),
      ]);

      if (seq !== reqSeqRef.current || scopeKeyRef.current !== expectedScope) return;
      setDepartments(deptsRes);
      setOccurrences(occRes.items);
      setSessions(sessRes.items);
      setSummaries(sumRes);
      setSelfData(selfRes);
    } catch (err) {
      if (seq !== reqSeqRef.current || scopeKeyRef.current !== expectedScope) return;
      setLoadError(formatAttendanceApiError(err, "Unable to load Attendance workspace."));
    } finally {
      if (seq === reqSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    hasAnyAccess,
    user?.tenant_id,
    canViewDepartments,
    canViewSessions,
    canViewReports,
    canViewSelf,
    fromDate,
    toDate,
    departmentFilter,
    statusFilter,
    onlyMine,
  ]);

  useEffect(() => {
    reqSeqRef.current += 1;
    setSelectedSession(null);
    setDraftMarks({});
    setDepartments([]);
    setOccurrences([]);
    setSessions([]);
    setSummaries(null);
    setSelfData(null);
    setDepartmentFilter("");
    setStatusFilter("");
    setOnlyMine(false);
    setCorrectionStudentId("");
    setCorrectionRemark("");
    setCorrectionReason("");
    setReopenReason("");
    setConfirmLockPending(false);
    setLoadError(null);
    setStatusMsg(null);
    setErrorMsg(null);
  }, [contextKey]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  const dirtyStudentCount = useMemo(() => {
    if (!selectedSession) return 0;
    let dirty = 0;
    for (const entry of selectedSession.roster) {
      const draft = draftMarks[entry.student_id];
      if (!draft) continue;
      if (
        entry.attendance_status !== draft.status ||
        (entry.remark ?? "") !== draft.remark.trim()
      ) {
        dirty += 1;
      }
    }
    return dirty;
  }, [selectedSession, draftMarks]);

  const handleOpenOccurrence = async (occ: ScheduledOccurrenceItem) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    setConfirmLockPending(false);
    try {
      const detail = occ.attendance_session_id
        ? await fetchAttendanceSessionDetail(occ.attendance_session_id)
        : await createAttendanceSession({
            timetable_session_id: occ.timetable_session_id,
            occurrence_date: occ.occurrence_date,
          });
      setSelectedSession(detail);
      syncDraftsFromSession(detail);
      setActiveTab("session");
      setStatusMsg(
        occ.attendance_session_id
          ? `Loaded attendance session for ${detail.course_code} ${detail.section_code} (${detail.occurrence_date}).`
          : `Opened attendance session for ${detail.course_code} ${detail.section_code} (${detail.occurrence_date}).`
      );
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to open attendance session."));
    } finally {
      setBusy(false);
    }
  };

  const handleSelectSession = async (sessionId: string) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    setConfirmLockPending(false);
    try {
      const detail = await fetchAttendanceSessionDetail(sessionId);
      setSelectedSession(detail);
      syncDraftsFromSession(detail);
      setActiveTab("session");
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to load attendance session."));
    } finally {
      setBusy(false);
    }
  };

  const setStudentDraftStatus = (studentId: string, status: AttendanceMarkStatus) => {
    setDraftMarks((prev) => ({
      ...prev,
      [studentId]: {
        status,
        remark: prev[studentId]?.remark ?? "",
      },
    }));
  };

  const setStudentDraftRemark = (studentId: string, remark: string) => {
    setDraftMarks((prev) => {
      const existing = prev[studentId];
      if (!existing) return prev;
      return {
        ...prev,
        [studentId]: {
          ...existing,
          remark,
        },
      };
    });
  };

  const applyBulkStatus = (status: AttendanceMarkStatus, unmarkedOnly: boolean) => {
    if (!selectedSession) return;
    setDraftMarks((prev) => {
      const next = { ...prev };
      for (const entry of selectedSession.roster) {
        if (!entry.registration_active) continue;
        if (unmarkedOnly && next[entry.student_id]) continue;
        next[entry.student_id] = {
          status,
          remark: next[entry.student_id]?.remark ?? "",
        };
      }
      return next;
    });
  };

  const handleSaveMarks = async (): Promise<AttendanceSessionDetailItem | null> => {
    if (!selectedSession) return null;
    const records: AttendanceRecordMarkInput[] = [];
    for (const entry of selectedSession.roster) {
      if (!entry.registration_active) continue;
      const draft = draftMarks[entry.student_id];
      if (!draft) continue;
      records.push({
        student_id: entry.student_id,
        status: draft.status,
        remark: draft.remark.trim() || null,
      });
    }
    if (records.length === 0) {
      setErrorMsg("Select an attendance status for at least one student before saving.");
      return null;
    }

    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await markAttendanceRecords(selectedSession.id, { records });
      setSelectedSession(updated);
      syncDraftsFromSession(updated);
      setStatusMsg(`Saved attendance marks for ${records.length} student(s).`);
      await loadWorkspace();
      return updated;
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to save attendance marks."));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitSession = async () => {
    if (!selectedSession) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      let current = selectedSession;
      if (dirtyStudentCount > 0) {
        const records: AttendanceRecordMarkInput[] = [];
        for (const entry of selectedSession.roster) {
          if (!entry.registration_active) continue;
          const draft = draftMarks[entry.student_id];
          if (draft) {
            records.push({
              student_id: entry.student_id,
              status: draft.status,
              remark: draft.remark.trim() || null,
            });
          }
        }
        if (records.length > 0) {
          current = await markAttendanceRecords(selectedSession.id, { records });
        }
      }
      const submitted = await submitAttendanceSession(current.id);
      setSelectedSession(submitted);
      syncDraftsFromSession(submitted);
      setStatusMsg(
        `Submitted attendance session for ${submitted.course_code} ${submitted.section_code}.`
      );
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to submit attendance session."));
    } finally {
      setBusy(false);
    }
  };

  const handleLockSession = async () => {
    if (!selectedSession) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const locked = await lockAttendanceSession(selectedSession.id);
      setSelectedSession(locked);
      syncDraftsFromSession(locked);
      setConfirmLockPending(false);
      setStatusMsg(
        `Locked attendance session for ${locked.course_code} ${locked.section_code}. Ordinary edits are now blocked.`
      );
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to lock attendance session."));
    } finally {
      setBusy(false);
    }
  };

  const handleReopenSession = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedSession) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const reopened = await reopenAttendanceSession(selectedSession.id, {
        reason: reopenReason.trim(),
      });
      setSelectedSession(reopened);
      syncDraftsFromSession(reopened);
      setReopenReason("");
      setStatusMsg("Attendance session reopened for authorized editing and re-submission.");
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to reopen attendance session."));
    } finally {
      setBusy(false);
    }
  };

  const handleApplyCorrection = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedSession || !correctionStudentId) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const corrected = await correctAttendanceRecords(selectedSession.id, {
        reason: correctionReason.trim(),
        corrections: [
          {
            student_id: correctionStudentId,
            status: correctionStatus,
            remark: correctionRemark.trim() || null,
          },
        ],
      });
      setSelectedSession(corrected);
      syncDraftsFromSession(corrected);
      setCorrectionReason("");
      setCorrectionRemark("");
      setStatusMsg("Audited attendance correction saved.");
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatAttendanceApiError(err, "Unable to apply audited correction."));
    } finally {
      setBusy(false);
    }
  };

  if (!user) {
    return <LoadingState label="Checking active university session..." />;
  }

  if (!user.tenant_id) {
    return (
      <EmptyState
        title="No Active University Context"
        description="Select or activate an institutional membership from the System Bar to access Attendance Management."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        requiredPermission="attendance.session.view | attendance.report.view | attendance.self.view"
        detail="Your current institutional role does not grant access to Attendance Management."
      />
    );
  }

  const metricOpen = sessions.filter((s) => s.status === "open").length;
  const metricSubmitted = sessions.filter((s) => s.status === "submitted").length;
  const metricLocked = sessions.filter((s) => s.status === "locked").length;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-[var(--campus-border)]">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Attendance Sections">
          {availableTabs.map((t) => {
            const Icon = t.icon;
            const active = resolvedTab === t.id;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveTab(t.id)}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition-colors ${
                  active
                    ? "bg-[#2864E8] text-white"
                    : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)] hover:border-[#2864E8]/50"
                }`}
              >
                <Icon className="w-3.5 h-3.5" aria-hidden="true" />
                {t.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={() => {
            void refreshAuth();
            void loadWorkspace();
          }}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold hover:border-[#2864E8]/50 cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {statusMsg && (
        <div
          role="status"
          className="flex items-start gap-2 px-3 py-2 rounded-xl border border-emerald-700/35 bg-emerald-500/15 text-xs font-medium text-emerald-800 dark:text-emerald-300"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{statusMsg}</span>
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          className="flex items-start gap-2 px-3 py-2 rounded-xl border border-rose-700/35 bg-rose-500/15 text-xs font-medium text-rose-800 dark:text-rose-300"
        >
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span>{errorMsg}</span>
        </div>
      )}

      {loadError ? (
        <ErrorState title="Attendance Load Error" detail={loadError} onRetry={() => void loadWorkspace()} />
      ) : loading && occurrences.length === 0 && sessions.length === 0 && !selfData ? (
        <LoadingState label="Loading scheduled classes and attendance data..." />
      ) : (
        <>
          {resolvedTab === "schedule" && canViewSessions && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Scheduled Classes
                  </div>
                  <div className="text-lg font-bold mt-0.5">{occurrences.length}</div>
                </div>
                <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Open Sessions
                  </div>
                  <div className="text-lg font-bold mt-0.5 text-sky-800 dark:text-sky-300">
                    {metricOpen}
                  </div>
                </div>
                <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Submitted
                  </div>
                  <div className="text-lg font-bold mt-0.5 text-amber-800 dark:text-amber-300">
                    {metricSubmitted}
                  </div>
                </div>
                <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
                  <div className="text-[11px] font-medium text-[var(--campus-muted)]">
                    Locked
                  </div>
                  <div className="text-lg font-bold mt-0.5 text-emerald-800 dark:text-emerald-300">
                    {metricLocked}
                  </div>
                </div>
              </div>

              <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
                <label className="block space-y-1">
                  <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                    From Date
                  </span>
                  <input
                    type="date"
                    value={fromDate}
                    onChange={(e) => setFromDate(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                    To Date
                  </span>
                  <input
                    type="date"
                    value={toDate}
                    onChange={(e) => setToDate(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                    Department
                  </span>
                  <select
                    value={departmentFilter}
                    onChange={(e) => setDepartmentFilter(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All Authorized Departments</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                    Session Status
                  </span>
                  <select
                    value={statusFilter}
                    onChange={(e) =>
                      setStatusFilter(e.target.value as AttendanceSessionStatus | "")
                    }
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All Statuses</option>
                    <option value="open">Open</option>
                    <option value="submitted">Submitted</option>
                    <option value="locked">Locked</option>
                  </select>
                </label>

                <label className="flex items-center gap-2 py-1.5 text-xs font-medium cursor-pointer">
                  <input
                    type="checkbox"
                    checked={onlyMine}
                    onChange={(e) => setOnlyMine(e.target.checked)}
                    className="rounded border-[var(--campus-border)]"
                  />
                  My Assigned Classes Only
                </label>
              </div>

              <section aria-labelledby="att-occ-heading" className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <h2 id="att-occ-heading" className="text-xs font-bold uppercase tracking-wider">
                    Scheduled Teaching Occurrences ({occurrences.length})
                  </h2>
                  <Link
                    href="/workspace/academics"
                    className="text-[11px] font-semibold text-[#2864E8] hover:underline"
                  >
                    Manage Timetables & Registrations →
                  </Link>
                </div>

                {occurrences.length === 0 ? (
                  <EmptyState
                    title="No Scheduled Occurrences in Date Range"
                    description="Publish a timetable and adjust the date window above to view scheduled classes ready for attendance."
                  />
                ) : (
                  <div className="space-y-2">
                    {occurrences.map((occ) => (
                      <div
                        key={`${occ.timetable_session_id}:${occ.occurrence_date}`}
                        className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3"
                      >
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-bold">
                              {occ.course_code} · {occ.section_code}
                            </span>
                            <span className="text-xs text-[var(--campus-muted)]">
                              {occ.course_title}
                            </span>
                            <SessionStatusBadge status={occ.attendance_status} />
                          </div>
                          <div className="text-[11px] text-[var(--campus-muted)] flex flex-wrap gap-x-3 gap-y-1">
                            <span>
                              Date: {occ.occurrence_date} ({occ.day_of_week})
                            </span>
                            <span>
                              Time:{" "}
                              {formatTimeRange(
                                occ.scheduled_start_time,
                                occ.scheduled_end_time,
                                occ.timetable_timezone
                              )}
                            </span>
                            <span>
                              Room: {occ.room_code} ({occ.room_name})
                            </span>
                            <span>Faculty: {occ.faculty_name ?? "Unassigned"}</span>
                            <span>Eligible Students: {occ.eligible_student_count}</span>
                          </div>
                          {occ.summary && (
                            <div className="text-[11px] font-medium text-[var(--campus-text)]">
                              Marked {occ.summary.marked_count}/{occ.summary.eligible_count} ·
                              Present {occ.summary.present_count} · Absent{" "}
                              {occ.summary.absent_count} · Late {occ.summary.late_count} · Excused{" "}
                              {occ.summary.excused_count}
                            </div>
                          )}
                        </div>

                        <div className="flex items-center gap-2 shrink-0">
                          {occ.attendance_session_id ? (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleOpenOccurrence(occ)}
                              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1e53c9] cursor-pointer disabled:opacity-50"
                            >
                              {occ.attendance_status === "open"
                                ? "Mark Roster"
                                : "Inspect Session"}
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={busy || !occ.can_open}
                              onClick={() => void handleOpenOccurrence(occ)}
                              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1e53c9] cursor-pointer disabled:opacity-50"
                            >
                              Open Attendance
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section aria-labelledby="att-sessions-heading" className="space-y-2">
                <h2
                  id="att-sessions-heading"
                  className="text-xs font-bold uppercase tracking-wider"
                >
                  Opened Attendance Sessions ({sessions.length})
                </h2>

                {sessions.length === 0 ? (
                  <EmptyState
                    title="No Opened Sessions in Filter"
                    description="Open attendance for a scheduled class above to begin recording student attendance."
                  />
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)] text-[11px] text-[var(--campus-muted)]">
                        <tr>
                          <th className="py-2 px-3">Date & Time</th>
                          <th className="py-2 px-3">Course / Section</th>
                          <th className="py-2 px-3">Faculty</th>
                          <th className="py-2 px-3">Status</th>
                          <th className="py-2 px-3">Marked Breakdown</th>
                          <th className="py-2 px-3 text-right">Action</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--campus-border)]">
                        {sessions.map((sess) => (
                          <tr key={sess.id}>
                            <td className="py-2 px-3 whitespace-nowrap">
                              <div className="font-semibold">{sess.occurrence_date}</div>
                              <div className="text-[11px] text-[var(--campus-muted)]">
                                {formatTimeRange(
                                  sess.scheduled_start_time,
                                  sess.scheduled_end_time,
                                  sess.timezone
                                )}
                              </div>
                            </td>
                            <td className="py-2 px-3">
                              <div className="font-semibold">
                                {sess.course_code} · {sess.section_code}
                              </div>
                              <div className="text-[11px] text-[var(--campus-muted)]">
                                {sess.department_code} · {sess.academic_term_code}
                              </div>
                            </td>
                            <td className="py-2 px-3">{sess.faculty_name ?? "—"}</td>
                            <td className="py-2 px-3">
                              <SessionStatusBadge status={sess.status} />
                            </td>
                            <td className="py-2 px-3">
                              <div>
                                {sess.summary.marked_count}/{sess.summary.eligible_count} marked
                              </div>
                              <div className="text-[11px] text-[var(--campus-muted)]">
                                P:{sess.summary.present_count} A:{sess.summary.absent_count} L:
                                {sess.summary.late_count} E:{sess.summary.excused_count}
                              </div>
                            </td>
                            <td className="py-2 px-3 text-right">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void handleSelectSession(sess.id)}
                                className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] font-semibold hover:border-[#2864E8] cursor-pointer"
                              >
                                View
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          )}

          {resolvedTab === "session" && selectedSession && (
            <div className="space-y-4">
              <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-sm font-bold">
                        {selectedSession.course_code} — {selectedSession.course_title} (
                        {selectedSession.section_code})
                      </h2>
                      <SessionStatusBadge status={selectedSession.status} />
                    </div>
                    <p className="text-xs text-[var(--campus-muted)] mt-1">
                      {selectedSession.occurrence_date} ·{" "}
                      {formatTimeRange(
                        selectedSession.scheduled_start_time,
                        selectedSession.scheduled_end_time,
                        selectedSession.timezone
                      )}{" "}
                      · Faculty: {selectedSession.faculty_name ?? "Unassigned"} · Term:{" "}
                      {selectedSession.academic_term_code}
                    </p>
                  </div>

                  <button
                    type="button"
                    onClick={() => setActiveTab("schedule")}
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs font-semibold hover:border-[#2864E8] cursor-pointer"
                  >
                    Back to Schedule
                  </button>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-6 gap-2 text-xs">
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Eligible</div>
                    <div className="font-bold">{selectedSession.summary.eligible_count}</div>
                  </div>
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Unmarked</div>
                    <div className="font-bold">{selectedSession.summary.unmarked_count}</div>
                  </div>
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Present</div>
                    <div className="font-bold text-emerald-800 dark:text-emerald-300">
                      {selectedSession.summary.present_count}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Absent</div>
                    <div className="font-bold text-rose-800 dark:text-rose-300">
                      {selectedSession.summary.absent_count}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Late</div>
                    <div className="font-bold text-amber-800 dark:text-amber-300">
                      {selectedSession.summary.late_count}
                    </div>
                  </div>
                  <div className="p-2 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]">
                    <div className="text-[11px] text-[var(--campus-muted)]">Excused</div>
                    <div className="font-bold text-sky-800 dark:text-sky-300">
                      {selectedSession.summary.excused_count}
                    </div>
                  </div>
                </div>

                {selectedSession.can_mark && (
                  <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[var(--campus-border)]">
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy || selectedSession.roster.length === 0}
                        onClick={() => applyBulkStatus("present", true)}
                        className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold hover:border-[#2864E8] cursor-pointer disabled:opacity-50"
                      >
                        Mark Unmarked Present
                      </button>
                      <button
                        type="button"
                        disabled={busy || selectedSession.roster.length === 0}
                        onClick={() => applyBulkStatus("present", false)}
                        className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold hover:border-[#2864E8] cursor-pointer disabled:opacity-50"
                      >
                        Mark All Present
                      </button>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy || Object.keys(draftMarks).length === 0}
                        onClick={() => void handleSaveMarks()}
                        className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1e53c9] cursor-pointer disabled:opacity-50"
                      >
                        Save Attendance Marks
                        {dirtyStudentCount > 0 ? ` (${dirtyStudentCount} changed)` : ""}
                      </button>
                      {selectedSession.can_submit && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleSubmitSession()}
                          className="px-3 py-1.5 rounded-lg bg-amber-700 text-white text-xs font-semibold hover:bg-amber-800 cursor-pointer disabled:opacity-50"
                        >
                          Submit Attendance Session
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {selectedSession.status === "submitted" && selectedSession.can_lock && (
                  <div className="p-3 rounded-xl border border-amber-700/35 bg-amber-500/10 flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs">
                      <span className="font-bold">Submitted:</span> Ordinary faculty editing is
                      now blocked. Lock the session to finalize the official attendance record.
                    </div>
                    {!confirmLockPending ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmLockPending(true)}
                        className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-semibold hover:bg-emerald-800 cursor-pointer disabled:opacity-50"
                      >
                        Lock Session
                      </button>
                    ) : (
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleLockSession()}
                          className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white text-xs font-semibold hover:bg-emerald-800 cursor-pointer"
                        >
                          Confirm Lock
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => setConfirmLockPending(false)}
                          className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                )}

                {selectedSession.status === "locked" && !selectedSession.can_correct && (
                  <div
                    role="note"
                    className="p-3 rounded-xl border border-emerald-700/35 bg-emerald-500/10 text-xs text-emerald-800 dark:text-emerald-300 flex items-center gap-2"
                  >
                    <Lock className="w-4 h-4 shrink-0" aria-hidden="true" />
                    <span>
                      This attendance session is locked. Contact your Department Head or Registrar
                      if an audited correction is required.
                    </span>
                  </div>
                )}
              </div>

              {selectedSession.roster.length === 0 ? (
                <EmptyState
                  title="No Registered Students in Section"
                  description="Enroll and register eligible students into this course section from Course Management before marking attendance."
                />
              ) : (
                <div className="space-y-2">
                  {selectedSession.roster.map((entry) => {
                    const draft = draftMarks[entry.student_id];
                    const effectiveStatus = draft?.status ?? entry.attendance_status;
                    return (
                      <div
                        key={entry.student_id}
                        className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3"
                      >
                        <div className="space-y-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-bold">{entry.student_name}</span>
                            <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-[var(--campus-surface)] border border-[var(--campus-border)]">
                              {entry.student_number}
                            </span>
                            <MarkStatusBadge status={effectiveStatus} />
                            {!entry.registration_active && (
                              <span className="text-[11px] px-1.5 py-0.5 rounded border border-amber-700/35 bg-amber-500/10 text-amber-800 dark:text-amber-300 font-semibold">
                                Dropped (Historical Record)
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-[var(--campus-muted)]">
                            {entry.institutional_email ?? "No institutional email"}
                            {entry.last_correction_reason
                              ? ` · Last corrected: ${entry.last_correction_reason}`
                              : ""}
                          </div>
                        </div>

                        {selectedSession.can_mark && entry.registration_active ? (
                          <div className="flex flex-wrap items-center gap-2">
                            <div
                              className="flex flex-wrap gap-1"
                              role="group"
                              aria-label={`Attendance status for ${entry.student_name}`}
                            >
                              {MARK_OPTIONS.map((opt) => {
                                const Icon = opt.icon;
                                const isSelected = draft?.status === opt.value;
                                return (
                                  <button
                                    key={opt.value}
                                    type="button"
                                    aria-pressed={isSelected}
                                    onClick={() =>
                                      setStudentDraftStatus(entry.student_id, opt.value)
                                    }
                                    className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border text-xs font-semibold cursor-pointer transition-colors ${
                                      isSelected
                                        ? opt.activeClass
                                        : "border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8]/50"
                                    }`}
                                  >
                                    <Icon className="w-3.5 h-3.5" aria-hidden="true" />
                                    {opt.label}
                                  </button>
                                );
                              })}
                            </div>
                            <input
                              type="text"
                              aria-label={`Remark for ${entry.student_name}`}
                              placeholder="Optional remark"
                              value={draft?.remark ?? ""}
                              onChange={(e) =>
                                setStudentDraftRemark(entry.student_id, e.target.value)
                              }
                              disabled={!draft}
                              maxLength={250}
                              className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs w-44 disabled:opacity-50"
                            />
                          </div>
                        ) : (
                          <div className="text-xs text-[var(--campus-muted)]">
                            {entry.remark ? `Remark: ${entry.remark}` : "Read-only"}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}

              {selectedSession.can_correct && selectedSession.roster.length > 0 && (
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <form
                    onSubmit={handleApplyCorrection}
                    className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
                  >
                    <h3 className="text-xs font-bold uppercase tracking-wider">
                      Authorized Attendance Correction (Audited)
                    </h3>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                          Student
                        </span>
                        <select
                          value={correctionStudentId}
                          onChange={(e) => setCorrectionStudentId(e.target.value)}
                          required
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        >
                          {selectedSession.roster.map((entry) => (
                            <option key={entry.student_id} value={entry.student_id}>
                              {entry.student_number} — {entry.student_name} (
                              {entry.attendance_status ?? "unmarked"})
                            </option>
                          ))}
                        </select>
                      </label>

                      <label className="block space-y-1">
                        <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                          Corrected Status
                        </span>
                        <select
                          value={correctionStatus}
                          onChange={(e) =>
                            setCorrectionStatus(e.target.value as AttendanceMarkStatus)
                          }
                          className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                        >
                          {MARK_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </label>
                    </div>

                    <label className="block space-y-1">
                      <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                        Mandatory Correction Reason
                      </span>
                      <input
                        type="text"
                        required
                        minLength={5}
                        placeholder="e.g. Approved medical leave note verified by HOD"
                        value={correctionReason}
                        onChange={(e) => setCorrectionReason(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </label>

                    <label className="block space-y-1">
                      <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                        Updated Remark (Optional)
                      </span>
                      <input
                        type="text"
                        placeholder="Optional note stored on the student record"
                        value={correctionRemark}
                        onChange={(e) => setCorrectionRemark(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </label>

                    <button
                      type="submit"
                      disabled={busy || correctionReason.trim().length < 5}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold hover:bg-[#1e53c9] cursor-pointer disabled:opacity-50"
                    >
                      Apply Audited Correction
                    </button>
                  </form>

                  <form
                    onSubmit={handleReopenSession}
                    className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
                  >
                    <h3 className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5">
                      <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
                      Reopen Session for Re-Marking
                    </h3>
                    <p className="text-xs text-[var(--campus-muted)]">
                      Transitions this {selectedSession.status} session back to{" "}
                      <strong>open</strong> with a permanent audit entry so bulk marks can be
                      updated and re-submitted.
                    </p>
                    <label className="block space-y-1">
                      <span className="text-[11px] font-semibold text-[var(--campus-muted)]">
                        Mandatory Reopen Reason
                      </span>
                      <input
                        type="text"
                        required
                        minLength={5}
                        placeholder="e.g. Faculty requested full roster verification"
                        value={reopenReason}
                        onChange={(e) => setReopenReason(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </label>
                    <button
                      type="submit"
                      disabled={busy || reopenReason.trim().length < 5}
                      className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold hover:border-[#2864E8] cursor-pointer disabled:opacity-50"
                    >
                      Reopen Attendance Session
                    </button>
                  </form>
                </div>
              )}

              <section aria-labelledby="att-audit-heading" className="space-y-2">
                <h3
                  id="att-audit-heading"
                  className="text-xs font-bold uppercase tracking-wider flex items-center gap-1.5"
                >
                  <History className="w-3.5 h-3.5" aria-hidden="true" />
                  Append-Only Session Audit Trail ({selectedSession.audit_events.length})
                </h3>
                <div className="space-y-1.5">
                  {selectedSession.audit_events.map((ev) => (
                    <div
                      key={ev.id}
                      className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <span className="font-bold">{ev.action}</span>
                        {ev.student_number ? ` · ${ev.student_number} (${ev.student_name})` : ""}
                        {ev.previous_status || ev.new_status
                          ? ` · ${ev.previous_status ?? "none"} → ${ev.new_status ?? "none"}`
                          : ""}
                        {ev.reason ? ` · Reason: ${ev.reason}` : ""}
                      </div>
                      <div className="text-[11px] text-[var(--campus-muted)]">
                        {ev.actor_name ?? "System"} · {new Date(ev.created_at).toLocaleString()}
                      </div>
                    </div>
                  ))}
                </div>
              </section>
            </div>
          )}

          {resolvedTab === "summaries" && canViewReports && (
            <div className="space-y-4">
              <section aria-labelledby="att-sec-sum-heading" className="space-y-2">
                <h2
                  id="att-sec-sum-heading"
                  className="text-xs font-bold uppercase tracking-wider"
                >
                  Course Section Attendance Summaries
                </h2>
                {!summaries || summaries.sections.length === 0 ? (
                  <EmptyState
                    title="No Section Attendance Data Yet"
                    description="Section summaries populate once attendance sessions are opened and marked."
                  />
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)] text-[11px] text-[var(--campus-muted)]">
                        <tr>
                          <th className="py-2 px-3">Course / Section</th>
                          <th className="py-2 px-3">Sessions</th>
                          <th className="py-2 px-3">Present</th>
                          <th className="py-2 px-3">Late</th>
                          <th className="py-2 px-3">Excused</th>
                          <th className="py-2 px-3">Absent</th>
                          <th className="py-2 px-3 text-right">Rate</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--campus-border)]">
                        {summaries.sections.map((sec) => (
                          <tr key={`${sec.course_section_id}:${sec.academic_term_id}`}>
                            <td className="py-2 px-3">
                              <div className="font-semibold">
                                {sec.course_code} · {sec.section_code}
                              </div>
                              <div className="text-[11px] text-[var(--campus-muted)]">
                                {sec.course_title} ({sec.academic_term_code})
                              </div>
                            </td>
                            <td className="py-2 px-3">
                              {sec.total_sessions} ({sec.locked_sessions} locked)
                            </td>
                            <td className="py-2 px-3">{sec.present_count}</td>
                            <td className="py-2 px-3">{sec.late_count}</td>
                            <td className="py-2 px-3">{sec.excused_count}</td>
                            <td className="py-2 px-3">{sec.absent_count}</td>
                            <td className="py-2 px-3 text-right font-semibold">
                              {sec.attendance_rate_percent !== null
                                ? `${sec.attendance_rate_percent}%`
                                : "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>

              {summaries && summaries.students.length > 0 && (
                <section aria-labelledby="att-stu-sum-heading" className="space-y-2">
                  <h2
                    id="att-stu-sum-heading"
                    className="text-xs font-bold uppercase tracking-wider"
                  >
                    Student Course Attendance Breakdown
                  </h2>
                  <div className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)] text-[11px] text-[var(--campus-muted)]">
                        <tr>
                          <th className="py-2 px-3">Student</th>
                          <th className="py-2 px-3">Course / Section</th>
                          <th className="py-2 px-3">Marked Sessions</th>
                          <th className="py-2 px-3">Attended</th>
                          <th className="py-2 px-3">Absent</th>
                          <th className="py-2 px-3 text-right">Attendance Rate</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--campus-border)]">
                        {summaries.students.map((st) => (
                          <tr key={`${st.student_id}:${st.course_section_id}`}>
                            <td className="py-2 px-3">
                              <div className="font-semibold">{st.student_name}</div>
                              <div className="text-[11px] font-mono text-[var(--campus-muted)]">
                                {st.student_number}
                              </div>
                            </td>
                            <td className="py-2 px-3">
                              {st.course_code} · {st.section_code}
                            </td>
                            <td className="py-2 px-3">{st.total_marked_sessions}</td>
                            <td className="py-2 px-3">
                              {st.attended_count} (P:{st.present_count} L:{st.late_count} E:
                              {st.excused_count})
                            </td>
                            <td className="py-2 px-3">{st.absent_count}</td>
                            <td className="py-2 px-3 text-right font-semibold">
                              {st.attendance_rate_percent !== null
                                ? `${st.attendance_rate_percent}%`
                                : "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </div>
          )}

          {resolvedTab === "self" && canViewSelf && (
            <div className="space-y-4">
              {!selfData || !selfData.student_id ? (
                <EmptyState
                  title="No Linked Student Record"
                  description="Your user account is not linked to an enrolled student profile in this university yet."
                />
              ) : (
                <>
                  <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs">
                    <span className="font-bold">{selfData.student_name}</span> · Student No:{" "}
                    <span className="font-mono">{selfData.student_number}</span>
                  </div>

                  {selfData.course_summaries.length === 0 ? (
                    <EmptyState
                      title="No Marked Attendance Records"
                      description="Your attendance summary will appear here once instructors mark class attendance."
                    />
                  ) : (
                    <div className="space-y-2">
                      {selfData.course_summaries.map((cs) => (
                        <div
                          key={cs.course_section_id}
                          className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2 text-xs"
                        >
                          <div>
                            <div className="font-bold">
                              {cs.course_code} · {cs.course_title} ({cs.section_code})
                            </div>
                            <div className="text-[11px] text-[var(--campus-muted)]">
                              Attended {cs.attended_count} of {cs.total_marked_sessions} marked
                              sessions (Present {cs.present_count}, Late {cs.late_count}, Excused{" "}
                              {cs.excused_count}, Absent {cs.absent_count})
                            </div>
                          </div>
                          <div className="font-bold text-sm">
                            {cs.attendance_rate_percent !== null
                              ? `${cs.attendance_rate_percent}%`
                              : "—"}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
