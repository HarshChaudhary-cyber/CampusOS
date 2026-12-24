"use client";

import React from "react";
import { AlertCircle, Info, Loader2, Inbox, ShieldX } from "lucide-react";

export function DemoBoundaryBanner({ message }: { message: string }) {
  return (
    <div
      role="note"
      className="flex items-start gap-2.5 px-3.5 py-2.5 rounded-xl border border-[#8264E8]/35 bg-[#8264E8]/10 text-xs"
    >
      <Info className="w-4 h-4 text-[#8264E8] shrink-0 mt-0.5" aria-hidden="true" />
      <span>{message}</span>
    </div>
  );
}

export function LoadingState({ label = "Loading CampusOS workspace..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex flex-col items-center justify-center gap-2 p-8 text-center"
    >
      <Loader2 className="w-6 h-6 animate-spin text-[#2864E8]" aria-hidden="true" />
      <p className="text-xs font-medium text-[var(--campus-muted)]">{label}</p>
    </div>
  );
}

export function ErrorState({
  title = "Unable to load view",
  detail,
  onRetry,
}: {
  title?: string;
  detail: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="p-4 rounded-xl border border-rose-500/35 bg-rose-500/10 flex flex-col gap-2"
    >
      <div className="flex items-center gap-2 text-xs font-bold text-rose-600 dark:text-rose-400">
        <AlertCircle className="w-4 h-4 shrink-0" aria-hidden="true" />
        <span>{title}</span>
      </div>
      <p className="text-xs text-[var(--campus-muted)]">{detail}</p>
      {onRetry && (
        <div>
          <button
            type="button"
            onClick={onRetry}
            className="px-3 py-1.5 rounded-lg bg-[#2864E8] text-white text-xs font-semibold cursor-pointer hover:bg-[#1e53c9]"
          >
            Retry
          </button>
        </div>
      )}
    </div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="p-6 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-surface)] text-center flex flex-col items-center gap-2">
      <Inbox className="w-5 h-5 text-[var(--campus-muted)]" aria-hidden="true" />
      <h3 className="text-xs font-bold">{title}</h3>
      <p className="text-xs text-[var(--campus-muted)] max-w-md">{description}</p>
    </div>
  );
}

export function AccessDeniedState({
  title = "Institutional Access Denied",
  detail,
  requiredPermission,
}: {
  title?: string;
  detail: string;
  requiredPermission?: string;
}) {
  return (
    <div
      role="alert"
      className="p-5 rounded-xl border border-amber-500/40 bg-amber-500/10 flex flex-col gap-2"
    >
      <div className="flex items-center gap-2 text-xs font-bold text-amber-700 dark:text-amber-300">
        <ShieldX className="w-4 h-4 shrink-0" aria-hidden="true" />
        <span>{title}</span>
      </div>
      <p className="text-xs text-[var(--campus-muted)]">{detail}</p>
      {requiredPermission && (
        <div className="text-[11px] font-mono text-[var(--campus-muted)]">
          Required permission: {requiredPermission} (enforced by backend RBAC &amp; PostgreSQL RLS)
        </div>
      )}
    </div>
  );
}
