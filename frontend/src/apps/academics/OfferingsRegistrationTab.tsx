"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  ClipboardList,
  Edit3,
  Layers,
  Plus,
  Search,
  UserPlus,
  Users,
  XCircle,
} from "lucide-react";
import { AuthApiError } from "@/lib/auth-client";
import {
  createCourseOffering,
  createOfferingSection,
  dropCourseRegistration,
  fetchCourseOfferings,
  fetchCourseRegistrations,
  fetchOfferingSections,
  registerStudentInSection,
  transitionCourseOfferingStatus,
  updateCourseSection,
} from "@/lib/academics-client";
import { fetchStudents } from "@/lib/sis-client";
import {
  AcademicTermItem,
  CourseItem,
  CourseOfferingItem,
  CourseOfferingStatus,
  CourseRegistrationItem,
  CourseSectionItem,
  CourseSectionStatus,
  ProgramItem,
  StudentSummaryItem,
} from "@/types/api";
import { EmptyState, LoadingState } from "@/components/ui/StatusStates";

interface Props {
  mode: "offerings" | "registrations";
  tenantId: string;
  terms: AcademicTermItem[];
  programs: ProgramItem[];
  courses: CourseItem[];
  canViewOfferings: boolean;
  canManageOfferings: boolean;
  canViewSections: boolean;
  canManageSections: boolean;
  canViewRegistrations: boolean;
  canManageRegistrations: boolean;
  canDropRegistrations: boolean;
  canViewStudents: boolean;
  onStatus: (message: string | null) => void;
  onError: (message: string | null) => void;
  onNavigateToRegistrations?: () => void;
}

const OFFERING_BADGE_CLASSES: Record<string, string> = {
  open: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/35",
  draft: "bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/35",
  closed: "bg-[#2864E8]/15 text-[#1e4fc0] dark:text-[#7da6ff] border-[#2864E8]/35",
  archived: "bg-slate-500/15 text-slate-700 dark:text-slate-300 border-slate-500/35",
  registered: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/35",
  dropped: "bg-rose-500/15 text-rose-800 dark:text-rose-300 border-rose-500/35",
};

function OfferingBadge({ status }: { status: string }) {
  const cls = OFFERING_BADGE_CLASSES[status] ?? OFFERING_BADGE_CLASSES.draft;
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase border ${cls}`}>
      {status}
    </span>
  );
}

interface PendingAction {
  label: string;
  detail: string;
  requiresReason?: boolean;
  run: (reason?: string) => Promise<void>;
}

export function OfferingsRegistrationTab({
  mode,
  tenantId,
  terms,
  programs,
  courses,
  canViewOfferings,
  canManageOfferings,
  canViewSections,
  canManageSections,
  canViewRegistrations,
  canManageRegistrations,
  canDropRegistrations,
  canViewStudents,
  onStatus,
  onError,
  onNavigateToRegistrations,
}: Props) {
  const onStatusRef = useRef(onStatus);
  const onErrorRef = useRef(onError);
  useEffect(() => {
    onStatusRef.current = onStatus;
    onErrorRef.current = onError;
  }, [onStatus, onError]);

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [offerings, setOfferings] = useState<CourseOfferingItem[]>([]);
  const [sections, setSections] = useState<CourseSectionItem[]>([]);
  const [registrations, setRegistrations] = useState<CourseRegistrationItem[]>([]);
  const [students, setStudents] = useState<StudentSummaryItem[]>([]);

  // Filters & Selections
  const [searchQuery, setSearchQuery] = useState("");
  const [termFilterId, setTermFilterId] = useState("");
  const [programFilterId, setProgramFilterId] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedOfferingId, setSelectedOfferingId] = useState("");
  const [selectedSectionId, setSelectedSectionId] = useState("");
  const [regOfferingFilterId, setRegOfferingFilterId] = useState("");
  const [regStatusFilter, setRegStatusFilter] = useState("");
  const [regStudentFilterId, setRegStudentFilterId] = useState("");
  const regLoadSeqRef = useRef(0);
  const offerSeqRef = useRef(0);
  const secSeqRef = useRef(0);
  const studSeqRef = useRef(0);

  // Offering Form
  const [createCourseId, setCreateCourseId] = useState("");
  const [createTermId, setCreateTermId] = useState("");
  const [createProgramId, setCreateProgramId] = useState("");
  const [createNotes, setCreateNotes] = useState("");

  // Section Form
  const [editingSectionId, setEditingSectionId] = useState<string | null>(null);
  const [sectionCode, setSectionCode] = useState("");
  const [sectionName, setSectionName] = useState("");
  const [sectionCapacity, setSectionCapacity] = useState("40");
  const [sectionRoom, setSectionRoom] = useState("");
  const [sectionStatus, setSectionStatus] = useState<CourseSectionStatus>("open");

  // Registration Form
  const [regOfferingId, setRegOfferingId] = useState("");
  const [regSectionOptions, setRegSectionOptions] = useState<CourseSectionItem[]>([]);
  const [regSectionId, setRegSectionId] = useState("");
  const [regStudentId, setRegStudentId] = useState("");
  const [manualStudentId, setManualStudentId] = useState("");

  // Confirmation Dialog
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(null);
  const [dropReasonInput, setDropReasonInput] = useState("");

  // Reset tenant-scoped state when institution switches
  useEffect(() => {
    regLoadSeqRef.current += 1;
    offerSeqRef.current += 1;
    secSeqRef.current += 1;
    studSeqRef.current += 1;
    setOfferings([]);
    setSections([]);
    setRegistrations([]);
    setStudents([]);
    setSelectedOfferingId("");
    setSelectedSectionId("");
    setRegOfferingFilterId("");
    setRegOfferingId("");
    setRegSectionOptions([]);
    setRegSectionId("");
    setRegStudentId("");
    setRegStudentFilterId("");
    setCreateCourseId("");
    setCreateTermId("");
    setCreateProgramId("");
    setEditingSectionId(null);
    setPendingAction(null);
  }, [tenantId]);

  // Seed default form selectors when parent catalog loads
  useEffect(() => {
    const activeCourses = courses.filter((c) => c.status !== "archived");
    if (!createCourseId && activeCourses[0]) {
      setCreateCourseId(activeCourses[0].id);
    }
    const eligibleTerms = terms.filter((t) => t.status === "draft" || t.status === "active");
    if (!createTermId && eligibleTerms[0]) {
      setCreateTermId(eligibleTerms[0].id);
    }
  }, [courses, terms, createCourseId, createTermId]);

  const loadOfferings = useCallback(async () => {
    const seq = ++offerSeqRef.current;
    if (!tenantId || !canViewOfferings) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const res = await fetchCourseOfferings({
        academic_term_id: termFilterId || undefined,
        program_id: programFilterId || undefined,
        status: statusFilter || undefined,
        q: searchQuery || undefined,
        limit: 100,
      });
      if (seq !== offerSeqRef.current) return;
      setOfferings(res.items);
      setSelectedOfferingId((prev) => {
        if (prev && res.items.some((o) => o.id === prev)) return prev;
        return res.items[0]?.id ?? "";
      });
      const firstOpen = res.items.find((o) => o.status === "open");
      setRegOfferingId((prev) => {
        if (prev && res.items.some((o) => o.id === prev && o.status === "open")) return prev;
        return firstOpen?.id ?? "";
      });
    } catch (err) {
      if (seq === offerSeqRef.current) {
        onErrorRef.current(
          err instanceof AuthApiError ? err.message : "Failed to load course offerings."
        );
      }
    } finally {
      if (seq === offerSeqRef.current) {
        setLoading(false);
      }
    }
  }, [tenantId, canViewOfferings, termFilterId, programFilterId, statusFilter, searchQuery]);

  const loadSectionsForSelected = useCallback(async () => {
    const seq = ++secSeqRef.current;
    if (!tenantId || !selectedOfferingId || !canViewSections) {
      setSections([]);
      return;
    }
    try {
      const res = await fetchOfferingSections(selectedOfferingId);
      if (seq === secSeqRef.current) {
        setSections(res.items);
      }
    } catch (err) {
      if (seq === secSeqRef.current) {
        onErrorRef.current(
          err instanceof AuthApiError ? err.message : "Failed to load course sections."
        );
      }
    }
  }, [tenantId, selectedOfferingId, canViewSections]);

  const loadRegistrations = useCallback(async () => {
    const seq = ++regLoadSeqRef.current;
    if (!tenantId || !canViewRegistrations) return;
    try {
      const res = await fetchCourseRegistrations({
        offering_id:
          regOfferingFilterId && !selectedSectionId && !regStudentFilterId
            ? regOfferingFilterId
            : undefined,
        section_id: selectedSectionId || undefined,
        student_id: regStudentFilterId || undefined,
        status: regStatusFilter || undefined,
        limit: 100,
      });
      if (seq === regLoadSeqRef.current) {
        setRegistrations(res.items);
      }
    } catch (err) {
      if (seq === regLoadSeqRef.current) {
        onErrorRef.current(
          err instanceof AuthApiError ? err.message : "Failed to load course registrations."
        );
      }
    }
  }, [
    tenantId,
    canViewRegistrations,
    regOfferingFilterId,
    selectedSectionId,
    regStudentFilterId,
    regStatusFilter,
  ]);

  const loadStudentsList = useCallback(async () => {
    const seq = ++studSeqRef.current;
    if (!tenantId || !canViewStudents) return;
    try {
      const res = await fetchStudents({ limit: 100 });
      if (seq !== studSeqRef.current) return;
      setStudents(res.items);
      setRegStudentId((prev) => {
        if (prev && res.items.some((s) => s.id === prev)) return prev;
        const enrolled = res.items.find((s) => s.status === "enrolled");
        return enrolled?.id ?? res.items[0]?.id ?? "";
      });
    } catch {
      // Non-fatal: manual UUID fallback remains available if SIS view is restricted.
    }
  }, [tenantId, canViewStudents]);

  useEffect(() => {
    void loadOfferings();
  }, [loadOfferings]);

  useEffect(() => {
    void loadSectionsForSelected();
  }, [loadSectionsForSelected]);

  useEffect(() => {
    if (mode === "registrations") {
      void loadRegistrations();
      void loadStudentsList();
    }
  }, [mode, loadRegistrations, loadStudentsList]);

  useEffect(() => {
    if (!tenantId || mode !== "registrations" || !regOfferingId || !canViewSections) {
      if (!regOfferingId) {
        setRegSectionOptions([]);
        setRegSectionId("");
      }
      return;
    }
    let active = true;
    fetchOfferingSections(regOfferingId)
      .then((res) => {
        if (!active) return;
        setRegSectionOptions(res.items);
        const firstOpen = res.items.find((s) => s.status === "open");
        setRegSectionId((prev) =>
          prev && res.items.some((s) => s.id === prev) ? prev : firstOpen?.id ?? res.items[0]?.id ?? ""
        );
      })
      .catch(() => {
        if (active) setRegSectionOptions([]);
      });
    return () => {
      active = false;
    };
  }, [tenantId, mode, regOfferingId, canViewSections]);

  const runMutation = async (fn: () => Promise<void>, successMessage: string) => {
    setBusy(true);
    onErrorRef.current(null);
    onStatusRef.current(null);
    try {
      await fn();
      onStatusRef.current(successMessage);
      await loadOfferings();
      await loadSectionsForSelected();
      if (mode === "registrations") {
        await loadRegistrations();
        if (regOfferingId) {
          const secRes = await fetchOfferingSections(regOfferingId);
          setRegSectionOptions(secRes.items);
        }
      }
    } catch (err) {
      onErrorRef.current(err instanceof AuthApiError ? err.message : "Operation failed.");
    } finally {
      setBusy(false);
    }
  };

  const selectedOffering = useMemo(
    () => offerings.find((o) => o.id === selectedOfferingId) ?? null,
    [offerings, selectedOfferingId]
  );

  const openOfferings = useMemo(
    () => offerings.filter((o) => o.status === "open"),
    [offerings]
  );

  const summaryMetrics = useMemo(() => {
    const total = offerings.length;
    const openCount = offerings.filter((o) => o.status === "open").length;
    const sectionCount = offerings.reduce((acc, o) => acc + o.section_count, 0);
    const totalCap = offerings.reduce((acc, o) => acc + o.total_capacity, 0);
    const totalEnrolled = offerings.reduce((acc, o) => acc + o.total_enrolled, 0);
    return { total, openCount, sectionCount, totalCap, totalEnrolled };
  }, [offerings]);

  const handleCreateOffering = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!createCourseId || !createTermId) {
      onErrorRef.current("Select both a course and an academic term.");
      return;
    }
    await runMutation(async () => {
      const created = await createCourseOffering({
        course_id: createCourseId,
        academic_term_id: createTermId,
        program_id: createProgramId || null,
        notes: createNotes.trim() || null,
      });
      setSelectedOfferingId(created.id);
      setCreateNotes("");
    }, "Course offering created.");
  };

  const handleSaveSection = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedOfferingId) {
      onErrorRef.current("Select a course offering before managing sections.");
      return;
    }
    const capNum = Number(sectionCapacity);
    if (!Number.isInteger(capNum) || capNum < 1 || capNum > 2000) {
      onErrorRef.current("Section max capacity must be an integer between 1 and 2000.");
      return;
    }
    if (editingSectionId) {
      await runMutation(async () => {
        await updateCourseSection(editingSectionId, {
          section_name: sectionName,
          max_capacity: capNum,
          status: sectionStatus,
          room_reference: sectionRoom.trim() || null,
        });
        setEditingSectionId(null);
        setSectionCode("");
        setSectionName("");
        setSectionCapacity("40");
        setSectionRoom("");
        setSectionStatus("open");
      }, "Course section updated.");
    } else {
      await runMutation(async () => {
        await createOfferingSection(selectedOfferingId, {
          section_code: sectionCode,
          section_name: sectionName,
          max_capacity: capNum,
          status: sectionStatus,
          room_reference: sectionRoom.trim() || null,
        });
        setSectionCode("");
        setSectionName("");
        setSectionCapacity("40");
        setSectionRoom("");
      }, "Course section created.");
    }
  };

  const handleRegisterStudent = async (e: React.FormEvent) => {
    e.preventDefault();
    const effectiveStudentId = canViewStudents && regStudentId ? regStudentId : manualStudentId.trim();
    if (!effectiveStudentId || !regSectionId) {
      onErrorRef.current("Select both an eligible student and an open course section.");
      return;
    }
    await runMutation(async () => {
      await registerStudentInSection({
        student_id: effectiveStudentId,
        section_id: regSectionId,
      });
    }, "Student successfully registered in course section.");
  };

  if (loading && offerings.length === 0) {
    return <LoadingState label="Loading course offerings and registration state..." />;
  }

  return (
    <div className="space-y-4">
      {/* Inline confirmation dialog for lifecycle changes and drops */}
      {pendingAction && (
        <div
          role="alertdialog"
          aria-label="Confirm offering or registration action"
          className="p-3.5 rounded-xl border border-amber-500/45 bg-amber-500/10 space-y-2.5"
        >
          <p className="text-xs font-bold">{pendingAction.label}</p>
          <p className="text-xs text-[var(--campus-muted)]">{pendingAction.detail}</p>
          {pendingAction.requiresReason && (
            <label className="block space-y-1 text-xs">
              <span className="font-semibold">Drop Reason (optional)</span>
              <input
                type="text"
                value={dropReasonInput}
                onChange={(e) => setDropReasonInput(e.target.value)}
                placeholder="Student schedule change / administrative drop"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const action = pendingAction;
                const reason = dropReasonInput;
                setPendingAction(null);
                setDropReasonInput("");
                await action.run(reason);
              }}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
            >
              Confirm Action
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setPendingAction(null);
                setDropReasonInput("");
              }}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Offerings Metrics Summary Strip */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Course Offerings
          </p>
          <p className="text-base font-bold">{summaryMetrics.total}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Open for Enrollment
          </p>
          <p className="text-base font-bold">{summaryMetrics.openCount}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Active Sections
          </p>
          <p className="text-base font-bold">{summaryMetrics.sectionCount}</p>
        </div>
        <div className="p-2.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
          <p className="text-[10px] font-semibold uppercase text-[var(--campus-muted)]">
            Seats Occupied
          </p>
          <p className="text-base font-bold">
            {summaryMetrics.totalEnrolled} / {summaryMetrics.totalCap}
          </p>
        </div>
      </div>

      {mode === "offerings" && (
        <div className="space-y-4">
          {/* Filters */}
          <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
            <div className="relative">
              <Search
                className="w-3.5 h-3.5 text-[var(--campus-muted)] absolute left-2.5 top-2.5"
                aria-hidden="true"
              />
              <input
                type="search"
                aria-label="Search course offerings"
                placeholder="Search course code or title..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full pl-8 pr-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              />
            </div>
            <select
              aria-label="Filter offerings by term"
              value={termFilterId}
              onChange={(e) => setTermFilterId(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All terms</option>
              {terms.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.code} · {t.name} ({t.status})
                </option>
              ))}
            </select>
            <select
              aria-label="Filter offerings by program"
              value={programFilterId}
              onChange={(e) => setProgramFilterId(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All programs</option>
              {programs.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.code} · {p.name}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter offerings by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All statuses</option>
              <option value="draft">Draft</option>
              <option value="open">Open</option>
              <option value="closed">Closed</option>
              <option value="archived">Archived</option>
            </select>
          </div>

          {/* Create Offering Form */}
          {canManageOfferings && (
            <form
              onSubmit={handleCreateOffering}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
            >
              <h3 className="text-xs font-bold flex items-center gap-1.5">
                <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                <span>Create Course Offering</span>
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-2">
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Course</span>
                  <select
                    aria-label="Offering Course"
                    value={createCourseId}
                    onChange={(e) => setCreateCourseId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select course...</option>
                    {courses
                      .filter((c) => c.status !== "archived")
                      .map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.code} · {c.title} ({c.credits} cr)
                        </option>
                      ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Academic Term</span>
                  <select
                    aria-label="Offering Academic Term"
                    value={createTermId}
                    onChange={(e) => setCreateTermId(e.target.value)}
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
                  <span className="font-semibold">Program Restriction (Optional)</span>
                  <select
                    aria-label="Offering Program Restriction"
                    value={createProgramId}
                    onChange={(e) => setCreateProgramId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">All eligible programs</option>
                    {programs
                      .filter((p) => p.status !== "archived")
                      .map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.code} · {p.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Notes (Optional)</span>
                  <input
                    type="text"
                    placeholder="Cohort or lab notes"
                    value={createNotes}
                    onChange={(e) => setCreateNotes(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                </label>
              </div>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
              >
                <Plus className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Create Offering</span>
              </button>
            </form>
          )}

          {/* Offerings List & Sections Two-Column Split */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
            {/* Offerings List */}
            <div className="lg:col-span-7 space-y-2">
              {offerings.length === 0 ? (
                <EmptyState
                  title="No course offerings found"
                  description="Create a course offering for a draft or active term to open sections for registration."
                />
              ) : (
                offerings.map((off) => {
                  const selected = off.id === selectedOfferingId;
                  const transitions: CourseOfferingStatus[] =
                    off.status === "draft"
                      ? ["open", "archived"]
                      : off.status === "open"
                        ? ["closed"]
                        : off.status === "closed"
                          ? ["open", "archived"]
                          : [];

                  return (
                    <div
                      key={off.id}
                      className={`p-3 rounded-xl border transition ${
                        selected
                          ? "border-[#2864E8] bg-[#2864E8]/5"
                          : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setSelectedOfferingId(off.id)}
                          className="text-left space-y-0.5 cursor-pointer flex-1 min-w-0"
                        >
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-xs font-bold">{off.course_code}</span>
                            <span className="text-xs font-semibold truncate">{off.course_title}</span>
                            <OfferingBadge status={off.status} />
                          </div>
                          <p className="text-[11px] text-[var(--campus-muted)]">
                            {off.academic_term_code} ({off.academic_term_name} ·{" "}
                            {off.academic_term_status}) · {off.course_credits} credits ·{" "}
                            {off.department_code}
                            {off.program_code ? ` · Program: ${off.program_code}` : " · Open to curriculum"}
                          </p>
                          <p className="text-[11px] text-[var(--campus-muted)]">
                            {off.section_count} section{off.section_count === 1 ? "" : "s"} ·{" "}
                            {off.total_enrolled} / {off.total_capacity} seats enrolled
                          </p>
                        </button>
                        <div className="flex flex-wrap gap-1.5">
                          <button
                            type="button"
                            onClick={() => setSelectedOfferingId(off.id)}
                            className="px-2 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                          >
                            Sections
                          </button>
                          {canManageOfferings &&
                            transitions.map((nextStatus) => (
                              <button
                                key={nextStatus}
                                type="button"
                                onClick={() =>
                                  setPendingAction({
                                    label: `${nextStatus.toUpperCase()} offering ${off.course_code} (${off.academic_term_code})?`,
                                    detail:
                                      nextStatus === "open"
                                        ? "Allows staff to register eligible students into open sections during an active term."
                                        : nextStatus === "closed"
                                          ? "Pauses new student registrations while retaining existing enrollments."
                                          : "Archives this offering permanently as read-only historical record.",
                                    run: async () =>
                                      runMutation(async () => {
                                        await transitionCourseOfferingStatus(off.id, nextStatus);
                                      }, `Course offering ${off.course_code} transitioned to ${nextStatus}.`),
                                  })
                                }
                                className="px-2 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[11px] font-semibold capitalize cursor-pointer hover:border-[#2864E8]"
                              >
                                {nextStatus === "open"
                                  ? "Open"
                                  : nextStatus === "closed"
                                    ? "Close"
                                    : "Archive"}
                              </button>
                            ))}
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {/* Selected Offering Sections Panel */}
            <div className="lg:col-span-5 space-y-3">
              <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Layers className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>
                      {selectedOffering
                        ? `Sections · ${selectedOffering.course_code} (${selectedOffering.academic_term_code})`
                        : "Course Sections"}
                    </span>
                  </h3>
                  {selectedOffering && canViewRegistrations && onNavigateToRegistrations && (
                    <button
                      type="button"
                      onClick={() => {
                        setRegOfferingId(selectedOffering.id);
                        setRegOfferingFilterId(selectedOffering.id);
                        setSelectedSectionId("");
                        setRegStudentFilterId("");
                        onNavigateToRegistrations();
                      }}
                      className="text-[11px] font-semibold text-[#1e4fc0] dark:text-[#7da6ff] hover:underline cursor-pointer"
                    >
                      View Enrollments
                    </button>
                  )}
                </div>

                {!selectedOffering ? (
                  <p className="text-xs text-[var(--campus-muted)]">
                    Select a course offering on the left to view or manage sections.
                  </p>
                ) : (
                  <>
                    {canManageSections && selectedOffering.status !== "archived" && (
                      <form
                        onSubmit={handleSaveSection}
                        className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-2"
                      >
                        <p className="text-[11px] font-bold">
                          {editingSectionId ? "Edit Section" : "Add Section"}
                        </p>
                        <div className="grid grid-cols-2 gap-2">
                          <label className="space-y-1 text-[11px]">
                            <span className="font-semibold">Section Code</span>
                            <input
                              type="text"
                              required
                              disabled={Boolean(editingSectionId)}
                              placeholder="SEC-A"
                              value={sectionCode}
                              onChange={(e) => setSectionCode(e.target.value)}
                              className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs uppercase disabled:opacity-60"
                            />
                          </label>
                          <label className="space-y-1 text-[11px]">
                            <span className="font-semibold">Max Capacity</span>
                            <input
                              type="number"
                              required
                              min={1}
                              max={2000}
                              value={sectionCapacity}
                              onChange={(e) => setSectionCapacity(e.target.value)}
                              className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                          </label>
                          <label className="space-y-1 text-[11px]">
                            <span className="font-semibold">Section Name</span>
                            <input
                              type="text"
                              required
                              placeholder="Lecture Section A"
                              value={sectionName}
                              onChange={(e) => setSectionName(e.target.value)}
                              className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                          </label>
                          <label className="space-y-1 text-[11px]">
                            <span className="font-semibold">Room (Optional)</span>
                            <input
                              type="text"
                              placeholder="AB-104"
                              value={sectionRoom}
                              onChange={(e) => setSectionRoom(e.target.value)}
                              className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            />
                          </label>
                        </div>
                        {editingSectionId && (
                          <label className="block space-y-1 text-[11px]">
                            <span className="font-semibold">Section Status</span>
                            <select
                              value={sectionStatus}
                              onChange={(e) =>
                                setSectionStatus(e.target.value as CourseSectionStatus)
                              }
                              className="w-full px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                            >
                              <option value="open">Open</option>
                              <option value="closed">Closed</option>
                              <option value="archived">Archived</option>
                            </select>
                          </label>
                        )}
                        <div className="flex gap-1.5">
                          <button
                            type="submit"
                            disabled={busy}
                            className="px-2.5 py-1 rounded bg-[#2864E8] text-white text-[11px] font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                          >
                            {editingSectionId ? "Save Section" : "Create Section"}
                          </button>
                          {editingSectionId && (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingSectionId(null);
                                setSectionCode("");
                                setSectionName("");
                                setSectionCapacity("40");
                                setSectionRoom("");
                                setSectionStatus("open");
                              }}
                              className="px-2.5 py-1 rounded border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
                            >
                              Cancel
                            </button>
                          )}
                        </div>
                      </form>
                    )}

                    {sections.length === 0 ? (
                      <p className="text-xs text-[var(--campus-muted)]">
                        No sections defined yet for this offering.
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {sections.map((sec) => (
                          <div
                            key={sec.id}
                            className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-1.5">
                                <span className="font-mono text-xs font-bold">
                                  {sec.section_code}
                                </span>
                                <span className="text-xs font-semibold">{sec.section_name}</span>
                                <OfferingBadge status={sec.status} />
                              </div>
                              {canManageSections && sec.status !== "archived" && (
                                <button
                                  type="button"
                                  aria-label={`Edit section ${sec.section_code}`}
                                  onClick={() => {
                                    setEditingSectionId(sec.id);
                                    setSectionCode(sec.section_code);
                                    setSectionName(sec.section_name);
                                    setSectionCapacity(String(sec.max_capacity));
                                    setSectionRoom(sec.room_reference ?? "");
                                    setSectionStatus(sec.status);
                                  }}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[var(--campus-border)] text-[10px] font-semibold cursor-pointer hover:border-[#2864E8]"
                                >
                                  <Edit3 className="w-3 h-3" aria-hidden="true" />
                                  <span>Edit</span>
                                </button>
                              )}
                            </div>
                            <p className="text-[11px] text-[var(--campus-muted)]">
                              Enrolled: <strong>{sec.current_enrollment}</strong> /{" "}
                              {sec.max_capacity} ({sec.remaining_seats} seats available)
                              {sec.room_reference ? ` · Room ${sec.room_reference}` : ""}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {mode === "registrations" && (
        <div className="space-y-4">
          {/* Register Eligible Student Form */}
          {canManageRegistrations && (
            <form
              onSubmit={handleRegisterStudent}
              className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-xs font-bold flex items-center gap-1.5">
                  <UserPlus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                  <span>Register Eligible Student into Course Section</span>
                </h3>
                <span className="text-[11px] text-[var(--campus-muted)]">
                  Requires active term, open offering &amp; section, enrolled student, and curriculum
                  compatibility
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Open Course Offering</span>
                  <select
                    aria-label="Registration Offering"
                    value={regOfferingId}
                    onChange={(e) => setRegOfferingId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select open offering...</option>
                    {openOfferings.map((o) => (
                      <option key={o.id} value={o.id}>
                        {o.course_code} · {o.course_title} ({o.academic_term_code})
                      </option>
                    ))}
                  </select>
                </label>
                <label className="space-y-1 text-xs">
                  <span className="font-semibold">Course Section</span>
                  <select
                    aria-label="Registration Section"
                    value={regSectionId}
                    onChange={(e) => setRegSectionId(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  >
                    <option value="">Select section...</option>
                    {regSectionOptions.map((sec) => (
                      <option key={sec.id} value={sec.id}>
                        {sec.section_code} · {sec.section_name} ({sec.current_enrollment}/
                        {sec.max_capacity} seats) [{sec.status}]
                      </option>
                    ))}
                  </select>
                </label>
                {canViewStudents && students.length > 0 ? (
                  <label className="space-y-1 text-xs">
                    <span className="font-semibold">Student Record</span>
                    <select
                      aria-label="Registration Student"
                      value={regStudentId}
                      onChange={(e) => setRegStudentId(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select student...</option>
                      {students.map((st) => (
                        <option key={st.id} value={st.id}>
                          {st.student_number} · {st.full_name}
                          {st.program_code ? ` · ${st.program_code}` : ""} ({st.status})
                        </option>
                      ))}
                    </select>
                  </label>
                ) : (
                  <label className="space-y-1 text-xs">
                    <span className="font-semibold">Student UUID</span>
                    <input
                      type="text"
                      placeholder="Student record UUID"
                      value={manualStudentId}
                      onChange={(e) => setManualStudentId(e.target.value)}
                      className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </label>
                )}
              </div>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
              >
                <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Register Student</span>
              </button>
            </form>
          )}

          {/* Enrollment Roster Filters */}
          <div className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-bold flex items-center gap-1.5">
                <ClipboardList className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                <span>Section Enrollment Roster &amp; Student Registrations</span>
              </h3>
              <span className="text-[11px] text-[var(--campus-muted)] flex items-center gap-1">
                <Users className="w-3.5 h-3.5" aria-hidden="true" />
                <span>{registrations.length} registration record(s)</span>
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              <select
                aria-label="Filter registrations by offering"
                value={regOfferingFilterId}
                onChange={(e) => {
                  setRegOfferingFilterId(e.target.value);
                  setSelectedSectionId("");
                }}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All offerings</option>
                {offerings.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.course_code} · {o.academic_term_code}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter registrations by student"
                value={regStudentFilterId}
                onChange={(e) => setRegStudentFilterId(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All students</option>
                {students.map((st) => (
                  <option key={st.id} value={st.id}>
                    {st.student_number} · {st.full_name}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter registrations by status"
                value={regStatusFilter}
                onChange={(e) => setRegStatusFilter(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">All statuses</option>
                <option value="registered">Registered</option>
                <option value="dropped">Dropped</option>
              </select>
            </div>

            {registrations.length === 0 ? (
              <EmptyState
                title="No course registrations found"
                description="Register an eligible student into an open course section or broaden your filters."
              />
            ) : (
              <div className="space-y-2">
                {registrations.map((reg) => (
                  <div
                    key={reg.id}
                    className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
                  >
                    <div className="space-y-0.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold">{reg.student_number}</span>
                        <span className="text-xs font-semibold">{reg.student_name}</span>
                        <OfferingBadge status={reg.status} />
                      </div>
                      <p className="text-[11px] text-[var(--campus-muted)]">
                        {reg.course_code} ({reg.course_title} · {reg.course_credits} cr) · Section{" "}
                        <strong>{reg.section_code}</strong> · {reg.academic_term_code}
                        {reg.program_code ? ` · ${reg.program_code}` : ""}
                        {reg.cohort_label ? ` (${reg.cohort_label})` : ""}
                      </p>
                      {reg.drop_reason && (
                        <p className="text-[11px] text-[var(--campus-muted)]">
                          Drop reason: {reg.drop_reason}
                        </p>
                      )}
                    </div>
                    {canDropRegistrations && reg.status === "registered" && (
                      <button
                        type="button"
                        onClick={() =>
                          setPendingAction({
                            label: `Drop registration for ${reg.student_number} (${reg.course_code} · ${reg.section_code})?`,
                            detail:
                              "Transitions the registration to dropped and restores 1 available seat in the section.",
                            requiresReason: true,
                            run: async (reason) =>
                              runMutation(async () => {
                                await dropCourseRegistration(reg.id, {
                                  reason: reason?.trim() || null,
                                });
                              }, `Dropped registration for ${reg.student_number} and restored section seat.`),
                          })
                        }
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-rose-500/40 text-rose-800 dark:text-rose-300 text-[11px] font-semibold cursor-pointer hover:bg-rose-500/10"
                      >
                        <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                        <span>Drop Registration</span>
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
