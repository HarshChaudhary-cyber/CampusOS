"use client";

import React, { useState } from "react";
import { EmptyState } from "@/components/ui/StatusStates";
import {
  ResearchAcademicOptionsResponse,
  ResearchCategory,
  ResearchConfidentialityLevel,
  ResearchDepartmentOption,
  ResearchParticipantCandidateItem,
  ResearchParticipantType,
  ResearchProjectDetailResponse,
  ResearchProjectItem,
  ResearchProjectStatus,
  ResearchTeamMemberItem,
  ResearchTeamRole,
} from "@/types/api";

interface ProjectsViewProps {
  projects: ResearchProjectItem[];
  selectedDetail: ResearchProjectDetailResponse | null;
  departments: ResearchDepartmentOption[];
  academicOptions: ResearchAcademicOptionsResponse;
  candidates: ResearchParticipantCandidateItem[];
  filters: { status: string; department_id: string; search: string };
  onFilterChange: (next: { status: string; department_id: string; search: string }) => void;
  onSelectProject: (projectId: string) => Promise<void>;
  onCreateProject: (payload: {
    title: string;
    abstract: string;
    detailed_description?: string | null;
    internal_notes?: string | null;
    research_area: string;
    research_category: ResearchCategory;
    department_id: string;
    academic_program_id?: string | null;
    academic_term_id?: string | null;
    pi_user_id?: string | null;
    start_date: string;
    planned_end_date: string;
    confidentiality_level: ResearchConfidentialityLevel;
  }) => Promise<void>;
  onTransitionStatus: (
    projectId: string,
    payload: {
      status: ResearchProjectStatus;
      reason?: string | null;
      actual_completion_date?: string | null;
    }
  ) => Promise<void>;
  canCreate: boolean;
  canManage: boolean;
  isStudentView: boolean;
  busy: boolean;
}

const NEXT_TRANSITIONS: Record<
  ResearchProjectStatus,
  Array<{ status: ResearchProjectStatus; label: string; staffOnly: boolean; needsReason?: boolean }>
> = {
  draft: [
    { status: "submitted", label: "Submit for Review", staffOnly: false },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  submitted: [
    { status: "under_review", label: "Start Review", staffOnly: true },
    { status: "approved", label: "Approve Project", staffOnly: true },
    { status: "rejected", label: "Reject Project", staffOnly: true, needsReason: true },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  under_review: [
    { status: "approved", label: "Approve Project", staffOnly: true },
    { status: "rejected", label: "Reject Project", staffOnly: true, needsReason: true },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  approved: [
    { status: "active", label: "Activate Project", staffOnly: true },
    { status: "suspended", label: "Suspend Project", staffOnly: true, needsReason: true },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  active: [
    { status: "completed", label: "Mark Completed", staffOnly: true },
    { status: "suspended", label: "Suspend Project", staffOnly: true, needsReason: true },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  suspended: [
    { status: "active", label: "Resume Active", staffOnly: true },
    { status: "cancelled", label: "Cancel Project", staffOnly: true, needsReason: true },
  ],
  completed: [],
  rejected: [],
  cancelled: [],
};

export function ResearchProjectsView({
  projects,
  selectedDetail,
  departments,
  academicOptions,
  candidates,
  filters,
  onFilterChange,
  onSelectProject,
  onCreateProject,
  onTransitionStatus,
  canCreate,
  canManage,
  isStudentView,
  busy,
}: ProjectsViewProps) {
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [abstract, setAbstract] = useState("");
  const [detailedDesc, setDetailedDesc] = useState("");
  const [internalNotes, setInternalNotes] = useState("");
  const [researchArea, setResearchArea] = useState("");
  const [category, setCategory] = useState<ResearchCategory>("applied_research");
  const [deptId, setDeptId] = useState("");
  const [progId, setProgId] = useState("");
  const [termId, setTermId] = useState("");
  const [piUserId, setPiUserId] = useState("");
  const [startDate, setStartDate] = useState("2026-07-01");
  const [plannedEndDate, setPlannedEndDate] = useState("2027-06-30");
  const [confidentiality, setConfidentiality] = useState<ResearchConfidentialityLevel>("internal");

  const [pendingAction, setPendingAction] = useState<{
    status: ResearchProjectStatus;
    label: string;
    needsReason?: boolean;
  } | null>(null);
  const [transitionReason, setTransitionReason] = useState("");
  const [completionDate, setCompletionDate] = useState("2026-12-30");

  const handleSubmitCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const resolvedDept = deptId || departments[0]?.id || "";
    if (!resolvedDept) return;
    await onCreateProject({
      title,
      abstract,
      detailed_description: detailedDesc || null,
      internal_notes: canManage ? internalNotes || null : null,
      research_area: researchArea,
      research_category: category,
      department_id: resolvedDept,
      academic_program_id: progId || null,
      academic_term_id: termId || null,
      pi_user_id: piUserId || null,
      start_date: startDate,
      planned_end_date: plannedEndDate,
      confidentiality_level: confidentiality,
    });
    setTitle("");
    setAbstract("");
    setDetailedDesc("");
    setInternalNotes("");
    setResearchArea("");
    setShowCreate(false);
  };

  const selected = selectedDetail?.project ?? null;
  const availableTransitions = selected
    ? (NEXT_TRANSITIONS[selected.status] ?? []).filter((t) => !t.staffOnly || canManage)
    : [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div className="flex flex-wrap gap-2">
          <div>
            <label htmlFor="res-proj-search" className="block text-[11px] font-semibold mb-1">
              Search Projects
            </label>
            <input
              id="res-proj-search"
              type="search"
              value={filters.search}
              onChange={(e) => onFilterChange({ ...filters, search: e.target.value })}
              placeholder="Code, title, area..."
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            />
          </div>
          <div>
            <label htmlFor="res-proj-status" className="block text-[11px] font-semibold mb-1">
              Status
            </label>
            <select
              id="res-proj-status"
              value={filters.status}
              onChange={(e) => onFilterChange({ ...filters, status: e.target.value })}
              className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
            >
              <option value="">All Statuses</option>
              <option value="draft">Draft</option>
              <option value="submitted">Submitted</option>
              <option value="under_review">Under Review</option>
              <option value="approved">Approved</option>
              <option value="active">Active</option>
              <option value="suspended">Suspended</option>
              <option value="completed">Completed</option>
              <option value="rejected">Rejected</option>
              <option value="cancelled">Cancelled</option>
            </select>
          </div>
          {departments.length > 0 && (
            <div>
              <label htmlFor="res-proj-dept" className="block text-[11px] font-semibold mb-1">
                Department
              </label>
              <select
                id="res-proj-dept"
                value={filters.department_id}
                onChange={(e) => onFilterChange({ ...filters, department_id: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
              >
                <option value="">All Authorized Departments</option>
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            </div>
          )}
        </div>

        {canCreate && (
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9]"
          >
            {showCreate ? "Hide Form" : "Register Research Project"}
          </button>
        )}
      </div>

      {showCreate && canCreate && (
        <form
          onSubmit={handleSubmitCreate}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <h3 className="text-xs font-bold">New Research Project (Draft)</h3>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="new-proj-title" className="block text-[11px] font-semibold mb-1">
                Project Title
              </label>
              <input
                id="new-proj-title"
                required
                minLength={3}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="new-proj-area" className="block text-[11px] font-semibold mb-1">
                Research Area
              </label>
              <input
                id="new-proj-area"
                required
                minLength={2}
                value={researchArea}
                onChange={(e) => setResearchArea(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="new-proj-dept" className="block text-[11px] font-semibold mb-1">
                Owning Department
              </label>
              <select
                id="new-proj-dept"
                value={deptId || departments[0]?.id || ""}
                onChange={(e) => setDeptId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {departments.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.code} — {d.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="new-proj-cat" className="block text-[11px] font-semibold mb-1">
                Category
              </label>
              <select
                id="new-proj-cat"
                value={category}
                onChange={(e) => setCategory(e.target.value as ResearchCategory)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="applied_research">Applied Research</option>
                <option value="basic_research">Basic Research</option>
                <option value="experimental_development">Experimental Development</option>
                <option value="institutional_grant">Institutional Grant</option>
                <option value="consultancy">Consultancy</option>
                <option value="innovation">Innovation</option>
              </select>
            </div>
            {canManage && (
              <div>
                <label htmlFor="new-proj-pi" className="block text-[11px] font-semibold mb-1">
                  Principal Investigator (defaults to you)
                </label>
                <select
                  id="new-proj-pi"
                  value={piUserId}
                  onChange={(e) => setPiUserId(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                >
                  <option value="">Assign Self as PI</option>
                  {candidates
                    .filter((c) => c.participant_type !== "student")
                    .map((c) => (
                      <option key={c.user_id} value={c.user_id}>
                        {c.full_name} ({c.participant_type})
                      </option>
                    ))}
                </select>
              </div>
            )}
            <div>
              <label htmlFor="new-proj-conf" className="block text-[11px] font-semibold mb-1">
                Confidentiality Level
              </label>
              <select
                id="new-proj-conf"
                value={confidentiality}
                onChange={(e) => setConfidentiality(e.target.value as ResearchConfidentialityLevel)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="internal">Internal</option>
                <option value="public">Public</option>
                <option value="confidential">Confidential</option>
                <option value="restricted">Restricted</option>
              </select>
            </div>
            <div>
              <label htmlFor="new-proj-start" className="block text-[11px] font-semibold mb-1">
                Start Date
              </label>
              <input
                id="new-proj-start"
                type="date"
                required
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="new-proj-end" className="block text-[11px] font-semibold mb-1">
                Planned End Date
              </label>
              <input
                id="new-proj-end"
                type="date"
                required
                value={plannedEndDate}
                onChange={(e) => setPlannedEndDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="new-proj-prog" className="block text-[11px] font-semibold mb-1">
                Academic Program (Optional)
              </label>
              <select
                id="new-proj-prog"
                value={progId}
                onChange={(e) => setProgId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">None</option>
                {academicOptions.programs.map((pr) => (
                  <option key={pr.id} value={pr.id}>
                    {pr.code} — {pr.name}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="new-proj-term" className="block text-[11px] font-semibold mb-1">
                Academic Term (Optional)
              </label>
              <select
                id="new-proj-term"
                value={termId}
                onChange={(e) => setTermId(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="">None</option>
                {academicOptions.terms.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.code} — {t.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div>
            <label htmlFor="new-proj-abstract" className="block text-[11px] font-semibold mb-1">
              Abstract
            </label>
            <textarea
              id="new-proj-abstract"
              required
              minLength={10}
              rows={2}
              value={abstract}
              onChange={(e) => setAbstract(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>
          <div>
            <label htmlFor="new-proj-desc" className="block text-[11px] font-semibold mb-1">
              Detailed Description (Optional)
            </label>
            <textarea
              id="new-proj-desc"
              rows={2}
              value={detailedDesc}
              onChange={(e) => setDetailedDesc(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>
          {canManage && (
            <div>
              <label htmlFor="new-proj-internal" className="block text-[11px] font-semibold mb-1">
                Internal Governance Notes (Staff Only)
              </label>
              <textarea
                id="new-proj-internal"
                rows={2}
                value={internalNotes}
                onChange={(e) => setInternalNotes(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          )}
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={busy}
              className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Save Draft Project
            </button>
          </div>
        </form>
      )}

      {projects.length === 0 ? (
        <EmptyState
          title="No Research Projects Found"
          description="No research projects match your current filters or institutional role scope."
        />
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          <div className="space-y-2">
            {projects.map((p) => {
              const active = selected?.id === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => void onSelectProject(p.id)}
                  className={`w-full text-left p-3 rounded-xl border cursor-pointer transition-colors ${
                    active
                      ? "border-[#2864E8] bg-[#2864E8]/10"
                      : "border-[var(--campus-border)] bg-[var(--campus-surface)] hover:border-[#2864E8]/60"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-bold text-[#2864E8]">{p.project_code}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-500/15 uppercase font-semibold">
                      {p.status}
                    </span>
                  </div>
                  <div className="text-xs font-bold mt-1">{p.title}</div>
                  <div className="text-[11px] text-[var(--campus-muted)] mt-0.5">
                    {p.department_name ?? p.department_code} · PI: {p.pi_name ?? "Assigned"} ·{" "}
                    {p.confidentiality_level}
                  </div>
                </button>
              );
            })}
          </div>

          {selected && (
            <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <span className="text-[11px] font-bold text-[#2864E8]">
                    {selected.project_code}
                  </span>
                  <h3 className="text-sm font-bold">{selected.title}</h3>
                  <p className="text-[11px] text-[var(--campus-muted)]">
                    {selected.research_area} · {selected.research_category} ·{" "}
                    {selected.start_date} to {selected.planned_end_date}
                  </p>
                </div>
                <span className="text-[10px] px-2 py-0.5 rounded-full bg-[#8264E8]/15 text-[#6040C8] dark:text-[#A892F8] font-bold uppercase">
                  {selected.status}
                </span>
              </div>

              <p className="text-xs text-[var(--campus-text)]">{selected.abstract}</p>

              {selected.detailed_description && (
                <div className="p-2.5 rounded-lg bg-[var(--campus-canvas)] text-xs">
                  <div className="text-[10px] font-bold uppercase text-[var(--campus-muted)] mb-1">
                    Project Scope &amp; Details
                  </div>
                  <p>{selected.detailed_description}</p>
                </div>
              )}

              {!isStudentView && selected.internal_notes && (
                <div className="p-2.5 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs">
                  <div className="text-[10px] font-bold uppercase text-amber-800 dark:text-amber-300 mb-1">
                    Internal Governance Notes
                  </div>
                  <p>{selected.internal_notes}</p>
                </div>
              )}

              {availableTransitions.length > 0 && (
                <div className="space-y-2 pt-2 border-t border-[var(--campus-border)]">
                  <div className="flex flex-wrap gap-1.5">
                    {availableTransitions.map((t) => (
                      <button
                        key={t.status}
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          setPendingAction(t);
                          setTransitionReason("");
                        }}
                        className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8] text-xs font-semibold cursor-pointer"
                      >
                        {t.label}
                      </button>
                    ))}
                  </div>

                  {pendingAction && (
                    <div className="p-3 rounded-lg border border-[#2864E8]/40 bg-[#2864E8]/5 space-y-2">
                      <div className="text-xs font-bold">
                        Confirm Action: {pendingAction.label}
                      </div>
                      {pendingAction.needsReason && (
                        <div>
                          <label
                            htmlFor="proj-trans-reason"
                            className="block text-[11px] font-semibold mb-1"
                          >
                            Reason (Required)
                          </label>
                          <input
                            id="proj-trans-reason"
                            value={transitionReason}
                            onChange={(e) => setTransitionReason(e.target.value)}
                            placeholder="Document institutional rationale..."
                            className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                          />
                        </div>
                      )}
                      {pendingAction.status === "completed" && (
                        <div>
                          <label
                            htmlFor="proj-comp-date"
                            className="block text-[11px] font-semibold mb-1"
                          >
                            Actual Completion Date
                          </label>
                          <input
                            id="proj-comp-date"
                            type="date"
                            value={completionDate}
                            onChange={(e) => setCompletionDate(e.target.value)}
                            className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                          />
                        </div>
                      )}
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={async () => {
                            await onTransitionStatus(selected.id, {
                              status: pendingAction.status,
                              reason: transitionReason || null,
                              actual_completion_date:
                                pendingAction.status === "completed" ? completionDate : null,
                            });
                            setPendingAction(null);
                          }}
                          className="px-3 py-1 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
                        >
                          Confirm {pendingAction.label}
                        </button>
                        <button
                          type="button"
                          onClick={() => setPendingAction(null)}
                          className="px-3 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}

              {selectedDetail && selectedDetail.status_history.length > 0 && (
                <div className="pt-2 border-t border-[var(--campus-border)]">
                  <div className="text-[11px] font-bold mb-1">Lifecycle History</div>
                  <ul className="space-y-1 text-[11px] text-[var(--campus-muted)]">
                    {selectedDetail.status_history.map((h) => (
                      <li key={h.id}>
                        {h.from_status ?? "created"} → <strong>{h.to_status}</strong>
                        {h.actor_name ? ` by ${h.actor_name}` : ""}
                        {h.reason ? ` (${h.reason})` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

interface TeamViewProps {
  projects: ResearchProjectItem[];
  selectedProjectId: string;
  onSelectProjectId: (projectId: string) => Promise<void>;
  teamMembers: ResearchTeamMemberItem[];
  candidates: ResearchParticipantCandidateItem[];
  canManageTeam: boolean;
  onAddTeamMember: (
    projectId: string,
    payload: {
      participant_type: ResearchParticipantType;
      role_in_project: ResearchTeamRole;
      user_id?: string | null;
      student_id?: string | null;
      employee_id?: string | null;
      external_name?: string | null;
      external_email?: string | null;
      external_affiliation?: string | null;
      external_orcid?: string | null;
      start_date: string;
    }
  ) => Promise<void>;
  onDeactivateMember: (projectId: string, memberId: string) => Promise<void>;
  busy: boolean;
}

export function ResearchTeamView({
  projects,
  selectedProjectId,
  onSelectProjectId,
  teamMembers,
  candidates,
  canManageTeam,
  onAddTeamMember,
  onDeactivateMember,
  busy,
}: TeamViewProps) {
  const [participantType, setParticipantType] = useState<ResearchParticipantType>("student");
  const [roleInProject, setRoleInProject] = useState<ResearchTeamRole>("student_researcher");
  const [selectedUserId, setSelectedUserId] = useState("");
  const [extName, setExtName] = useState("");
  const [extEmail, setExtEmail] = useState("");
  const [extAffiliation, setExtAffiliation] = useState("");
  const [startDate, setStartDate] = useState("2026-07-01");
  const [confirmDeactivateId, setConfirmDeactivateId] = useState<string | null>(null);

  const matchingCandidates = candidates.filter((c) => c.participant_type === participantType);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProjectId) return;
    if (participantType === "external_collaborator") {
      await onAddTeamMember(selectedProjectId, {
        participant_type: participantType,
        role_in_project: roleInProject,
        external_name: extName,
        external_email: extEmail || null,
        external_affiliation: extAffiliation,
        start_date: startDate,
      });
      setExtName("");
      setExtEmail("");
      setExtAffiliation("");
    } else {
      const targetCand =
        matchingCandidates.find((c) => c.user_id === selectedUserId) ?? matchingCandidates[0];
      if (!targetCand) return;
      await onAddTeamMember(selectedProjectId, {
        participant_type: participantType,
        role_in_project: roleInProject,
        user_id: targetCand.user_id,
        student_id: targetCand.student_id,
        employee_id: targetCand.employee_id,
        start_date: startDate,
      });
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <label htmlFor="team-proj-select" className="block text-[11px] font-semibold mb-1">
          Select Research Project
        </label>
        <select
          id="team-proj-select"
          value={selectedProjectId}
          onChange={(e) => void onSelectProjectId(e.target.value)}
          className="w-full max-w-md px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs"
        >
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.project_code} — {p.title}
            </option>
          ))}
        </select>
      </div>

      {canManageTeam && selectedProjectId && (
        <form
          onSubmit={handleAdd}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <h3 className="text-xs font-bold">Add Project Team Member</h3>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div>
              <label htmlFor="tm-ptype" className="block text-[11px] font-semibold mb-1">
                Participant Type
              </label>
              <select
                id="tm-ptype"
                value={participantType}
                onChange={(e) => {
                  const pt = e.target.value as ResearchParticipantType;
                  setParticipantType(pt);
                  if (pt === "student") setRoleInProject("student_researcher");
                  else if (pt === "external_collaborator") setRoleInProject("external_collaborator");
                  else setRoleInProject("co_investigator");
                  setSelectedUserId("");
                }}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="student">Student Researcher</option>
                <option value="faculty">Faculty</option>
                <option value="employee">Institutional Employee</option>
                <option value="external_collaborator">External Collaborator</option>
              </select>
            </div>
            <div>
              <label htmlFor="tm-role" className="block text-[11px] font-semibold mb-1">
                Role in Project
              </label>
              <select
                id="tm-role"
                value={roleInProject}
                onChange={(e) => setRoleInProject(e.target.value as ResearchTeamRole)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="student_researcher">Student Researcher</option>
                <option value="co_investigator">Co-Investigator</option>
                <option value="researcher">Researcher</option>
                <option value="external_collaborator">External Collaborator</option>
                <option value="advisor">Advisor</option>
              </select>
            </div>
            <div>
              <label htmlFor="tm-start" className="block text-[11px] font-semibold mb-1">
                Membership Start Date
              </label>
              <input
                id="tm-start"
                type="date"
                required
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
          </div>

          {participantType === "external_collaborator" ? (
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
              <div>
                <label htmlFor="tm-ext-name" className="block text-[11px] font-semibold mb-1">
                  External Name
                </label>
                <input
                  id="tm-ext-name"
                  required
                  value={extName}
                  onChange={(e) => setExtName(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="tm-ext-aff" className="block text-[11px] font-semibold mb-1">
                  External Affiliation
                </label>
                <input
                  id="tm-ext-aff"
                  required
                  value={extAffiliation}
                  onChange={(e) => setExtAffiliation(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                />
              </div>
              <div>
                <label htmlFor="tm-ext-email" className="block text-[11px] font-semibold mb-1">
                  External Email (Optional)
                </label>
                <input
                  id="tm-ext-email"
                  type="email"
                  value={extEmail}
                  onChange={(e) => setExtEmail(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                />
              </div>
            </div>
          ) : (
            <div>
              <label htmlFor="tm-cand" className="block text-[11px] font-semibold mb-1">
                Institutional Participant
              </label>
              <select
                id="tm-cand"
                value={selectedUserId || matchingCandidates[0]?.user_id || ""}
                onChange={(e) => setSelectedUserId(e.target.value)}
                className="w-full max-w-md px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {matchingCandidates.length === 0 ? (
                  <option value="">No eligible participants found</option>
                ) : (
                  matchingCandidates.map((c) => (
                    <option key={c.user_id} value={c.user_id}>
                      {c.full_name} ({c.email})
                      {c.student_number ? ` · ${c.student_number}` : ""}
                    </option>
                  ))
                )}
              </select>
            </div>
          )}

          <button
            type="submit"
            disabled={busy || (participantType !== "external_collaborator" && matchingCandidates.length === 0)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
          >
            Add Team Member
          </button>
        </form>
      )}

      {teamMembers.length === 0 ? (
        <EmptyState
          title="No Team Members Recorded"
          description="Select a project with authorized access to inspect or assign team investigators."
        />
      ) : (
        <div className="space-y-2">
          {teamMembers.map((m) => (
            <div
              key={m.id}
              className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
            >
              <div>
                <div className="text-xs font-bold">
                  {m.member_name}{" "}
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-500/15 uppercase">
                    {m.role_in_project}
                  </span>
                </div>
                <div className="text-[11px] text-[var(--campus-muted)]">
                  {m.participant_type} · {m.member_email ?? m.external_affiliation ?? "Internal"} ·{" "}
                  {m.is_active ? "Active" : "Inactive"} ({m.start_date}
                  {m.end_date ? ` to ${m.end_date}` : ""})
                </div>
              </div>
              {canManageTeam && m.is_active && m.role_in_project !== "principal_investigator" && (
                <div className="flex items-center gap-1.5">
                  {confirmDeactivateId === m.id ? (
                    <>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                          await onDeactivateMember(selectedProjectId, m.id);
                          setConfirmDeactivateId(null);
                        }}
                        className="px-2.5 py-1 rounded-lg bg-rose-600 text-white text-xs font-semibold cursor-pointer"
                      >
                        Confirm Deactivate
                      </button>
                      <button
                        type="button"
                        onClick={() => setConfirmDeactivateId(null)}
                        className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer"
                      >
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={() => setConfirmDeactivateId(m.id)}
                      className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-xs cursor-pointer hover:border-rose-500"
                    >
                      Deactivate
                    </button>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
