"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import {
  AccessDeniedState,
  EmptyState,
  ErrorState,
  LoadingState,
} from "@/components/ui/StatusStates";
import {
  acknowledgeAnnouncement,
  actOnWorkflowTask,
  activateWorkflowDefinition,
  archiveAnnouncement,
  cancelWorkflowInstance,
  createAnnouncement,
  createWorkflowDefinition,
  decideAnnouncement,
  deprecateWorkflowDefinition,
  fetchAnalyticsDashboard,
  fetchAnnouncements,
  fetchCwfContextOptions,
  fetchNotificationPreferences,
  fetchNotifications,
  fetchWorkflowDefinitions,
  fetchWorkflowInstances,
  fetchWorkflowTasks,
  formatCommsApiError,
  markAllNotificationsRead,
  markNotificationRead,
  publishAnnouncement,
  reconcileWorkflowDomainAction,
  resubmitWorkflowInstance,
  submitAnnouncement,
  updateNotificationPreferences,
} from "@/lib/comms-workflows-client";
import {
  AnnouncementsTabView,
  NotificationsTabView,
} from "@/apps/comms-workflows/AnnouncementsAndInboxViews";
import {
  AnalyticsTabView,
  MyTasksTabView,
  WorkflowAdminTabView,
} from "@/apps/comms-workflows/WorkflowsAndAnalyticsViews";
import {
  AnalyticsDashboardResponse,
  AnnouncementItem,
  CwfContextOptionsResponse,
  NotificationItem,
  NotificationPreferenceResponse,
  WorkflowDefinitionItem,
  WorkflowInstanceItem,
  WorkflowTaskItem,
} from "@/types/api";

type CommsTab =
  | "overview"
  | "announcements"
  | "notifications"
  | "tasks"
  | "workflows"
  | "analytics";

export function CommsWorkflowsApp() {
  const { user, hasPermission } = useAuth();

  const canViewAnn = hasPermission("comms.announcement.view");
  const canManageAnn = hasPermission("comms.announcement.manage");
  const canPublishAnn = hasPermission("comms.announcement.publish");
  const canTargetAud = hasPermission("comms.announcement.audience.manage");
  const canViewNotifs = hasPermission("comms.notification.self");
  const canViewWfDefs = hasPermission("workflow.definition.view");
  const canManageWfDefs = hasPermission("workflow.definition.manage");
  const canViewTasks = hasPermission("workflow.task.view");
  const canActTasks = hasPermission("workflow.task.act");
  const canViewAnalytics =
    hasPermission("analytics.institution.view") ||
    hasPermission("analytics.department.view") ||
    hasPermission("analytics.self.view");

  const hasAnyAccess =
    canViewAnn || canViewNotifs || canViewWfDefs || canViewTasks || canViewAnalytics;

  const isInstitutionWideManager = Boolean(
    user?.active_roles.some((r) => r.scope_type === "INSTITUTION")
  );

  const [tab, setTab] = useState<CommsTab>("overview");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const [contextOptions, setContextOptions] = useState<CwfContextOptionsResponse | null>(null);
  const [announcements, setAnnouncements] = useState<AnnouncementItem[]>([]);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [preferences, setPreferences] = useState<NotificationPreferenceResponse | null>(null);
  const [definitions, setDefinitions] = useState<WorkflowDefinitionItem[]>([]);
  const [tasks, setTasks] = useState<WorkflowTaskItem[]>([]);
  const [instances, setInstances] = useState<WorkflowInstanceItem[]>([]);
  const [dashboard, setDashboard] = useState<AnalyticsDashboardResponse | null>(null);
  const [analyticsDept, setAnalyticsDept] = useState("");
  const [analyticsDays, setAnalyticsDays] = useState(90);

  const activeScopeKey = `${user?.id ?? "anon"}:${user?.active_membership_id ?? "none"}`;
  const scopeRef = useRef(activeScopeKey);
  scopeRef.current = activeScopeKey;

  const loadWorkspace = useCallback(
    async (deptFilter = analyticsDept, daysFilter = analyticsDays) => {
      if (!user || !user.tenant_id || !hasAnyAccess) {
        setLoading(false);
        return;
      }
      const reqKey = scopeRef.current;
      setLoading(true);
      setError(null);
      try {
        const [ctxRes, annRes, notifRes, prefRes, defRes, taskRes, instRes, dashRes] =
          await Promise.all([
            fetchCwfContextOptions().catch(() => null),
            canViewAnn ? fetchAnnouncements() : Promise.resolve(null),
            canViewNotifs ? fetchNotifications() : Promise.resolve(null),
            canViewNotifs ? fetchNotificationPreferences() : Promise.resolve(null),
            canViewWfDefs ? fetchWorkflowDefinitions() : Promise.resolve(null),
            canViewTasks ? fetchWorkflowTasks() : Promise.resolve(null),
            canViewTasks || canViewWfDefs
              ? fetchWorkflowInstances()
              : Promise.resolve(null),
            canViewAnalytics
              ? fetchAnalyticsDashboard({
                  department_id: deptFilter || null,
                  window_days: daysFilter,
                })
              : Promise.resolve(null),
          ]);
        if (scopeRef.current !== reqKey) return;
        setContextOptions(ctxRes);
        setAnnouncements(annRes?.items ?? []);
        setNotifications(notifRes?.items ?? []);
        setUnreadCount(notifRes?.unread_count ?? 0);
        setPreferences(prefRes);
        setDefinitions(defRes?.items ?? []);
        setTasks(taskRes?.items ?? []);
        setInstances(instRes?.items ?? []);
        setDashboard(dashRes);
      } catch (err) {
        if (scopeRef.current === reqKey) {
          setError(formatCommsApiError(err, "Unable to load Communication & Analytics workspace."));
        }
      } finally {
        if (scopeRef.current === reqKey) setLoading(false);
      }
    },
    [
      user,
      hasAnyAccess,
      canViewAnn,
      canViewNotifs,
      canViewWfDefs,
      canViewTasks,
      canViewAnalytics,
      analyticsDept,
      analyticsDays,
    ]
  );

  useEffect(() => {
    setAnnouncements([]);
    setNotifications([]);
    setUnreadCount(0);
    setPreferences(null);
    setDefinitions([]);
    setTasks([]);
    setInstances([]);
    setDashboard(null);
    loadWorkspace().catch(() => {});
  }, [activeScopeKey, loadWorkspace]);

  const availableTabs = useMemo(() => {
    const list: Array<{ id: CommsTab; label: string }> = [
      { id: "overview", label: "Overview" },
    ];
    if (canViewAnn) list.push({ id: "announcements", label: "Announcements" });
    if (canViewNotifs) {
      list.push({
        id: "notifications",
        label: unreadCount > 0 ? `Inbox (${unreadCount})` : "Inbox",
      });
    }
    if (canViewTasks) list.push({ id: "tasks", label: "My Tasks" });
    if (canViewWfDefs) list.push({ id: "workflows", label: "Workflow Admin" });
    if (canViewAnalytics) list.push({ id: "analytics", label: "Analytics" });
    return list;
  }, [canViewAnn, canViewNotifs, canViewTasks, canViewWfDefs, canViewAnalytics, unreadCount]);

  if (!user || !user.tenant_id) {
    return (
      <EmptyState
        title="Select an Active Institution"
        description="Choose an institutional membership before opening Communication, Workflows & Analytics."
      />
    );
  }

  if (!hasAnyAccess) {
    return (
      <AccessDeniedState
        title="Communication & Analytics Access Not Granted"
        detail="Your active institutional role does not grant communication, workflow, or analytics permissions."
      />
    );
  }

  if (loading) {
    return <LoadingState label="Loading communication, workflow tasks, and analytics..." />;
  }

  if (error) {
    return <ErrorState detail={error} onRetry={() => loadWorkspace().catch(() => {})} />;
  }

  async function runAction(fn: () => Promise<void>, successMessage: string): Promise<boolean> {
    setBusy(true);
    setBanner(null);
    setError(null);
    try {
      await fn();
      setBanner(successMessage);
      await loadWorkspace();
      return true;
    } catch (err) {
      setError(formatCommsApiError(err, "Operation failed."));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const openTaskCount = tasks.filter(
    (t) => t.status === "pending" || t.status === "escalated"
  ).length;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="tablist" aria-label="Communication, Workflows & Analytics Sections" className="flex flex-wrap gap-1.5">
          {availableTabs.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={tab === item.id}
              onClick={() => setTab(item.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                tab === item.id
                  ? "bg-[#2864E8] text-white"
                  : "border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-[var(--campus-muted)]"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={() => loadWorkspace().catch(() => {})}
          aria-label="Refresh"
          className="px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] text-xs font-semibold inline-flex items-center gap-1 cursor-pointer"
        >
          <RefreshCw className="w-3.5 h-3.5" aria-hidden="true" />
          Refresh
        </button>
      </div>

      {banner && (
        <div
          role="status"
          className="p-2.5 rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-xs font-semibold text-emerald-800 dark:text-emerald-300"
        >
          {banner}
        </div>
      )}

      {tab === "overview" && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Visible Announcements</div>
              <div className="text-lg font-bold mt-0.5">{announcements.length}</div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Unread Notifications</div>
              <div className="text-lg font-bold mt-0.5">{unreadCount}</div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Open Approval Tasks</div>
              <div className="text-lg font-bold mt-0.5">{openTaskCount}</div>
            </div>
            <div className="p-3 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)]">
              <div className="text-[11px] text-[var(--campus-muted)]">Analytics Scope</div>
              <div className="text-lg font-bold mt-0.5 uppercase">
                {dashboard?.scope_mode ?? "N/A"}
              </div>
            </div>
          </div>

          <div className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] text-xs space-y-1">
            <div className="font-bold">Connected Governance, Notifications & Analytics</div>
            <p className="text-[var(--campus-muted)]">
              Audience-scoped circulars, deduplicated internal notifications, maker-checker approval
              workflows integrated with CampusOS modules, and SQL-authorized operational dashboards.
            </p>
          </div>
        </div>
      )}

      {tab === "announcements" && canViewAnn && (
        <AnnouncementsTabView
          announcements={announcements}
          contextOptions={contextOptions}
          canManage={canManageAnn}
          canPublish={canPublishAnn}
          canTargetAudience={canTargetAud}
          isInstitutionWideManager={isInstitutionWideManager}
          busy={busy}
          onCreateAnnouncement={async (payload) =>
            runAction(
              async () => {
                await createAnnouncement(payload);
              },
              "Draft announcement created."
            )
          }
          onSubmitAnnouncement={async (id) => {
            await runAction(async () => {
              await submitAnnouncement(id);
            }, "Announcement submitted for approval.");
          }}
          onDecideAnnouncement={async (id, decision, comment) => {
            await runAction(async () => {
              await decideAnnouncement(id, decision, comment);
            }, `Announcement ${decision}.`);
          }}
          onPublishAnnouncement={async (id) => {
            await runAction(async () => {
              await publishAnnouncement(id, { dispatch_notifications: true });
            }, "Announcement published to targeted audience.");
          }}
          onArchiveAnnouncement={async (id, reason) => {
            await runAction(async () => {
              await archiveAnnouncement(id, reason);
            }, "Announcement archived.");
          }}
          onAcknowledgeAnnouncement={async (id, note) => {
            await runAction(async () => {
              await acknowledgeAnnouncement(id, note);
            }, "Announcement receipt recorded.");
          }}
        />
      )}

      {tab === "notifications" && canViewNotifs && (
        <NotificationsTabView
          notifications={notifications}
          unreadCount={unreadCount}
          preferences={preferences}
          busy={busy}
          onMarkRead={async (id) => {
            await runAction(async () => {
              await markNotificationRead(id);
            }, "Notification marked read.");
          }}
          onMarkAllRead={async () => {
            await runAction(async () => {
              await markAllNotificationsRead();
            }, "All notifications marked read.");
          }}
          onUpdatePreferences={async (payload) => {
            await runAction(async () => {
              await updateNotificationPreferences(payload);
            }, "Notification preferences saved.");
          }}
        />
      )}

      {tab === "tasks" && canViewTasks && (
        <MyTasksTabView
          currentUserId={user.id}
          tasks={tasks}
          instances={instances}
          canAct={canActTasks}
          busy={busy}
          onActTask={async (id, action, comment) => {
            await runAction(async () => {
              await actOnWorkflowTask(id, { action, comment });
            }, `Workflow task action '${action}' recorded.`);
          }}
          onResubmitInstance={async (id, comment) => {
            await runAction(async () => {
              await resubmitWorkflowInstance(id, comment);
            }, "Workflow instance resubmitted.");
          }}
          onCancelInstance={async (id, reason) => {
            await runAction(async () => {
              await cancelWorkflowInstance(id, reason);
            }, "Workflow instance cancelled.");
          }}
          onReconcileDomainAction={async (id, action) => {
            await runAction(async () => {
              await reconcileWorkflowDomainAction(id, { action });
            }, `Workflow domain action '${action}' reconciled.`);
          }}
        />
      )}

      {tab === "workflows" && canViewWfDefs && (
        <WorkflowAdminTabView
          definitions={definitions}
          contextOptions={contextOptions}
          canManageDefinitions={canManageWfDefs}
          busy={busy}
          onCreateDefinition={async (payload) =>
            runAction(
              async () => {
                await createWorkflowDefinition(payload);
              },
              "Workflow definition draft version created."
            )
          }
          onActivateDefinition={async (id) => {
            await runAction(async () => {
              await activateWorkflowDefinition(id);
            }, "Workflow definition version activated.");
          }}
          onDeprecateDefinition={async (id) => {
            await runAction(async () => {
              await deprecateWorkflowDefinition(id);
            }, "Workflow definition deprecated.");
          }}
        />
      )}

      {tab === "analytics" && canViewAnalytics && (
        <AnalyticsTabView
          dashboard={dashboard}
          contextOptions={contextOptions}
          selectedDepartmentId={analyticsDept}
          windowDays={analyticsDays}
          onChangeFilter={(dept, days) => {
            setAnalyticsDept(dept);
            setAnalyticsDays(days);
            loadWorkspace(dept, days).catch(() => {});
          }}
        />
      )}
    </div>
  );
}
