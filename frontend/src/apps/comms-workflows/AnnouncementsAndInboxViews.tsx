"use client";

import React, { useEffect, useState } from "react";
import { CheckCircle2, Bell, Megaphone, SlidersHorizontal, Archive, Send } from "lucide-react";
import {
  AnnouncementAudienceScope,
  AnnouncementCategory,
  AnnouncementItem,
  AnnouncementPriority,
  CwfContextOptionsResponse,
  NotificationDigestMode,
  NotificationItem,
  NotificationPreferenceResponse,
} from "@/types/api";

interface AnnouncementsTabProps {
  announcements: AnnouncementItem[];
  contextOptions: CwfContextOptionsResponse | null;
  canManage: boolean;
  canPublish: boolean;
  canTargetAudience: boolean;
  isInstitutionWideManager: boolean;
  busy: boolean;
  onCreateAnnouncement: (payload: {
    title: string;
    summary?: string | null;
    body: string;
    internal_notes?: string | null;
    category: AnnouncementCategory;
    priority: AnnouncementPriority;
    audience_scope: AnnouncementAudienceScope;
    department_id?: string | null;
    program_id?: string | null;
    requires_approval?: boolean;
    requires_acknowledgement?: boolean;
    is_mandatory?: boolean;
    audiences?: Array<{
      target_type: "all_institution" | "department" | "role" | "program";
      department_id?: string | null;
      role_key?: string | null;
      program_id?: string | null;
    }>;
  }) => Promise<boolean>;
  onSubmitAnnouncement: (id: string) => Promise<void>;
  onDecideAnnouncement: (id: string, decision: "approved" | "rejected", comment: string) => Promise<void>;
  onPublishAnnouncement: (id: string) => Promise<void>;
  onArchiveAnnouncement: (id: string, reason: string) => Promise<void>;
  onAcknowledgeAnnouncement: (id: string, note: string) => Promise<void>;
}

export function AnnouncementsTabView({
  announcements,
  contextOptions,
  canManage,
  canPublish,
  isInstitutionWideManager,
  busy,
  onCreateAnnouncement,
  onSubmitAnnouncement,
  onDecideAnnouncement,
  onPublishAnnouncement,
  onArchiveAnnouncement,
  onAcknowledgeAnnouncement,
}: AnnouncementsTabProps) {
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [body, setBody] = useState("");
  const [internalNotes, setInternalNotes] = useState("");
  const [category, setCategory] = useState<AnnouncementCategory>("general");
  const [priority, setPriority] = useState<AnnouncementPriority>("normal");
  const [audienceScope, setAudienceScope] = useState<AnnouncementAudienceScope>(
    isInstitutionWideManager ? "institution" : "department"
  );
  const [departmentId, setDepartmentId] = useState(
    contextOptions?.departments[0]?.id ?? ""
  );
  const [targetRole, setTargetRole] = useState("");
  const [requiresApproval, setRequiresApproval] = useState(false);
  const [requiresAck, setRequiresAck] = useState(false);
  const [isMandatory, setIsMandatory] = useState(false);
  const [reviewComment, setReviewComment] = useState<Record<string, string>>({});
  const [ackNotes, setAckNotes] = useState<Record<string, string>>({});

  async function handleSubmitCreate(e: React.FormEvent) {
    e.preventDefault();
    const chosenDept =
      audienceScope === "department"
        ? departmentId || contextOptions?.departments[0]?.id || null
        : departmentId || null;

    const audiences: Array<{
      target_type: "all_institution" | "department" | "role" | "program";
      department_id?: string | null;
      role_key?: string | null;
    }> = [];
    if (audienceScope === "institution") {
      audiences.push({ target_type: "all_institution" });
    } else if (audienceScope === "department" && chosenDept) {
      audiences.push({ target_type: "department", department_id: chosenDept });
    } else if (audienceScope === "role" && targetRole) {
      audiences.push({ target_type: "role", role_key: targetRole });
    }

    const ok = await onCreateAnnouncement({
      title,
      summary: summary || null,
      body,
      internal_notes: internalNotes || null,
      category,
      priority,
      audience_scope: audienceScope,
      department_id: chosenDept,
      requires_approval: requiresApproval,
      requires_acknowledgement: requiresAck,
      is_mandatory: isMandatory,
      audiences,
    });
    if (ok) {
      setTitle("");
      setSummary("");
      setBody("");
      setInternalNotes("");
      setShowCreate(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-bold flex items-center gap-1.5">
            <Megaphone className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Institutional Announcements & Circulars
          </h2>
          <p className="text-xs text-[var(--campus-muted)]">
            Audience-scoped notices with approval gating, read tracking, and acknowledgements.
          </p>
        </div>
        {canManage && (
          <button
            type="button"
            onClick={() => setShowCreate((v) => !v)}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer"
          >
            {showCreate ? "Close Composer" : "New Announcement"}
          </button>
        )}
      </div>

      {showCreate && canManage && (
        <form
          onSubmit={handleSubmitCreate}
          className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
        >
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="ann-title" className="block text-[11px] font-semibold mb-1">
                Announcement Title
              </label>
              <input
                id="ann-title"
                required
                minLength={3}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g., End-Semester Examination Schedule"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="ann-summary" className="block text-[11px] font-semibold mb-1">
                Short Summary
              </label>
              <input
                id="ann-summary"
                value={summary}
                onChange={(e) => setSummary(e.target.value)}
                placeholder="Optional brief summary"
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              />
            </div>
            <div>
              <label htmlFor="ann-category" className="block text-[11px] font-semibold mb-1">
                Category
              </label>
              <select
                id="ann-category"
                value={category}
                onChange={(e) => setCategory(e.target.value as AnnouncementCategory)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="general">General</option>
                <option value="academic">Academic</option>
                <option value="examination">Examination</option>
                <option value="finance">Finance</option>
                <option value="placement">Placement</option>
                <option value="student_services">Student Services</option>
                <option value="research">Research</option>
                <option value="governance">Governance</option>
                <option value="emergency">Emergency</option>
              </select>
            </div>
            <div>
              <label htmlFor="ann-priority" className="block text-[11px] font-semibold mb-1">
                Priority
              </label>
              <select
                id="ann-priority"
                value={priority}
                onChange={(e) => setPriority(e.target.value as AnnouncementPriority)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                <option value="low">Low</option>
                <option value="normal">Normal</option>
                <option value="high">High</option>
                <option value="urgent">Urgent</option>
              </select>
            </div>
            <div>
              <label htmlFor="ann-scope" className="block text-[11px] font-semibold mb-1">
                Audience Scope
              </label>
              <select
                id="ann-scope"
                value={audienceScope}
                onChange={(e) => setAudienceScope(e.target.value as AnnouncementAudienceScope)}
                className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
              >
                {isInstitutionWideManager && <option value="institution">Institution-Wide</option>}
                <option value="department">Specific Department</option>
                <option value="role">Specific Role</option>
              </select>
            </div>
            {audienceScope === "department" && (
              <div>
                <label htmlFor="ann-dept" className="block text-[11px] font-semibold mb-1">
                  Target Department
                </label>
                <select
                  id="ann-dept"
                  value={departmentId}
                  onChange={(e) => setDepartmentId(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                >
                  <option value="">Select Department</option>
                  {contextOptions?.departments.map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.code} — {d.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {audienceScope === "role" && (
              <div>
                <label htmlFor="ann-role" className="block text-[11px] font-semibold mb-1">
                  Target Role
                </label>
                <select
                  id="ann-role"
                  value={targetRole}
                  onChange={(e) => setTargetRole(e.target.value)}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
                >
                  <option value="">Select Role</option>
                  {contextOptions?.roles.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <div>
            <label htmlFor="ann-body" className="block text-[11px] font-semibold mb-1">
              Announcement Body
            </label>
            <textarea
              id="ann-body"
              required
              minLength={5}
              rows={3}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder="Write the official circular text..."
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>

          <div>
            <label htmlFor="ann-internal-notes" className="block text-[11px] font-semibold mb-1">
              Internal Staff Notes (hidden from students)
            </label>
            <input
              id="ann-internal-notes"
              value={internalNotes}
              onChange={(e) => setInternalNotes(e.target.value)}
              placeholder="Optional internal drafting notes"
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
            />
          </div>

          <div className="flex flex-wrap gap-4 text-xs">
            <label className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={requiresApproval}
                onChange={(e) => setRequiresApproval(e.target.checked)}
              />
              Requires Workflow Approval
            </label>
            <label className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={requiresAck}
                onChange={(e) => setRequiresAck(e.target.checked)}
              />
              Requires Read Acknowledgement
            </label>
            <label className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={isMandatory}
                onChange={(e) => setIsMandatory(e.target.checked)}
              />
              Mandatory Notice
            </label>
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
            >
              Create Draft Announcement
            </button>
          </div>
        </form>
      )}

      {announcements.length === 0 ? (
        <div className="p-6 rounded-xl border border-dashed border-[var(--campus-border)] text-center text-xs text-[var(--campus-muted)]">
          No announcements targeted to your current workspace view.
        </div>
      ) : (
        <div className="space-y-3">
          {announcements.map((ann) => (
            <article
              key={ann.id}
              className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider">
                    <span className="px-1.5 py-0.5 rounded bg-slate-500/15">
                      {ann.announcement_code}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8]">
                      {ann.status}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-600 dark:text-amber-300">
                      {ann.priority} · {ann.category}
                    </span>
                    <span className="px-1.5 py-0.5 rounded bg-purple-500/15 text-purple-600 dark:text-purple-300">
                      scope: {ann.audience_scope}
                    </span>
                    {ann.is_mandatory && (
                      <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500">
                        mandatory
                      </span>
                    )}
                  </div>
                  <h3 className="text-sm font-bold mt-1">{ann.title}</h3>
                  {ann.summary && (
                    <p className="text-xs text-[var(--campus-muted)]">{ann.summary}</p>
                  )}
                </div>

                {(canManage || canPublish) && (
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    Reads: {ann.read_count} · Acks: {ann.acknowledged_count}
                  </div>
                )}
              </div>

              <p className="text-xs whitespace-pre-line">{ann.body}</p>

              {ann.internal_notes && (
                <div className="p-2 rounded-lg bg-amber-500/10 border border-amber-500/20 text-[11px]">
                  <strong>Internal Staff Notes:</strong> {ann.internal_notes}
                </div>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                {canManage && ann.status === "draft" && ann.requires_approval && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onSubmitAnnouncement(ann.id)}
                    className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                  >
                    <Send className="w-3 h-3" aria-hidden="true" />
                    Submit for Approval
                  </button>
                )}

                {canPublish && ann.status === "pending_approval" && (
                  <>
                    <input
                      aria-label={`Review comment for ${ann.announcement_code}`}
                      value={reviewComment[ann.id] ?? ""}
                      onChange={(e) =>
                        setReviewComment((p) => ({ ...p, [ann.id]: e.target.value }))
                      }
                      placeholder="Reviewer comment"
                      className="px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[11px]"
                    />
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        onDecideAnnouncement(ann.id, "approved", reviewComment[ann.id] ?? "")
                      }
                      className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        onDecideAnnouncement(ann.id, "rejected", reviewComment[ann.id] ?? "")
                      }
                      className="px-2.5 py-1 rounded-lg bg-rose-600 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Reject
                    </button>
                  </>
                )}

                {canPublish &&
                  ((ann.requires_approval && ann.status === "approved") ||
                    (!ann.requires_approval &&
                      (ann.status === "draft" || ann.status === "approved"))) && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onPublishAnnouncement(ann.id)}
                      className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white text-[11px] font-semibold cursor-pointer"
                    >
                      Publish Announcement
                    </button>
                  )}

                {canPublish && ann.status === "published" && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onArchiveAnnouncement(ann.id, "Archived by staff")}
                    className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                  >
                    <Archive className="w-3 h-3" aria-hidden="true" />
                    Archive
                  </button>
                )}

                {ann.status === "published" && !ann.my_acknowledged_at && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {ann.requires_acknowledgement && (
                      <input
                        aria-label={`Acknowledgement note for ${ann.announcement_code}`}
                        value={ackNotes[ann.id] ?? ""}
                        onChange={(e) =>
                          setAckNotes((p) => ({ ...p, [ann.id]: e.target.value }))
                        }
                        placeholder="Optional acknowledgement note"
                        className="px-2 py-1 rounded border border-[var(--campus-border)] bg-[var(--campus-surface)] text-[11px]"
                      />
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onAcknowledgeAnnouncement(ann.id, ackNotes[ann.id] ?? "")}
                      className="px-2.5 py-1 rounded-lg bg-[#2864E8]/15 text-[#2864E8] text-[11px] font-semibold inline-flex items-center gap-1 cursor-pointer"
                    >
                      <CheckCircle2 className="w-3 h-3" aria-hidden="true" />
                      {ann.requires_acknowledgement ? "Acknowledge Notice" : "Mark Read"}
                    </button>
                  </div>
                )}

                {ann.my_acknowledged_at && (
                  <span className="text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
                    Acknowledged
                  </span>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}

interface NotificationsTabProps {
  notifications: NotificationItem[];
  unreadCount: number;
  preferences: NotificationPreferenceResponse | null;
  busy: boolean;
  onMarkRead: (id: string) => Promise<void>;
  onMarkAllRead: () => Promise<void>;
  onUpdatePreferences: (payload: {
    announcements_enabled: boolean;
    workflow_tasks_enabled: boolean;
    academics_exams_enabled: boolean;
    finance_enabled: boolean;
    placement_services_enabled: boolean;
    digest_mode: NotificationDigestMode;
  }) => Promise<void>;
}

export function NotificationsTabView({
  notifications,
  unreadCount,
  preferences,
  busy,
  onMarkRead,
  onMarkAllRead,
  onUpdatePreferences,
}: NotificationsTabProps) {
  const [annEnabled, setAnnEnabled] = useState(preferences?.announcements_enabled ?? true);
  const [wfEnabled, setWfEnabled] = useState(preferences?.workflow_tasks_enabled ?? true);
  const [acadEnabled, setAcadEnabled] = useState(preferences?.academics_exams_enabled ?? true);
  const [finEnabled, setFinEnabled] = useState(preferences?.finance_enabled ?? true);
  const [psEnabled, setPsEnabled] = useState(preferences?.placement_services_enabled ?? true);
  const [digestMode, setDigestMode] = useState<NotificationDigestMode>(
    preferences?.digest_mode ?? "immediate"
  );

  useEffect(() => {
    setAnnEnabled(preferences?.announcements_enabled ?? true);
    setWfEnabled(preferences?.workflow_tasks_enabled ?? true);
    setAcadEnabled(preferences?.academics_exams_enabled ?? true);
    setFinEnabled(preferences?.finance_enabled ?? true);
    setPsEnabled(preferences?.placement_services_enabled ?? true);
    setDigestMode(preferences?.digest_mode ?? "immediate");
  }, [preferences]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
      <div className="lg:col-span-2 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-sm font-bold flex items-center gap-1.5">
            <Bell className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            Notification Inbox ({unreadCount} unread)
          </h2>
          {unreadCount > 0 && (
            <button
              type="button"
              disabled={busy}
              onClick={onMarkAllRead}
              className="px-2.5 py-1 rounded-lg border border-[var(--campus-border)] text-[11px] font-semibold cursor-pointer"
            >
              Mark All Read
            </button>
          )}
        </div>

        {notifications.length === 0 ? (
          <div className="p-6 rounded-xl border border-dashed border-[var(--campus-border)] text-center text-xs text-[var(--campus-muted)]">
            Your institutional inbox is clear.
          </div>
        ) : (
          <div className="space-y-2">
            {notifications.map((n) => (
              <div
                key={n.id}
                className={`p-3 rounded-xl border ${
                  n.status === "unread"
                    ? "border-[#2864E8]/50 bg-[#2864E8]/5"
                    : "border-[var(--campus-border)] bg-[var(--campus-canvas)]"
                } flex items-start justify-between gap-3`}
              >
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-bold uppercase">
                    <span className="px-1.5 py-0.5 rounded bg-slate-500/15">{n.category}</span>
                    {n.is_mandatory && (
                      <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-500">
                        Mandatory
                      </span>
                    )}
                    <span className="text-[var(--campus-muted)]">{n.status}</span>
                  </div>
                  <div className="text-xs font-bold">{n.title}</div>
                  <p className="text-xs text-[var(--campus-muted)]">{n.body}</p>
                </div>
                {n.status === "unread" && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onMarkRead(n.id)}
                    className="px-2.5 py-1 rounded-lg bg-[#2864E8] text-white text-[11px] font-semibold shrink-0 cursor-pointer"
                  >
                    Mark Read
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          onUpdatePreferences({
            announcements_enabled: annEnabled,
            workflow_tasks_enabled: wfEnabled,
            academics_exams_enabled: acadEnabled,
            finance_enabled: finEnabled,
            placement_services_enabled: psEnabled,
            digest_mode: digestMode,
          });
        }}
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3 h-fit"
      >
        <h2 className="text-sm font-bold flex items-center gap-1.5">
          <SlidersHorizontal className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
          Notification Preferences
        </h2>
        <p className="text-[11px] text-[var(--campus-muted)]">
          Control optional internal categories. Mandatory security and operational notices are always delivered.
        </p>

        <div className="space-y-2 text-xs">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={annEnabled}
              onChange={(e) => setAnnEnabled(e.target.checked)}
            />
            Announcements
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={wfEnabled}
              onChange={(e) => setWfEnabled(e.target.checked)}
            />
            Workflow Approvals & Tasks
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={acadEnabled}
              onChange={(e) => setAcadEnabled(e.target.checked)}
            />
            Academic & Examinations
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={finEnabled}
              onChange={(e) => setFinEnabled(e.target.checked)}
            />
            Finance & Fee Alerts
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={psEnabled}
              onChange={(e) => setPsEnabled(e.target.checked)}
            />
            Placement & Student Services
          </label>
        </div>

        <div>
          <label htmlFor="pref-digest" className="block text-[11px] font-semibold mb-1">
            Internal Digest Mode
          </label>
          <select
            id="pref-digest"
            value={digestMode}
            onChange={(e) => setDigestMode(e.target.value as NotificationDigestMode)}
            className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] text-xs"
          >
            <option value="immediate">Immediate In-App</option>
            <option value="daily_summary">Daily Summary</option>
            <option value="in_app_only">Inbox Only</option>
          </select>
        </div>

        <button
          type="submit"
          disabled={busy}
          className="w-full px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
        >
          Save Preferences
        </button>
      </form>
    </div>
  );
}
