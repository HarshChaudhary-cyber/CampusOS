"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Award,
  BarChart3,
  CalendarClock,
  CheckCircle2,
  ClipboardCheck,
  FileSpreadsheet,
  GraduationCap,
  History,
  LayoutGrid,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import {
  fetchAcademicRooms,
  fetchAcademicTerms,
  fetchAcademicYears,
  fetchCourseOfferings,
  fetchEligibleFaculty,
  fetchOfferingSections,
} from "@/lib/academics-client";
import {
  approveExamResults,
  assignSessionSeating,
  autoAssignSessionSeating,
  calculateExamResults,
  cancelSeatingAssignment,
  correctPublishedResult,
  createExamCycle,
  createExamSession,
  createExamination,
  decideCandidateEligibility,
  evaluateExamCandidates,
  fetchExamAuditEvents,
  fetchExamCandidates,
  fetchExamConflicts,
  fetchExamCycles,
  fetchExamMarks,
  fetchExamResults,
  fetchExamSessions,
  fetchExamSummaryReports,
  fetchExaminations,
  fetchMyPublishedResults,
  fetchSessionSeating,
  formatExamApiError,
  publishExamResults,
  transitionExamCycle,
  transitionExamination,
  upsertExamMarks,
  verifyExamMarks,
} from "@/lib/examinations-client";
import {
  AcademicRoomItem,
  AcademicTermItem,
  AcademicYearItem,
  CourseOfferingItem,
  CourseSectionItem,
  EligibleFacultyItem,
  ExamConflictItem,
  ExamCycleItem,
  ExamCycleStatus,
  ExamCycleType,
  ExamMarkAttendanceStatus,
  ExamSessionItem,
  ExamStatus,
  ExaminationAuditEventItem,
  ExaminationCandidateItem,
  ExaminationItem,
  ExaminationMarkItem,
  ExaminationResultItem,
  ExaminationSeatingItem,
  ExaminationSummaryReportItem,
  GradingBandInput,
  StudentPublishedResultListResponse,
} from "@/types/api";

type ExamsTabId =
  | "overview"
  | "cycles"
  | "exams"
  | "schedule"
  | "candidates"
  | "seating"
  | "marks"
  | "results"
  | "reports"
  | "self";

const CYCLE_NEXT_ACTIONS: Record<ExamCycleStatus, Array<{ target: ExamCycleStatus; label: string }>> = {
  draft: [
    { target: "scheduled", label: "Mark Scheduled" },
    { target: "open", label: "Open Cycle" },
  ],
  scheduled: [{ target: "open", label: "Open Cycle" }],
  open: [{ target: "in_progress", label: "Start In Progress" }],
  in_progress: [{ target: "completed", label: "Mark Completed" }],
  completed: [{ target: "results_processing", label: "Start Results Processing" }],
  results_processing: [{ target: "results_published", label: "Mark Results Published" }],
  results_published: [{ target: "archived", label: "Archive Cycle" }],
  archived: [],
};

const EXAM_NEXT_ACTIONS: Record<
  ExamStatus,
  Array<{ target: ExamStatus; label: string; permission: string }>
> = {
  draft: [
    { target: "scheduled", label: "Mark Scheduled", permission: "exams.exam.manage" },
    { target: "active", label: "Activate Exam", permission: "exams.exam.manage" },
  ],
  scheduled: [{ target: "active", label: "Activate Exam", permission: "exams.exam.manage" }],
  active: [{ target: "marks_entry", label: "Open Marks Entry", permission: "exams.exam.manage" }],
  marks_entry: [],
  verified: [],
  approved: [],
  published: [{ target: "archived", label: "Archive Exam", permission: "exams.exam.manage" }],
  archived: [],
};

function StatusBadge({ label, tone = "neutral" }: { label: string; tone?: "neutral" | "info" | "success" | "warn" | "danger" }) {
  const palette: Record<typeof tone, string> = {
    neutral: "border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-text)]",
    info: "border-sky-700/35 bg-sky-500/15 text-sky-900 dark:text-sky-200",
    success: "border-emerald-700/35 bg-emerald-500/15 text-emerald-900 dark:text-emerald-200",
    warn: "border-amber-700/35 bg-amber-500/15 text-amber-900 dark:text-amber-200",
    danger: "border-rose-700/35 bg-rose-500/15 text-rose-900 dark:text-rose-200",
  };
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border capitalize ${palette[tone]}`}
    >
      {label.replace(/_/g, " ")}
    </span>
  );
}

function statusTone(status: string): "neutral" | "info" | "success" | "warn" | "danger" {
  if (["published", "results_published", "approved", "verified", "eligible", "assigned", "pass"].includes(status)) {
    return "success";
  }
  if (["open", "active", "scheduled", "submitted", "present", "in_progress"].includes(status)) {
    return "info";
  }
  if (["marks_entry", "results_processing", "pending", "withheld", "exempted", "late"].includes(status)) {
    return "warn";
  }
  if (["ineligible", "withdrawn", "cancelled", "fail", "absent"].includes(status)) {
    return "danger";
  }
  return "neutral";
}

export function ExaminationsApp() {
  const { user, hasPermission } = useAuth();

  const canViewCycles = hasPermission("exams.cycle.view");
  const canManageCycles = hasPermission("exams.cycle.manage");
  const canViewExams = hasPermission("exams.exam.view");
  const canManageExams = hasPermission("exams.exam.manage");
  const canManageSchedule = hasPermission("exams.schedule.manage");
  const canViewCandidates = hasPermission("exams.candidate.view");
  const canEvaluateElig = hasPermission("exams.eligibility.evaluate");
  const canManageSeating = hasPermission("exams.seating.manage");
  const canEnterMarks = hasPermission("exams.marks.enter");
  const canVerifyMarks = hasPermission("exams.marks.verify");
  const canApproveResults = hasPermission("exams.results.approve");
  const canPublishResults = hasPermission("exams.results.publish");
  const canCorrectResults = hasPermission("exams.results.correct");
  const canViewReports = hasPermission("exams.reports.view");
  const canViewSelf = hasPermission("exams.self.view");

  const hasStaffAccess =
    canViewCycles ||
    canViewExams ||
    canViewCandidates ||
    canEnterMarks ||
    canViewReports;
  const hasAnyAccess = hasStaffAccess || canViewSelf;

  const tabs = useMemo(
    () =>
      [
        { id: "overview" as const, label: "Overview", icon: LayoutGrid, allowed: hasStaffAccess },
        { id: "cycles" as const, label: "Cycles", icon: CalendarClock, allowed: canViewCycles },
        { id: "exams" as const, label: "Examinations", icon: FileSpreadsheet, allowed: canViewExams },
        { id: "schedule" as const, label: "Schedule", icon: ClipboardCheck, allowed: canViewExams },
        { id: "candidates" as const, label: "Candidates", icon: Users, allowed: canViewCandidates },
        { id: "seating" as const, label: "Seating", icon: Sparkles, allowed: canViewCandidates },
        { id: "marks" as const, label: "Marks", icon: Award, allowed: canViewExams },
        { id: "results" as const, label: "Results", icon: ShieldCheck, allowed: canViewExams },
        { id: "reports" as const, label: "Reports & Audit", icon: BarChart3, allowed: canViewReports },
        { id: "self" as const, label: "My Results", icon: GraduationCap, allowed: canViewSelf },
      ].filter((t) => t.allowed),
    [
      hasStaffAccess,
      canViewCycles,
      canViewExams,
      canViewCandidates,
      canViewReports,
      canViewSelf,
    ]
  );

  const [activeTab, setActiveTab] = useState<ExamsTabId>(() =>
    hasStaffAccess ? "overview" : "self"
  );
  const resolvedTab: ExamsTabId = tabs.some((t) => t.id === activeTab)
    ? activeTab
    : (tabs[0]?.id ?? "self");

  // Core loaded state
  const [loading, setLoading] = useState<boolean>(true);
  const [busyMessage, setBusyMessage] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [feedbackMsg, setFeedbackMsg] = useState<string | null>(null);

  const [cycles, setCycles] = useState<ExamCycleItem[]>([]);
  const [selectedCycleId, setSelectedCycleId] = useState<string>("");
  const [exams, setExams] = useState<ExaminationItem[]>([]);
  const [selectedExamId, setSelectedExamId] = useState<string>("");

  // Reference data for forms (populated only when caller holds relevant academic lookup perms)
  const [years, setYears] = useState<AcademicYearItem[]>([]);
  const [terms, setTerms] = useState<AcademicTermItem[]>([]);
  const [offerings, setOfferings] = useState<CourseOfferingItem[]>([]);
  const [sectionsByOffering, setSectionsByOffering] = useState<Record<string, CourseSectionItem[]>>({});
  const [rooms, setRooms] = useState<AcademicRoomItem[]>([]);
  const [facultyList, setFacultyList] = useState<EligibleFacultyItem[]>([]);

  // Exam sub-resources
  const [sessions, setSessions] = useState<ExamSessionItem[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string>("");
  const [conflicts, setConflicts] = useState<ExamConflictItem[] | null>(null);
  const [candidates, setCandidates] = useState<ExaminationCandidateItem[]>([]);
  const [seatingList, setSeatingList] = useState<ExaminationSeatingItem[]>([]);
  const [marks, setMarks] = useState<ExaminationMarkItem[]>([]);
  const [results, setResults] = useState<ExaminationResultItem[]>([]);
  const [summaryReports, setSummaryReports] = useState<ExaminationSummaryReportItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<ExaminationAuditEventItem[]>([]);
  const [selfResults, setSelfResults] = useState<StudentPublishedResultListResponse | null>(null);

  // Cycle form state
  const [cycleYearId, setCycleYearId] = useState<string>("");
  const [cycleTermId, setCycleTermId] = useState<string>("");
  const [cycleName, setCycleName] = useState<string>("");
  const [cycleCode, setCycleCode] = useState<string>("");
  const [cycleType, setCycleType] = useState<ExamCycleType>("end_term");
  const [cycleStart, setCycleStart] = useState<string>("2026-12-01");
  const [cycleEnd, setCycleEnd] = useState<string>("2026-12-20");
  const [cycleSelfApproval, setCycleSelfApproval] = useState<boolean>(false);
  const [useGradingScale, setUseGradingScale] = useState<boolean>(false);
  const [gradingBands, setGradingBands] = useState<GradingBandInput[]>([
    { grade: "A", min_percentage: 80, max_percentage: 100 },
    { grade: "B", min_percentage: 60, max_percentage: 79.99 },
    { grade: "C", min_percentage: 40, max_percentage: 59.99 },
    { grade: "F", min_percentage: 0, max_percentage: 39.99 },
  ]);

  // Exam form state
  const [examOfferingId, setExamOfferingId] = useState<string>("");
  const [examSectionId, setExamSectionId] = useState<string>("");
  const [examCode, setExamCode] = useState<string>("");
  const [examTitle, setExamTitle] = useState<string>("");
  const [examCategory, setExamCategory] = useState<"written" | "practical" | "internal" | "viva">("written");
  const [examMaxMarks, setExamMaxMarks] = useState<string>("100");
  const [examPassingMarks, setExamPassingMarks] = useState<string>("40");
  const [examDuration, setExamDuration] = useState<string>("180");

  // Session form state
  const [sessionRoomId, setSessionRoomId] = useState<string>("");
  const [sessionInvigId, setSessionInvigId] = useState<string>("");
  const [sessionDate, setSessionDate] = useState<string>("2026-12-10");
  const [sessionStart, setSessionStart] = useState<string>("09:30");
  const [sessionEnd, setSessionEnd] = useState<string>("12:30");
  const [sessionTz, setSessionTz] = useState<string>("Asia/Kolkata");
  const [sessionCap, setSessionCap] = useState<string>("30");

  // Eligibility decision inline state
  const [eligDecisionCandId, setEligDecisionCandId] = useState<string | null>(null);
  const [eligDecisionStatus, setEligDecisionStatus] = useState<"eligible" | "ineligible" | "exempted" | "withdrawn">("ineligible");
  const [eligDecisionReason, setEligDecisionReason] = useState<string>("");

  // Manual seat form & cancel reason
  const [manualSeatCandidateId, setManualSeatCandidateId] = useState<string>("");
  const [manualSeatCode, setManualSeatCode] = useState<string>("");
  const [cancelSeatId, setCancelSeatId] = useState<string | null>(null);
  const [cancelSeatReason, setCancelSeatReason] = useState<string>("");

  // Editable marks draft map keyed by `${candidate_id}::${component_id}`
  const [markDrafts, setMarkDrafts] = useState<
    Record<string, { attendance_status: ExamMarkAttendanceStatus; marks_obtained: string; remarks: string }>
  >({});

  // Post-publication result correction inline state
  const [correctResultId, setCorrectResultId] = useState<string | null>(null);
  const [correctMarksInput, setCorrectMarksInput] = useState<string>("");
  const [correctReasonInput, setCorrectReasonInput] = useState<string>("");

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const hasInstitution = Boolean(user?.tenant_id);
  const baseSeqRef = useRef(0);
  const detailSeqRef = useRef(0);
  const seatingSeqRef = useRef(0);
  const sectionSeqRef = useRef(0);

  const selectedExam = useMemo(
    () => exams.find((e) => e.id === selectedExamId) ?? null,
    [exams, selectedExamId]
  );
  const selectedCycle = useMemo(
    () => cycles.find((c) => c.id === selectedCycleId) ?? null,
    [cycles, selectedCycleId]
  );
  const selectedSession = useMemo(
    () => sessions.find((s) => s.id === selectedSessionId) ?? null,
    [sessions, selectedSessionId]
  );

  useEffect(() => {
    baseSeqRef.current += 1;
    detailSeqRef.current += 1;
    seatingSeqRef.current += 1;
    sectionSeqRef.current += 1;
    setBusyMessage(null);
    setErrorMsg(null);
    setFeedbackMsg(null);
    setCycles([]);
    setSelectedCycleId("");
    setExams([]);
    setSelectedExamId("");
    setYears([]);
    setTerms([]);
    setOfferings([]);
    setSectionsByOffering({});
    setRooms([]);
    setFacultyList([]);
    setSessions([]);
    setSelectedSessionId("");
    setConflicts(null);
    setCandidates([]);
    setSeatingList([]);
    setMarks([]);
    setResults([]);
    setSummaryReports([]);
    setAuditEvents([]);
    setSelfResults(null);
    setCycleYearId("");
    setCycleTermId("");
    setCycleName("");
    setCycleCode("");
    setExamOfferingId("");
    setExamSectionId("");
    setExamCode("");
    setExamTitle("");
    setSessionRoomId("");
    setSessionInvigId("");
    setEligDecisionCandId(null);
    setEligDecisionReason("");
    setManualSeatCandidateId("");
    setManualSeatCode("");
    setCancelSeatId(null);
    setCancelSeatReason("");
    setMarkDrafts({});
    setCorrectResultId(null);
    setCorrectMarksInput("");
    setCorrectReasonInput("");
  }, [contextKey]);

  const loadBaseData = useCallback(async () => {
    const seq = ++baseSeqRef.current;
    const expectedScope = contextKey;
    if (!hasInstitution || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const promises: Promise<void>[] = [];

      if (canViewCycles) {
        promises.push(
          fetchExamCycles({ limit: 100 }).then((res) => {
            if (seq !== baseSeqRef.current || scopeKeyRef.current !== expectedScope) return;
            setCycles(res.items);
            setSelectedCycleId((prev) =>
              prev && res.items.some((c) => c.id === prev) ? prev : (res.items[0]?.id ?? "")
            );
          })
        );
      }

      if (canViewExams) {
        promises.push(
          fetchExaminations({ limit: 100 }).then((res) => {
            if (seq !== baseSeqRef.current) return;
            setExams(res.items);
            setSelectedExamId((prev) =>
              prev && res.items.some((e) => e.id === prev) ? prev : (res.items[0]?.id ?? "")
            );
          })
        );
      }

      if (canViewReports) {
        promises.push(
          fetchExamSummaryReports().then((res) => {
            if (seq === baseSeqRef.current) setSummaryReports(res.items);
          }),
          fetchExamAuditEvents().then((res) => {
            if (seq === baseSeqRef.current) setAuditEvents(res.items);
          })
        );
      }

      if (canViewSelf) {
        promises.push(
          fetchMyPublishedResults()
            .then((res) => {
              if (seq === baseSeqRef.current) setSelfResults(res);
            })
            .catch(() => {
              if (seq === baseSeqRef.current) setSelfResults(null);
            })
        );
      }

      if (canManageCycles && hasPermission("academic.structure.view")) {
        promises.push(
          fetchAcademicYears({ limit: 50 }).then((res) => {
            if (seq !== baseSeqRef.current) return;
            setYears(res.items);
            const preferredYear =
              res.items.find((y) => y.status === "active") ?? res.items[0];
            if (preferredYear) {
              setCycleYearId((prev) => prev || preferredYear.id);
            }
          }),
          fetchAcademicTerms({ limit: 100 }).then((res) => {
            if (seq === baseSeqRef.current) setTerms(res.items);
          })
        );
      }

      if (canManageExams && hasPermission("academic.offering.view")) {
        promises.push(
          fetchCourseOfferings({ limit: 100 }).then((res) => {
            if (seq !== baseSeqRef.current) return;
            setOfferings(res.items);
            const firstOff = res.items[0];
            if (firstOff) {
              setExamOfferingId((prev) => prev || firstOff.id);
            }
          })
        );
      }

      if (canManageSchedule && hasPermission("academic.room.view")) {
        promises.push(
          fetchAcademicRooms({ status: "active", limit: 100 }).then((res) => {
            if (seq !== baseSeqRef.current) return;
            setRooms(res.items);
            const firstRoom = res.items[0];
            if (firstRoom) {
              setSessionRoomId((prev) => prev || firstRoom.id);
            }
          })
        );
      }

      if (canManageSchedule && hasPermission("academic.timetable.view")) {
        promises.push(
          fetchEligibleFaculty()
            .then((res) => {
              if (seq === baseSeqRef.current) setFacultyList(res.items);
            })
            .catch(() => {
              if (seq === baseSeqRef.current) setFacultyList([]);
            })
        );
      }

      await Promise.all(promises);
    } catch (err) {
      if (seq === baseSeqRef.current) {
        setErrorMsg(formatExamApiError(err, "Unable to load examination workspace data."));
      }
    } finally {
      if (seq === baseSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    hasInstitution,
    hasAnyAccess,
    canViewCycles,
    canViewExams,
    canViewReports,
    canViewSelf,
    canManageCycles,
    canManageExams,
    canManageSchedule,
    hasPermission,
  ]);

  const loadExamDetails = useCallback(
    async (examId: string) => {
      const seq = ++detailSeqRef.current;
      if (!hasInstitution || !examId) {
        setSessions([]);
        setCandidates([]);
        setMarks([]);
        setResults([]);
        return;
      }
      try {
        const taskList: Promise<void>[] = [
          fetchExamSessions({ examination_id: examId, limit: 100 }).then((res) => {
            if (seq !== detailSeqRef.current) return;
            setSessions(res.items);
            setSelectedSessionId((prev) =>
              prev && res.items.some((s) => s.id === prev) ? prev : (res.items[0]?.id ?? "")
            );
          }),
          fetchExamMarks(examId).then((res) => {
            if (seq === detailSeqRef.current) setMarks(res.items);
          }),
          fetchExamResults(examId).then((res) => {
            if (seq === detailSeqRef.current) setResults(res.items);
          }),
        ];
        if (canViewCandidates) {
          taskList.push(
            fetchExamCandidates(examId, { limit: 200 }).then((res) => {
              if (seq === detailSeqRef.current) setCandidates(res.items);
            })
          );
        }
        await Promise.all(taskList);
      } catch (err) {
        if (seq === detailSeqRef.current) {
          setErrorMsg(formatExamApiError(err, "Unable to load examination details."));
        }
      }
    },
    [canViewCandidates, hasInstitution]
  );

  useEffect(() => {
    void loadBaseData();
  }, [loadBaseData]);

  useEffect(() => {
    if (selectedExamId && canViewExams) {
      void loadExamDetails(selectedExamId);
    }
  }, [selectedExamId, canViewExams, loadExamDetails]);

  useEffect(() => {
    if (!cycleYearId || terms.length === 0) return;
    const matching = terms.filter((t) => t.academic_year_id === cycleYearId);
    if (matching.length === 0) {
      if (cycleTermId) setCycleTermId("");
      return;
    }
    if (!matching.some((t) => t.id === cycleTermId)) {
      const preferredTerm = matching.find((t) => t.status === "active") ?? matching[0];
      if (preferredTerm) setCycleTermId(preferredTerm.id);
    }
  }, [cycleYearId, terms, cycleTermId]);

  useEffect(() => {
    if (!hasInstitution || !examOfferingId) return;
    const loaded = sectionsByOffering[examOfferingId];
    if (loaded) {
      if (!loaded.some((s) => s.id === examSectionId)) {
        const firstSec = loaded[0];
        setExamSectionId(firstSec ? firstSec.id : "");
      }
      return;
    }
    if (!hasPermission("academic.section.view")) return;
    const seq = ++sectionSeqRef.current;
    fetchOfferingSections(examOfferingId)
      .then((res) => {
        if (seq !== sectionSeqRef.current) return;
        setSectionsByOffering((prev) => ({ ...prev, [examOfferingId]: res.items }));
        const firstSec = res.items[0];
        if (firstSec) {
          setExamSectionId(firstSec.id);
        }
      })
      .catch(() => undefined);
  }, [hasInstitution, examOfferingId, sectionsByOffering, examSectionId, hasPermission]);

  useEffect(() => {
    const seq = ++seatingSeqRef.current;
    if (!hasInstitution || !selectedSessionId || !canViewCandidates) {
      setSeatingList([]);
      return;
    }
    fetchSessionSeating(selectedSessionId)
      .then((res) => {
        if (seq === seatingSeqRef.current) setSeatingList(res.items);
      })
      .catch(() => {
        if (seq === seatingSeqRef.current) setSeatingList([]);
      });
  }, [hasInstitution, selectedSessionId, canViewCandidates]);

  // Synchronize editable mark draft state whenever candidates, selectedExam, or marks change
  useEffect(() => {
    if (!selectedExam) {
      setMarkDrafts({});
      return;
    }
    const existingMap = new Map<string, ExaminationMarkItem>();
    for (const m of marks) {
      existingMap.set(`${m.candidate_id}::${m.component_id}`, m);
    }
    const nextDrafts: Record<
      string,
      { attendance_status: ExamMarkAttendanceStatus; marks_obtained: string; remarks: string }
    > = {};
    for (const cand of candidates) {
      if (cand.eligibility_status !== "eligible" && cand.eligibility_status !== "exempted") {
        continue;
      }
      for (const comp of selectedExam.components) {
        const key = `${cand.id}::${comp.id}`;
        const existing = existingMap.get(key);
        nextDrafts[key] = existing
          ? {
              attendance_status: existing.attendance_status,
              marks_obtained: existing.marks_obtained ?? "",
              remarks: existing.remarks ?? "",
            }
          : {
              attendance_status: "present",
              marks_obtained: "",
              remarks: "",
            };
      }
    }
    setMarkDrafts(nextDrafts);
  }, [selectedExam, candidates, marks]);

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setBusyMessage(label);
    setErrorMsg(null);
    setFeedbackMsg(null);
    try {
      await fn();
    } catch (err) {
      setErrorMsg(formatExamApiError(err, `Failed to ${label.toLowerCase()}.`));
    } finally {
      setBusyMessage(null);
    }
  };

  if (!user) {
    return (
      <AccessDeniedState
        title="Sign in required"
        detail="Sign in to access CampusOS Examinations."
      />
    );
  }

  if (!hasInstitution) {
    return (
      <EmptyState
        title="No Active Institution Selected"
        description="Select an active university in the System Bar to access Examinations."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Examinations Access Required"
        detail="You do not hold institutional examination permissions in the active university workspace."
      />
    );
  }

  if (loading) {
    return <LoadingState label="Loading CampusOS Examinations workspace..." />;
  }

  const eligibleCandidates = candidates.filter(
    (c) => (c.eligibility_status === "eligible" || c.eligibility_status === "exempted") && c.enrollment_status === "enrolled"
  );

  const offeringSections = sectionsByOffering[examOfferingId] ?? [];

  const handleCreateCycle = async (e: React.FormEvent) => {
    e.preventDefault();
    await runAction("Creating examination cycle", async () => {
      const created = await createExamCycle({
        academic_year_id: cycleYearId,
        academic_term_id: cycleTermId,
        name: cycleName,
        code: cycleCode,
        exam_type: cycleType,
        start_date: cycleStart,
        end_date: cycleEnd,
        allow_self_approval: cycleSelfApproval,
        grading_scale: useGradingScale ? { bands: gradingBands } : null,
      });
      setCycleName("");
      setCycleCode("");
      setSelectedCycleId(created.id);
      setFeedbackMsg(`Examination cycle ${created.code} created in draft status.`);
      await loadBaseData();
    });
  };

  const handleCreateExam = async (e: React.FormEvent) => {
    e.preventDefault();
    await runAction("Creating examination", async () => {
      const created = await createExamination({
        cycle_id: selectedCycleId,
        course_section_id: examSectionId,
        code: examCode,
        title: examTitle,
        category: examCategory,
        max_marks: Number(examMaxMarks),
        passing_marks: Number(examPassingMarks),
        duration_minutes: Number(examDuration),
      });
      setExamCode("");
      setExamTitle("");
      setSelectedExamId(created.id);
      setFeedbackMsg(`Examination ${created.code} created with default component.`);
      await loadBaseData();
      await loadExamDetails(created.id);
    });
  };

  const handleCreateSession = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedExam) return;
    await runAction("Scheduling examination session", async () => {
      const created = await createExamSession(selectedExam.id, {
        room_id: sessionRoomId,
        invigilator_user_id: sessionInvigId || null,
        session_date: sessionDate,
        start_time: sessionStart,
        end_time: sessionEnd,
        timezone: sessionTz,
        allocated_capacity: Number(sessionCap),
      });
      setSelectedSessionId(created.id);
      setFeedbackMsg(
        `Scheduled session in room ${created.room_code} on ${created.session_date}.`
      );
      await loadExamDetails(selectedExam.id);
      await loadBaseData();
    });
  };

  const handleSaveMarks = async (submitForVerification: boolean) => {
    if (!selectedExam) return;
    await runAction(
      submitForVerification ? "Submitting marks" : "Saving draft marks",
      async () => {
        const entries = Object.entries(markDrafts)
          .filter(([, val]) => val.attendance_status !== "present" || val.marks_obtained.trim() !== "")
          .map(([key, val]) => {
            const parts = key.split("::");
            const candidate_id = parts[0] ?? "";
            const component_id = parts[1] ?? "";
            return {
              candidate_id,
              component_id,
              attendance_status: val.attendance_status,
              marks_obtained:
                val.attendance_status === "present" ? Number(val.marks_obtained) : null,
              remarks: val.remarks.trim() || null,
            };
          });
        if (entries.length === 0) {
          throw new Error("Enter marks for at least one eligible candidate before saving.");
        }
        await upsertExamMarks(selectedExam.id, entries, submitForVerification);
        await loadExamDetails(selectedExam.id);
        await loadBaseData();
        setFeedbackMsg(
          submitForVerification
            ? "Marks submitted for verification."
            : "Draft marks saved safely."
        );
      }
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--campus-border)] pb-3">
        <div>
          <span className="text-[11px] font-bold uppercase tracking-wider text-[#6040C8] dark:text-[#A892F8]">
            Examination Governance · Institutional Assessment
          </span>
          <h2 className="text-base font-bold text-[var(--campus-text)]">
            Examinations, Eligibility, Seating &amp; Results
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {hasStaffAccess && cycles.length > 0 && (
            <div className="flex items-center gap-1.5">
              <label htmlFor="exam-active-cycle" className="text-xs font-medium text-[var(--campus-muted)]">
                Cycle:
              </label>
              <select
                id="exam-active-cycle"
                value={selectedCycleId}
                onChange={(e) => setSelectedCycleId(e.target.value)}
                className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)]"
              >
                {cycles.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.name} ({c.status})
                  </option>
                ))}
              </select>
            </div>
          )}

          {hasStaffAccess && exams.length > 0 && (
            <div className="flex items-center gap-1.5">
              <label htmlFor="exam-active-exam" className="text-xs font-medium text-[var(--campus-muted)]">
                Exam:
              </label>
              <select
                id="exam-active-exam"
                value={selectedExamId}
                onChange={(e) => {
                  setSelectedExamId(e.target.value);
                  setConflicts(null);
                }}
                className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[var(--campus-text)]"
              >
                {exams.map((ex) => (
                  <option key={ex.id} value={ex.id}>
                    {ex.code} — {ex.course_code} {ex.section_code} ({ex.status})
                  </option>
                ))}
              </select>
            </div>
          )}

          <button
            type="button"
            onClick={() => void loadBaseData()}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
          >
            <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
            Refresh
          </button>
        </div>
      </div>

      {/* Tab navigation */}
      <nav aria-label="Examination module sections" className="flex flex-wrap gap-1.5">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = resolvedTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              aria-current={isActive ? "page" : undefined}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition-colors ${
                isActive
                  ? "bg-[#2864E8] text-white border-[#2864E8]"
                  : "bg-[var(--campus-surface)] text-[var(--campus-text)] border-[var(--campus-border)] hover:bg-[var(--campus-canvas)]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              {tab.label}
            </button>
          );
        })}
      </nav>

      {busyMessage && (
        <div role="status" className="px-3 py-2 rounded-lg text-xs font-medium bg-sky-500/10 border border-sky-700/30 text-sky-900 dark:text-sky-200">
          {busyMessage}…
        </div>
      )}

      {errorMsg && (
        <ErrorState
          title="Examination Action Error"
          detail={errorMsg}
          onRetry={() => setErrorMsg(null)}
        />
      )}

      {feedbackMsg && (
        <div
          role="status"
          className="flex items-center gap-2 px-3 py-2 rounded-lg text-xs font-semibold bg-emerald-500/15 border border-emerald-700/35 text-emerald-900 dark:text-emerald-200"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{feedbackMsg}</span>
        </div>
      )}

      {/* TAB 1: Overview */}
      {resolvedTab === "overview" && (
        <section className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-3">
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] font-semibold text-[var(--campus-muted)]">Cycles</div>
              <div className="text-xl font-bold mt-1">{cycles.length}</div>
              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                {selectedCycle ? `${selectedCycle.code} (${selectedCycle.status})` : "No cycle selected"}
              </div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] font-semibold text-[var(--campus-muted)]">Examinations</div>
              <div className="text-xl font-bold mt-1">{exams.length}</div>
              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                {selectedExam ? `${selectedExam.code} (${selectedExam.status})` : "No exam selected"}
              </div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] font-semibold text-[var(--campus-muted)]">Eligible Candidates</div>
              <div className="text-xl font-bold mt-1">{selectedExam?.eligible_count ?? 0}</div>
              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                Total candidates: {selectedExam?.candidate_count ?? 0}
              </div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] font-semibold text-[var(--campus-muted)]">Published Results</div>
              <div className="text-xl font-bold mt-1">{selectedExam?.published_result_count ?? 0}</div>
              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                Student-visible when published
              </div>
            </div>
          </div>

          <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
            <h3 className="text-sm font-bold">Institutional Examination Workflow</h3>
            <p className="text-xs text-[var(--campus-muted)]">
              Cycle → Exam &amp; Assessment Components → Schedule &amp; Conflict Check → Candidate
              Eligibility → Room Seating → Marks Entry → Marks Verification → Result Calculation &amp;
              Maker-Checker Approval → Official Publication → Post-Publication Audited Corrections.
            </p>
            <div className="flex flex-wrap gap-2 pt-1">
              {canViewCycles && (
                <button
                  type="button"
                  onClick={() => setActiveTab("cycles")}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                >
                  Manage Cycles
                </button>
              )}
              {canViewExams && (
                <button
                  type="button"
                  onClick={() => setActiveTab("exams")}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                >
                  Manage Exams
                </button>
              )}
              {canViewCandidates && (
                <button
                  type="button"
                  onClick={() => setActiveTab("candidates")}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                >
                  Candidate Eligibility
                </button>
              )}
              {canViewExams && (
                <button
                  type="button"
                  onClick={() => setActiveTab("marks")}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                >
                  Enter &amp; Verify Marks
                </button>
              )}
              {canViewExams && (
                <button
                  type="button"
                  onClick={() => setActiveTab("results")}
                  className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                >
                  Approve &amp; Publish Results
                </button>
              )}
            </div>
          </div>
        </section>
      )}

      {/* TAB 2: Cycles */}
      {resolvedTab === "cycles" && (
        <section className="space-y-4">
          {canManageCycles && (
            <form
              onSubmit={(e) => void handleCreateCycle(e)}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <h3 className="text-sm font-bold">Create Examination Cycle</h3>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="cycle-year" className="block text-xs font-semibold mb-1">
                    Academic Year
                  </label>
                  <select
                    id="cycle-year"
                    required
                    value={cycleYearId}
                    onChange={(e) => setCycleYearId(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="">Select year…</option>
                    {years.map((y) => (
                      <option key={y.id} value={y.id}>
                        {y.code} — {y.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="cycle-term" className="block text-xs font-semibold mb-1">
                    Academic Term
                  </label>
                  <select
                    id="cycle-term"
                    required
                    value={cycleTermId}
                    onChange={(e) => setCycleTermId(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="">Select term…</option>
                    {terms
                      .filter((t) => !cycleYearId || t.academic_year_id === cycleYearId)
                      .map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.code} — {t.name}
                        </option>
                      ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="cycle-type" className="block text-xs font-semibold mb-1">
                    Exam Type
                  </label>
                  <select
                    id="cycle-type"
                    value={cycleType}
                    onChange={(e) => setCycleType(e.target.value as ExamCycleType)}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="end_term">End Term</option>
                    <option value="midterm">Midterm</option>
                    <option value="supplementary">Supplementary</option>
                    <option value="internal">Internal</option>
                    <option value="practical">Practical</option>
                    <option value="arrear">Arrear</option>
                    <option value="special">Special</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="cycle-code" className="block text-xs font-semibold mb-1">
                    Cycle Code
                  </label>
                  <input
                    id="cycle-code"
                    required
                    value={cycleCode}
                    onChange={(e) => setCycleCode(e.target.value)}
                    placeholder="DEC26-END"
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                </div>
                <div>
                  <label htmlFor="cycle-name" className="block text-xs font-semibold mb-1">
                    Cycle Name
                  </label>
                  <input
                    id="cycle-name"
                    required
                    value={cycleName}
                    onChange={(e) => setCycleName(e.target.value)}
                    placeholder="Fall 2026 End-Term Examinations"
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label htmlFor="cycle-start" className="block text-xs font-semibold mb-1">
                      Start Date
                    </label>
                    <input
                      id="cycle-start"
                      type="date"
                      required
                      value={cycleStart}
                      onChange={(e) => setCycleStart(e.target.value)}
                      className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                  <div>
                    <label htmlFor="cycle-end" className="block text-xs font-semibold mb-1">
                      End Date
                    </label>
                    <input
                      id="cycle-end"
                      type="date"
                      required
                      value={cycleEnd}
                      onChange={(e) => setCycleEnd(e.target.value)}
                      className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-4 text-xs">
                <label className="inline-flex items-center gap-1.5 font-medium">
                  <input
                    type="checkbox"
                    checked={useGradingScale}
                    onChange={(e) => setUseGradingScale(e.target.checked)}
                  />
                  Configure institutional percentage grade bands (optional)
                </label>
                <label className="inline-flex items-center gap-1.5 font-medium">
                  <input
                    type="checkbox"
                    checked={cycleSelfApproval}
                    onChange={(e) => setCycleSelfApproval(e.target.checked)}
                  />
                  Allow same user to enter &amp; approve results (disables maker-checker)
                </label>
              </div>

              {useGradingScale && (
                <div className="p-3 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2">
                  <div className="text-xs font-semibold">Explicit Grade Bands</div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    {gradingBands.map((b, idx) => (
                      <div key={b.grade} className="flex items-center gap-2 text-xs">
                        <span className="w-10 font-bold">{b.grade}</span>
                        <input
                          type="number"
                          step="0.01"
                          aria-label={`Min percentage for grade ${b.grade}`}
                          value={b.min_percentage}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setGradingBands((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, min_percentage: val } : row))
                            );
                          }}
                          className="w-20 px-2 py-1 rounded border border-[var(--campus-border)]"
                        />
                        <span>to</span>
                        <input
                          type="number"
                          step="0.01"
                          aria-label={`Max percentage for grade ${b.grade}`}
                          value={b.max_percentage}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            setGradingBands((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, max_percentage: val } : row))
                            );
                          }}
                          className="w-20 px-2 py-1 rounded border border-[var(--campus-border)]"
                        />
                        <span>%</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <button
                type="submit"
                className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
              >
                Create Examination Cycle
              </button>
            </form>
          )}

          {cycles.length === 0 ? (
            <EmptyState
              title="No Examination Cycles"
              description="Create an examination cycle linked to an academic year and term to start scheduling exams."
            />
          ) : (
            <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-semibold">Code</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Name</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Term</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Window</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Maker-Checker</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--campus-border)]">
                  {cycles.map((c) => (
                    <tr key={c.id} className="hover:bg-[var(--campus-canvas)]/60">
                      <td className="px-3 py-2 font-bold">{c.code}</td>
                      <td className="px-3 py-2">{c.name}</td>
                      <td className="px-3 py-2">{c.academic_term_code}</td>
                      <td className="px-3 py-2">
                        {c.start_date} → {c.end_date}
                      </td>
                      <td className="px-3 py-2">
                        {c.allow_self_approval ? "Self-approval allowed" : "Enforced"}
                      </td>
                      <td className="px-3 py-2">
                        <StatusBadge label={c.status} tone={statusTone(c.status)} />
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => setSelectedCycleId(c.id)}
                            className="px-2 py-1 rounded border border-[var(--campus-border)] font-semibold hover:bg-[var(--campus-surface)]"
                          >
                            Select
                          </button>
                          {canManageCycles &&
                            CYCLE_NEXT_ACTIONS[c.status].map((act) => (
                              <button
                                key={act.target}
                                type="button"
                                onClick={() =>
                                  void runAction(`Transitioning cycle ${c.code}`, async () => {
                                    await transitionExamCycle(c.id, act.target);
                                    setFeedbackMsg(`Cycle ${c.code} transitioned to ${act.target}.`);
                                    await loadBaseData();
                                  })
                                }
                                className="px-2 py-1 rounded bg-[#2864E8] text-white font-semibold hover:bg-[#1E53C6]"
                              >
                                {act.label}
                              </button>
                            ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* TAB 3: Examinations & Components */}
      {resolvedTab === "exams" && (
        <section className="space-y-4">
          {canManageExams && (
            <form
              onSubmit={(e) => void handleCreateExam(e)}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
            >
              <h3 className="text-sm font-bold">Create Examination</h3>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label htmlFor="exam-offering" className="block text-xs font-semibold mb-1">
                    Course Offering
                  </label>
                  <select
                    id="exam-offering"
                    required
                    value={examOfferingId}
                    onChange={(e) => {
                      setExamOfferingId(e.target.value);
                      setExamSectionId("");
                    }}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="">Select course offering…</option>
                    {offerings.map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.course_code} — {o.course_title} ({o.academic_term_code})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="exam-section" className="block text-xs font-semibold mb-1">
                    Course Section
                  </label>
                  <select
                    id="exam-section"
                    required
                    value={examSectionId}
                    onChange={(e) => setExamSectionId(e.target.value)}
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="">Select section…</option>
                    {offeringSections.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.section_code} — {s.section_name} ({s.current_enrollment} enrolled)
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="exam-category" className="block text-xs font-semibold mb-1">
                    Category
                  </label>
                  <select
                    id="exam-category"
                    value={examCategory}
                    onChange={(e) =>
                      setExamCategory(e.target.value as "written" | "practical" | "internal" | "viva")
                    }
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    <option value="written">Written</option>
                    <option value="practical">Practical</option>
                    <option value="internal">Internal</option>
                    <option value="viva">Viva</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="exam-code" className="block text-xs font-semibold mb-1">
                    Exam Code
                  </label>
                  <input
                    id="exam-code"
                    required
                    value={examCode}
                    onChange={(e) => setExamCode(e.target.value)}
                    placeholder="CS101-END"
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                </div>
                <div>
                  <label htmlFor="exam-title" className="block text-xs font-semibold mb-1">
                    Exam Title
                  </label>
                  <input
                    id="exam-title"
                    required
                    value={examTitle}
                    onChange={(e) => setExamTitle(e.target.value)}
                    placeholder="CS101 Final Theory Examination"
                    className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  />
                </div>
                <div className="grid grid-cols-3 gap-2">
                  <div>
                    <label htmlFor="exam-max" className="block text-xs font-semibold mb-1">
                      Max Marks
                    </label>
                    <input
                      id="exam-max"
                      type="number"
                      min="1"
                      required
                      value={examMaxMarks}
                      onChange={(e) => setExamMaxMarks(e.target.value)}
                      className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                  <div>
                    <label htmlFor="exam-pass" className="block text-xs font-semibold mb-1">
                      Passing
                    </label>
                    <input
                      id="exam-pass"
                      type="number"
                      min="0"
                      required
                      value={examPassingMarks}
                      onChange={(e) => setExamPassingMarks(e.target.value)}
                      className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                  <div>
                    <label htmlFor="exam-dur" className="block text-xs font-semibold mb-1">
                      Minutes
                    </label>
                    <input
                      id="exam-dur"
                      type="number"
                      min="10"
                      required
                      value={examDuration}
                      onChange={(e) => setExamDuration(e.target.value)}
                      className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                </div>
              </div>
              <button
                type="submit"
                disabled={!selectedCycleId || !examSectionId}
                className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6] disabled:opacity-50"
              >
                Create Examination
              </button>
            </form>
          )}

          {exams.length === 0 ? (
            <EmptyState
              title="No Examinations Yet"
              description="Create an examination for a course section inside an active or draft cycle."
            />
          ) : (
            <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-semibold">Code</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Title &amp; Course</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Max / Pass</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Components</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--campus-border)]">
                  {exams.map((ex) => (
                    <tr key={ex.id} className="hover:bg-[var(--campus-canvas)]/60">
                      <td className="px-3 py-2 font-bold">{ex.code}</td>
                      <td className="px-3 py-2">
                        <div className="font-semibold">{ex.title}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">
                          {ex.course_code} · Sec {ex.section_code} · {ex.department_code}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        {ex.max_marks} / {ex.passing_marks}
                      </td>
                      <td className="px-3 py-2">
                        {ex.components.map((c) => `${c.code} (${c.max_marks})`).join(", ")}
                      </td>
                      <td className="px-3 py-2">
                        <StatusBadge label={ex.status} tone={statusTone(ex.status)} />
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => setSelectedExamId(ex.id)}
                            className="px-2 py-1 rounded border border-[var(--campus-border)] font-semibold hover:bg-[var(--campus-surface)]"
                          >
                            Select
                          </button>
                          {EXAM_NEXT_ACTIONS[ex.status]
                            .filter((act) => hasPermission(act.permission))
                            .map((act) => (
                              <button
                                key={act.target}
                                type="button"
                                onClick={() =>
                                  void runAction(`Transitioning exam ${ex.code}`, async () => {
                                    await transitionExamination(ex.id, act.target);
                                    setFeedbackMsg(`Exam ${ex.code} moved to ${act.target}.`);
                                    await loadBaseData();
                                    await loadExamDetails(ex.id);
                                  })
                                }
                                className="px-2 py-1 rounded bg-[#2864E8] text-white font-semibold hover:bg-[#1E53C6]"
                              >
                                {act.label}
                              </button>
                            ))}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* TAB 4: Schedule & Conflicts */}
      {resolvedTab === "schedule" && (
        <section className="space-y-4">
          {!selectedExam ? (
            <EmptyState title="Select an Examination" description="Choose an examination above to schedule rooms and check conflicts." />
          ) : (
            <>
              {canManageSchedule && (
                <form
                  onSubmit={(e) => void handleCreateSession(e)}
                  className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-bold">
                      Schedule Sitting for {selectedExam.code}
                    </h3>
                    <button
                      type="button"
                      onClick={() =>
                        void runAction("Checking schedule conflicts", async () => {
                          const res = await fetchExamConflicts(selectedExam.id);
                          setConflicts(res.conflicts);
                          if (!res.has_blocking_conflicts) {
                            setFeedbackMsg("No room, invigilator, student, or DST conflicts detected.");
                          }
                        })
                      }
                      className="px-3 py-1 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                    >
                      Run Conflict Check
                    </button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                    <div>
                      <label htmlFor="sess-room" className="block text-xs font-semibold mb-1">
                        Academic Room
                      </label>
                      <select
                        id="sess-room"
                        required
                        value={sessionRoomId}
                        onChange={(e) => setSessionRoomId(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      >
                        <option value="">Select room…</option>
                        {rooms.map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.room_code} — {r.room_name} (cap {r.capacity})
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="sess-invig" className="block text-xs font-semibold mb-1">
                        Invigilator (Optional)
                      </label>
                      <select
                        id="sess-invig"
                        value={sessionInvigId}
                        onChange={(e) => setSessionInvigId(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      >
                        <option value="">Unassigned</option>
                        {facultyList.map((f) => (
                          <option key={f.user_id} value={f.user_id}>
                            {f.full_name} ({f.email})
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="sess-cap" className="block text-xs font-semibold mb-1">
                        Allocated Capacity
                      </label>
                      <input
                        id="sess-cap"
                        type="number"
                        min="1"
                        required
                        value={sessionCap}
                        onChange={(e) => setSessionCap(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      />
                    </div>
                    <div>
                      <label htmlFor="sess-date" className="block text-xs font-semibold mb-1">
                        Session Date
                      </label>
                      <input
                        id="sess-date"
                        type="date"
                        required
                        value={sessionDate}
                        onChange={(e) => setSessionDate(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <div>
                        <label htmlFor="sess-start" className="block text-xs font-semibold mb-1">
                          Start Time
                        </label>
                        <input
                          id="sess-start"
                          type="time"
                          required
                          value={sessionStart}
                          onChange={(e) => setSessionStart(e.target.value)}
                          className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                        />
                      </div>
                      <div>
                        <label htmlFor="sess-end" className="block text-xs font-semibold mb-1">
                          End Time
                        </label>
                        <input
                          id="sess-end"
                          type="time"
                          required
                          value={sessionEnd}
                          onChange={(e) => setSessionEnd(e.target.value)}
                          className="w-full px-2 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                        />
                      </div>
                    </div>
                    <div>
                      <label htmlFor="sess-tz" className="block text-xs font-semibold mb-1">
                        IANA Timezone
                      </label>
                      <input
                        id="sess-tz"
                        required
                        value={sessionTz}
                        onChange={(e) => setSessionTz(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                      />
                    </div>
                  </div>
                  <button
                    type="submit"
                    className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
                  >
                    Schedule Session
                  </button>
                </form>
              )}

              {conflicts && conflicts.length > 0 && (
                <div className="p-3 rounded-xl border border-rose-700/40 bg-rose-500/10 space-y-1.5">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-rose-900 dark:text-rose-200">
                    <AlertTriangle className="w-4 h-4" aria-hidden="true" />
                    Detected Scheduling Conflicts ({conflicts.length})
                  </div>
                  {conflicts.map((c, idx) => (
                    <div key={`${c.conflict_type}-${idx}`} className="text-xs">
                      <span className="font-bold">{c.conflict_type}:</span> {c.message}
                    </div>
                  ))}
                </div>
              )}

              {sessions.length === 0 ? (
                <EmptyState title="No Sessions Scheduled" description="Schedule an examination room and time slot above." />
              ) : (
                <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                  <table className="w-full text-left text-xs border-collapse">
                    <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">Date &amp; Time</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Room</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Invigilator</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Seating Load</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--campus-border)]">
                      {sessions.map((s) => (
                        <tr key={s.id} className="hover:bg-[var(--campus-canvas)]/60">
                          <td className="px-3 py-2 font-semibold">
                            {s.session_date} · {s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)} ({s.timezone})
                          </td>
                          <td className="px-3 py-2">
                            {s.room_code} — {s.room_name}
                          </td>
                          <td className="px-3 py-2">{s.invigilator_name ?? "Unassigned"}</td>
                          <td className="px-3 py-2">
                            {s.assigned_seats_count} / {s.allocated_capacity}
                          </td>
                          <td className="px-3 py-2">
                            <StatusBadge label={s.status} tone={statusTone(s.status)} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* TAB 5: Candidates & Eligibility */}
      {resolvedTab === "candidates" && (
        <section className="space-y-4">
          {!selectedExam ? (
            <EmptyState title="Select an Examination" description="Choose an examination to evaluate registered section candidates." />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold">
                    Candidates for {selectedExam.code} (Section {selectedExam.section_code})
                  </h3>
                  <p className="text-xs text-[var(--campus-muted)]">
                    Eligibility derives strictly from confirmed course registrations and explicit
                    staff decisions. Attendance (when permitted) is informational only.
                  </p>
                </div>
                {canEvaluateElig && (
                  <button
                    type="button"
                    onClick={() =>
                      void runAction("Evaluating registered candidates", async () => {
                        await evaluateExamCandidates(selectedExam.id);
                        setFeedbackMsg("Candidate eligibility synchronized from course registrations.");
                        await loadExamDetails(selectedExam.id);
                        await loadBaseData();
                      })
                    }
                    className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
                  >
                    Evaluate Eligibility from Registrations
                  </button>
                )}
              </div>

              {candidates.length === 0 ? (
                <EmptyState
                  title="No Candidates Evaluated"
                  description="Run eligibility evaluation to generate candidate records and hall tickets from registered students."
                />
              ) : (
                <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                  <table className="w-full text-left text-xs border-collapse">
                    <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">Student</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Hall Ticket</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Eligibility</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Seat / Room</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Attendance (Info)</th>
                        {canEvaluateElig && <th scope="col" className="px-3 py-2 font-semibold">Decision</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--campus-border)]">
                      {candidates.map((c) => (
                        <tr key={c.id} className="hover:bg-[var(--campus-canvas)]/60">
                          <td className="px-3 py-2">
                            <div className="font-semibold">{c.student_full_name}</div>
                            <div className="text-[11px] text-[var(--campus-muted)]">{c.student_number}</div>
                          </td>
                          <td className="px-3 py-2 font-mono">{c.hall_ticket_number ?? "—"}</td>
                          <td className="px-3 py-2">
                            <StatusBadge label={c.eligibility_status} tone={statusTone(c.eligibility_status)} />
                            {c.eligibility_reason && (
                              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5 max-w-xs">
                                {c.eligibility_reason}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            {c.seat_code ? `${c.seat_code} (${c.room_code})` : "Unseated"}
                          </td>
                          <td className="px-3 py-2">
                            {c.attendance_visible && c.attendance_info ? (
                              <span>
                                {c.attendance_info.attended_sessions}/{c.attendance_info.marked_sessions}
                                {c.attendance_info.attendance_rate
                                  ? ` (${c.attendance_info.attendance_rate}%)`
                                  : ""}
                              </span>
                            ) : (
                              <span className="text-[var(--campus-muted)]">Not in scope</span>
                            )}
                          </td>
                          {canEvaluateElig && (
                            <td className="px-3 py-2">
                              {eligDecisionCandId === c.id ? (
                                <div className="space-y-1.5 min-w-52">
                                  <select
                                    aria-label={`Decision for ${c.student_full_name}`}
                                    value={eligDecisionStatus}
                                    onChange={(e) =>
                                      setEligDecisionStatus(
                                        e.target.value as "eligible" | "ineligible" | "exempted" | "withdrawn"
                                      )
                                    }
                                    className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                                  >
                                    <option value="eligible">Eligible</option>
                                    <option value="ineligible">Ineligible</option>
                                    <option value="exempted">Exempted</option>
                                    <option value="withdrawn">Withdrawn</option>
                                  </select>
                                  <input
                                    aria-label="Decision reason"
                                    value={eligDecisionReason}
                                    onChange={(e) => setEligDecisionReason(e.target.value)}
                                    placeholder="Reason (required)"
                                    className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                                  />
                                  <div className="flex gap-1">
                                    <button
                                      type="button"
                                      onClick={() =>
                                        void runAction("Recording eligibility decision", async () => {
                                          await decideCandidateEligibility(c.id, {
                                            eligibility_status: eligDecisionStatus,
                                            reason: eligDecisionReason,
                                            assign_hall_ticket: true,
                                          });
                                          setEligDecisionCandId(null);
                                          setEligDecisionReason("");
                                          setFeedbackMsg(`Updated eligibility for ${c.student_number}.`);
                                          await loadExamDetails(selectedExam.id);
                                        })
                                      }
                                      className="px-2 py-1 rounded bg-[#2864E8] text-white font-semibold"
                                    >
                                      Save
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => setEligDecisionCandId(null)}
                                      className="px-2 py-1 rounded border border-[var(--campus-border)]"
                                    >
                                      Cancel
                                    </button>
                                  </div>
                                </div>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEligDecisionCandId(c.id);
                                    setEligDecisionStatus(
                                      c.eligibility_status === "eligible" ? "ineligible" : "eligible"
                                    );
                                    setEligDecisionReason("");
                                  }}
                                  className="px-2 py-1 rounded border border-[var(--campus-border)] font-semibold hover:bg-[var(--campus-surface)]"
                                >
                                  Decide
                                </button>
                              )}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* TAB 6: Seating */}
      {resolvedTab === "seating" && (
        <section className="space-y-4">
          {!selectedSession ? (
            <EmptyState title="No Exam Session Selected" description="Schedule an examination session first to allocate room seating." />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
                <div className="flex items-center gap-2">
                  <label htmlFor="seating-session-select" className="text-xs font-semibold">
                    Session:
                  </label>
                  <select
                    id="seating-session-select"
                    value={selectedSessionId}
                    onChange={(e) => setSelectedSessionId(e.target.value)}
                    className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                  >
                    {sessions.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.room_code} · {s.session_date} ({s.assigned_seats_count}/{s.allocated_capacity})
                      </option>
                    ))}
                  </select>
                </div>

                {canManageSeating && (
                  <button
                    type="button"
                    onClick={() =>
                      void runAction("Auto-assigning seats", async () => {
                        const res = await autoAssignSessionSeating(selectedSession.id);
                        setSeatingList(res.items);
                        setFeedbackMsg("Auto-assigned seats to eligible candidates within room capacity.");
                        if (selectedExam) await loadExamDetails(selectedExam.id);
                      })
                    }
                    className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
                  >
                    Auto-Assign Eligible Candidates
                  </button>
                )}
              </div>

              {canManageSeating && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (!manualSeatCandidateId || !manualSeatCode) return;
                    void runAction("Assigning seat", async () => {
                      const res = await assignSessionSeating(selectedSession.id, [
                        { candidate_id: manualSeatCandidateId, seat_code: manualSeatCode },
                      ]);
                      setSeatingList(res.items);
                      setManualSeatCode("");
                      setFeedbackMsg(`Assigned seat ${manualSeatCode}.`);
                      if (selectedExam) await loadExamDetails(selectedExam.id);
                    });
                  }}
                  className="flex flex-wrap items-end gap-3 p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                >
                  <div>
                    <label htmlFor="manual-seat-cand" className="block text-xs font-semibold mb-1">
                      Candidate
                    </label>
                    <select
                      id="manual-seat-cand"
                      value={manualSeatCandidateId}
                      onChange={(e) => setManualSeatCandidateId(e.target.value)}
                      className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    >
                      <option value="">Select eligible candidate…</option>
                      {eligibleCandidates.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.student_number} — {c.student_full_name}
                          {c.seat_code ? ` (${c.seat_code})` : " (Unseated)"}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label htmlFor="manual-seat-code" className="block text-xs font-semibold mb-1">
                      Seat Code
                    </label>
                    <input
                      id="manual-seat-code"
                      value={manualSeatCode}
                      onChange={(e) => setManualSeatCode(e.target.value)}
                      placeholder="A-01"
                      className="px-2.5 py-1.5 text-xs rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    />
                  </div>
                  <button
                    type="submit"
                    className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                  >
                    Assign Seat
                  </button>
                </form>
              )}

              {seatingList.length === 0 ? (
                <EmptyState title="No Seats Assigned" description="Assign seats individually or use Auto-Assign above." />
              ) : (
                <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                  <table className="w-full text-left text-xs border-collapse">
                    <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">Seat</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Student</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Hall Ticket</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Room</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                        {canManageSeating && <th scope="col" className="px-3 py-2 font-semibold">Action</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--campus-border)]">
                      {seatingList.map((seat) => (
                        <tr key={seat.id} className="hover:bg-[var(--campus-canvas)]/60">
                          <td className="px-3 py-2 font-bold">{seat.seat_code}</td>
                          <td className="px-3 py-2">
                            {seat.student_number} — {seat.student_full_name}
                          </td>
                          <td className="px-3 py-2 font-mono">{seat.hall_ticket_number ?? "—"}</td>
                          <td className="px-3 py-2">{seat.room_code}</td>
                          <td className="px-3 py-2">
                            <StatusBadge label={seat.status} tone={statusTone(seat.status)} />
                            {seat.notes && (
                              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                                {seat.notes}
                              </div>
                            )}
                          </td>
                          {canManageSeating && (
                            <td className="px-3 py-2">
                              {seat.status === "assigned" &&
                                (cancelSeatId === seat.id ? (
                                  <div className="flex items-center gap-1.5">
                                    <input
                                      aria-label="Cancellation reason"
                                      value={cancelSeatReason}
                                      onChange={(e) => setCancelSeatReason(e.target.value)}
                                      placeholder="Reason"
                                      className="px-2 py-1 rounded border border-[var(--campus-border)]"
                                    />
                                    <button
                                      type="button"
                                      onClick={() =>
                                        void runAction("Cancelling seat", async () => {
                                          await cancelSeatingAssignment(seat.id, cancelSeatReason);
                                          setCancelSeatId(null);
                                          setCancelSeatReason("");
                                          const [res] = await Promise.all([
                                            fetchSessionSeating(selectedSession.id),
                                            selectedExam
                                              ? loadExamDetails(selectedExam.id)
                                              : Promise.resolve(),
                                          ]);
                                          setSeatingList(res.items);
                                          setFeedbackMsg(`Cancelled seat ${seat.seat_code}.`);
                                        })
                                      }
                                      className="px-2 py-1 rounded bg-rose-700 text-white font-semibold"
                                    >
                                      Confirm
                                    </button>
                                  </div>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => setCancelSeatId(seat.id)}
                                    className="px-2 py-1 rounded border border-[var(--campus-border)] font-semibold"
                                  >
                                    Cancel Seat
                                  </button>
                                ))}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* TAB 7: Marks Entry & Verification */}
      {resolvedTab === "marks" && (
        <section className="space-y-4">
          {!selectedExam ? (
            <EmptyState title="Select an Examination" description="Choose an examination to enter or verify component marks." />
          ) : eligibleCandidates.length === 0 ? (
            <EmptyState title="No Eligible Candidates" description="Evaluate candidate eligibility before entering marks." />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold">
                    Marks Sheet — {selectedExam.code} (Status: {selectedExam.status})
                  </h3>
                  <p className="text-xs text-[var(--campus-muted)]">
                    Bounds enforced per component; verification and approval require separated authority.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {canEnterMarks && (
                    <>
                      <button
                        type="button"
                        onClick={() => void handleSaveMarks(false)}
                        className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                      >
                        Save Draft Marks
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleSaveMarks(true)}
                        className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
                      >
                        Submit Marks for Verification
                      </button>
                    </>
                  )}
                  {canVerifyMarks && (
                    <button
                      type="button"
                      onClick={() =>
                        void runAction("Verifying marks", async () => {
                          await verifyExamMarks(selectedExam.id);
                          setFeedbackMsg(`Verified marks for ${selectedExam.code}.`);
                          await loadExamDetails(selectedExam.id);
                          await loadBaseData();
                        })
                      }
                      className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-700 text-white hover:bg-emerald-800"
                    >
                      Verify Marks
                    </button>
                  )}
                </div>
              </div>

              <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                    <tr>
                      <th scope="col" className="px-3 py-2 font-semibold">Candidate</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Component</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Presence</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Marks</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Max</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--campus-border)]">
                    {eligibleCandidates.flatMap((cand) =>
                      selectedExam.components.map((comp) => {
                        const key = `${cand.id}::${comp.id}`;
                        const draft = markDrafts[key] ?? {
                          attendance_status: "present",
                          marks_obtained: "",
                          remarks: "",
                        };
                        const saved = marks.find(
                          (m) => m.candidate_id === cand.id && m.component_id === comp.id
                        );
                        const locked =
                          saved?.status === "verified" ||
                          selectedExam.status === "published" ||
                          !canEnterMarks;
                        return (
                          <tr key={key} className="hover:bg-[var(--campus-canvas)]/60">
                            <td className="px-3 py-2">
                              <div className="font-semibold">{cand.student_full_name}</div>
                              <div className="text-[11px] text-[var(--campus-muted)]">{cand.student_number}</div>
                            </td>
                            <td className="px-3 py-2">
                              {comp.code} — {comp.name}
                            </td>
                            <td className="px-3 py-2">
                              <select
                                aria-label={`Exam attendance for ${cand.student_number} ${comp.code}`}
                                disabled={locked}
                                value={draft.attendance_status}
                                onChange={(e) => {
                                  const nextAtt = e.target.value as ExamMarkAttendanceStatus;
                                  setMarkDrafts((prev) => ({
                                    ...prev,
                                    [key]: {
                                      ...draft,
                                      attendance_status: nextAtt,
                                      marks_obtained: nextAtt === "present" ? draft.marks_obtained : "",
                                    },
                                  }));
                                }}
                                className="px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] disabled:opacity-60"
                              >
                                <option value="present">Present</option>
                                <option value="absent">Absent</option>
                                <option value="exempted">Exempted</option>
                              </select>
                            </td>
                            <td className="px-3 py-2">
                              <input
                                type="number"
                                step="0.5"
                                min="0"
                                max={comp.max_marks}
                                aria-label={`Marks for ${cand.student_number} ${comp.code}`}
                                disabled={locked || draft.attendance_status !== "present"}
                                value={draft.marks_obtained}
                                onChange={(e) =>
                                  setMarkDrafts((prev) => ({
                                    ...prev,
                                    [key]: { ...draft, marks_obtained: e.target.value },
                                  }))
                                }
                                placeholder={draft.attendance_status === "present" ? "0–" + comp.max_marks : "N/A"}
                                className="w-24 px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] disabled:opacity-60"
                              />
                            </td>
                            <td className="px-3 py-2">{comp.max_marks}</td>
                            <td className="px-3 py-2">
                              <StatusBadge
                                label={saved?.status ?? "unentered"}
                                tone={statusTone(saved?.status ?? "pending")}
                              />
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      )}

      {/* TAB 8: Results, Approval, Publication & Corrections */}
      {resolvedTab === "results" && (
        <section className="space-y-4">
          {!selectedExam ? (
            <EmptyState title="Select an Examination" description="Choose an examination to calculate, approve, or publish results." />
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold">Results &amp; Governance — {selectedExam.code}</h3>
                  <p className="text-xs text-[var(--campus-muted)]">
                    {selectedCycle?.allow_self_approval
                      ? "Self-approval policy active on cycle."
                      : "Maker-checker enforcement active: marks enterer cannot approve results."}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {canVerifyMarks && (
                    <button
                      type="button"
                      onClick={() =>
                        void runAction("Calculating results", async () => {
                          const res = await calculateExamResults(selectedExam.id);
                          setResults(res.items);
                          setFeedbackMsg("Calculated examination results.");
                          await loadBaseData();
                        })
                      }
                      className="px-3 py-1.5 text-xs font-semibold rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:bg-[var(--campus-canvas)]"
                    >
                      Calculate Results
                    </button>
                  )}
                  {canApproveResults && (
                    <button
                      type="button"
                      onClick={() =>
                        void runAction("Approving results", async () => {
                          const res = await approveExamResults(selectedExam.id);
                          setResults(res.items);
                          setFeedbackMsg("Examination results approved.");
                          await loadExamDetails(selectedExam.id);
                          await loadBaseData();
                        })
                      }
                      className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-[#2864E8] text-white hover:bg-[#1E53C6]"
                    >
                      Approve Results
                    </button>
                  )}
                  {canPublishResults && (
                    <button
                      type="button"
                      onClick={() =>
                        void runAction("Publishing results", async () => {
                          const res = await publishExamResults(selectedExam.id);
                          setResults(res.items);
                          setFeedbackMsg("Results published officially and visible to students.");
                          await loadExamDetails(selectedExam.id);
                          await loadBaseData();
                        })
                      }
                      className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-700 text-white hover:bg-emerald-800"
                    >
                      Publish Results
                    </button>
                  )}
                </div>
              </div>

              {results.length === 0 ? (
                <EmptyState
                  title="No Results Calculated Yet"
                  description="Verify candidate marks and click Calculate Results to compute totals and pass/fail status."
                />
              ) : (
                <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                  <table className="w-full text-left text-xs border-collapse">
                    <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                      <tr>
                        <th scope="col" className="px-3 py-2 font-semibold">Student</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Score</th>
                        <th scope="col" className="px-3 py-2 font-semibold">%</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Grade</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Outcome</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Approval</th>
                        <th scope="col" className="px-3 py-2 font-semibold">Published</th>
                        {canCorrectResults && <th scope="col" className="px-3 py-2 font-semibold">Correction</th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--campus-border)]">
                      {results.map((r) => (
                        <tr key={r.id} className="hover:bg-[var(--campus-canvas)]/60">
                          <td className="px-3 py-2">
                            <div className="font-semibold">{r.student_full_name}</div>
                            <div className="text-[11px] text-[var(--campus-muted)]">{r.student_number}</div>
                          </td>
                          <td className="px-3 py-2 font-semibold">
                            {r.total_marks_obtained} / {r.max_marks}
                          </td>
                          <td className="px-3 py-2">{r.percentage}%</td>
                          <td className="px-3 py-2">{r.grade ?? "—"}</td>
                          <td className="px-3 py-2">
                            <StatusBadge label={r.result_status} tone={statusTone(r.result_status)} />
                          </td>
                          <td className="px-3 py-2">
                            <StatusBadge label={r.approval_status} tone={statusTone(r.approval_status)} />
                          </td>
                          <td className="px-3 py-2">
                            {r.is_published ? (
                              <StatusBadge label="published" tone="success" />
                            ) : (
                              <StatusBadge label="unpublished" tone="neutral" />
                            )}
                            {r.last_correction_reason && (
                              <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                                Corrected: {r.last_correction_reason}
                              </div>
                            )}
                          </td>
                          {canCorrectResults && (
                            <td className="px-3 py-2">
                              {r.is_published &&
                                (correctResultId === r.id ? (
                                  <div className="space-y-1.5 min-w-48">
                                    <input
                                      type="number"
                                      step="0.5"
                                      min="0"
                                      max={r.max_marks}
                                      aria-label="Corrected total marks"
                                      value={correctMarksInput}
                                      onChange={(e) => setCorrectMarksInput(e.target.value)}
                                      placeholder="New total marks"
                                      className="w-full px-2 py-1 rounded border border-[var(--campus-border)]"
                                    />
                                    <input
                                      aria-label="Correction reason"
                                      value={correctReasonInput}
                                      onChange={(e) => setCorrectReasonInput(e.target.value)}
                                      placeholder="Audit reason (min 5 chars)"
                                      className="w-full px-2 py-1 rounded border border-[var(--campus-border)]"
                                    />
                                    <div className="flex gap-1">
                                      <button
                                        type="button"
                                        onClick={() =>
                                          void runAction("Recording post-publication correction", async () => {
                                            await correctPublishedResult(r.id, {
                                              total_marks_obtained: Number(correctMarksInput),
                                              reason: correctReasonInput,
                                            });
                                            setCorrectResultId(null);
                                            setCorrectMarksInput("");
                                            setCorrectReasonInput("");
                                            setFeedbackMsg(`Recorded audited correction for ${r.student_number}.`);
                                            await loadExamDetails(selectedExam.id);
                                            await loadBaseData();
                                          })
                                        }
                                        className="px-2 py-1 rounded bg-[#2864E8] text-white font-semibold"
                                      >
                                        Save Correction
                                      </button>
                                      <button
                                        type="button"
                                        onClick={() => setCorrectResultId(null)}
                                        className="px-2 py-1 rounded border border-[var(--campus-border)]"
                                      >
                                        Cancel
                                      </button>
                                    </div>
                                  </div>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setCorrectResultId(r.id);
                                      setCorrectMarksInput(r.total_marks_obtained);
                                      setCorrectReasonInput("");
                                    }}
                                    className="px-2 py-1 rounded border border-[var(--campus-border)] font-semibold"
                                  >
                                    Correct Result
                                  </button>
                                ))}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {/* TAB 9: Reports & Audit */}
      {resolvedTab === "reports" && (
        <section className="space-y-4">
          <div className="space-y-2">
            <h3 className="text-sm font-bold">Examination Summary Report</h3>
            {summaryReports.length === 0 ? (
              <EmptyState title="No Examinations to Summarize" description="Create and run examinations to view institutional progress counts." />
            ) : (
              <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                    <tr>
                      <th scope="col" className="px-3 py-2 font-semibold">Exam</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Status</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Eligible / Total</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Seated</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Published</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Pass / Fail / Absent</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--campus-border)]">
                    {summaryReports.map((rep) => (
                      <tr key={rep.examination_id}>
                        <td className="px-3 py-2 font-semibold">
                          {rep.examination_code} ({rep.course_code}-{rep.section_code})
                        </td>
                        <td className="px-3 py-2">
                          <StatusBadge label={rep.status} tone={statusTone(rep.status)} />
                        </td>
                        <td className="px-3 py-2">
                          {rep.eligible_count} / {rep.candidate_count}
                        </td>
                        <td className="px-3 py-2">{rep.seated_count}</td>
                        <td className="px-3 py-2">{rep.result_published_count}</td>
                        <td className="px-3 py-2">
                          {rep.pass_count} / {rep.fail_count} / {rep.absent_count}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="space-y-2">
            <h3 className="text-sm font-bold flex items-center gap-1.5">
              <History className="w-4 h-4" aria-hidden="true" />
              Append-Only Examination Audit Trail
            </h3>
            {auditEvents.length === 0 ? (
              <EmptyState title="No Audit Events Yet" description="All lifecycle transitions, seating, marks, and publication events are logged here." />
            ) : (
              <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                    <tr>
                      <th scope="col" className="px-3 py-2 font-semibold">Action</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Actor</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Reason / Details</th>
                      <th scope="col" className="px-3 py-2 font-semibold">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--campus-border)]">
                    {auditEvents.map((ev) => (
                      <tr key={ev.id}>
                        <td className="px-3 py-2 font-semibold">{ev.action}</td>
                        <td className="px-3 py-2">{ev.actor_name ?? "System"}</td>
                        <td className="px-3 py-2">
                          {ev.reason ??
                            (ev.new_value_json ? JSON.stringify(ev.new_value_json) : "—")}
                        </td>
                        <td className="px-3 py-2">{new Date(ev.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}

      {/* TAB 10: Student Self-View (Published Results ONLY) */}
      {resolvedTab === "self" && (
        <section className="space-y-4">
          <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
            <h3 className="text-sm font-bold">My Official Examination Results</h3>
            <p className="text-xs text-[var(--campus-muted)] mt-0.5">
              Only officially published examination results are displayed here. Draft, unverified,
              withheld, or unpublished results remain hidden.
            </p>
          </div>

          {!selfResults || selfResults.items.length === 0 ? (
            <EmptyState
              title="No Published Results Available"
              description="Your official examination results will appear here once approved and published by the Examination Controller."
            />
          ) : (
            <div tabIndex={0} className="overflow-x-auto rounded-xl border border-[var(--campus-border)]">
              <table className="w-full text-left text-xs border-collapse">
                <thead className="bg-[var(--campus-canvas)] border-b border-[var(--campus-border)]">
                  <tr>
                    <th scope="col" className="px-3 py-2 font-semibold">Cycle &amp; Term</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Course &amp; Exam</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Marks</th>
                    <th scope="col" className="px-3 py-2 font-semibold">%</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Grade</th>
                    <th scope="col" className="px-3 py-2 font-semibold">Outcome</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--campus-border)]">
                  {selfResults.items.map((item) => (
                    <tr key={item.result_id}>
                      <td className="px-3 py-2">
                        <div className="font-semibold">{item.cycle_name}</div>
                        <div className="text-[11px] text-[var(--campus-muted)]">{item.academic_term_name}</div>
                      </td>
                      <td className="px-3 py-2">
                        <div className="font-semibold">
                          {item.course_code} — {item.course_title}
                        </div>
                        <div className="text-[11px] text-[var(--campus-muted)]">
                          {item.examination_title} (Sec {item.section_code})
                        </div>
                      </td>
                      <td className="px-3 py-2 font-semibold">
                        {item.total_marks_obtained} / {item.max_marks}
                      </td>
                      <td className="px-3 py-2">{item.percentage}%</td>
                      <td className="px-3 py-2">{item.grade ?? "—"}</td>
                      <td className="px-3 py-2">
                        <StatusBadge label={item.result_status} tone={statusTone(item.result_status)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
