"use client";

import React, { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { KeyRound, LogOut, ShieldCheck, Trash2, AlertCircle, CheckCircle2 } from "lucide-react";
import { useAuth } from "@/components/auth/AuthProvider";
import {
  AuthApiError,
  changeUserPassword,
  fetchUserSessions,
  revokeUserSession,
} from "@/lib/auth-client";
import { SessionSummary } from "@/types/api";
import { LoadingState } from "@/components/ui/StatusStates";

export function AccountSecurityApp() {
  const router = useRouter();
  const { user, setAuthenticatedUser, logout, logoutAll } = useAuth();

  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsError, setSessionsError] = useState<string | null>(null);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwLoading, setPwLoading] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);
  const [pwSuccess, setPwSuccess] = useState<string | null>(null);

  const loadSessions = useCallback(async () => {
    setSessionsLoading(true);
    setSessionsError(null);
    try {
      const data = await fetchUserSessions();
      setSessions(data.items);
    } catch (err) {
      setSessionsError(
        err instanceof AuthApiError ? err.message : "Failed to load active sessions."
      );
    } finally {
      setSessionsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwError(null);
    setPwSuccess(null);

    if (!currentPassword || !newPassword) {
      setPwError("Both current and new password are required.");
      return;
    }
    if (newPassword.length < 12) {
      setPwError("New password must be at least 12 characters.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwError("New password confirmation does not match.");
      return;
    }

    setPwLoading(true);
    try {
      const updatedUser = await changeUserPassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setAuthenticatedUser(updatedUser);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPwSuccess("Password updated. Prior sessions were revoked and this session was rotated.");
      await loadSessions();
    } catch (err) {
      setPwError(err instanceof AuthApiError ? err.message : "Unable to update password.");
    } finally {
      setPwLoading(false);
    }
  };

  const handleRevoke = async (sessionId: string) => {
    setSessionsError(null);
    try {
      await revokeUserSession(sessionId);
      if (user?.active_session_id === sessionId) {
        await logout();
        router.replace("/login");
        return;
      }
      await loadSessions();
    } catch (err) {
      setSessionsError(err instanceof AuthApiError ? err.message : "Failed to revoke session.");
    }
  };

  const handleLogoutCurrent = async () => {
    await logout();
    router.replace("/login");
  };

  const handleLogoutAll = async () => {
    await logoutAll();
    router.replace("/login");
  };

  if (!user) {
    return null;
  }

  return (
    <div className="space-y-4 text-xs">
      {/* Authenticated Identity Summary */}
      <section
        aria-label="Authenticated User Identity"
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-[#2864E8]" aria-hidden="true" />
            <h3 className="font-bold text-sm">{user.full_name}</h3>
          </div>
          <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 font-semibold text-[11px]">
            Status: {user.status}
          </span>
        </div>

        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1">
          <div>
            <dt className="text-[11px] text-[var(--campus-muted)]">Email</dt>
            <dd className="font-semibold">{user.email}</dd>
          </div>
          <div>
            <dt className="text-[11px] text-[var(--campus-muted)]">Institutional Membership</dt>
            <dd className="font-semibold">
              {user.membership_status === "none_assigned"
                ? "None assigned (Global Identity Only)"
                : user.membership_status}
            </dd>
          </div>
        </dl>

        <div className="flex flex-wrap items-center gap-2 pt-2">
          <button
            type="button"
            onClick={handleLogoutCurrent}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#10182B] text-white font-semibold cursor-pointer hover:bg-[#1e2c4a]"
          >
            <LogOut className="w-3.5 h-3.5" aria-hidden="true" />
            Sign Out
          </button>
          <button
            type="button"
            onClick={handleLogoutAll}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-rose-500/40 text-rose-600 dark:text-rose-400 font-semibold cursor-pointer hover:bg-rose-500/10"
          >
            Sign Out All Sessions
          </button>
        </div>
      </section>

      {/* Password Change */}
      <section
        aria-label="Change Password"
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-3"
      >
        <div className="flex items-center gap-2">
          <KeyRound className="w-4 h-4 text-[#8264E8]" aria-hidden="true" />
          <h3 className="font-bold text-xs">Change Password</h3>
        </div>

        {pwError && (
          <div
            role="alert"
            className="p-2.5 rounded-lg border border-rose-500/35 bg-rose-500/10 text-rose-700 dark:text-rose-300 flex items-center gap-2"
          >
            <AlertCircle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>{pwError}</span>
          </div>
        )}

        {pwSuccess && (
          <div
            role="status"
            className="p-2.5 rounded-lg border border-emerald-500/35 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 flex items-center gap-2"
          >
            <CheckCircle2 className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
            <span>{pwSuccess}</span>
          </div>
        )}

        <form onSubmit={handlePasswordChange} className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
          <div>
            <label htmlFor="acct-current-pw" className="block text-[11px] font-semibold mb-1">
              Current Password
            </label>
            <input
              id="acct-current-pw"
              type="password"
              autoComplete="current-password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
            />
          </div>
          <div>
            <label htmlFor="acct-new-pw" className="block text-[11px] font-semibold mb-1">
              New Password (12+ chars)
            </label>
            <input
              id="acct-new-pw"
              type="password"
              autoComplete="new-password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
            />
          </div>
          <div>
            <label htmlFor="acct-confirm-pw" className="block text-[11px] font-semibold mb-1">
              Confirm New Password
            </label>
            <input
              id="acct-confirm-pw"
              type="password"
              autoComplete="new-password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              className="w-full px-2.5 py-1.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)]"
            />
          </div>
          <div className="sm:col-span-3">
            <button
              type="submit"
              disabled={pwLoading}
              className="px-3.5 py-1.5 rounded-lg bg-[#2864E8] text-white font-semibold cursor-pointer disabled:opacity-60 hover:bg-[#1e53c9]"
            >
              {pwLoading ? "Updating..." : "Update Password"}
            </button>
          </div>
        </form>
      </section>

      {/* Active Server-Side Sessions */}
      <section
        aria-label="Active Sessions"
        className="p-4 rounded-xl border border-[var(--campus-border)] bg-[var(--campus-canvas)] space-y-2.5"
      >
        <div className="flex items-center justify-between">
          <h3 className="font-bold text-xs">Active Server-Side Sessions</h3>
          <button
            type="button"
            onClick={() => void loadSessions()}
            className="text-[11px] font-semibold text-[#2864E8] hover:underline cursor-pointer"
          >
            Refresh
          </button>
        </div>

        {sessionsError && (
          <div role="alert" className="text-rose-600 dark:text-rose-400">
            {sessionsError}
          </div>
        )}

        {sessionsLoading ? (
          <LoadingState label="Loading active sessions..." />
        ) : (
          <ul className="space-y-2">
            {sessions.map((s) => (
              <li
                key={s.id}
                className="p-2.5 rounded-lg border border-[var(--campus-border)] bg-[var(--campus-surface)] flex flex-wrap items-center justify-between gap-2"
              >
                <div className="space-y-0.5 min-w-0">
                  <div className="flex items-center gap-2 font-semibold">
                    <span className="truncate">{s.user_agent_summary || "Web Session"}</span>
                    {s.is_current && (
                      <span className="px-1.5 py-0.5 rounded bg-[#2864E8]/15 text-[#2864E8] text-[10px]">
                        Current
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--campus-muted)]">
                    IP Prefix: {s.ip_prefix ?? "unavailable"} · Expires:{" "}
                    {new Date(s.expires_at).toLocaleString()}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => void handleRevoke(s.id)}
                  aria-label={`Revoke session ${s.id}`}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[var(--campus-border)] hover:border-rose-500 hover:text-rose-600 cursor-pointer text-[11px]"
                >
                  <Trash2 className="w-3 h-3" aria-hidden="true" />
                  Revoke
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
