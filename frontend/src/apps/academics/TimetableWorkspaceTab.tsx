"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Building2,
  CalendarClock,
  CheckCircle2,
  CopyPlus,
  Edit3,
  Lock,
  Plus,
  RotateCcw,
  Send,
  ShieldCheck,
} from "lucide-react";
import { AuthApiError } from "@/lib/auth-client";
import {
  approveTimetable,
  checkProposedSession,
  createAcademicRoom,
  createNewTimetableVersion,
  createTimetable,
  createTimetableSession,
  deleteTimetableSession,
  fetchAcademicRooms,
  fetchCourseOfferings,
  fetchEligibleFaculty,
  fetchOfferingSections,
  fetchRoomAvailability,
  fetchTimetableDetail,
  fetchTimetables,
  fetchTimetableVersions,
  publishTimetable,
  returnTimetableToDraft,
  submitTimetableForReview,
  transitionAcademicRoomStatus,
  updateAcademicRoom,
  updateTimetableSession,
  validateTimetable,
} from "@/lib/academics-client";
import {
  AcademicRoomItem,
  AcademicTermItem,
  CourseOfferingItem,
  CourseSectionItem,
  DayOfWeek,
  DepartmentItem,
  EligibleFacultyItem,
  ProgramItem,
  RoomAvailabilityResponse,
  RoomStatus,
  RoomType,
  SessionType,
  TimetableDetailItem,
  TimetableItem,
  TimetableSessionItem,
  TimetableValidationResponse,
} from "@/types/api";
import { EmptyState, LoadingState } from "@/components/ui/StatusStates";

interface Props {
  tenantId: string;
  terms: AcademicTermItem[];
  programs: ProgramItem[];
  departments: DepartmentItem[];
  manageableDepartments: DepartmentItem[];
  isInstitutionWide: boolean;
  canViewRooms: boolean;
  canManageRooms: boolean;
  canViewTimetables: boolean;
  canManageTimetables: boolean;
  canReviewTimetables: boolean;
  canApproveTimetables: boolean;
  canPublishTimetables: boolean;
  canViewConflicts: boolean;
  onStatus: (message: string | null) => void;
  onError: (message: string | null) => void;
}

type TimetableSubView = "overview" | "builder" | "conflicts" | "rooms";

const DAYS_ORDER: readonly { key: DayOfWeek; label: string }[] = [
  { key: "monday", label: "Monday" },
  { key: "tuesday", label: "Tuesday" },
  { key: "wednesday", label: "Wednesday" },
  { key: "thursday", label: "Thursday" },
  { key: "friday", label: "Friday" },
  { key: "saturday", label: "Saturday" },
  { key: "sunday", label: "Sunday" },
];

const TT_BADGE_CLASSES: Record<string, string> = {
  draft: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/35",
  review: "bg-[#2864E8]/15 text-[#1e4fc0] dark:text-[#7da6ff] border-[#2864E8]/35",
  approved: "bg-[#8264E8]/15 text-[#5b3cc4] dark:text-[#b49dff] border-[#8264E8]/35",
  published: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/35",
  active: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/35",
  inactive: "bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/35",
  maintenance: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/35",
  archived: "bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/35",
  blocking: "bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/35",
  warning: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/35",
};

function PillBadge({ value }: { value: string }) {
  const cls = TT_BADGE_CLASSES[value] ?? TT_BADGE_CLASSES.draft;
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase border ${cls}`}>
      {value}
    </span>
  );
}

interface PendingLifecycleConfirm {
  label: string;
  detail: string;
  run: () => Promise<void>;
}

function shortTime(val: string): string {
  return val.slice(0, 5);
}

export function TimetableWorkspaceTab({
  tenantId,
  terms,
  programs,
  departments,
  manageableDepartments,
  isInstitutionWide,
  canViewRooms,
  canManageRooms,
  canViewTimetables,
  canManageTimetables,
  canReviewTimetables,
  canApproveTimetables,
  canPublishTimetables,
  canViewConflicts,
  onStatus,
  onError,
}: Props) {
  const onStatusRef = useRef(onStatus);
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onStatusRef.current = onStatus;
    onErrorRef.current = onError;
  }, [onStatus, onError]);

  const [subView, setSubView] = useState<TimetableSubView>(
    canViewTimetables ? "overview" : "rooms"
  );
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pendingConfirm, setPendingConfirm] = useState<PendingLifecycleConfirm | null>(null);
  const workspaceSeqRef = useRef(0);
  const detailSeqRef = useRef(0);

  // Domain state
  const [timetables, setTimetables] = useState<TimetableItem[]>([]);
  const [selectedTimetableId, setSelectedTimetableId] = useState("");
  const selectedTimetableIdRef = useRef("");
  const selectTimetable = useCallback((id: string) => {
    selectedTimetableIdRef.current = id;
    setSelectedTimetableId(id);
  }, []);
  const [selectedDetail, setSelectedDetail] = useState<TimetableDetailItem | null>(null);
  const [versions, setVersions] = useState<TimetableItem[]>([]);
  const [rooms, setRooms] = useState<AcademicRoomItem[]>([]);
  const [selectedRoomAvailability, setSelectedRoomAvailability] =
    useState<RoomAvailabilityResponse | null>(null);
  const [offerings, setOfferings] = useState<CourseOfferingItem[]>([]);
  const [facultyList, setFacultyList] = useState<EligibleFacultyItem[]>([]);

  // Create Timetable Form
  const [ttTermId, setTtTermId] = useState("");
  const [ttDeptId, setTtDeptId] = useState("");
  const [ttProgramId, setTtProgramId] = useState("");
  const [ttName, setTtName] = useState("");
  const [ttTimezone, setTtTimezone] = useState("Asia/Kolkata");
  const [ttStartDate, setTtStartDate] = useState("");
  const [ttEndDate, setTtEndDate] = useState("");

  // Session Form (Schedule Builder)
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null);
  const [sessOfferingId, setSessOfferingId] = useState("");
  const [sessSectionOptions, setSessSectionOptions] = useState<CourseSectionItem[]>([]);
  const [sessSectionId, setSessSectionId] = useState("");
  const [sessFacultyId, setSessFacultyId] = useState("");
  const [sessRoomId, setSessRoomId] = useState("");
  const [sessDay, setSessDay] = useState<DayOfWeek>("monday");
  const [sessStartTime, setSessStartTime] = useState("09:00");
  const [sessEndTime, setSessEndTime] = useState("10:00");
  const [sessType, setSessType] = useState<SessionType>("lecture");
  const [sessEffStart, setSessEffStart] = useState("");
  const [sessEffEnd, setSessEffEnd] = useState("");
  const [previewCheck, setPreviewCheck] = useState<TimetableValidationResponse | null>(null);

  // Room Form
  const [editingRoomId, setEditingRoomId] = useState<string | null>(null);
  const [roomDeptId, setRoomDeptId] = useState("");
  const [roomCode, setRoomCode] = useState("");
  const [roomName, setRoomName] = useState("");
  const [roomBuilding, setRoomBuilding] = useState("");
  const [roomCapacity, setRoomCapacity] = useState("60");
  const [roomType, setRoomType] = useState<RoomType>("classroom");

  useEffect(() => {
    workspaceSeqRef.current += 1;
    detailSeqRef.current += 1;
    setTimetables([]);
    selectTimetable("");
    setSelectedDetail(null);
    setVersions([]);
    setRooms([]);
    setSelectedRoomAvailability(null);
    setOfferings([]);
    setFacultyList([]);
    setTtTermId("");
    setTtDeptId("");
    setTtProgramId("");
    setEditingSessionId(null);
    setSessOfferingId("");
    setSessSectionOptions([]);
    setSessSectionId("");
    setSessFacultyId("");
    setSessRoomId("");
    setEditingRoomId(null);
    setRoomDeptId("");
    setPreviewCheck(null);
    setPendingConfirm(null);
  }, [tenantId, selectTimetable]);

  // Seed default timetable form selectors
  useEffect(() => {
    const eligibleTerms = terms.filter((t) => t.status === "active" || t.status === "draft");
    if (!ttTermId && eligibleTerms[0]) {
      setTtTermId(eligibleTerms[0].id);
      setTtStartDate(eligibleTerms[0].start_date);
      setTtEndDate(eligibleTerms[0].end_date);
    }
    const defaultDept = manageableDepartments[0] ?? departments[0];
    if (!ttDeptId && defaultDept) {
      setTtDeptId(defaultDept.id);
    }
    if (!roomDeptId && !isInstitutionWide && defaultDept) {
      setRoomDeptId(defaultDept.id);
    }
  }, [terms, departments, manageableDepartments, ttTermId, ttDeptId, roomDeptId, isInstitutionWide]);

  const loadWorkspace = useCallback(async () => {
    const seq = ++workspaceSeqRef.current;
    if (!tenantId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [ttRes, roomRes, facRes] = await Promise.all([
        canViewTimetables ? fetchTimetables({ limit: 100 }) : Promise.resolve(null),
        canViewRooms ? fetchAcademicRooms({ limit: 100 }) : Promise.resolve(null),
        canViewTimetables
          ? fetchEligibleFaculty().catch(() => ({ tenant_id: tenantId, items: [], total: 0 }))
          : Promise.resolve(null),
      ]);
      if (seq !== workspaceSeqRef.current) return;
      if (ttRes) {
        setTimetables(ttRes.items);
        const cur = selectedTimetableIdRef.current;
        const nextId =
          cur && ttRes.items.some((t) => t.id === cur) ? cur : ttRes.items[0]?.id ?? "";
        if (nextId !== cur) {
          selectTimetable(nextId);
        }
      }
      if (roomRes) {
        setRooms(roomRes.items);
        const firstActiveRoom = roomRes.items.find((r) => r.status === "active");
        setSessRoomId((prev) =>
          prev && roomRes.items.some((r) => r.id === prev && r.status === "active")
            ? prev
            : firstActiveRoom?.id ?? ""
        );
      }
      if (facRes) {
        setFacultyList(facRes.items);
      }
    } catch (err) {
      if (seq === workspaceSeqRef.current) {
        onErrorRef.current(
          err instanceof AuthApiError ? err.message : "Failed to load timetable workspace."
        );
      }
    } finally {
      if (seq === workspaceSeqRef.current) {
        setLoading(false);
      }
    }
  }, [tenantId, canViewTimetables, canViewRooms, selectTimetable]);

  const loadSelectedTimetable = useCallback(async () => {
    const seq = ++detailSeqRef.current;
    const targetId = selectedTimetableIdRef.current || selectedTimetableId;
    if (!tenantId || !targetId || !canViewTimetables) {
      setSelectedDetail(null);
      setVersions([]);
      setOfferings([]);
      return;
    }
    try {
      const [detail, vers, offRes] = await Promise.all([
        fetchTimetableDetail(targetId),
        fetchTimetableVersions(targetId),
        fetchCourseOfferings({
          limit: 100,
        }).catch(() => null),
      ]);
      if (seq !== detailSeqRef.current) return;
      setSelectedDetail(detail);
      setVersions(vers.items);
      setSessEffStart(detail.effective_start_date);
      setSessEffEnd(detail.effective_end_date);
      if (offRes) {
        const filteredOffs = offRes.items.filter(
          (o) =>
            o.academic_term_id === detail.academic_term_id &&
            o.department_id === detail.department_id &&
            o.status !== "archived"
        );
        setOfferings(filteredOffs);
        setSessOfferingId((prev) => {
          if (prev && filteredOffs.some((o) => o.id === prev)) return prev;
          return filteredOffs[0]?.id ?? "";
        });
      }
    } catch (err) {
      if (seq === detailSeqRef.current) {
        onErrorRef.current(
          err instanceof AuthApiError ? err.message : "Failed to load timetable details."
        );
      }
    }
  }, [tenantId, selectedTimetableId, canViewTimetables]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  useEffect(() => {
    void loadSelectedTimetable();
  }, [loadSelectedTimetable]);

  useEffect(() => {
    setSessSectionOptions([]);
    if (!tenantId || !sessOfferingId) {
      setSessSectionId("");
      return;
    }
    let active = true;
    fetchOfferingSections(sessOfferingId)
      .then((res) => {
        if (!active) return;
        const eligibleSecs = res.items.filter((s) => s.status !== "archived");
        setSessSectionOptions(eligibleSecs);
        setSessSectionId((prev) =>
          prev && eligibleSecs.some((s) => s.id === prev) ? prev : eligibleSecs[0]?.id ?? ""
        );
      })
      .catch(() => {
        if (active) setSessSectionOptions([]);
      });
    return () => {
      active = false;
    };
  }, [tenantId, sessOfferingId]);

  const runMutation = async (fn: () => Promise<void>, successMessage: string) => {
    setBusy(true);
    onErrorRef.current(null);
    onStatusRef.current(null);
    try {
      await fn();
      onStatusRef.current(successMessage);
      await loadWorkspace();
      await loadSelectedTimetable();
    } catch (err) {
      onErrorRef.current(err instanceof AuthApiError ? err.message : "Timetable operation failed.");
    } finally {
      setBusy(false);
    }
  };

  const activeTerm = useMemo(
    () => terms.find((t) => t.status === "active") ?? terms[0] ?? null,
    [terms]
  );

  const metrics = useMemo(() => {
    const total = timetables.length;
    const drafts = timetables.filter((t) => t.status === "draft").length;
    const pendingReview = timetables.filter(
      (t) => t.status === "review" || t.status === "approved"
    ).length;
    const published = timetables.filter((t) => t.status === "published").length;
    const sessions = selectedDetail
      ? selectedDetail.sessions.length
      : timetables.reduce((acc, t) => acc + t.session_count, 0);
    const blocking = selectedDetail
      ? selectedDetail.validation.blocking_count
      : timetables.reduce((acc, t) => acc + t.blocking_conflict_count, 0);
    return { total, drafts, pendingReview, published, sessions, blocking };
  }, [timetables, selectedDetail]);

  const conflictingSessionIds = useMemo(() => {
    const ids = new Set<string>();
    if (!selectedDetail) return ids;
    for (const c of selectedDetail.validation.conflicts) {
      if (c.severity === "blocking") {
        c.affected_session_ids.forEach((sid) => ids.add(sid));
      }
    }
    return ids;
  }, [selectedDetail]);

  const scopedRooms = useMemo(() => {
    if (!selectedDetail) return rooms.filter((r) => r.status === "active");
    return rooms.filter(
      (r) =>
        r.status === "active" &&
        (r.department_id === null || r.department_id === selectedDetail.department_id)
    );
  }, [rooms, selectedDetail]);

  const scopedFaculty = useMemo(() => {
    if (!selectedDetail) return facultyList;
    return facultyList.filter(
      (f) => f.scope_type !== "DEPARTMENT" || f.scope_id === selectedDetail.department_id
    );
  }, [facultyList, selectedDetail]);

  const handleCreateTimetable = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ttTermId || !ttDeptId || !ttName.trim()) {
      onErrorRef.current("Select an academic term, department, and timetable name.");
      return;
    }
    await runMutation(async () => {
      const created = await createTimetable({
        academic_term_id: ttTermId,
        department_id: ttDeptId,
        program_id: ttProgramId || null,
        name: ttName,
        timezone: ttTimezone.trim() || null,
        effective_start_date: ttStartDate || null,
        effective_end_date: ttEndDate || null,
      });
      selectTimetable(created.id);
      setTtName("");
      setSubView("builder");
    }, "Draft timetable created.");
  };

  const handlePreviewSessionConflicts = async () => {
    if (!selectedDetail || !sessSectionId || !sessRoomId) {
      onErrorRef.current("Select a course section and active room before checking conflicts.");
      return;
    }
    onErrorRef.current(null);
    setBusy(true);
    try {
      const report = await checkProposedSession(selectedDetail.id, {
        course_section_id: sessSectionId,
        room_id: sessRoomId,
        faculty_user_id: sessFacultyId || null,
        day_of_week: sessDay,
        start_time: sessStartTime,
        end_time: sessEndTime,
        effective_start_date: sessEffStart || null,
        effective_end_date: sessEffEnd || null,
        session_type: sessType,
        exclude_session_id: editingSessionId,
      });
      setPreviewCheck(report);
    } catch (err) {
      onErrorRef.current(
        err instanceof AuthApiError ? err.message : "Failed to run conflict check."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleSaveSession = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedDetail || !sessSectionId || !sessRoomId) {
      onErrorRef.current("Select both a course section and an active room.");
      return;
    }
    setPreviewCheck(null);
    setBusy(true);
    onErrorRef.current(null);
    onStatusRef.current(null);
    try {
      const res = editingSessionId
        ? await updateTimetableSession(editingSessionId, {
            course_section_id: sessSectionId,
            room_id: sessRoomId,
            faculty_user_id: sessFacultyId || null,
            day_of_week: sessDay,
            start_time: sessStartTime,
            end_time: sessEndTime,
            effective_start_date: sessEffStart || undefined,
            effective_end_date: sessEffEnd || undefined,
            session_type: sessType,
          })
        : await createTimetableSession(selectedDetail.id, {
            course_section_id: sessSectionId,
            room_id: sessRoomId,
            faculty_user_id: sessFacultyId || null,
            day_of_week: sessDay,
            start_time: sessStartTime,
            end_time: sessEndTime,
            effective_start_date: sessEffStart || null,
            effective_end_date: sessEffEnd || null,
            session_type: sessType,
          });
      if (editingSessionId) {
        setEditingSessionId(null);
      }
      await loadWorkspace();
      await loadSelectedTimetable();
      if (res.validation.has_blocking_conflicts) {
        onErrorRef.current(
          `Session saved to draft with ${res.validation.blocking_count} blocking conflict(s). Review and resolve conflicts before submitting.`
        );
      } else {
        onStatusRef.current(
          editingSessionId
            ? "Draft session updated cleanly with zero conflicts."
            : "Session scheduled cleanly with zero conflicts."
        );
      }
    } catch (err) {
      onErrorRef.current(err instanceof AuthApiError ? err.message : "Failed to save session.");
    } finally {
      setBusy(false);
    }
  };

  const handleStartEditSession = (sess: TimetableSessionItem) => {
    setEditingSessionId(sess.id);
    setSessOfferingId(sess.course_offering_id);
    setSessSectionId(sess.course_section_id);
    setSessFacultyId(sess.faculty_user_id ?? "");
    setSessRoomId(sess.room_id);
    setSessDay(sess.day_of_week);
    setSessStartTime(shortTime(sess.start_time));
    setSessEndTime(shortTime(sess.end_time));
    setSessType(sess.session_type);
    setSessEffStart(sess.effective_start_date);
    setSessEffEnd(sess.effective_end_date);
    setPreviewCheck(null);
    setSubView("builder");
  };

  const handleSaveRoom = async (e: React.FormEvent) => {
    e.preventDefault();
    const capNum = Number(roomCapacity);
    if (!Number.isInteger(capNum) || capNum < 1 || capNum > 5000) {
      onErrorRef.current("Room capacity must be an integer between 1 and 5000.");
      return;
    }
    if (editingRoomId) {
      await runMutation(async () => {
        await updateAcademicRoom(editingRoomId, {
          department_id: roomDeptId || null,
          room_name: roomName,
          building: roomBuilding.trim() || null,
          capacity: capNum,
          room_type: roomType,
        });
        setEditingRoomId(null);
        setRoomCode("");
        setRoomName("");
        setRoomBuilding("");
      }, "Room updated.");
    } else {
      await runMutation(async () => {
        await createAcademicRoom({
          department_id: roomDeptId || null,
          room_code: roomCode,
          room_name: roomName,
          building: roomBuilding.trim() || null,
          capacity: capNum,
          room_type: roomType,
        });
        setRoomCode("");
        setRoomName("");
        setRoomBuilding("");
      }, "Academic room created.");
    }
  };

  if (loading && timetables.length === 0 && rooms.length === 0) {
    return <LoadingState label="Loading timetable workspace and room inventory..." />;
  }

  return (
    <div className="space-y-4">
      {pendingConfirm && (
        <div
          role="alertdialog"
          aria-label="Confirm timetable action"
          className="p-3.5 rounded-xl border border-amber-500/45 bg-amber-500/10 space-y-2"
        >
          <p className="text-xs font-bold">{pendingConfirm.label}</p>
          <p className="text-xs text-[var(--campus-muted)]">{pendingConfirm.detail}</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const act = pendingConfirm;
                setPendingConfirm(null);
                await act.run();
              }}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
            >
              Confirm Action
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setPendingConfirm(null)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Overview KPI Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Active Term
          </p>
          <p className="text-xs font-bold truncate">
            {activeTerm ? `${activeTerm.code} (${activeTerm.name})` : "None Active"}
          </p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Timetables
          </p>
          <p className="text-base font-bold">
            {metrics.total}{" "}
            <span className="text-[10px] font-normal text-[var(--campus-muted)]">
              ({metrics.drafts} draft)
            </span>
          </p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Review / Approved
          </p>
          <p className="text-base font-bold">{metrics.pendingReview}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Published
          </p>
          <p className="text-base font-bold">{metrics.published}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Sessions
          </p>
          <p className="text-base font-bold">{metrics.sessions}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Blocking Conflicts
          </p>
          <p
            className={`text-base font-bold ${
              metrics.blocking > 0
                ? "text-rose-800 dark:text-rose-300"
                : "text-emerald-800 dark:text-emerald-300"
            }`}
          >
            {metrics.blocking}
          </p>
        </div>
      </div>

      {/* Sub-navigation */}
      <div
        role="tablist"
        aria-label="Timetable Workspace Sections"
        className="flex flex-wrap gap-1.5 border-b border-[var(--campus-border)] pb-2"
      >
        {canViewTimetables && (
          <>
            <button
              type="button"
              role="tab"
              aria-selected={subView === "overview"}
              onClick={() => setSubView("overview")}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                subView === "overview"
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
              }`}
            >
              <CalendarClock className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Timetables &amp; Versions</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={subView === "builder"}
              onClick={() => setSubView("builder")}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                subView === "builder"
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
              }`}
            >
              <CalendarClock className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Schedule Builder</span>
            </button>
          </>
        )}
        {canViewConflicts && (
          <button
            type="button"
            role="tab"
            aria-selected={subView === "conflicts"}
            onClick={() => setSubView("conflicts")}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              subView === "conflicts"
                ? "bg-[#2864E8] text-white"
                : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
            }`}
          >
            <AlertTriangle className="w-3.5 h-3.5" aria-hidden="true" />
            <span>
              Conflict Review
              {selectedDetail && selectedDetail.validation.blocking_count > 0
                ? ` (${selectedDetail.validation.blocking_count})`
                : ""}
            </span>
          </button>
        )}
        {canViewRooms && (
          <button
            type="button"
            role="tab"
            aria-selected={subView === "rooms"}
            onClick={() => setSubView("rooms")}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
              subView === "rooms"
                ? "bg-[#2864E8] text-white"
                : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
            }`}
          >
            <Building2 className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Rooms ({rooms.length})</span>
          </button>
        )}
      </div>

      {/* SUBVIEW 1: OVERVIEW & VERSIONS */}
      {subView === "overview" && canViewTimetables && (
        <div className="space-y-4">
          {canManageTimetables && (
            <form
              onSubmit={handleCreateTimetable}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
            >
              <h3 className="text-xs font-bold flex items-center gap-1.5">
                <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                <span>Create Draft Timetable</span>
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Academic Term</span>
                  <select
                    aria-label="Timetable Academic Term"
                    value={ttTermId}
                    onChange={(e) => {
                      const val = e.target.value;
                      setTtTermId(val);
                      const picked = terms.find((t) => t.id === val);
                      if (picked) {
                        setTtStartDate(picked.start_date);
                        setTtEndDate(picked.end_date);
                      }
                    }}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select term...</option>
                    {terms
                      .filter((t) => t.status === "draft" || t.status === "active")
                      .map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.code} · {t.name} ({t.status})
                        </option>
                      ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Department</span>
                  <select
                    aria-label="Timetable Department"
                    value={ttDeptId}
                    onChange={(e) => {
                      setTtDeptId(e.target.value);
                      setTtProgramId("");
                    }}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select department...</option>
                    {manageableDepartments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Program (Optional)</span>
                  <select
                    aria-label="Timetable Program"
                    value={ttProgramId}
                    onChange={(e) => setTtProgramId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All department programs</option>
                    {programs
                      .filter((p) => (!ttDeptId || p.department_id === ttDeptId) && p.status !== "archived")
                      .map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.code} — {p.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Timetable Name</span>
                  <input
                    type="text"
                    required
                    placeholder="CS Fall 2029 Schedule"
                    value={ttName}
                    onChange={(e) => setTtName(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Timezone (IANA)</span>
                  <input
                    type="text"
                    required
                    value={ttTimezone}
                    onChange={(e) => setTtTimezone(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
                <div className="grid grid-cols-2 gap-1.5">
                  <label className="space-y-1 text-xs">
                    <span className="font-semibold">Effective From</span>
                    <input
                      type="date"
                      value={ttStartDate}
                      onChange={(e) => setTtStartDate(e.target.value)}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </label>
                  <label className="space-y-1 text-xs">
                    <span className="font-semibold">Effective To</span>
                    <input
                      type="date"
                      value={ttEndDate}
                      onChange={(e) => setTtEndDate(e.target.value)}
                      className="w-full px-2 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </label>
                </div>
              </div>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
              >
                <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Create Timetable</span>
              </button>
            </form>
          )}

          {timetables.length === 0 ? (
            <EmptyState
              title="No Timetables Created Yet"
              description="Create a draft timetable for an academic term and department to start scheduling sessions."
            />
          ) : (
            <div className="space-y-2">
              {timetables.map((tt) => {
                const selected = tt.id === selectedTimetableId;
                return (
                  <div
                    key={tt.id}
                    className={`p-3 rounded-xl border transition ${
                      selected
                        ? "border-[#2864E8] bg-[#2864E8]/5"
                        : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => selectTimetable(tt.id)}
                        className="text-left space-y-0.5 cursor-pointer flex-1 min-w-0"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-bold">{tt.name}</span>
                          <span className="font-mono text-[11px] font-semibold">
                            v{tt.version_number}
                          </span>
                          <PillBadge value={tt.status} />
                          {tt.blocking_conflict_count > 0 && (
                            <PillBadge value="blocking" />
                          )}
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)]">
                          {tt.academic_term_code} · {tt.department_code}
                          {tt.program_code ? ` · ${tt.program_code}` : " · Department-wide"} ·{" "}
                          {tt.timezone} · {tt.effective_start_date} to {tt.effective_end_date} ·{" "}
                          {tt.session_count} session(s) · {tt.blocking_conflict_count} blocking
                          conflict(s)
                        </p>
                      </button>

                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            selectTimetable(tt.id);
                            setSubView("builder");
                          }}
                          className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                        >
                          {tt.status === "published" ? "View Schedule" : "Open Builder"}
                        </button>

                        {tt.status === "draft" && canManageTimetables && (
                          <button
                            type="button"
                            onClick={() =>
                              setPendingConfirm({
                                label: `Submit "${tt.name}" v${tt.version_number} for review?`,
                                detail:
                                  "Runs live conflict validation across rooms, faculty, sections, and active student registrations. Blocking conflicts will reject submission.",
                                run: async () =>
                                  runMutation(async () => {
                                    await submitTimetableForReview(tt.id);
                                  }, `Submitted "${tt.name}" v${tt.version_number} for review.`),
                              })
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#2864E8] text-[#1e4fc0] dark:text-[#7da6ff] text-[11px] font-semibold cursor-pointer"
                          >
                            <Send className="w-3 h-3" aria-hidden="true" />
                            <span>Submit for Review</span>
                          </button>
                        )}

                        {(tt.status === "review" || tt.status === "approved") &&
                          (canReviewTimetables || canManageTimetables) && (
                            <button
                              type="button"
                              onClick={() =>
                                setPendingConfirm({
                                  label: `Return "${tt.name}" v${tt.version_number} to draft?`,
                                  detail: "Unlocks session editing before approval or publication.",
                                  run: async () =>
                                    runMutation(async () => {
                                      await returnTimetableToDraft(tt.id);
                                    }, `Returned "${tt.name}" v${tt.version_number} to draft.`),
                                })
                              }
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                            >
                              <RotateCcw className="w-3 h-3" aria-hidden="true" />
                              <span>Return to Draft</span>
                            </button>
                          )}

                        {tt.status === "review" && canApproveTimetables && (
                          <button
                            type="button"
                            onClick={() =>
                              setPendingConfirm({
                                label: `Approve "${tt.name}" v${tt.version_number}?`,
                                detail:
                                  "Re-validates all scheduled sessions and marks this version approved for publication.",
                                run: async () =>
                                  runMutation(async () => {
                                    await approveTimetable(tt.id);
                                  }, `Approved "${tt.name}" v${tt.version_number}.`),
                              })
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#8264E8] text-white text-[11px] font-semibold cursor-pointer"
                          >
                            <ShieldCheck className="w-3 h-3" aria-hidden="true" />
                            <span>Approve Timetable</span>
                          </button>
                        )}

                        {tt.status === "approved" && canPublishTimetables && (
                          <button
                            type="button"
                            onClick={() =>
                              setPendingConfirm({
                                label: `Publish "${tt.name}" v${tt.version_number}?`,
                                detail:
                                  "Makes this timetable version permanently immutable. Subsequent edits require creating a new draft version.",
                                run: async () =>
                                  runMutation(async () => {
                                    await publishTimetable(tt.id);
                                  }, `Published "${tt.name}" v${tt.version_number} (immutable).`),
                              })
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-700 text-white text-[11px] font-semibold cursor-pointer hover:bg-emerald-800"
                          >
                            <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
                            <span>Publish Timetable</span>
                          </button>
                        )}

                        {tt.status === "published" && canManageTimetables && (
                          <button
                            type="button"
                            onClick={() =>
                              setPendingConfirm({
                                label: `Create new draft version from v${tt.version_number}?`,
                                detail:
                                  "Preserves published v" +
                                  tt.version_number +
                                  " intact and clones its sessions into an editable new draft version.",
                                run: async () =>
                                  runMutation(async () => {
                                    const nextVer = await createNewTimetableVersion(tt.id);
                                    selectTimetable(nextVer.id);
                                    setSubView("builder");
                                  }, `Created new draft version from v${tt.version_number}.`),
                              })
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#2864E8] text-[#1e4fc0] dark:text-[#7da6ff] text-[11px] font-semibold cursor-pointer"
                          >
                            <CopyPlus className="w-3 h-3" aria-hidden="true" />
                            <span>New Draft Version</span>
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {versions.length > 0 && (
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2">
              <h4 className="text-xs font-bold">Version History for Selected Context</h4>
              <div className="flex flex-wrap gap-2">
                {versions.map((v) => (
                  <button
                    key={v.id}
                    type="button"
                    onClick={() => selectTimetable(v.id)}
                    className={`px-2.5 py-1.5 rounded-lg border text-left text-[11px] cursor-pointer ${
                      v.id === selectedTimetableId
                        ? "border-[#2864E8] bg-[#2864E8]/10 font-bold"
                        : "border-[var(--campus-border)] bg-[var(--campus-surface)]"
                    }`}
                  >
                    <span>v{v.version_number}</span> · <PillBadge value={v.status} />
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* SUBVIEW 2: SCHEDULE BUILDER */}
      {subView === "builder" && canViewTimetables && (
        <div className="space-y-4">
          {!selectedDetail ? (
            <EmptyState
              title="No Timetable Selected"
              description="Select or create a timetable in Timetables & Versions to view or build weekly sessions."
            />
          ) : (
            <>
              <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-xs font-bold">
                      {selectedDetail.name} · v{selectedDetail.version_number}
                    </h3>
                    <PillBadge value={selectedDetail.status} />
                  </div>
                  <p className="text-[11px] text-[var(--campus-muted)]">
                    {selectedDetail.academic_term_code} · {selectedDetail.department_code} · Timezone:{" "}
                    <strong>{selectedDetail.timezone}</strong> · {selectedDetail.effective_start_date}{" "}
                    to {selectedDetail.effective_end_date}
                  </p>
                </div>
                {canViewConflicts && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      runMutation(async () => {
                        await validateTimetable(selectedDetail.id);
                      }, "Timetable conflict validation completed.")
                    }
                    className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold cursor-pointer hover:border-[#2864E8]"
                  >
                    Validate Timetable
                  </button>
                )}
              </div>

              {selectedDetail.status !== "draft" && (
                <div
                  role="note"
                  className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs flex items-center gap-2"
                >
                  <Lock className="w-4 h-4 text-[var(--campus-muted)] shrink-0" aria-hidden="true" />
                  <span>
                    {selectedDetail.status === "published"
                      ? "Published timetable version is immutable. Create a new draft version to propose schedule changes."
                      : `Timetable is currently '${selectedDetail.status}'. Return it to draft status before editing sessions.`}
                  </span>
                </div>
              )}

              {selectedDetail.status === "draft" && canManageTimetables && (
                <form
                  onSubmit={handleSaveSession}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h4 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>{editingSessionId ? "Update Draft Session" : "Add Session to Draft"}</span>
                  </h4>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Course Offering</span>
                      <select
                        aria-label="Session Course Offering"
                        value={sessOfferingId}
                        onChange={(e) => {
                          setSessOfferingId(e.target.value);
                          setSessSectionOptions([]);
                          setSessSectionId("");
                        }}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="">Select offering...</option>
                        {offerings.map((o) => (
                          <option key={o.id} value={o.id}>
                            {o.course_code} · {o.course_title}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Course Section</span>
                      <select
                        aria-label="Session Course Section"
                        value={sessSectionId}
                        onChange={(e) => setSessSectionId(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="">Select section...</option>
                        {sessSectionOptions.map((sec) => (
                          <option key={sec.id} value={sec.id}>
                            {sec.section_code} · {sec.section_name} ({sec.current_enrollment}/
                            {sec.max_capacity})
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Assigned Faculty</span>
                      <select
                        aria-label="Session Faculty"
                        value={sessFacultyId}
                        onChange={(e) => setSessFacultyId(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="">TBA / Unassigned</option>
                        {scopedFaculty.map((f) => (
                          <option key={`${f.user_id}-${f.scope_type}`} value={f.user_id}>
                            {f.full_name} ({f.email})
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Room</span>
                      <select
                        aria-label="Session Room"
                        value={sessRoomId}
                        onChange={(e) => setSessRoomId(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="">Select active room...</option>
                        {scopedRooms.map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.room_code} · {r.room_name} (Cap {r.capacity})
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Day of Week</span>
                      <select
                        aria-label="Session Day of Week"
                        value={sessDay}
                        onChange={(e) => setSessDay(e.target.value as DayOfWeek)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        {DAYS_ORDER.map((d) => (
                          <option key={d.key} value={d.key}>
                            {d.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Start Time</span>
                      <input
                        type="time"
                        required
                        aria-label="Session Start Time"
                        value={sessStartTime}
                        onChange={(e) => setSessStartTime(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">End Time</span>
                      <input
                        type="time"
                        required
                        aria-label="Session End Time"
                        value={sessEndTime}
                        onChange={(e) => setSessEndTime(e.target.value)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      />
                    </label>
                    <label className="space-y-1 text-xs">
                      <span className="font-semibold">Session Type</span>
                      <select
                        aria-label="Session Type"
                        value={sessType}
                        onChange={(e) => setSessType(e.target.value as SessionType)}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                      >
                        <option value="lecture">Lecture</option>
                        <option value="tutorial">Tutorial</option>
                        <option value="practical">Practical</option>
                        <option value="laboratory">Laboratory</option>
                        <option value="seminar">Seminar</option>
                      </select>
                    </label>
                  </div>

                  {previewCheck && (
                    <div
                      role="status"
                      className={`p-2.5 rounded-lg border text-xs ${
                        previewCheck.has_blocking_conflicts
                          ? "border-rose-500/40 bg-rose-500/10 text-rose-800 dark:text-rose-300"
                          : "border-emerald-500/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-300"
                      }`}
                    >
                      {previewCheck.has_blocking_conflicts
                        ? `Conflict Preview: ${previewCheck.blocking_count} blocking conflict(s) detected — ${previewCheck.conflicts.find((c) => c.severity === "blocking")?.explanation}`
                        : "Conflict Preview: Proposed slot is clear of room, faculty, section, and student conflicts."}
                    </div>
                  )}

                  <div className="flex flex-wrap gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>{editingSessionId ? "Save Session" : "Add Session"}</span>
                    </button>
                    {canViewConflicts && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handlePreviewSessionConflicts()}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs font-semibold cursor-pointer hover:border-[#2864E8]"
                      >
                        Check Conflicts
                      </button>
                    )}
                    {editingSessionId && (
                      <button
                        type="button"
                        onClick={() => {
                          setEditingSessionId(null);
                          setPreviewCheck(null);
                        }}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                      >
                        Cancel Edit
                      </button>
                    )}
                  </div>
                </form>
              )}

              {/* Weekly Timetable Grid (Desktop) & Responsive Day List (Mobile) */}
              {selectedDetail.sessions.length === 0 ? (
                <EmptyState
                  title="No Sessions Scheduled Yet"
                  description="Add teaching sessions above to populate this timetable version."
                />
              ) : (
                <>
                  <div className="hidden md:grid md:grid-cols-3 lg:grid-cols-6 gap-2">
                    {DAYS_ORDER.slice(0, 6).map((day) => {
                      const daySessions = selectedDetail.sessions.filter(
                        (s) => s.day_of_week === day.key
                      );
                      return (
                        <div
                          key={day.key}
                          className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2 min-h-[140px]"
                        >
                          <p className="text-[11px] font-bold uppercase tracking-wider text-[var(--campus-muted)]">
                            {day.label}
                          </p>
                          {daySessions.length === 0 ? (
                            <p className="text-[11px] text-[var(--campus-muted)]">No classes</p>
                          ) : (
                            daySessions.map((s) => {
                              const hasConflict = conflictingSessionIds.has(s.id);
                              return (
                                <div
                                  key={s.id}
                                  className={`p-2 rounded-lg border space-y-1 text-[11px] ${
                                    hasConflict
                                      ? "border-rose-500/60 bg-rose-500/10"
                                      : "border-[var(--campus-border)] bg-[var(--campus-surface)]"
                                  }`}
                                >
                                  <div className="flex items-center justify-between gap-1">
                                    <span className="font-mono font-bold">
                                      {s.course_code} ({s.section_code})
                                    </span>
                                    {hasConflict && <PillBadge value="blocking" />}
                                  </div>
                                  <p className="font-semibold">
                                    {shortTime(s.start_time)}–{shortTime(s.end_time)}
                                  </p>
                                  <p className="text-[var(--campus-muted)]">
                                    Room {s.room_code} · {s.session_type}
                                  </p>
                                  <p className="text-[var(--campus-muted)]">
                                    {s.faculty_name ?? "TBA Faculty"}
                                  </p>
                                  {selectedDetail.status === "draft" && canManageTimetables && (
                                    <div className="flex gap-1 pt-1">
                                      <button
                                        type="button"
                                        aria-label={`Edit session ${s.course_code} ${s.section_code} ${s.day_of_week}`}
                                        onClick={() => handleStartEditSession(s)}
                                        className="px-1.5 py-0.5 rounded border border-[var(--campus-border)] text-[10px] font-semibold cursor-pointer"
                                      >
                                        Edit
                                      </button>
                                      <button
                                        type="button"
                                        aria-label={`Remove session ${s.course_code} ${s.section_code}`}
                                        onClick={() =>
                                          runMutation(async () => {
                                            await deleteTimetableSession(s.id);
                                          }, `Removed ${s.course_code} (${s.section_code}) session.`)
                                        }
                                        className="px-1.5 py-0.5 rounded border border-rose-500/40 text-rose-800 dark:text-rose-300 text-[10px] font-semibold cursor-pointer"
                                      >
                                        Remove
                                      </button>
                                    </div>
                                  )}
                                </div>
                              );
                            })
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Mobile Responsive Day-by-Day List */}
                  <div className="md:hidden space-y-2">
                    {selectedDetail.sessions.map((s) => {
                      const hasConflict = conflictingSessionIds.has(s.id);
                      return (
                        <div
                          key={s.id}
                          className={`p-3 rounded-xl border space-y-1 text-xs ${
                            hasConflict
                              ? "border-rose-500/60 bg-rose-500/10"
                              : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-bold">
                              {s.course_code} ({s.section_code})
                            </span>
                            <span className="uppercase text-[10px] font-semibold">
                              {s.day_of_week} · {shortTime(s.start_time)}–{shortTime(s.end_time)}
                            </span>
                          </div>
                          <p className="text-[11px] text-[var(--campus-muted)]">
                            Room {s.room_code} ({s.room_name}) · {s.faculty_name ?? "TBA Faculty"} ·{" "}
                            {s.session_type}
                          </p>
                          {selectedDetail.status === "draft" && canManageTimetables && (
                            <div className="flex gap-1.5 pt-1">
                              <button
                                type="button"
                                onClick={() => handleStartEditSession(s)}
                                className="px-2 py-0.5 rounded border border-[var(--campus-border)] text-[10px] font-semibold cursor-pointer"
                              >
                                Edit
                              </button>
                              <button
                                type="button"
                                onClick={() =>
                                  runMutation(async () => {
                                    await deleteTimetableSession(s.id);
                                  }, `Removed ${s.course_code} (${s.section_code}) session.`)
                                }
                                className="px-2 py-0.5 rounded border border-rose-500/40 text-rose-800 dark:text-rose-300 text-[10px] font-semibold cursor-pointer"
                              >
                                Remove
                              </button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </>
          )}
        </div>
      )}

      {/* SUBVIEW 3: CONFLICT REVIEW */}
      {subView === "conflicts" && canViewConflicts && (
        <div className="space-y-3">
          {!selectedDetail ? (
            <EmptyState
              title="No Timetable Selected"
              description="Select a timetable in Timetables & Versions to inspect schedule conflicts."
            />
          ) : (
            <>
              <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-xs font-bold">
                    Conflict Report · {selectedDetail.name} (v{selectedDetail.version_number})
                  </h3>
                  <p className="text-[11px] text-[var(--campus-muted)]">
                    {selectedDetail.validation.blocking_count} blocking ·{" "}
                    {selectedDetail.validation.warning_count} warning(s)
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    runMutation(async () => {
                      await validateTimetable(selectedDetail.id);
                    }, "Conflict validation refreshed.")
                  }
                  className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9]"
                >
                  Re-validate Timetable
                </button>
              </div>

              {selectedDetail.validation.conflicts.length === 0 ? (
                <div
                  role="status"
                  className="p-4 rounded-xl border border-emerald-500/40 bg-emerald-500/10 text-xs text-emerald-800 dark:text-emerald-300 flex items-center gap-2"
                >
                  <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
                  <span>
                    Zero room, faculty, section, or student registration conflicts detected. Ready
                    for workflow progression.
                  </span>
                </div>
              ) : (
                <div className="space-y-2">
                  {selectedDetail.validation.conflicts.map((c, idx) => {
                    const editableSess =
                      selectedDetail.status === "draft"
                        ? selectedDetail.sessions.find((s) =>
                            c.affected_session_ids.includes(s.id)
                          )
                        : undefined;
                    return (
                      <div
                        key={`${c.conflict_type}-${idx}`}
                        className="p-3 rounded-xl border border-rose-500/40 bg-rose-500/5 space-y-1.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-bold">{c.conflict_type}</span>
                            <PillBadge value={c.severity} />
                            <span className="text-[11px] font-semibold capitalize">
                              {c.day_of_week} · {shortTime(c.start_time)}–{shortTime(c.end_time)}
                            </span>
                          </div>
                          {editableSess && canManageTimetables && (
                            <button
                              type="button"
                              onClick={() => handleStartEditSession(editableSess)}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                            >
                              <Edit3 className="w-3 h-3" aria-hidden="true" />
                              <span>Fix Draft Session</span>
                            </button>
                          )}
                        </div>
                        <p className="text-xs">{c.explanation}</p>
                        <p className="text-[11px] text-[var(--campus-muted)]">
                          Suggested resolution: {c.suggested_resolution}
                        </p>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* SUBVIEW 4: ROOMS */}
      {subView === "rooms" && canViewRooms && (
        <div className="space-y-4">
          {canManageRooms && (
            <form
              onSubmit={handleSaveRoom}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
            >
              <h3 className="text-xs font-bold flex items-center gap-1.5">
                <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                <span>{editingRoomId ? "Update Academic Room" : "Add Academic Room"}</span>
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Room Code</span>
                  <input
                    type="text"
                    required
                    disabled={Boolean(editingRoomId)}
                    placeholder="AB-101"
                    value={roomCode}
                    onChange={(e) => setRoomCode(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs uppercase disabled:opacity-60"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Room Name</span>
                  <input
                    type="text"
                    required
                    placeholder="Smart Lecture Hall 101"
                    value={roomName}
                    onChange={(e) => setRoomName(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Building (Optional)</span>
                  <input
                    type="text"
                    placeholder="Academic Block A"
                    value={roomBuilding}
                    onChange={(e) => setRoomBuilding(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Capacity</span>
                  <input
                    type="number"
                    required
                    min={1}
                    max={5000}
                    value={roomCapacity}
                    onChange={(e) => setRoomCapacity(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Room Type</span>
                  <select
                    aria-label="Room Type"
                    value={roomType}
                    onChange={(e) => setRoomType(e.target.value as RoomType)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="classroom">Classroom</option>
                    <option value="lecture_hall">Lecture Hall</option>
                    <option value="laboratory">Laboratory</option>
                    <option value="seminar_room">Seminar Room</option>
                    <option value="auditorium">Auditorium</option>
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Department Ownership</span>
                  <select
                    aria-label="Room Department"
                    value={roomDeptId}
                    onChange={(e) => setRoomDeptId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    {isInstitutionWide && <option value="">Campus Shared (All Departments)</option>}
                    {manageableDepartments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.code} — {d.name}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="flex gap-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                >
                  <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>{editingRoomId ? "Save Room" : "Create Room"}</span>
                </button>
                {editingRoomId && (
                  <button
                    type="button"
                    onClick={() => {
                      setEditingRoomId(null);
                      setRoomCode("");
                      setRoomName("");
                      setRoomBuilding("");
                    }}
                    className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                  >
                    Cancel Edit
                  </button>
                )}
              </div>
            </form>
          )}

          {rooms.length === 0 ? (
            <EmptyState
              title="No Academic Rooms Found"
              description="Add classrooms, laboratories, or lecture halls to assign rooms during timetable scheduling."
            />
          ) : (
            <div className="space-y-2">
              {rooms.map((rm) => {
                const canMutateThisRoom =
                  canManageRooms &&
                  (rm.department_id === null
                    ? isInstitutionWide
                    : manageableDepartments.some((d) => d.id === rm.department_id));
                return (
                  <div
                    key={rm.id}
                    className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                  >
                    <div className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold">{rm.room_code}</span>
                        <span className="text-xs font-semibold">{rm.room_name}</span>
                        <PillBadge value={rm.status} />
                      </div>
                      <p className="text-[11px] text-[var(--campus-muted)]">
                        {rm.room_type.replace("_", " ")} · Capacity {rm.capacity} ·{" "}
                        {rm.department_code ?? "Campus Shared"}
                        {rm.building ? ` · ${rm.building}` : ""}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={async () => {
                          try {
                            const avail = await fetchRoomAvailability(
                              rm.id,
                              activeTerm?.id
                            );
                            setSelectedRoomAvailability(avail);
                          } catch (err) {
                            onErrorRef.current(
                              err instanceof AuthApiError
                                ? err.message
                                : "Failed to load room schedule."
                            );
                          }
                        }}
                        className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                      >
                        Availability
                      </button>
                      {canMutateThisRoom && rm.status !== "archived" && (
                        <>
                          <button
                            type="button"
                            onClick={() => {
                              setEditingRoomId(rm.id);
                              setRoomCode(rm.room_code);
                              setRoomName(rm.room_name);
                              setRoomBuilding(rm.building ?? "");
                              setRoomCapacity(String(rm.capacity));
                              setRoomType(rm.room_type);
                              setRoomDeptId(rm.department_id ?? "");
                            }}
                            className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              runMutation(async () => {
                                const next: RoomStatus =
                                  rm.status === "active" ? "inactive" : "active";
                                await transitionAcademicRoomStatus(rm.id, next);
                              }, `Updated room ${rm.room_code} status.`)
                            }
                            className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                          >
                            {rm.status === "active" ? "Deactivate" : "Activate"}
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {selectedRoomAvailability && (
            <div className="p-3.5 rounded-xl border border-[#2864E8]/40 bg-[#2864E8]/5 space-y-2">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-bold">
                  Room Availability: {selectedRoomAvailability.room_code} ·{" "}
                  {selectedRoomAvailability.room_name}
                </h4>
                <button
                  type="button"
                  onClick={() => setSelectedRoomAvailability(null)}
                  className="text-[11px] font-semibold underline cursor-pointer"
                >
                  Close
                </button>
              </div>
              {selectedRoomAvailability.slots.length === 0 ? (
                <p className="text-xs text-[var(--campus-muted)]">
                  Unbooked across current schedules.
                </p>
              ) : (
                <div className="space-y-1">
                  {selectedRoomAvailability.slots.map((sl) => (
                    <p key={sl.session_id} className="text-xs">
                      <strong className="capitalize">{sl.day_of_week}</strong>{" "}
                      {shortTime(sl.start_time)}–{shortTime(sl.end_time)} · {sl.course_code} (
                      {sl.section_code}) · {sl.timetable_name} v{sl.timetable_version} [
                      {sl.timetable_status}]
                    </p>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
