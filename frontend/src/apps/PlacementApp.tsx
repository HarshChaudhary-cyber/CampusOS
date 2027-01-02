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
import { fetchPrograms } from "@/lib/academics-client";
import {
  createDrive,
  createEmployer,
  createEmployerContact,
  createInterviewStage,
  createMyApplication,
  createOpportunity,
  createPlacementOffer,
  fetchDrives,
  fetchEmployers,
  fetchInterviewStages,
  fetchMyApplications,
  fetchMyEligibility,
  fetchMyInterviews,
  fetchMyOffers,
  fetchMyOutcomes,
  fetchOpportunities,
  fetchPlacementApplications,
  fetchPlacementAuditEvents,
  fetchPlacementInterviews,
  fetchPlacementOffers,
  fetchPlacementOutcomes,
  fetchPlacementSummary,
  formatPlacementApiError,
  respondToMyOffer,
  reviewApplication,
  scheduleInterview,
  submitMyApplication,
  transitionDrive,
  transitionOpportunity,
  updateInterview,
  verifyApplicationEligibility,
  verifyPlacementOutcome,
  withdrawMyApplication,
} from "@/lib/placement-client";
import { PlacementStaffViews } from "@/apps/placement/PlacementStaffViews";
import { PlacementStudentViews } from "@/apps/placement/PlacementStudentViews";
import {
  EmployerItem,
  InterviewStageItem,
  PlacementApplicationItem,
  PlacementAuditEventItem,
  PlacementDriveItem,
  PlacementInterviewItem,
  PlacementOfferItem,
  PlacementOpportunityItem,
  PlacementOutcomeItem,
  PlacementSummaryResponse,
  ProgramItem,
} from "@/types/api";

type PlacementTab =
  | "overview"
  | "employers"
  | "opportunities"
  | "drives"
  | "applications"
  | "interviews"
  | "offers"
  | "reports"
  | "student_opportunities"
  | "student_applications"
  | "student_interviews"
  | "student_offers";

interface ConfirmActionState {
  title: string;
  detail: string;
  confirmLabel: string;
  destructive?: boolean;
  run: () => Promise<void>;
}

const STAFF_TABS: PlacementTab[] = [
  "overview",
  "employers",
  "opportunities",
  "drives",
  "applications",
  "interviews",
  "offers",
  "reports",
];

export function PlacementApp() {
  const { user, hasPermission } = useAuth();

  const canViewEmployers = hasPermission("placement.employer.view");
  const canManageEmployers = hasPermission("placement.employer.manage");
  const canViewContacts = hasPermission("placement.employer.contact.view");
  const canViewOpportunities = hasPermission("placement.opportunity.view");
  const canManageOpportunities = hasPermission("placement.opportunity.manage");
  const canViewDrives = hasPermission("placement.drive.view");
  const canManageDrives = hasPermission("placement.drive.manage");
  const canEvaluateElig = hasPermission("placement.eligibility.evaluate");
  const canViewApps = hasPermission("placement.application.view");
  const canReviewApps = hasPermission("placement.application.review");
  const canManageInterviews = hasPermission("placement.interview.manage");
  const canManageOffers = hasPermission("placement.offer.manage");
  const canVerifyOutcomes = hasPermission("placement.outcome.verify");
  const canViewReports = hasPermission("placement.report.view");
  const canViewAudit = hasPermission("audit.view");
  const canViewPrograms = hasPermission("academic.program.view");
  const canSelfView = hasPermission("placement.self.view");
  const canSelfApply = hasPermission("placement.self.apply");

  const isStaffUser =
    canViewEmployers ||
    canViewOpportunities ||
    canViewDrives ||
    canViewApps ||
    canViewReports;
  const hasAnyPlacementAccess = isStaffUser || canSelfView;

  const [activeTab, setActiveTab] = useState<PlacementTab>("overview");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<ConfirmActionState | null>(null);

  const [summary, setSummary] = useState<PlacementSummaryResponse | null>(null);
  const [employers, setEmployers] = useState<EmployerItem[]>([]);
  const [opportunities, setOpportunities] = useState<PlacementOpportunityItem[]>([]);
  const [drives, setDrives] = useState<PlacementDriveItem[]>([]);
  const [applications, setApplications] = useState<PlacementApplicationItem[]>([]);
  const [interviews, setInterviews] = useState<PlacementInterviewItem[]>([]);
  const [offers, setOffers] = useState<PlacementOfferItem[]>([]);
  const [outcomes, setOutcomes] = useState<PlacementOutcomeItem[]>([]);
  const [auditEvents, setAuditEvents] = useState<PlacementAuditEventItem[]>([]);
  const [programs, setPrograms] = useState<ProgramItem[]>([]);
  const [stagesByOpp, setStagesByOpp] = useState<Record<string, InterviewStageItem[]>>({});

  const [myApplications, setMyApplications] = useState<PlacementApplicationItem[]>([]);
  const [myInterviews, setMyInterviews] = useState<PlacementInterviewItem[]>([]);
  const [myOffers, setMyOffers] = useState<PlacementOfferItem[]>([]);
  const [myOutcomes, setMyOutcomes] = useState<PlacementOutcomeItem[]>([]);

  const contextKey = getInstitutionScopeKey(user);
  const scopeKeyRef = useRef(contextKey);
  scopeKeyRef.current = contextKey;
  const seqRef = useRef(0);

  const visibleTabs = useMemo(() => {
    const items: { id: PlacementTab; label: string; visible: boolean }[] = [
      { id: "overview", label: "Overview", visible: isStaffUser },
      { id: "employers", label: "Employers", visible: canViewEmployers },
      {
        id: "opportunities",
        label: "Opportunities",
        visible: isStaffUser && canViewOpportunities,
      },
      { id: "drives", label: "Drives", visible: isStaffUser && canViewDrives },
      { id: "applications", label: "Applications", visible: canViewApps },
      { id: "interviews", label: "Interviews", visible: canViewApps },
      { id: "offers", label: "Offers & Outcomes", visible: canViewApps || canVerifyOutcomes },
      { id: "reports", label: "Reports", visible: canViewReports },
      {
        id: "student_opportunities",
        label: "Opportunities & Eligibility",
        visible: !isStaffUser && canSelfView,
      },
      {
        id: "student_applications",
        label: "My Applications",
        visible: !isStaffUser && canSelfView,
      },
      {
        id: "student_interviews",
        label: "My Interviews",
        visible: !isStaffUser && canSelfView,
      },
      {
        id: "student_offers",
        label: "Offers & Outcomes",
        visible: !isStaffUser && canSelfView,
      },
    ];
    return items.filter((t) => t.visible);
  }, [
    isStaffUser,
    canViewEmployers,
    canViewOpportunities,
    canViewDrives,
    canViewApps,
    canVerifyOutcomes,
    canViewReports,
    canSelfView,
  ]);

  useEffect(() => {
    const firstTab = visibleTabs[0];
    if (firstTab && !visibleTabs.some((t) => t.id === activeTab)) {
      setActiveTab(firstTab.id);
    }
  }, [visibleTabs, activeTab]);

  useEffect(() => {
    seqRef.current += 1;
    setBusy(false);
    setSummary(null);
    setEmployers([]);
    setOpportunities([]);
    setDrives([]);
    setApplications([]);
    setInterviews([]);
    setOffers([]);
    setOutcomes([]);
    setAuditEvents([]);
    setPrograms([]);
    setStagesByOpp({});
    setMyApplications([]);
    setMyInterviews([]);
    setMyOffers([]);
    setMyOutcomes([]);
    setPendingConfirm(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setLoadError(null);
  }, [contextKey]);

  const loadAll = useCallback(async () => {
    const reqId = ++seqRef.current;
    const expectedScope = contextKey;
    if (!user?.tenant_id || !hasAnyPlacementAccess) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setLoadError(null);
    try {
      const jobs: Promise<void>[] = [];
      if (canViewReports) {
        jobs.push(
          fetchPlacementSummary().then((res) => {
            if (reqId === seqRef.current && scopeKeyRef.current === expectedScope) setSummary(res);
          })
        );
        jobs.push(
          fetchPlacementOutcomes({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setOutcomes(r.items);
          })
        );
        if (canViewAudit) {
          jobs.push(
            fetchPlacementAuditEvents({ limit: 40 }).then((r) => {
              if (reqId === seqRef.current) setAuditEvents(r.items);
            })
          );
        }
      }
      if (canViewEmployers) {
        jobs.push(
          fetchEmployers({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setEmployers(r.items);
          })
        );
      }
      if (canViewOpportunities || (!isStaffUser && canSelfView)) {
        jobs.push(
          fetchOpportunities({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setOpportunities(r.items);
          })
        );
      }
      if (canViewDrives || (!isStaffUser && canSelfView)) {
        jobs.push(
          fetchDrives({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setDrives(r.items);
          })
        );
      }
      if (canViewApps) {
        jobs.push(
          fetchPlacementApplications({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setApplications(r.items);
          })
        );
        jobs.push(
          fetchPlacementInterviews({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setInterviews(r.items);
          })
        );
        jobs.push(
          fetchPlacementOffers({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setOffers(r.items);
          })
        );
      }
      if (isStaffUser && canViewPrograms) {
        jobs.push(
          fetchPrograms({ limit: 100 })
            .then((r) => {
              if (reqId === seqRef.current) setPrograms(r.items);
            })
            .catch(() => {})
        );
      }
      if (!isStaffUser && canSelfView) {
        jobs.push(
          fetchMyApplications({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setMyApplications(r.items);
          })
        );
        jobs.push(
          fetchMyInterviews({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setMyInterviews(r.items);
          })
        );
        jobs.push(
          fetchMyOffers({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setMyOffers(r.items);
          })
        );
        jobs.push(
          fetchMyOutcomes({ limit: 50 }).then((r) => {
            if (reqId === seqRef.current) setMyOutcomes(r.items);
          })
        );
      }
      await Promise.all(jobs);
    } catch (err) {
      if (reqId !== seqRef.current) return;
      setLoadError(formatPlacementApiError(err, "Failed to load Placement workspace."));
    } finally {
      if (reqId === seqRef.current) {
        setLoading(false);
      }
    }
  }, [
    contextKey,
    user?.tenant_id,
    hasAnyPlacementAccess,
    isStaffUser,
    canViewReports,
    canViewAudit,
    canViewEmployers,
    canViewOpportunities,
    canViewDrives,
    canViewApps,
    canViewPrograms,
    canSelfView,
  ]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const executeMutation = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const msg = await fn();
      await loadAll();
      setStatusMsg(msg || `${label} completed.`);
    } catch (err) {
      setErrorMsg(formatPlacementApiError(err, `${label} failed.`));
    } finally {
      setBusy(false);
    }
  };

  const runConfirmed = async () => {
    if (!pendingConfirm) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await pendingConfirm.run();
      setPendingConfirm(null);
      await loadAll();
    } catch (err) {
      setPendingConfirm(null);
      setErrorMsg(formatPlacementApiError(err, "Action failed."));
    } finally {
      setBusy(false);
    }
  };

  if (!user?.tenant_id) {
    return (
      <EmptyState
        title="No Active University Selected"
        description="Select an institutional membership in the system bar to access Placement & Career services."
      />
    );
  }

  if (!hasAnyPlacementAccess) {
    return (
      <AccessDeniedState
        title="Placement Workspace Access Restricted"
        detail="Your institutional role does not hold permissions to view or manage Placement & Career records."
      />
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-wider text-[#2864E8]">
            Placement &amp; Career Management (Module 9)
          </p>
          <h2 className="text-base font-bold">
            {user.tenant_name} ({user.tenant_slug})
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Tenant-isolated via PostgreSQL RLS · Role:{" "}
            {user.active_roles.map((r) => r.role_key).join(", ") || "member"}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadAll()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {statusMsg && (
        <div
          role="status"
          className="p-3 rounded-xl border border-emerald-500/40 bg-emerald-500/10 text-xs font-semibold text-emerald-800 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}
      {errorMsg && <ErrorState title="Placement Action Notice" detail={errorMsg} />}

      {pendingConfirm && (
        <div
          role="alertdialog"
          aria-label={pendingConfirm.title}
          className="p-4 rounded-xl border-2 border-[#2864E8]/50 bg-[var(--campus-surface)] space-y-2"
        >
          <p className="text-sm font-bold">{pendingConfirm.title}</p>
          <p className="text-xs text-[var(--campus-muted)]">{pendingConfirm.detail}</p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void runConfirmed()}
              className={`px-3 py-1.5 rounded-lg text-white text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                pendingConfirm.destructive ? "bg-rose-700" : "bg-[#2864E8]"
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

      <nav
        aria-label="Placement Sections"
        role="tablist"
        className="flex flex-wrap gap-1.5 border-b border-[var(--campus-border)] pb-2"
      >
        {visibleTabs.map((t) => {
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveTab(t.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition ${
                active
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] text-[var(--campus-text)] hover:bg-[var(--campus-surface)]"
              }`}
            >
              {t.label}
            </button>
          );
        })}
      </nav>

      {loadError ? (
        <ErrorState
          title="Unable to Load Placement Workspace"
          detail={loadError}
          onRetry={() => void loadAll()}
        />
      ) : loading &&
        employers.length === 0 &&
        opportunities.length === 0 &&
        myApplications.length === 0 ? (
        <LoadingState label="Loading Placement & Career workspace..." />
      ) : STAFF_TABS.includes(activeTab) ? (
        <PlacementStaffViews
          section={activeTab as "overview"}
          busy={busy}
          canManageEmployers={canManageEmployers}
          canViewEmployerContacts={canViewContacts}
          canManageOpportunities={canManageOpportunities}
          canManageDrives={canManageDrives}
          canEvaluateEligibility={canEvaluateElig}
          canReviewApplications={canReviewApps}
          canManageInterviews={canManageInterviews}
          canManageOffers={canManageOffers}
          canVerifyOutcomes={canVerifyOutcomes}
          summary={summary}
          employers={employers}
          opportunities={opportunities}
          drives={drives}
          applications={applications}
          interviews={interviews}
          offers={offers}
          outcomes={outcomes}
          auditEvents={auditEvents}
          programs={programs}
          stagesByOpp={stagesByOpp}
          onLoadStages={(oppId) => {
            void fetchInterviewStages(oppId)
              .then((stgs) => setStagesByOpp((prev) => ({ ...prev, [oppId]: stgs })))
              .catch(() => {});
          }}
          onCreateEmployer={(payload) =>
            void executeMutation("Create employer", async () => {
              const created = await createEmployer(payload);
              return `Created employer ${created.employer_code} (${created.name}).`;
            })
          }
          onCreateContact={(empId, payload) =>
            void executeMutation("Add employer contact", async () => {
              const c = await createEmployerContact(empId, payload);
              return `Added recruiter contact ${c.full_name}.`;
            })
          }
          onCreateOpportunity={(payload) =>
            void executeMutation("Create opportunity", async () => {
              const opp = await createOpportunity(payload);
              return `Created draft opportunity ${opp.opportunity_code} (${opp.title}).`;
            })
          }
          onTransitionOpportunity={(oppId, target) =>
            void executeMutation("Update opportunity status", async () => {
              const opp = await transitionOpportunity(oppId, { target_status: target });
              return `Opportunity ${opp.opportunity_code} is now ${opp.status}.`;
            })
          }
          onCreateDrive={(payload) =>
            void executeMutation("Create placement drive", async () => {
              const drv = await createDrive(payload);
              return `Created draft drive ${drv.drive_code} (${drv.name}).`;
            })
          }
          onTransitionDrive={(driveId, target) =>
            void executeMutation("Update drive status", async () => {
              const drv = await transitionDrive(driveId, { target_status: target });
              return `Placement drive ${drv.drive_code} is now ${drv.status}.`;
            })
          }
          onVerifyAppEligibility={(appId, eligibility_status, notes) =>
            void executeMutation("Verify eligibility", async () => {
              const app = await verifyApplicationEligibility(appId, { eligibility_status, notes });
              return `Updated ${app.application_number} eligibility to ${app.eligibility_status}.`;
            })
          }
          onReviewApplication={(appId, appNumber, target_status, reason, staffNotes) => {
            setPendingConfirm({
              title: `Confirm ${target_status} for ${appNumber}?`,
              detail: `Updates application ${appNumber} to ${target_status} with reason: "${reason}".`,
              confirmLabel: `Confirm ${target_status}`,
              destructive: target_status === "rejected",
              run: async () => {
                await reviewApplication(appId, {
                  target_status,
                  reason,
                  staff_review_notes: staffNotes || null,
                });
                setStatusMsg(`Application ${appNumber} marked ${target_status}.`);
              },
            });
          }}
          onCreateStage={(payload) =>
            void executeMutation("Create interview stage", async () => {
              const stg = await createInterviewStage(payload);
              const list = await fetchInterviewStages(payload.opportunity_id);
              setStagesByOpp((prev) => ({ ...prev, [payload.opportunity_id]: list }));
              return `Added interview stage ${stg.name}.`;
            })
          }
          onScheduleInterview={(payload) =>
            void executeMutation("Schedule interview", async () => {
              const iv = await scheduleInterview(payload);
              return `Scheduled Stage ${iv.stage_order} interview for ${iv.student_name}.`;
            })
          }
          onUpdateInterview={(ivId, payload) =>
            void executeMutation("Update interview", async () => {
              const iv = await updateInterview(ivId, payload);
              return `Updated interview outcome to ${iv.outcome}.`;
            })
          }
          onCreateOffer={(payload) =>
            void executeMutation("Record employer offer", async () => {
              const off = await createPlacementOffer(payload);
              return `Issued offer ${off.offer_number} for ${off.student_name}.`;
            })
          }
          onVerifyOutcome={(payload) => {
            setPendingConfirm({
              title: "Verify Final Placement Outcome?",
              detail:
                "Marks the student-accepted offer as a verified institutional placement outcome and writes an immutable audit event.",
              confirmLabel: "Confirm Verified Outcome",
              run: async () => {
                const out = await verifyPlacementOutcome(payload);
                setStatusMsg(`Verified outcome ${out.outcome_number} recorded.`);
              },
            });
          }}
        />
      ) : (
        <PlacementStudentViews
          section={
            activeTab === "student_applications"
              ? "my_applications"
              : activeTab === "student_interviews"
                ? "my_interviews"
                : activeTab === "student_offers"
                  ? "my_offers"
                  : "opportunities"
          }
          canApply={canSelfApply}
          busy={busy}
          opportunities={opportunities}
          drives={drives}
          myApplications={myApplications}
          myInterviews={myInterviews}
          myOffers={myOffers}
          myOutcomes={myOutcomes}
          onCheckEligibility={async (oppId, drvId) => {
            try {
              setErrorMsg(null);
              return await fetchMyEligibility(oppId, drvId);
            } catch (err) {
              setErrorMsg(formatPlacementApiError(err, "Unable to evaluate eligibility."));
              return null;
            }
          }}
          onCreateAndSubmit={({ opportunityId, driveId, statement, submitImmediately }) => {
            if (submitImmediately) {
              setPendingConfirm({
                title: "Submit Placement Application?",
                detail:
                  "Submits your application using your verified academic eligibility snapshot.",
                confirmLabel: "Submit Application",
                run: async () => {
                  const created = await createMyApplication({
                    opportunity_id: opportunityId,
                    drive_id: driveId,
                    student_statement: statement || null,
                    submit_immediately: true,
                  });
                  setStatusMsg(`Application ${created.application_number} submitted.`);
                },
              });
            } else {
              void executeMutation("Save draft application", async () => {
                const created = await createMyApplication({
                  opportunity_id: opportunityId,
                  drive_id: driveId,
                  student_statement: statement || null,
                  submit_immediately: false,
                });
                return `Saved draft application ${created.application_number}.`;
              });
            }
          }}
          onSubmitDraft={(appId, appNo) => {
            setPendingConfirm({
              title: `Submit Draft ${appNo}?`,
              detail: "Locks and submits your draft application for placement review.",
              confirmLabel: "Submit Draft",
              run: async () => {
                await submitMyApplication(appId);
                setStatusMsg(`Application ${appNo} submitted.`);
              },
            });
          }}
          onWithdrawApplication={(appId, appNo, reason) => {
            setPendingConfirm({
              title: `Withdraw Application ${appNo}?`,
              detail: "Withdrawing marks this application as terminal for the current cycle.",
              confirmLabel: "Confirm Withdrawal",
              destructive: true,
              run: async () => {
                await withdrawMyApplication(appId, reason);
                setStatusMsg(`Application ${appNo} withdrawn.`);
              },
            });
          }}
          onRespondOffer={(offerId, offerNo, decision, note) => {
            setPendingConfirm({
              title: `${decision === "accepted" ? "Accept" : "Decline"} Offer ${offerNo}?`,
              detail:
                decision === "accepted"
                  ? "Confirms your offer acceptance and reserves the opportunity vacancy."
                  : "Declines this placement offer cleanly.",
              confirmLabel: decision === "accepted" ? "Accept Offer" : "Decline Offer",
              destructive: decision === "declined",
              run: async () => {
                await respondToMyOffer(offerId, { decision, note: note || null });
                setStatusMsg(`Offer ${offerNo} marked as ${decision}.`);
              },
            });
          }}
        />
      )}
    </div>
  );
}
