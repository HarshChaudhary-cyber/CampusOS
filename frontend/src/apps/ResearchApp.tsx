"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getInstitutionScopeKey, useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import {
  addResearchTeamMember,
  assignResearchProposalReviewer,
  createResearchFundingAllocation,
  createResearchFundingAward,
  createResearchMilestone,
  createResearchProject,
  createResearchProposal,
  createResearchPublication,
  decideResearchProposal,
  fetchResearchAcademicOptions,
  fetchResearchAuditEvents,
  fetchResearchDepartments,
  fetchResearchFundingAwardDetail,
  fetchResearchFundingAwards,
  fetchResearchMilestones,
  fetchResearchParticipantCandidates,
  fetchResearchProjectDetail,
  fetchResearchProjects,
  fetchResearchProposalDetail,
  fetchResearchProposals,
  fetchResearchPublications,
  fetchResearchReports,
  formatResearchApiError,
  recordResearchProposalReviewNote,
  reviewResearchMilestone,
  reviseResearchProposal,
  submitResearchMilestoneDeliverable,
  submitResearchProposal,
  transitionResearchProjectStatus,
  updateResearchTeamMember,
  verifyResearchPublication,
} from "@/lib/research-client";
import {
  ResearchProjectsView,
  ResearchTeamView,
} from "@/apps/research/ResearchProjectsAndTeamViews";
import { ResearchProposalsView } from "@/apps/research/ResearchProposalsAndReviewsViews";
import {
  ResearchFundingView,
  ResearchMilestonesView,
  ResearchPublicationsView,
  ResearchReportsView,
} from "@/apps/research/ResearchOperationsViews";
import {
  ResearchAcademicOptionsResponse,
  ResearchAuditEventItem,
  ResearchDepartmentOption,
  ResearchFundingAwardDetailResponse,
  ResearchFundingAwardItem,
  ResearchMilestoneItem,
  ResearchParticipantCandidateItem,
  ResearchProjectDetailResponse,
  ResearchProjectItem,
  ResearchProjectStatus,
  ResearchProposalDetailResponse,
  ResearchProposalItem,
  ResearchPublicationItem,
  ResearchReportsResponse,
  ResearchTeamMemberItem,
} from "@/types/api";

type ResearchTab =
  | "overview"
  | "projects"
  | "proposals"
  | "team"
  | "funding"
  | "milestones"
  | "publications"
  | "reports";

export function ResearchApp() {
  const { user, hasPermission } = useAuth();

  const canViewProjects = hasPermission("research.project.view");
  const canCreateProjects = hasPermission("research.project.create");
  const canManageProjects = hasPermission("research.project.manage");
  const canViewTeam = hasPermission("research.team.view");
  const canManageTeam = hasPermission("research.team.manage");
  const canViewProposals = hasPermission("research.proposal.view");
  const canSubmitProposals = hasPermission("research.proposal.submit");
  const canReviewProposals = hasPermission("research.proposal.review");
  const canDecideProposals = hasPermission("research.proposal.decide");
  const canViewFunding = hasPermission("research.funding.view");
  const canManageFunding = hasPermission("research.funding.manage");
  const canViewMilestones = hasPermission("research.milestone.view");
  const canSubmitMilestones =
    hasPermission("research.milestone.submit") || hasPermission("research.milestone.manage");
  const canManageMilestones = hasPermission("research.milestone.manage");
  const canViewPublications = hasPermission("research.publication.view");
  const canManagePublications = hasPermission("research.publication.manage");
  const canVerifyPublications = hasPermission("research.publication.verify");
  const canViewReports = hasPermission("research.report.view");
  const canViewAudit = canViewReports && hasPermission("audit.view");

  const isStudentView = Boolean(
    user?.active_roles.every((r) => r.role_key === "student") &&
      !canManageProjects &&
      !canReviewProposals &&
      !canViewReports
  );

  const hasAnyAccess =
    canViewProjects ||
    canViewProposals ||
    canViewFunding ||
    canViewMilestones ||
    canViewPublications ||
    canViewReports;

  const availableTabs = useMemo(() => {
    const tabs: Array<{ id: ResearchTab; label: string }> = [];
    if (hasAnyAccess) tabs.push({ id: "overview", label: "Overview" });
    if (canViewProjects) tabs.push({ id: "projects", label: "Projects" });
    if (canViewProposals) tabs.push({ id: "proposals", label: "Proposals & Reviews" });
    if (canViewTeam) tabs.push({ id: "team", label: "Research Team" });
    if (canViewFunding) tabs.push({ id: "funding", label: "Funding" });
    if (canViewMilestones) tabs.push({ id: "milestones", label: "Milestones" });
    if (canViewPublications) tabs.push({ id: "publications", label: "Publications" });
    if (canViewReports) tabs.push({ id: "reports", label: "Reports" });
    return tabs;
  }, [
    hasAnyAccess,
    canViewProjects,
    canViewProposals,
    canViewTeam,
    canViewFunding,
    canViewMilestones,
    canViewPublications,
    canViewReports,
  ]);

  const [activeTab, setActiveTab] = useState<ResearchTab>("overview");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const [departments, setDepartments] = useState<ResearchDepartmentOption[]>([]);
  const [academicOptions, setAcademicOptions] = useState<ResearchAcademicOptionsResponse>({
    programs: [],
    terms: [],
  });
  const [candidates, setCandidates] = useState<ResearchParticipantCandidateItem[]>([]);

  const [projects, setProjects] = useState<ResearchProjectItem[]>([]);
  const [projectFilters, setProjectFilters] = useState({
    status: "",
    department_id: "",
    search: "",
  });
  const [selectedProjectDetail, setSelectedProjectDetail] =
    useState<ResearchProjectDetailResponse | null>(null);
  const [selectedTeamMembers, setSelectedTeamMembers] = useState<ResearchTeamMemberItem[]>([]);

  const [proposals, setProposals] = useState<ResearchProposalItem[]>([]);
  const [selectedProposalDetail, setSelectedProposalDetail] =
    useState<ResearchProposalDetailResponse | null>(null);

  const [awards, setAwards] = useState<ResearchFundingAwardItem[]>([]);
  const [selectedAwardDetail, setSelectedAwardDetail] =
    useState<ResearchFundingAwardDetailResponse | null>(null);

  const [milestones, setMilestones] = useState<ResearchMilestoneItem[]>([]);
  const [publications, setPublications] = useState<ResearchPublicationItem[]>([]);
  const [reports, setReports] = useState<ResearchReportsResponse | null>(null);
  const [auditEvents, setAuditEvents] = useState<ResearchAuditEventItem[]>([]);

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const hasInstitution = Boolean(user?.tenant_id);
  const refreshSeq = useRef(0);
  const projIdRef = useRef<string | null>(null);
  const propIdRef = useRef<string | null>(null);
  const awardIdRef = useRef<string | null>(null);
  projIdRef.current = selectedProjectDetail?.project?.id ?? null;
  propIdRef.current = selectedProposalDetail?.proposal?.id ?? null;
  awardIdRef.current = selectedAwardDetail?.award?.id ?? null;

  useEffect(() => {
    refreshSeq.current += 1;
    setBusy(false);
    setErrorMsg(null);
    setStatusMsg(null);
    setDepartments([]);
    setAcademicOptions({ programs: [], terms: [] });
    setCandidates([]);
    setProjects([]);
    setProjectFilters({ status: "", department_id: "", search: "" });
    setSelectedProjectDetail(null);
    setSelectedTeamMembers([]);
    setProposals([]);
    setSelectedProposalDetail(null);
    setAwards([]);
    setSelectedAwardDetail(null);
    setMilestones([]);
    setPublications([]);
    setReports(null);
    setAuditEvents([]);
    projIdRef.current = null;
    propIdRef.current = null;
    awardIdRef.current = null;
  }, [contextKey]);

  useEffect(() => {
    const firstTab = availableTabs[0];
    if (firstTab && !availableTabs.some((t) => t.id === activeTab)) {
      setActiveTab(firstTab.id);
    }
  }, [availableTabs, activeTab]);

  const loadWorkspace = useCallback(async () => {
    const seq = ++refreshSeq.current;
    const expectedScope = contextKey;
    if (!hasInstitution || !hasAnyAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setErrorMsg(null);
    try {
      const tasks: Promise<void>[] = [
        fetchResearchDepartments().then((d) => {
          if (seq === refreshSeq.current && scopeKeyRef.current === expectedScope) setDepartments(d);
        }),
        fetchResearchAcademicOptions().then((opts) => {
          if (seq === refreshSeq.current) setAcademicOptions(opts);
        }),
      ];

      if (canCreateProjects || canManageTeam || canReviewProposals) {
        tasks.push(
          fetchResearchParticipantCandidates({ limit: 100 }).then((c) => {
            if (seq === refreshSeq.current) setCandidates(c);
          })
        );
      }

      if (canViewProjects) {
        tasks.push(
          fetchResearchProjects({
            status: (projectFilters.status || undefined) as ResearchProjectStatus | undefined,
            department_id: projectFilters.department_id || undefined,
            search: projectFilters.search || undefined,
            limit: 100,
          }).then(async (res) => {
            if (seq !== refreshSeq.current) return;
            setProjects(res.items);
            const cur = projIdRef.current;
            const targetId =
              cur && res.items.some((p) => p.id === cur) ? cur : (res.items[0]?.id ?? null);
            if (targetId) {
              const det = await fetchResearchProjectDetail(targetId);
              if (seq === refreshSeq.current) {
                setSelectedProjectDetail(det);
                setSelectedTeamMembers(det.team_members);
              }
            } else if (seq === refreshSeq.current) {
              setSelectedProjectDetail(null);
              setSelectedTeamMembers([]);
            }
          })
        );
      }

      if (canViewProposals) {
        tasks.push(
          fetchResearchProposals({ limit: 100 }).then(async (res) => {
            if (seq !== refreshSeq.current) return;
            setProposals(res.items);
            const cur = propIdRef.current;
            const targetId =
              cur && res.items.some((p) => p.id === cur) ? cur : (res.items[0]?.id ?? null);
            if (targetId) {
              const det = await fetchResearchProposalDetail(targetId);
              if (seq === refreshSeq.current) setSelectedProposalDetail(det);
            } else if (seq === refreshSeq.current) {
              setSelectedProposalDetail(null);
            }
          })
        );
      }

      if (canViewFunding) {
        tasks.push(
          fetchResearchFundingAwards({ limit: 100 }).then(async (res) => {
            if (seq !== refreshSeq.current) return;
            setAwards(res.items);
            const cur = awardIdRef.current;
            const targetId =
              cur && res.items.some((a) => a.id === cur) ? cur : (res.items[0]?.id ?? null);
            if (targetId) {
              const det = await fetchResearchFundingAwardDetail(targetId);
              if (seq === refreshSeq.current) setSelectedAwardDetail(det);
            } else if (seq === refreshSeq.current) {
              setSelectedAwardDetail(null);
            }
          })
        );
      }

      if (canViewMilestones) {
        tasks.push(
          fetchResearchMilestones({ limit: 100 }).then((res) => {
            if (seq === refreshSeq.current) setMilestones(res.items);
          })
        );
      }

      if (canViewPublications) {
        tasks.push(
          fetchResearchPublications({ limit: 100 }).then((res) => {
            if (seq === refreshSeq.current) setPublications(res.items);
          })
        );
      }

      if (canViewReports) {
        tasks.push(
          fetchResearchReports().then((r) => {
            if (seq === refreshSeq.current) setReports(r);
          })
        );
      }

      if (canViewAudit) {
        tasks.push(
          fetchResearchAuditEvents({ limit: 30 }).then((a) => {
            if (seq === refreshSeq.current) setAuditEvents(a.items);
          })
        );
      }

      await Promise.all(tasks);
    } catch (err) {
      if (seq === refreshSeq.current) {
        setErrorMsg(formatResearchApiError(err, "Unable to load Research workspace data."));
      }
    } finally {
      if (seq === refreshSeq.current) setLoading(false);
    }
  }, [
    contextKey,
    hasInstitution,
    hasAnyAccess,
    canCreateProjects,
    canManageTeam,
    canReviewProposals,
    canViewProjects,
    canViewProposals,
    canViewFunding,
    canViewMilestones,
    canViewPublications,
    canViewReports,
    canViewAudit,
    projectFilters.status,
    projectFilters.department_id,
    projectFilters.search,
  ]);

  useEffect(() => {
    void loadWorkspace();
  }, [loadWorkspace]);

  const runAction = async (fn: () => Promise<void>, successMessage: string) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await fn();
      setStatusMsg(successMessage);
      await loadWorkspace();
    } catch (err) {
      setErrorMsg(formatResearchApiError(err, "Research action failed."));
    } finally {
      setBusy(false);
    }
  };

  if (!user) {
    return (
      <AccessDeniedState
        title="Sign in required"
        detail="Sign in to access Research & Institutional Development."
      />
    );
  }

  if (!hasInstitution) {
    return (
      <EmptyState
        title="No Active Institution Selected"
        description="Select an active university in the System Bar to access Research & Institutional Development."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Research Workspace Access Not Granted"
        detail="Your active institutional role does not include Research & Institutional Development permissions."
        requiredPermission="research.project.view | research.funding.view"
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold">Research &amp; Institutional Development</h2>
          <p className="text-[11px] text-[var(--campus-muted)]">
            Tenant-isolated projects, team memberships, proposals, funding awards, milestones, and
            research outputs.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadWorkspace()}
          disabled={loading || busy}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs font-semibold cursor-pointer"
        >
          <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
          Refresh
        </button>
      </div>

      <div role="tablist" aria-label="Research Sections" className="flex flex-wrap gap-1.5">
        {availableTabs.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              role="tab"
              type="button"
              aria-selected={active}
              onClick={() => setActiveTab(tab.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition-colors ${
                active
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] hover:border-[#2864E8]"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {statusMsg && (
        <div
          role="status"
          className="px-3 py-2 rounded-lg border border-emerald-500/35 bg-emerald-500/10 text-xs text-emerald-800 dark:text-emerald-300"
        >
          {statusMsg}
        </div>
      )}

      {errorMsg && <ErrorState detail={errorMsg} onRetry={() => void loadWorkspace()} />}

      {loading && projects.length === 0 && proposals.length === 0 && awards.length === 0 ? (
        <LoadingState label="Loading Research workspace..." />
      ) : activeTab === "overview" ? (
        <div className="space-y-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Authorized Projects</div>
              <div className="text-lg font-bold">{reports?.summary.total_projects ?? projects.length}</div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Proposals</div>
              <div className="text-lg font-bold">
                {reports?.summary.total_proposals ?? proposals.length}
              </div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Funding Awards</div>
              <div className="text-lg font-bold">
                {reports?.summary.total_funding_awards ?? awards.length}
              </div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Outputs / Milestones</div>
              <div className="text-lg font-bold">
                {publications.length} / {milestones.length}
              </div>
            </div>
          </div>
          {projects.length === 0 && proposals.length === 0 && awards.length === 0 && (
            <EmptyState
              title="Research Workspace Ready"
              description="Use the tabs above to manage authorized projects, proposals, funding awards, milestones, and outputs."
            />
          )}
        </div>
      ) : activeTab === "projects" ? (
        <ResearchProjectsView
          projects={projects}
          selectedDetail={selectedProjectDetail}
          departments={departments}
          academicOptions={academicOptions}
          candidates={candidates}
          filters={projectFilters}
          onFilterChange={setProjectFilters}
          onSelectProject={async (id) => {
            const det = await fetchResearchProjectDetail(id);
            setSelectedProjectDetail(det);
            setSelectedTeamMembers(det.team_members);
          }}
          onCreateProject={async (payload) => {
            await runAction(async () => {
              const det = await createResearchProject(payload);
              setSelectedProjectDetail(det);
              setSelectedTeamMembers(det.team_members);
            }, "Research project saved as draft.");
          }}
          onTransitionStatus={async (id, payload) => {
            await runAction(async () => {
              const det = await transitionResearchProjectStatus(id, payload);
              setSelectedProjectDetail(det);
              setSelectedTeamMembers(det.team_members);
            }, `Project transitioned to ${payload.status}.`);
          }}
          canCreate={canCreateProjects}
          canManage={canManageProjects}
          isStudentView={isStudentView}
          busy={busy}
        />
      ) : activeTab === "team" ? (
        <ResearchTeamView
          projects={projects}
          selectedProjectId={selectedProjectDetail?.project.id ?? projects[0]?.id ?? ""}
          onSelectProjectId={async (pid) => {
            const det = await fetchResearchProjectDetail(pid);
            setSelectedProjectDetail(det);
            setSelectedTeamMembers(det.team_members);
          }}
          teamMembers={selectedTeamMembers}
          candidates={candidates}
          canManageTeam={canManageTeam}
          onAddTeamMember={async (pid, payload) => {
            await runAction(async () => {
              await addResearchTeamMember(pid, payload);
            }, "Team member added to research project.");
          }}
          onDeactivateMember={async (pid, mid) => {
            await runAction(async () => {
              await updateResearchTeamMember(pid, mid, { is_active: false });
            }, "Team membership deactivated.");
          }}
          busy={busy}
        />
      ) : activeTab === "proposals" ? (
        <ResearchProposalsView
          proposals={proposals}
          selectedDetail={selectedProposalDetail}
          departments={departments}
          projects={projects}
          candidates={candidates}
          canSubmit={canSubmitProposals}
          canReview={canReviewProposals}
          canDecide={canDecideProposals}
          isStudentView={isStudentView}
          onSelectProposal={async (id) => {
            const det = await fetchResearchProposalDetail(id);
            setSelectedProposalDetail(det);
          }}
          onCreateProposal={async (payload) => {
            await runAction(async () => {
              const det = await createResearchProposal(payload);
              setSelectedProposalDetail(det);
            }, "Draft proposal created.");
          }}
          onSubmitProposal={async (id) => {
            await runAction(async () => {
              const det = await submitResearchProposal(id);
              setSelectedProposalDetail(det);
            }, "Proposal submitted for review.");
          }}
          onReviseProposal={async (id, reason) => {
            await runAction(async () => {
              const det = await reviseResearchProposal(id, reason);
              setSelectedProposalDetail(det);
            }, "New draft revision created.");
          }}
          onAssignReviewer={async (id, payload) => {
            await runAction(async () => {
              const det = await assignResearchProposalReviewer(id, payload);
              setSelectedProposalDetail(det);
            }, "Reviewer assigned to proposal.");
          }}
          onRecordReviewNote={async (id, payload) => {
            await runAction(async () => {
              const det = await recordResearchProposalReviewNote(id, payload);
              setSelectedProposalDetail(det);
            }, "Review feedback saved.");
          }}
          onDecideProposal={async (id, payload) => {
            await runAction(async () => {
              const det = await decideResearchProposal(id, payload);
              setSelectedProposalDetail(det);
            }, `Proposal marked ${payload.decision}.`);
          }}
          busy={busy}
        />
      ) : activeTab === "funding" ? (
        <ResearchFundingView
          awards={awards}
          selectedAwardDetail={selectedAwardDetail}
          projects={projects}
          proposals={proposals}
          canManageFunding={canManageFunding}
          onSelectAward={async (id) => {
            const det = await fetchResearchFundingAwardDetail(id);
            setSelectedAwardDetail(det);
          }}
          onCreateAward={async (payload) => {
            await runAction(async () => {
              const det = await createResearchFundingAward(payload);
              setSelectedAwardDetail(det);
            }, "Funding award recorded.");
          }}
          onCreateAllocation={async (awardId, payload) => {
            await runAction(async () => {
              await createResearchFundingAllocation(awardId, payload);
            }, "Budget head allocated.");
          }}
          busy={busy}
        />
      ) : activeTab === "milestones" ? (
        <ResearchMilestonesView
          milestones={milestones}
          projects={projects}
          canManageMilestones={canManageMilestones}
          canSubmitMilestones={canSubmitMilestones}
          onCreateMilestone={async (payload) => {
            await runAction(async () => {
              await createResearchMilestone(payload);
            }, "Project milestone created.");
          }}
          onSubmitDeliverable={async (id, payload) => {
            await runAction(async () => {
              await submitResearchMilestoneDeliverable(id, payload);
            }, "Deliverable submitted for review.");
          }}
          onReviewMilestone={async (id, payload) => {
            await runAction(async () => {
              await reviewResearchMilestone(id, payload);
            }, `Milestone deliverable ${payload.decision}.`);
          }}
          busy={busy}
        />
      ) : activeTab === "publications" ? (
        <ResearchPublicationsView
          publications={publications}
          departments={departments}
          projects={projects}
          canManagePublications={canManagePublications}
          canVerifyPublications={canVerifyPublications}
          isStudentView={isStudentView}
          onCreatePublication={async (payload) => {
            await runAction(async () => {
              await createResearchPublication(payload);
            }, "Research output registered for verification.");
          }}
          onVerifyPublication={async (id, payload) => {
            await runAction(async () => {
              await verifyResearchPublication(id, payload);
            }, `Output marked ${payload.verification_status}.`);
          }}
          busy={busy}
        />
      ) : (
        <ResearchReportsView
          reports={reports}
          auditEvents={auditEvents}
          canViewAudit={canViewAudit}
        />
      )}
    </div>
  );
}
