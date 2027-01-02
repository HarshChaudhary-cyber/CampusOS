"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  BookOpen,
  CalendarClock,
  CalendarDays,
  CheckCircle2,
  ClipboardList,
  Edit3,
  GraduationCap,
  Layers,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  UserPlus,
} from "lucide-react";
import { OfferingsRegistrationTab } from "@/apps/academics/OfferingsRegistrationTab";
import { TimetableWorkspaceTab } from "@/apps/academics/TimetableWorkspaceTab";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import { fetchDepartments } from "@/lib/access-client";
import { AuthApiError } from "@/lib/auth-client";
import {
  archiveCourse,
  archiveProgram,
  createAcademicTerm,
  createAcademicYear,
  createCourse,
  createCurriculumEntry,
  createProgram,
  deleteCurriculumEntry,
  fetchAcademicTerms,
  fetchAcademicYears,
  fetchCourses,
  fetchCurricula,
  fetchPrograms,
  transitionAcademicTermStatus,
  transitionAcademicYearStatus,
  updateAcademicTerm,
  updateAcademicYear,
  updateCourse,
  updateCurriculumEntry,
  updateProgram,
} from "@/lib/academics-client";
import {
  AcademicLifecycleStatus,
  AcademicTermItem,
  AcademicYearItem,
  CatalogEntityStatus,
  CourseItem,
  CourseType,
  CurriculumCategory,
  CurriculumEntryItem,
  DegreeType,
  DepartmentItem,
  ProgramItem,
} from "@/types/api";
import { AccessDeniedState, EmptyState, ErrorState, LoadingState } from "@/components/ui/StatusStates";

type AcademicTabId =
  | "years"
  | "terms"
  | "programs"
  | "courses"
  | "curricula"
  | "offerings"
  | "registrations"
  | "timetables";

interface PendingConfirmation {
  label: string;
  detail: string;
  run: () => Promise<void>;
}

const STATUS_BADGE_CLASSES: Record<string, string> = {
  active: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/30",
  draft: "bg-amber-500/15 text-amber-700 dark:text-amber-300 border-amber-500/30",
  completed: "bg-[#2864E8]/15 text-[#2864E8] border-[#2864E8]/30",
  archived: "bg-slate-500/15 text-[var(--campus-muted)] border-slate-500/30",
};

const ALLOWED_LIFECYCLE_TRANSITIONS: Record<
  AcademicLifecycleStatus,
  readonly AcademicLifecycleStatus[]
> = {
  draft: ["active", "archived"],
  active: ["completed"],
  completed: ["archived"],
  archived: [],
};

function StatusBadge({ status }: { status: string }) {
  const cls = STATUS_BADGE_CLASSES[status] ?? STATUS_BADGE_CLASSES.draft;
  return (
    <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase border ${cls}`}>
      {status}
    </span>
  );
}

export function AcademicsApp() {
  const { user, hasPermission } = useAuth();

  const canViewStructure = hasPermission("academic.structure.view");
  const canManageYears = hasPermission("academic.year.manage");
  const canManageTerms = hasPermission("academic.term.manage");
  const canViewPrograms = hasPermission("academic.program.view");
  const canManagePrograms = hasPermission("academic.program.manage");
  const canViewCourses = hasPermission("academic.course.view");
  const canManageCourses = hasPermission("academic.course.manage");
  const canViewCurricula = hasPermission("academic.curriculum.view");
  const canManageCurricula = hasPermission("academic.curriculum.manage");
  const canViewOfferings = hasPermission("academic.offering.view");
  const canManageOfferings = hasPermission("academic.offering.manage");
  const canViewSections = hasPermission("academic.section.view");
  const canManageSections = hasPermission("academic.section.manage");
  const canViewRegistrations = hasPermission("academic.registration.view");
  const canManageRegistrations = hasPermission("academic.registration.manage");
  const canDropRegistrations = hasPermission("academic.registration.drop");
  const canViewRooms = hasPermission("academic.room.view");
  const canManageRooms = hasPermission("academic.room.manage");
  const canViewTimetables = hasPermission("academic.timetable.view");
  const canManageTimetables = hasPermission("academic.timetable.manage");
  const canReviewTimetables = hasPermission("academic.timetable.review");
  const canApproveTimetables = hasPermission("academic.timetable.approve");
  const canPublishTimetables = hasPermission("academic.timetable.publish");
  const canViewConflicts = hasPermission("academic.timetable.conflict.view");
  const canViewStudents = hasPermission("sis.student.view");
  const canViewDepartments = hasPermission("department.view");

  const availableTabs = useMemo(
    () =>
      [
        { id: "years" as const, label: "Academic Years", icon: CalendarDays, allowed: canViewStructure },
        { id: "terms" as const, label: "Terms", icon: CalendarDays, allowed: canViewStructure },
        { id: "programs" as const, label: "Programs", icon: GraduationCap, allowed: canViewPrograms },
        { id: "courses" as const, label: "Course Catalog", icon: BookOpen, allowed: canViewCourses },
        { id: "curricula" as const, label: "Curriculum", icon: Layers, allowed: canViewCurricula },
        {
          id: "offerings" as const,
          label: "Offerings & Sections",
          icon: ClipboardList,
          allowed: canViewOfferings || canViewSections,
        },
        {
          id: "registrations" as const,
          label: "Student Registration",
          icon: UserPlus,
          allowed: canViewRegistrations,
        },
        {
          id: "timetables" as const,
          label: "Timetables & Rooms",
          icon: CalendarClock,
          allowed: canViewTimetables || canViewRooms,
        },
      ].filter((t) => t.allowed),
    [
      canViewStructure,
      canViewPrograms,
      canViewCourses,
      canViewCurricula,
      canViewOfferings,
      canViewSections,
      canViewRegistrations,
      canViewTimetables,
      canViewRooms,
    ]
  );

  const [activeTab, setActiveTab] = useState<AcademicTabId>("years");
  const resolvedTab: AcademicTabId = useMemo(() => {
    if (availableTabs.some((t) => t.id === activeTab)) {
      return activeTab;
    }
    return availableTabs[0]?.id ?? "years";
  }, [activeTab, availableTabs]);

  // Shared UI feedback state
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmation | null>(null);

  // Loaded domain collections
  const [years, setYears] = useState<AcademicYearItem[]>([]);
  const [terms, setTerms] = useState<AcademicTermItem[]>([]);
  const [programs, setPrograms] = useState<ProgramItem[]>([]);
  const [courses, setCourses] = useState<CourseItem[]>([]);
  const [curricula, setCurricula] = useState<CurriculumEntryItem[]>([]);
  const [departments, setDepartments] = useState<DepartmentItem[]>([]);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [yearFilterId, setYearFilterId] = useState("");
  const [departmentFilterId, setDepartmentFilterId] = useState("");
  const [degreeFilter, setDegreeFilter] = useState("");
  const [courseTypeFilter, setCourseTypeFilter] = useState("");
  const [selectedProgramId, setSelectedProgramId] = useState("");
  const [curriculumVersionFilter, setCurriculumVersionFilter] = useState("1");
  const [curriculumSemesterFilter, setCurriculumSemesterFilter] = useState("");

  // Academic Year form state
  const [editingYearId, setEditingYearId] = useState<string | null>(null);
  const [yearName, setYearName] = useState("");
  const [yearCode, setYearCode] = useState("");
  const [yearStart, setYearStart] = useState("");
  const [yearEnd, setYearEnd] = useState("");

  // Academic Term form state
  const [editingTermId, setEditingTermId] = useState<string | null>(null);
  const [termYearId, setTermYearId] = useState("");
  const [termName, setTermName] = useState("");
  const [termCode, setTermCode] = useState("");
  const [termStart, setTermStart] = useState("");
  const [termEnd, setTermEnd] = useState("");

  // Program form state
  const [editingProgramId, setEditingProgramId] = useState<string | null>(null);
  const [progDeptId, setProgDeptId] = useState("");
  const [progCode, setProgCode] = useState("");
  const [progName, setProgName] = useState("");
  const [progDesc, setProgDesc] = useState("");
  const [progDegree, setProgDegree] = useState<DegreeType>("undergraduate");
  const [progSemesters, setProgSemesters] = useState("8");
  const [progStatus, setProgStatus] = useState<CatalogEntityStatus>("active");

  // Course form state
  const [editingCourseId, setEditingCourseId] = useState<string | null>(null);
  const [courseDeptId, setCourseDeptId] = useState("");
  const [courseCode, setCourseCode] = useState("");
  const [courseTitle, setCourseTitle] = useState("");
  const [courseDesc, setCourseDesc] = useState("");
  const [courseCredits, setCourseCredits] = useState("4");
  const [courseType, setCourseType] = useState<CourseType>("core");
  const [courseStatus, setCourseStatus] = useState<CatalogEntityStatus>("active");

  // Curriculum form state
  const [currCourseId, setCurrCourseId] = useState("");
  const [currYearId, setCurrYearId] = useState("");
  const [currVersion, setCurrVersion] = useState("1");
  const [currSemester, setCurrSemester] = useState("1");
  const [currCategory, setCurrCategory] = useState<CurriculumCategory>("core");
  const [currMandatory, setCurrMandatory] = useState(true);

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const dataSeqRef = useRef(0);
  const curriculaSeqRef = useRef(0);

  const scopedDepartmentIds = useMemo(() => {
    if (!user) return null;
    const hasInstitutionGrant = user.active_roles.some(
      (r) =>
        r.scope_type === "INSTITUTION" &&
        (r.role_key === "university_admin" || r.role_key === "registrar")
    );
    if (hasInstitutionGrant) return null;
    const deptIds = user.active_roles
      .filter((r) => r.scope_type === "DEPARTMENT" && r.scope_id)
      .map((r) => r.scope_id as string);
    return deptIds.length > 0 ? new Set(deptIds) : null;
  }, [user]);

  const manageableDepartments = useMemo(() => {
    if (!scopedDepartmentIds) return departments;
    return departments.filter((d) => scopedDepartmentIds.has(d.id));
  }, [departments, scopedDepartmentIds]);

  const loadAcademicData = useCallback(async () => {
    const seq = ++dataSeqRef.current;
    const expectedScope = contextKey;
    if (!user?.tenant_id || availableTabs.length === 0) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setLoadError(null);
    try {
      const [yearsRes, termsRes, progsRes, coursesRes, deptsRes] = await Promise.all([
        canViewStructure
          ? fetchAcademicYears({ status: statusFilter || undefined, q: searchQuery || undefined, limit: 100 })
          : Promise.resolve(null),
        canViewStructure
          ? fetchAcademicTerms({
              academic_year_id: yearFilterId || undefined,
              status: statusFilter || undefined,
              q: searchQuery || undefined,
              limit: 100,
            })
          : Promise.resolve(null),
        canViewPrograms
          ? fetchPrograms({
              department_id: departmentFilterId || undefined,
              degree_type: degreeFilter || undefined,
              status: statusFilter || undefined,
              q: searchQuery || undefined,
              limit: 100,
            })
          : Promise.resolve(null),
        canViewCourses
          ? fetchCourses({
              department_id: departmentFilterId || undefined,
              course_type: courseTypeFilter || undefined,
              status: statusFilter || undefined,
              q: searchQuery || undefined,
              limit: 100,
            })
          : Promise.resolve(null),
        canViewDepartments
          ? fetchDepartments().catch(() => [] as DepartmentItem[])
          : Promise.resolve([] as DepartmentItem[]),
      ]);

      if (seq !== dataSeqRef.current || scopeKeyRef.current !== expectedScope) return;

      if (yearsRes) {
        setYears(yearsRes.items);
        const firstYear = yearsRes.items[0];
        if (!termYearId && firstYear) {
          setTermYearId(firstYear.id);
        }
      }
      if (termsRes) setTerms(termsRes.items);
      if (progsRes) {
        setPrograms(progsRes.items);
        const nextProgId = selectedProgramId || progsRes.items[0]?.id || "";
        if (nextProgId && nextProgId !== selectedProgramId) {
          setSelectedProgramId(nextProgId);
        }
      }
      if (coursesRes) {
        setCourses(coursesRes.items);
        const firstCourse = coursesRes.items[0];
        if (!currCourseId && firstCourse) {
          setCurrCourseId(firstCourse.id);
        }
      }
      setDepartments(deptsRes);
    } catch (err) {
      if (seq === dataSeqRef.current) {
        setLoadError(
          err instanceof AuthApiError
            ? err.message
            : "Failed to load institutional academic structure."
        );
      }
    } finally {
      if (seq === dataSeqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    user?.tenant_id,
    availableTabs.length,
    canViewStructure,
    canViewPrograms,
    canViewCourses,
    canViewDepartments,
    statusFilter,
    searchQuery,
    yearFilterId,
    departmentFilterId,
    degreeFilter,
    courseTypeFilter,
    termYearId,
    selectedProgramId,
    currCourseId,
  ]);

  const loadCurriculaList = useCallback(async () => {
    const seq = ++curriculaSeqRef.current;
    const expectedScope = contextKey;
    if (!user?.tenant_id || !canViewCurricula) return;
    try {
      const parsedVersion = Number(curriculumVersionFilter);
      const parsedSemester = Number(curriculumSemesterFilter);
      const res = await fetchCurricula({
        program_id: selectedProgramId || undefined,
        curriculum_version:
          Number.isFinite(parsedVersion) && parsedVersion >= 1 ? parsedVersion : undefined,
        semester_number:
          Number.isFinite(parsedSemester) && parsedSemester >= 1 ? parsedSemester : undefined,
        limit: 100,
      });
      if (seq === curriculaSeqRef.current && scopeKeyRef.current === expectedScope) {
        setCurricula(res.items);
      }
    } catch (err) {
      if (seq === curriculaSeqRef.current) {
        setErrorMsg(
          err instanceof AuthApiError ? err.message : "Failed to load program curriculum."
        );
      }
    }
  }, [
    contextKey,
    user?.tenant_id,
    canViewCurricula,
    selectedProgramId,
    curriculumVersionFilter,
    curriculumSemesterFilter,
  ]);

  useEffect(() => {
    dataSeqRef.current += 1;
    curriculaSeqRef.current += 1;
    setBusy(false);
    setLoadError(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setPendingConfirm(null);
    setYears([]);
    setTerms([]);
    setPrograms([]);
    setCourses([]);
    setCurricula([]);
    setDepartments([]);
    setSearchQuery("");
    setStatusFilter("");
    setYearFilterId("");
    setDepartmentFilterId("");
    setDegreeFilter("");
    setCourseTypeFilter("");
    setSelectedProgramId("");
    setCurriculumVersionFilter("1");
    setCurriculumSemesterFilter("");
    setEditingYearId(null);
    setYearName("");
    setYearCode("");
    setYearStart("");
    setYearEnd("");
    setEditingTermId(null);
    setTermYearId("");
    setTermName("");
    setTermCode("");
    setTermStart("");
    setTermEnd("");
    setEditingProgramId(null);
    setProgDeptId("");
    setProgCode("");
    setProgName("");
    setProgDesc("");
    setEditingCourseId(null);
    setCourseDeptId("");
    setCourseCode("");
    setCourseTitle("");
    setCourseDesc("");
    setCurrCourseId("");
    setCurrYearId("");
  }, [contextKey]);

  useEffect(() => {
    void loadAcademicData();
  }, [loadAcademicData]);

  useEffect(() => {
    if (resolvedTab === "curricula") {
      void loadCurriculaList();
    }
  }, [resolvedTab, loadCurriculaList]);

  useEffect(() => {
    const firstDept = manageableDepartments[0];
    if (firstDept) {
      if (!progDeptId) setProgDeptId(firstDept.id);
      if (!courseDeptId) setCourseDeptId(firstDept.id);
    }
  }, [manageableDepartments, progDeptId, courseDeptId]);

  if (!user) {
    return null;
  }

  if (!user.tenant_id) {
    return (
      <EmptyState
        title="No Active University Context"
        description="Select an active university membership in Institutions & Access before viewing or managing academic calendars, programs, courses, or curricula."
      />
    );
  }

  if (availableTabs.length === 0) {
    return (
      <AccessDeniedState
        title="Academic Catalog Access Denied"
        detail="Your active institutional role does not grant academic structure, program, course, or curriculum permissions. Backend endpoints enforce this fail-closed boundary."
        requiredPermission="academic.structure.view"
      />
    );
  }

  const runMutation = async (fn: () => Promise<void>, successMessage: string) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await fn();
      setStatusMsg(successMessage);
      await loadAcademicData();
      if (resolvedTab === "curricula") {
        await loadCurriculaList();
      }
    } catch (err) {
      setErrorMsg(err instanceof AuthApiError ? err.message : "Academic operation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveYear = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!yearStart || !yearEnd || yearStart >= yearEnd) {
      setErrorMsg("Academic year start date must be strictly before end date.");
      return;
    }
    if (editingYearId) {
      await runMutation(async () => {
        await updateAcademicYear(editingYearId, {
          name: yearName,
          start_date: yearStart,
          end_date: yearEnd,
        });
        setEditingYearId(null);
        setYearName("");
        setYearCode("");
        setYearStart("");
        setYearEnd("");
      }, "Academic year updated.");
    } else {
      await runMutation(async () => {
        await createAcademicYear({
          name: yearName,
          code: yearCode,
          start_date: yearStart,
          end_date: yearEnd,
        });
        setYearName("");
        setYearCode("");
        setYearStart("");
        setYearEnd("");
      }, "Academic year created in draft status.");
    }
  };

  const handleSaveTerm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!termStart || !termEnd || termStart >= termEnd) {
      setErrorMsg("Academic term start date must be strictly before end date.");
      return;
    }
    if (editingTermId) {
      await runMutation(async () => {
        await updateAcademicTerm(editingTermId, {
          name: termName,
          start_date: termStart,
          end_date: termEnd,
        });
        setEditingTermId(null);
        setTermName("");
        setTermCode("");
        setTermStart("");
        setTermEnd("");
      }, "Academic term updated.");
    } else {
      if (!termYearId) {
        setErrorMsg("Select a parent academic year first.");
        return;
      }
      await runMutation(async () => {
        await createAcademicTerm({
          academic_year_id: termYearId,
          name: termName,
          code: termCode,
          start_date: termStart,
          end_date: termEnd,
        });
        setTermName("");
        setTermCode("");
        setTermStart("");
        setTermEnd("");
      }, "Academic term created in draft status.");
    }
  };

  const handleSaveProgram = async (e: React.FormEvent) => {
    e.preventDefault();
    const semCount = Number(progSemesters);
    if (!Number.isInteger(semCount) || semCount < 1 || semCount > 16) {
      setErrorMsg("Duration must be an integer between 1 and 16 semesters.");
      return;
    }
    if (editingProgramId) {
      await runMutation(async () => {
        await updateProgram(editingProgramId, {
          name: progName,
          description: progDesc.trim() || null,
          degree_type: progDegree,
          duration_semesters: semCount,
          status: progStatus,
        });
        setEditingProgramId(null);
        setProgCode("");
        setProgName("");
        setProgDesc("");
      }, "Academic program updated.");
    } else {
      if (!progDeptId) {
        setErrorMsg("Select a department before creating a program.");
        return;
      }
      await runMutation(async () => {
        await createProgram({
          department_id: progDeptId,
          name: progName,
          code: progCode,
          description: progDesc.trim() || null,
          degree_type: progDegree,
          duration_semesters: semCount,
          status: progStatus,
        });
        setProgCode("");
        setProgName("");
        setProgDesc("");
      }, "Academic program created.");
    }
  };

  const handleSaveCourse = async (e: React.FormEvent) => {
    e.preventDefault();
    const parsedCredits = Number(courseCredits);
    if (!Number.isFinite(parsedCredits) || parsedCredits <= 0 || parsedCredits > 40) {
      setErrorMsg("Course credits must be greater than 0 and at most 40.");
      return;
    }
    if (editingCourseId) {
      await runMutation(async () => {
        await updateCourse(editingCourseId, {
          title: courseTitle,
          description: courseDesc.trim() || null,
          credits: parsedCredits,
          course_type: courseType,
          status: courseStatus,
        });
        setEditingCourseId(null);
        setCourseCode("");
        setCourseTitle("");
        setCourseDesc("");
      }, "Course catalog entry updated.");
    } else {
      if (!courseDeptId) {
        setErrorMsg("Select a department before creating a course.");
        return;
      }
      await runMutation(async () => {
        await createCourse({
          department_id: courseDeptId,
          code: courseCode,
          title: courseTitle,
          description: courseDesc.trim() || null,
          credits: parsedCredits,
          course_type: courseType,
          status: courseStatus,
        });
        setCourseCode("");
        setCourseTitle("");
        setCourseDesc("");
      }, "Course added to institutional catalog.");
    }
  };

  const handleAddCurriculumEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProgramId || !currCourseId) {
      setErrorMsg("Select both a program and a course.");
      return;
    }
    const semNum = Number(currSemester);
    const verNum = Number(currVersion);
    const activeProg = programs.find((p) => p.id === selectedProgramId);
    if (activeProg && semNum > activeProg.duration_semesters) {
      setErrorMsg(
        `Semester ${semNum} exceeds ${activeProg.code} duration (${activeProg.duration_semesters} semesters).`
      );
      return;
    }
    await runMutation(async () => {
      await createCurriculumEntry({
        program_id: selectedProgramId,
        course_id: currCourseId,
        curriculum_version: Number.isFinite(verNum) && verNum >= 1 ? verNum : 1,
        academic_year_id: currYearId || null,
        semester_number: semNum,
        course_category: currCategory,
        is_mandatory: currMandatory,
      });
    }, "Course linked to program curriculum.");
  };

  const totalCurriculumCredits = curricula.reduce((acc, item) => acc + item.course_credits, 0);

  return (
    <div className="space-y-4">
      {/* Header banner with active institution */}
      <div className="flex flex-wrap items-center justify-between gap-2 p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wider text-[#2864E8]">
            Institutional Academic Foundation
          </p>
          <h2 className="text-sm font-bold">
            {user.tenant_name} ({user.tenant_slug})
          </h2>
          <p className="text-[11px] text-[var(--campus-muted)]">
            Tenant-isolated via PostgreSQL RLS · Scoped to{" "}
            {user.active_roles.map((r) => `${r.role_key} (${r.scope_type})`).join(", ")}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAcademicData()}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {/* Navigation Tabs */}
      <div
        role="tablist"
        aria-label="Academic Management Sections"
        className="flex flex-wrap gap-1.5 border-b border-[var(--campus-border)] pb-2"
      >
        {availableTabs.map((item) => {
          const Icon = item.icon;
          const active = resolvedTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                setActiveTab(item.id);
                setErrorMsg(null);
                setStatusMsg(null);
                setPendingConfirm(null);
              }}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition ${
                active
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" aria-hidden="true" />
              <span>{item.label}</span>
            </button>
          );
        })}
      </div>

      {/* Feedback alerts & inline lifecycle confirmation */}
      {errorMsg && (
        <div
          role="alert"
          className="p-3 rounded-xl border border-rose-500/40 bg-rose-500/10 text-xs text-rose-700 dark:text-rose-300"
        >
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 text-xs text-emerald-700 dark:text-emerald-300 flex items-center gap-2"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{statusMsg}</span>
        </div>
      )}
      {pendingConfirm && (
        <div
          role="alertdialog"
          aria-label="Confirm academic lifecycle action"
          className="p-3.5 rounded-xl border border-amber-500/45 bg-amber-500/10 space-y-2"
        >
          <p className="text-xs font-bold">{pendingConfirm.label}</p>
          <p className="text-xs text-[var(--campus-muted)]">{pendingConfirm.detail}</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                const action = pendingConfirm;
                setPendingConfirm(null);
                await action.run();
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

      {/* Search & Filter toolbar for catalog/calendar tabs */}
      {resolvedTab !== "curricula" &&
        resolvedTab !== "offerings" &&
        resolvedTab !== "registrations" &&
        resolvedTab !== "timetables" && (
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
          <div className="relative">
            <Search
              className="w-3.5 h-3.5 text-[var(--campus-muted)] absolute left-2.5 top-2.5"
              aria-hidden="true"
            />
            <input
              type="search"
              aria-label="Search academic records"
              placeholder="Search code or name..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-8 pr-3 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            />
          </div>
          <select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All statuses</option>
            <option value="draft">Draft</option>
            <option value="active">Active</option>
            {(resolvedTab === "years" || resolvedTab === "terms") && (
              <option value="completed">Completed</option>
            )}
            <option value="archived">Archived</option>
          </select>

          {resolvedTab === "terms" ? (
            <select
              aria-label="Filter terms by academic year"
              value={yearFilterId}
              onChange={(e) => setYearFilterId(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All academic years</option>
              {years.map((y) => (
                <option key={y.id} value={y.id}>
                  {y.code} — {y.name}
                </option>
              ))}
            </select>
          ) : resolvedTab === "programs" ? (
            <select
              aria-label="Filter programs by degree type"
              value={degreeFilter}
              onChange={(e) => setDegreeFilter(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All degree types</option>
              <option value="undergraduate">Undergraduate</option>
              <option value="postgraduate">Postgraduate</option>
              <option value="diploma">Diploma</option>
              <option value="doctoral">Doctoral</option>
              <option value="certificate">Certificate</option>
            </select>
          ) : resolvedTab === "courses" ? (
            <select
              aria-label="Filter courses by type"
              value={courseTypeFilter}
              onChange={(e) => setCourseTypeFilter(e.target.value)}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All course types</option>
              <option value="core">Core</option>
              <option value="elective">Elective</option>
              <option value="practical">Practical</option>
              <option value="project">Project</option>
              <option value="seminar">Seminar</option>
            </select>
          ) : (
            <div />
          )}
        </div>
      )}

      {(resolvedTab === "programs" || resolvedTab === "courses") && departments.length > 0 && (
        <div className="flex items-center gap-2">
          <label htmlFor="acad-dept-filter" className="text-[11px] font-semibold text-[var(--campus-muted)]">
            Department filter:
          </label>
          <select
            id="acad-dept-filter"
            value={departmentFilterId}
            onChange={(e) => setDepartmentFilterId(e.target.value)}
            className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
          >
            <option value="">All authorized departments</option>
            {departments.map((d) => (
              <option key={d.id} value={d.id}>
                {d.code} — {d.name}
              </option>
            ))}
          </select>
        </div>
      )}

      {loadError ? (
        <ErrorState detail={loadError} onRetry={() => void loadAcademicData()} />
      ) : loading ? (
        <LoadingState label="Loading institutional academic records..." />
      ) : (
        <>
          {/* TAB 1: ACADEMIC YEARS */}
          {resolvedTab === "years" && (
            <div className="space-y-4">
              {canManageYears && (
                <form
                  onSubmit={handleSaveYear}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>{editingYearId ? "Update Academic Year" : "Create Academic Year"}</span>
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                    <input
                      type="text"
                      required
                      aria-label="Academic year code"
                      placeholder="Code (e.g. AY-2027-28)"
                      disabled={Boolean(editingYearId)}
                      value={yearCode}
                      onChange={(e) => setYearCode(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    />
                    <input
                      type="text"
                      required
                      aria-label="Academic year name"
                      placeholder="Name (e.g. 2027-2028)"
                      value={yearName}
                      onChange={(e) => setYearName(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="date"
                      required
                      aria-label="Academic year start date"
                      value={yearStart}
                      onChange={(e) => setYearStart(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="date"
                      required
                      aria-label="Academic year end date"
                      value={yearEnd}
                      onChange={(e) => setYearEnd(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      {editingYearId ? "Save Changes" : "Create Year"}
                    </button>
                    {editingYearId && (
                      <button
                        type="button"
                        onClick={() => {
                          setEditingYearId(null);
                          setYearCode("");
                          setYearName("");
                          setYearStart("");
                          setYearEnd("");
                        }}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                      >
                        Cancel Edit
                      </button>
                    )}
                  </div>
                </form>
              )}

              {years.length === 0 ? (
                <EmptyState
                  title="No Academic Years Found"
                  description="Create an academic year (for example, AY-2027-28) to establish institutional terms and curriculum planning."
                />
              ) : (
                <div className="space-y-2">
                  {years.map((year) => (
                    <div
                      key={year.id}
                      className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold">{year.code}</span>
                          <span className="text-xs">{year.name}</span>
                          <StatusBadge status={year.status} />
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                          {year.start_date} to {year.end_date}
                        </p>
                      </div>
                      {canManageYears && (
                        <div className="flex flex-wrap gap-1.5">
                          {year.status !== "archived" && (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingYearId(year.id);
                                setYearCode(year.code);
                                setYearName(year.name);
                                setYearStart(year.start_date);
                                setYearEnd(year.end_date);
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                            >
                              <Edit3 className="w-3 h-3" aria-hidden="true" />
                              <span>Edit</span>
                            </button>
                          )}
                          {(ALLOWED_LIFECYCLE_TRANSITIONS[year.status] ?? []).map((target) => (
                            <button
                              key={target}
                              type="button"
                              onClick={() =>
                                setPendingConfirm({
                                  label: `Transition ${year.code} to ${target}?`,
                                  detail:
                                    target === "archived"
                                      ? "Archiving freezes further edits and requires all child terms to be completed or archived."
                                      : `Sets academic year ${year.code} status to ${target}.`,
                                  run: async () =>
                                    runMutation(async () => {
                                      await transitionAcademicYearStatus(year.id, target);
                                    }, `Academic year ${year.code} transitioned to ${target}.`),
                                })
                              }
                              className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold capitalize cursor-pointer hover:border-[#2864E8]"
                            >
                              {target === "active"
                                ? "Activate"
                                : target === "completed"
                                  ? "Complete"
                                  : "Archive"}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 2: ACADEMIC TERMS */}
          {resolvedTab === "terms" && (
            <div className="space-y-4">
              {canManageTerms && (
                <form
                  onSubmit={handleSaveTerm}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>{editingTermId ? "Update Academic Term" : "Create Academic Term"}</span>
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
                    <select
                      aria-label="Term parent academic year"
                      disabled={Boolean(editingTermId)}
                      value={termYearId}
                      onChange={(e) => setTermYearId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    >
                      <option value="">Select Academic Year...</option>
                      {years
                        .filter((y) => y.status !== "archived")
                        .map((y) => (
                          <option key={y.id} value={y.id}>
                            {y.code}
                          </option>
                        ))}
                    </select>
                    <input
                      type="text"
                      required
                      aria-label="Academic term code"
                      placeholder="Code (e.g. SEM-1)"
                      disabled={Boolean(editingTermId)}
                      value={termCode}
                      onChange={(e) => setTermCode(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    />
                    <input
                      type="text"
                      required
                      aria-label="Academic term name"
                      placeholder="Name (e.g. Semester 1)"
                      value={termName}
                      onChange={(e) => setTermName(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="date"
                      required
                      aria-label="Academic term start date"
                      value={termStart}
                      onChange={(e) => setTermStart(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="date"
                      required
                      aria-label="Academic term end date"
                      value={termEnd}
                      onChange={(e) => setTermEnd(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      {editingTermId ? "Save Changes" : "Create Term"}
                    </button>
                    {editingTermId && (
                      <button
                        type="button"
                        onClick={() => {
                          setEditingTermId(null);
                          setTermCode("");
                          setTermName("");
                          setTermStart("");
                          setTermEnd("");
                        }}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                      >
                        Cancel Edit
                      </button>
                    )}
                  </div>
                </form>
              )}

              {terms.length === 0 ? (
                <EmptyState
                  title="No Academic Terms Found"
                  description="Add semesters or terms bounded inside an academic year to define teaching periods."
                />
              ) : (
                <div className="space-y-2">
                  {terms.map((term) => (
                    <div
                      key={term.id}
                      className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold">{term.code}</span>
                          <span className="text-xs">{term.name}</span>
                          <StatusBadge status={term.status} />
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                          {term.academic_year_code} · {term.start_date} to {term.end_date}
                        </p>
                      </div>
                      {canManageTerms && (
                        <div className="flex flex-wrap gap-1.5">
                          {term.status !== "archived" && (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingTermId(term.id);
                                setTermYearId(term.academic_year_id);
                                setTermCode(term.code);
                                setTermName(term.name);
                                setTermStart(term.start_date);
                                setTermEnd(term.end_date);
                              }}
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                            >
                              <Edit3 className="w-3 h-3" aria-hidden="true" />
                              <span>Edit</span>
                            </button>
                          )}
                          {(ALLOWED_LIFECYCLE_TRANSITIONS[term.status] ?? []).map((target) => (
                            <button
                              key={target}
                              type="button"
                              onClick={() =>
                                setPendingConfirm({
                                  label: `Transition term ${term.code} to ${target}?`,
                                  detail: `Updates term ${term.code} inside ${term.academic_year_code} to ${target}.`,
                                  run: async () =>
                                    runMutation(async () => {
                                      await transitionAcademicTermStatus(term.id, target);
                                    }, `Academic term ${term.code} transitioned to ${target}.`),
                                })
                              }
                              className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold capitalize cursor-pointer hover:border-[#2864E8]"
                            >
                              {target === "active"
                                ? "Activate"
                                : target === "completed"
                                  ? "Complete"
                                  : "Archive"}
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 3: PROGRAMS */}
          {resolvedTab === "programs" && (
            <div className="space-y-4">
              {canManagePrograms && (
                <form
                  onSubmit={handleSaveProgram}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>{editingProgramId ? "Update Program" : "Create Academic Program"}</span>
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                    <select
                      aria-label="Program department"
                      disabled={Boolean(editingProgramId)}
                      value={progDeptId}
                      onChange={(e) => setProgDeptId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    >
                      <option value="">Select Department...</option>
                      {manageableDepartments.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.code} — {d.name}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      required
                      aria-label="Program code"
                      placeholder="Code (e.g. BTECH-CSE)"
                      disabled={Boolean(editingProgramId)}
                      value={progCode}
                      onChange={(e) => setProgCode(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    />
                    <input
                      type="text"
                      required
                      aria-label="Program name"
                      placeholder="Name (e.g. B.Tech Computer Science)"
                      value={progName}
                      onChange={(e) => setProgName(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <select
                      aria-label="Program degree type"
                      value={progDegree}
                      onChange={(e) => setProgDegree(e.target.value as DegreeType)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="undergraduate">Undergraduate</option>
                      <option value="postgraduate">Postgraduate</option>
                      <option value="diploma">Diploma</option>
                      <option value="doctoral">Doctoral</option>
                      <option value="certificate">Certificate</option>
                    </select>
                    <input
                      type="number"
                      min={1}
                      max={16}
                      required
                      aria-label="Program duration in semesters"
                      placeholder="Semesters (1-16)"
                      value={progSemesters}
                      onChange={(e) => setProgSemesters(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <select
                      aria-label="Program status"
                      value={progStatus}
                      onChange={(e) => setProgStatus(e.target.value as CatalogEntityStatus)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="draft">Draft</option>
                      <option value="active">Active</option>
                    </select>
                  </div>
                  <input
                    type="text"
                    aria-label="Program description"
                    placeholder="Optional program description"
                    value={progDesc}
                    onChange={(e) => setProgDesc(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      {editingProgramId ? "Save Changes" : "Create Program"}
                    </button>
                    {editingProgramId && (
                      <button
                        type="button"
                        onClick={() => {
                          setEditingProgramId(null);
                          setProgCode("");
                          setProgName("");
                          setProgDesc("");
                        }}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                      >
                        Cancel Edit
                      </button>
                    )}
                  </div>
                </form>
              )}

              {programs.length === 0 ? (
                <EmptyState
                  title="No Academic Programs Found"
                  description="Create degree or diploma programs owned by an institutional department."
                />
              ) : (
                <div className="space-y-2">
                  {programs.map((prog) => (
                    <div
                      key={prog.id}
                      className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold">{prog.code}</span>
                          <span className="text-xs">{prog.name}</span>
                          <StatusBadge status={prog.status} />
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                          {prog.department_code} ({prog.department_name}) · {prog.degree_type} ·{" "}
                          {prog.duration_semesters} semesters
                        </p>
                      </div>
                      {canManagePrograms && (
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingProgramId(prog.id);
                              setProgDeptId(prog.department_id);
                              setProgCode(prog.code);
                              setProgName(prog.name);
                              setProgDesc(prog.description ?? "");
                              setProgDegree(prog.degree_type);
                              setProgSemesters(String(prog.duration_semesters));
                              setProgStatus(prog.status === "archived" ? "active" : prog.status);
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                          >
                            <Edit3 className="w-3 h-3" aria-hidden="true" />
                            <span>Edit</span>
                          </button>
                          {prog.status !== "archived" && (
                            <button
                              type="button"
                              onClick={() =>
                                setPendingConfirm({
                                  label: `Archive program ${prog.code}?`,
                                  detail:
                                    "Archived programs are preserved for historical student and curriculum records instead of destructive deletion.",
                                  run: async () =>
                                    runMutation(async () => {
                                      await archiveProgram(prog.id);
                                    }, `Program ${prog.code} archived.`),
                                })
                              }
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-amber-500"
                            >
                              <Archive className="w-3 h-3" aria-hidden="true" />
                              <span>Archive</span>
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 4: COURSE CATALOG */}
          {resolvedTab === "courses" && (
            <div className="space-y-4">
              {canManageCourses && (
                <form
                  onSubmit={handleSaveCourse}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>{editingCourseId ? "Update Course" : "Add Course to Catalog"}</span>
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                    <select
                      aria-label="Course department"
                      disabled={Boolean(editingCourseId)}
                      value={courseDeptId}
                      onChange={(e) => setCourseDeptId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    >
                      <option value="">Select Department...</option>
                      {manageableDepartments.map((d) => (
                        <option key={d.id} value={d.id}>
                          {d.code} — {d.name}
                        </option>
                      ))}
                    </select>
                    <input
                      type="text"
                      required
                      aria-label="Course code"
                      placeholder="Code (e.g. CS101)"
                      disabled={Boolean(editingCourseId)}
                      value={courseCode}
                      onChange={(e) => setCourseCode(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs disabled:opacity-60"
                    />
                    <input
                      type="text"
                      required
                      aria-label="Course title"
                      placeholder="Title (e.g. Data Structures)"
                      value={courseTitle}
                      onChange={(e) => setCourseTitle(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="number"
                      step="0.5"
                      min="0.5"
                      max="40"
                      required
                      aria-label="Course credits"
                      placeholder="Credits (e.g. 4)"
                      value={courseCredits}
                      onChange={(e) => setCourseCredits(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <select
                      aria-label="Course type"
                      value={courseType}
                      onChange={(e) => setCourseType(e.target.value as CourseType)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="core">Core</option>
                      <option value="elective">Elective</option>
                      <option value="practical">Practical</option>
                      <option value="project">Project</option>
                      <option value="seminar">Seminar</option>
                    </select>
                    <select
                      aria-label="Course status"
                      value={courseStatus}
                      onChange={(e) => setCourseStatus(e.target.value as CatalogEntityStatus)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="draft">Draft</option>
                      <option value="active">Active</option>
                    </select>
                  </div>
                  <input
                    type="text"
                    aria-label="Course description"
                    placeholder="Optional course syllabus summary"
                    value={courseDesc}
                    onChange={(e) => setCourseDesc(e.target.value)}
                    className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                  />
                  <div className="flex gap-2">
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      {editingCourseId ? "Save Changes" : "Create Course"}
                    </button>
                    {editingCourseId && (
                      <button
                        type="button"
                        onClick={() => {
                          setEditingCourseId(null);
                          setCourseCode("");
                          setCourseTitle("");
                          setCourseDesc("");
                        }}
                        className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer"
                      >
                        Cancel Edit
                      </button>
                    )}
                  </div>
                </form>
              )}

              {courses.length === 0 ? (
                <EmptyState
                  title="No Courses Found"
                  description="Add subjects to the institutional course catalog so they can be linked into program curricula."
                />
              ) : (
                <div className="space-y-2">
                  {courses.map((course) => (
                    <div
                      key={course.id}
                      className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-bold">{course.code}</span>
                          <span className="text-xs">{course.title}</span>
                          <StatusBadge status={course.status} />
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                          {course.department_code} · {course.credits} credits · {course.course_type}
                        </p>
                      </div>
                      {canManageCourses && (
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingCourseId(course.id);
                              setCourseDeptId(course.department_id);
                              setCourseCode(course.code);
                              setCourseTitle(course.title);
                              setCourseDesc(course.description ?? "");
                              setCourseCredits(String(course.credits));
                              setCourseType(course.course_type);
                              setCourseStatus(course.status === "archived" ? "active" : course.status);
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                          >
                            <Edit3 className="w-3 h-3" aria-hidden="true" />
                            <span>Edit</span>
                          </button>
                          {course.status !== "archived" && (
                            <button
                              type="button"
                              onClick={() =>
                                setPendingConfirm({
                                  label: `Archive course ${course.code}?`,
                                  detail:
                                    "Courses cannot be hard-deleted because future transcripts and curricula reference historical catalog entries.",
                                  run: async () =>
                                    runMutation(async () => {
                                      await archiveCourse(course.id);
                                    }, `Course ${course.code} archived.`),
                                })
                              }
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-amber-500"
                            >
                              <Archive className="w-3 h-3" aria-hidden="true" />
                              <span>Archive</span>
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 5: PROGRAM CURRICULUM */}
          {resolvedTab === "curricula" && (
            <div className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <select
                  aria-label="Select program for curriculum"
                  value={selectedProgramId}
                  onChange={(e) => setSelectedProgramId(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                >
                  <option value="">All authorized programs</option>
                  {programs.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.code} — {p.name}
                    </option>
                  ))}
                </select>
                <input
                  type="number"
                  min={1}
                  aria-label="Curriculum version filter"
                  placeholder="Version (e.g. 1)"
                  value={curriculumVersionFilter}
                  onChange={(e) => setCurriculumVersionFilter(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
                <input
                  type="number"
                  min={1}
                  max={16}
                  aria-label="Curriculum semester filter"
                  placeholder="All semesters (1-16)"
                  value={curriculumSemesterFilter}
                  onChange={(e) => setCurriculumSemesterFilter(e.target.value)}
                  className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
                />
              </div>

              {canManageCurricula && (
                <form
                  onSubmit={handleAddCurriculumEntry}
                  className="p-3.5 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
                >
                  <h3 className="text-xs font-bold flex items-center gap-1.5">
                    <Plus className="w-3.5 h-3.5 text-[#2864E8]" aria-hidden="true" />
                    <span>Map Course into Program Curriculum</span>
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
                    <select
                      aria-label="Curriculum course"
                      value={currCourseId}
                      onChange={(e) => setCurrCourseId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">Select Course...</option>
                      {courses
                        .filter((c) => c.status !== "archived")
                        .map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.code} — {c.title} ({c.credits} cr)
                          </option>
                        ))}
                    </select>
                    <input
                      type="number"
                      min={1}
                      max={16}
                      required
                      aria-label="Curriculum semester number"
                      placeholder="Semester (1-16)"
                      value={currSemester}
                      onChange={(e) => setCurrSemester(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <input
                      type="number"
                      min={1}
                      required
                      aria-label="Curriculum version number"
                      placeholder="Version (1+)"
                      value={currVersion}
                      onChange={(e) => setCurrVersion(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    />
                    <select
                      aria-label="Curriculum category"
                      value={currCategory}
                      onChange={(e) => setCurrCategory(e.target.value as CurriculumCategory)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="core">Core</option>
                      <option value="elective">Elective</option>
                      <option value="practical">Practical</option>
                      <option value="project">Project</option>
                      <option value="audit">Audit</option>
                    </select>
                    <select
                      aria-label="Optional academic year version"
                      value={currYearId}
                      onChange={(e) => setCurrYearId(e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                    >
                      <option value="">All Academic Years</option>
                      {years.map((y) => (
                        <option key={y.id} value={y.id}>
                          {y.code}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <label className="inline-flex items-center gap-2 text-xs cursor-pointer">
                      <input
                        type="checkbox"
                        checked={currMandatory}
                        onChange={(e) => setCurrMandatory(e.target.checked)}
                      />
                      <span>Mandatory requirement</span>
                    </label>
                    <button
                      type="submit"
                      disabled={busy}
                      className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9] disabled:opacity-50"
                    >
                      Add to Curriculum
                    </button>
                  </div>
                </form>
              )}

              <div className="flex items-center justify-between text-[11px] text-[var(--campus-muted)] px-1">
                <span>{curricula.length} curriculum entries shown</span>
                <span>Total visible credits: {totalCurriculumCredits}</span>
              </div>

              {curricula.length === 0 ? (
                <EmptyState
                  title="No Curriculum Entries Found"
                  description="Select a program or adjust version/semester filters to view or map courses into the curriculum."
                />
              ) : (
                <div className="space-y-2">
                  {curricula.map((entry) => (
                    <div
                      key={entry.id}
                      className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] flex flex-wrap items-center justify-between gap-2"
                    >
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-[#2864E8]/15 text-[#2864E8]">
                            Sem {entry.semester_number}
                          </span>
                          <span className="text-xs font-bold">{entry.course_code}</span>
                          <span className="text-xs">{entry.course_title}</span>
                        </div>
                        <p className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                          {entry.program_code} · v{entry.curriculum_version} · {entry.course_category} ·{" "}
                          {entry.course_credits} credits · {entry.is_mandatory ? "Mandatory" : "Optional"}
                          {entry.academic_year_code ? ` · ${entry.academic_year_code}` : ""}
                        </p>
                      </div>
                      {canManageCurricula && (
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              runMutation(async () => {
                                await updateCurriculumEntry(entry.id, {
                                  is_mandatory: !entry.is_mandatory,
                                });
                              }, `Updated mandatory flag for ${entry.course_code}.`)
                            }
                            className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer hover:border-[#2864E8]"
                          >
                            {entry.is_mandatory ? "Mark Optional" : "Mark Mandatory"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setPendingConfirm({
                                label: `Remove ${entry.course_code} from ${entry.program_code} curriculum?`,
                                detail: `Deletes curriculum mapping for Semester ${entry.semester_number} (v${entry.curriculum_version}). The course catalog entry itself remains preserved.`,
                                run: async () =>
                                  runMutation(async () => {
                                    await deleteCurriculumEntry(entry.id);
                                  }, `Removed ${entry.course_code} from curriculum.`),
                              })
                            }
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 text-[11px] font-semibold cursor-pointer hover:bg-rose-500/10"
                          >
                            <Trash2 className="w-3 h-3" aria-hidden="true" />
                            <span>Remove</span>
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {(resolvedTab === "offerings" || resolvedTab === "registrations") && (
            <OfferingsRegistrationTab
              mode={resolvedTab}
              tenantId={user.tenant_id}
              terms={terms}
              programs={programs}
              courses={courses}
              canViewOfferings={canViewOfferings}
              canManageOfferings={canManageOfferings}
              canViewSections={canViewSections}
              canManageSections={canManageSections}
              canViewRegistrations={canViewRegistrations}
              canManageRegistrations={canManageRegistrations}
              canDropRegistrations={canDropRegistrations}
              canViewStudents={canViewStudents}
              onStatus={setStatusMsg}
              onError={setErrorMsg}
              onNavigateToRegistrations={() => setActiveTab("registrations")}
            />
          )}

          {resolvedTab === "timetables" && (
            <TimetableWorkspaceTab
              tenantId={user.tenant_id}
              terms={terms}
              programs={programs}
              departments={departments}
              manageableDepartments={manageableDepartments}
              isInstitutionWide={scopedDepartmentIds === null}
              canViewRooms={canViewRooms}
              canManageRooms={canManageRooms}
              canViewTimetables={canViewTimetables}
              canManageTimetables={canManageTimetables}
              canReviewTimetables={canReviewTimetables}
              canApproveTimetables={canApproveTimetables}
              canPublishTimetables={canPublishTimetables}
              canViewConflicts={canViewConflicts}
              onStatus={setStatusMsg}
              onError={setErrorMsg}
            />
          )}
        </>
      )}
    </div>
  );
}
