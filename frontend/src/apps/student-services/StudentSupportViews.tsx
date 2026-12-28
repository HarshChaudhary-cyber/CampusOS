"use client";

import React, { useMemo, useState } from "react";
import { Send, RotateCcw, XCircle } from "lucide-react";
import { EmptyState } from "@/components/ui/StatusStates";
import {
  ServiceCategoryItem,
  ServiceRequestDetailResponse,
  ServiceRequestItem,
  ServiceRequestStatus,
  ServiceStudentPriority,
} from "@/types/api";

export const STATUS_BADGE: Record<ServiceRequestStatus, string> = {
  submitted: "bg-sky-500/15 text-sky-800 dark:text-sky-200",
  triaged: "bg-indigo-500/15 text-indigo-800 dark:text-indigo-200",
  in_progress: "bg-amber-500/15 text-amber-800 dark:text-amber-200",
  waiting_for_student: "bg-purple-500/15 text-purple-800 dark:text-purple-200",
  resolved: "bg-emerald-500/15 text-emerald-800 dark:text-emerald-200",
  closed: "bg-slate-500/15 text-slate-800 dark:text-slate-200",
  withdrawn: "bg-slate-400/20 text-slate-700 dark:text-slate-300",
  cancelled: "bg-rose-500/15 text-rose-800 dark:text-rose-200",
};

export const PRIORITY_BADGE: Record<string, string> = {
  low: "bg-slate-500/10 text-slate-700 dark:text-slate-200",
  normal: "bg-sky-500/10 text-sky-800 dark:text-sky-200",
  high: "bg-amber-500/15 text-amber-800 dark:text-amber-200",
  urgent: "bg-rose-500/15 text-rose-800 dark:text-rose-200",
};

interface StudentSupportViewsProps {
  section: "my_requests" | "submit";
  canCreate: boolean;
  canUpdate: boolean;
  busy: boolean;
  categories: ServiceCategoryItem[];
  myRequests: ServiceRequestItem[];
  selectedDetail: ServiceRequestDetailResponse | null;
  statusFilter: string;
  onStatusFilterChange: (value: string) => void;
  onSelectRequest: (requestId: string) => void;
  onCreateRequest: (payload: {
    category_id: string;
    subject: string;
    description: string;
    priority?: ServiceStudentPriority | null;
  }) => void;
  onSendMessage: (requestId: string, body: string) => void;
  onWithdrawRequest: (requestId: string, requestNumber: string, reason: string) => void;
  onReopenRequest: (requestId: string, requestNumber: string, reason: string) => void;
}

export function StudentSupportViews({
  section,
  canCreate,
  canUpdate,
  busy,
  categories,
  myRequests,
  selectedDetail,
  statusFilter,
  onStatusFilterChange,
  onSelectRequest,
  onCreateRequest,
  onSendMessage,
  onWithdrawRequest,
  onReopenRequest,
}: StudentSupportViewsProps) {
  const activeCategories = useMemo(
    () => categories.filter((c) => c.status === "active"),
    [categories]
  );

  const [categoryId, setCategoryId] = useState("");
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [priority, setPriority] = useState<ServiceStudentPriority>("normal");
  const [replyBody, setReplyBody] = useState("");
  const [actionReason, setActionReason] = useState("");

  const resolvedCategoryId = categoryId || activeCategories[0]?.id || "";

  if (section === "submit") {
    return (
      <div className="glass-panel rounded-xl p-4 space-y-4">
        <div>
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            Submit New Support Request
          </h2>
          <p className="text-xs text-slate-600 dark:text-slate-300">
            Requests route directly to the assigned university department or central student services team.
          </p>
        </div>
        {!canCreate ? (
          <EmptyState
            title="Submission restricted"
            description="Your account can view requests, but does not hold student_service.self.create."
          />
        ) : activeCategories.length === 0 ? (
          <EmptyState
            title="No active service categories"
            description="University support staff have not activated any service categories yet."
          />
        ) : (
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!resolvedCategoryId) return;
              onCreateRequest({
                category_id: resolvedCategoryId,
                subject,
                description,
                priority,
              });
              setSubject("");
              setDescription("");
            }}
          >
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <label className="space-y-1 text-xs">
                <span className="font-medium text-slate-700 dark:text-slate-200">
                  Service Category
                </span>
                <select
                  aria-label="Service Category"
                  value={resolvedCategoryId}
                  onChange={(e) => setCategoryId(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
                >
                  {activeCategories.map((cat) => (
                    <option key={cat.id} value={cat.id}>
                      {cat.name} ({cat.department_name ?? "Central Student Services"})
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1 text-xs">
                <span className="font-medium text-slate-700 dark:text-slate-200">
                  Requested Priority
                </span>
                <select
                  aria-label="Requested Priority"
                  value={priority}
                  onChange={(e) => setPriority(e.target.value as ServiceStudentPriority)}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
                >
                  <option value="low">Low</option>
                  <option value="normal">Normal</option>
                  <option value="high">High</option>
                </select>
              </label>
            </div>
            <label className="block space-y-1 text-xs">
              <span className="font-medium text-slate-700 dark:text-slate-200">Subject</span>
              <input
                aria-label="Subject"
                required
                minLength={3}
                maxLength={200}
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="Concise summary of your request (e.g., Bonafide Certificate Needed)"
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
              />
            </label>
            <label className="block space-y-1 text-xs">
              <span className="font-medium text-slate-700 dark:text-slate-200">Description</span>
              <textarea
                aria-label="Description"
                required
                minLength={10}
                rows={4}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Provide clear institutional context, semester details, or reference numbers..."
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
              />
            </label>
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950"
            >
              <Send className="h-3.5 w-3.5" aria-hidden="true" />
              Send Support Request
            </button>
          </form>
        )}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <div className="glass-panel rounded-xl p-4 space-y-3 lg:col-span-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            My Support Requests ({myRequests.length})
          </h2>
          <select
            aria-label="Filter My Requests by Status"
            value={statusFilter}
            onChange={(e) => onStatusFilterChange(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs dark:border-slate-700 dark:bg-slate-900"
          >
            <option value="">All Statuses</option>
            <option value="submitted">Submitted</option>
            <option value="triaged">Triaged</option>
            <option value="in_progress">In Progress</option>
            <option value="waiting_for_student">Waiting for Student</option>
            <option value="resolved">Resolved</option>
            <option value="closed">Closed</option>
            <option value="withdrawn">Withdrawn</option>
            <option value="cancelled">Cancelled</option>
          </select>
        </div>

        {myRequests.length === 0 ? (
          <EmptyState
            title="No support requests"
            description="Submit a new service request when you need help from university staff."
          />
        ) : (
          <div className="space-y-2">
            {myRequests.map((req) => {
              const isSelected = selectedDetail?.request.id === req.id;
              return (
                <button
                  key={req.id}
                  type="button"
                  onClick={() => onSelectRequest(req.id)}
                  className={`w-full rounded-xl border p-3 text-left transition ${
                    isSelected
                      ? "border-sky-500 bg-sky-500/10"
                      : "border-slate-200/70 bg-white/60 hover:bg-white dark:border-slate-800 dark:bg-slate-900/50"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                      {req.request_number}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${STATUS_BADGE[req.status]}`}
                    >
                      {req.status.replaceAll("_", " ")}
                    </span>
                  </div>
                  <p className="mt-1 text-xs font-semibold text-slate-900 dark:text-slate-100">
                    {req.subject}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-600 dark:text-slate-300">
                    <span>{req.category_name}</span>
                    <span>•</span>
                    <span>{req.assigned_service_team}</span>
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      <div className="glass-panel rounded-xl p-4 space-y-4 lg:col-span-7">
        {!selectedDetail ? (
          <EmptyState
            title="Select a request"
            description="Choose a support request from the list to inspect status history and conversation."
          />
        ) : (
          <>
            <div className="flex flex-wrap items-start justify-between gap-2 border-b border-slate-200/70 pb-3 dark:border-slate-800">
              <div>
                <div className="flex items-center gap-2">
                  <span className="font-mono text-xs font-semibold text-slate-600 dark:text-slate-300">
                    {selectedDetail.request.request_number}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${STATUS_BADGE[selectedDetail.request.status]}`}
                  >
                    {selectedDetail.request.status.replaceAll("_", " ")}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${PRIORITY_BADGE[selectedDetail.request.priority]}`}
                  >
                    {selectedDetail.request.priority}
                  </span>
                </div>
                <h3 className="mt-1 text-sm font-bold text-slate-900 dark:text-slate-100">
                  {selectedDetail.request.subject}
                </h3>
                <p className="mt-0.5 text-xs text-slate-600 dark:text-slate-300">
                  {selectedDetail.request.category_name} • Team:{" "}
                  {selectedDetail.request.assigned_service_team}
                  {selectedDetail.request.assigned_to_name
                    ? ` • Assigned to ${selectedDetail.request.assigned_to_name}`
                    : ""}
                </p>
              </div>
            </div>

            <div className="rounded-lg bg-slate-50 p-3 text-xs text-slate-700 dark:bg-slate-900/70 dark:text-slate-200">
              <p className="font-semibold text-[11px] uppercase tracking-wide text-slate-600 dark:text-slate-300 mb-1">
                Request Description
              </p>
              <p className="whitespace-pre-wrap">{selectedDetail.request.description}</p>
              {selectedDetail.request.resolution_summary ? (
                <div className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
                  <p className="font-semibold text-[11px] uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
                    Resolution Summary
                  </p>
                  <p className="mt-0.5 whitespace-pre-wrap">
                    {selectedDetail.request.resolution_summary}
                  </p>
                </div>
              ) : null}
              {selectedDetail.request.status_reason ? (
                <div className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
                  <p className="font-semibold text-[11px] uppercase tracking-wide text-slate-600 dark:text-slate-300">
                    Latest Status Explanation
                  </p>
                  <p className="mt-0.5 whitespace-pre-wrap">
                    {selectedDetail.request.status_reason}
                  </p>
                </div>
              ) : null}
            </div>

            {selectedDetail.status_history.length > 0 ? (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                  Status Timeline ({selectedDetail.status_history.length})
                </h4>
                <div className="space-y-1 max-h-36 overflow-y-auto pr-1">
                  {selectedDetail.status_history.map((h) => (
                    <div
                      key={h.id}
                      className="rounded-lg border border-slate-200/70 bg-white/60 px-2.5 py-1.5 text-[11px] dark:border-slate-800 dark:bg-slate-900/50"
                    >
                      <span className="font-semibold text-slate-800 dark:text-slate-200">
                        {h.from_status ? `${h.from_status} → ${h.to_status}` : h.to_status}
                      </span>
                      {h.reason ? ` • ${h.reason}` : ""}
                    </div>
                  ))}
                </div>
              </div>
            ) : null}

            <div className="space-y-2">
              <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">
                Public Updates & Messages ({selectedDetail.messages.length})
              </h4>
              {selectedDetail.messages.length === 0 ? (
                <p className="text-xs text-slate-600 dark:text-slate-300">No messages posted yet.</p>
              ) : (
                <div className="space-y-2 max-h-60 overflow-y-auto pr-1">
                  {selectedDetail.messages.map((msg) => (
                    <div
                      key={msg.id}
                      className="rounded-lg border border-slate-200/70 bg-white/70 p-2.5 text-xs dark:border-slate-800 dark:bg-slate-900/60"
                    >
                      <div className="flex items-center justify-between gap-2 text-[11px] text-slate-600 dark:text-slate-300">
                        <span className="font-semibold text-slate-800 dark:text-slate-200">
                          {msg.author_name ?? msg.sender_role} ({msg.sender_role})
                        </span>
                        <span>{new Date(msg.created_at).toLocaleString()}</span>
                      </div>
                      <p className="mt-1 whitespace-pre-wrap text-slate-700 dark:text-slate-200">
                        {msg.body}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {canUpdate && selectedDetail.request.can_student_reply ? (
              <form
                className="space-y-2 border-t border-slate-200/70 pt-3 dark:border-slate-800"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!replyBody.trim()) return;
                  onSendMessage(selectedDetail.request.id, replyBody.trim());
                  setReplyBody("");
                }}
              >
                <label className="block text-xs font-medium text-slate-700 dark:text-slate-200">
                  Reply to Staff
                </label>
                <textarea
                  aria-label="Reply to Staff"
                  rows={2}
                  required
                  value={replyBody}
                  onChange={(e) => setReplyBody(e.target.value)}
                  placeholder="Share additional details or respond to staff questions..."
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs dark:border-slate-700 dark:bg-slate-900"
                />
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950"
                >
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                  Send Reply
                </button>
              </form>
            ) : null}

            {canUpdate &&
            (selectedDetail.request.can_student_withdraw ||
              selectedDetail.request.can_student_reopen) ? (
              <div className="space-y-2 border-t border-slate-200/70 pt-3 dark:border-slate-800">
                <input
                  aria-label="Action reason"
                  value={actionReason}
                  onChange={(e) => setActionReason(e.target.value)}
                  placeholder="Reason (required to reopen resolved ticket, optional to withdraw)"
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs dark:border-slate-700 dark:bg-slate-900"
                />
                <div className="flex flex-wrap gap-2">
                  {selectedDetail.request.can_student_withdraw ? (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        onWithdrawRequest(
                          selectedDetail.request.id,
                          selectedDetail.request.request_number,
                          actionReason.trim()
                        );
                        setActionReason("");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-rose-300 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-100 disabled:opacity-50 dark:border-rose-800 dark:bg-rose-950/50 dark:text-rose-300"
                    >
                      <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                      Withdraw Request
                    </button>
                  ) : null}
                  {selectedDetail.request.can_student_reopen ? (
                    <button
                      type="button"
                      disabled={busy || actionReason.trim().length < 3}
                      onClick={() => {
                        onReopenRequest(
                          selectedDetail.request.id,
                          selectedDetail.request.request_number,
                          actionReason.trim()
                        );
                        setActionReason("");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-300"
                    >
                      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                      Reopen Resolved Request
                    </button>
                  ) : null}
                </div>
              </div>
            ) : null}
          </>
        )}
      </div>
    </div>
  );
}
