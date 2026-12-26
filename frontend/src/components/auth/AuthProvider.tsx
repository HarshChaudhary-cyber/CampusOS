"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  AcceptInvitationResponse,
  AuthPolicyResponse,
  AuthUserResponse,
  UserMembershipSummary,
} from "@/types/api";
import {
  AuthApiError,
  fetchAuthPolicy,
  fetchCurrentUser,
  logoutAllSessions,
  logoutSession,
} from "@/lib/auth-client";
import {
  acceptInvitationToken,
  clearInstitutionalContext,
  fetchMyMemberships,
  selectInstitutionalContext,
} from "@/lib/access-client";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  user: AuthUserResponse | null;
  memberships: UserMembershipSummary[];
  policy: AuthPolicyResponse | null;
  authError: string | null;
  refreshAuth: () => Promise<void>;
  setAuthenticatedUser: (user: AuthUserResponse) => void;
  selectInstitution: (membershipId: string) => Promise<void>;
  clearInstitution: () => Promise<void>;
  acceptInvitation: (token: string) => Promise<AcceptInvitationResponse>;
  hasPermission: (permissionCode: string) => boolean;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthUserResponse | null>(null);
  const [memberships, setMemberships] = useState<UserMembershipSummary[]>([]);
  const [policy, setPolicy] = useState<AuthPolicyResponse | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const loadMemberships = useCallback(async () => {
    try {
      const items = await fetchMyMemberships();
      setMemberships(items);
    } catch {
      setMemberships([]);
    }
  }, []);

  const refreshAuth = useCallback(async () => {
    setAuthError(null);
    const [policyResult, meResult] = await Promise.allSettled([
      fetchAuthPolicy(),
      fetchCurrentUser(),
    ]);

    if (policyResult.status === "fulfilled") {
      setPolicy(policyResult.value);
    }

    if (meResult.status === "fulfilled") {
      if (meResult.value) {
        setUser(meResult.value);
        setStatus("authenticated");
        await loadMemberships();
      } else {
        setUser(null);
        setMemberships([]);
        setStatus("unauthenticated");
      }
      return;
    }

    // Fail closed if the session verification endpoint is unreachable or errored.
    setUser(null);
    setMemberships([]);
    setStatus("unauthenticated");
    const reason = meResult.reason;
    if (reason instanceof AuthApiError) {
      setAuthError(reason.message);
    } else if (reason instanceof Error) {
      setAuthError(reason.message);
    } else {
      setAuthError("Unable to verify session status.");
    }
  }, [loadMemberships]);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const setAuthenticatedUser = useCallback(
    (nextUser: AuthUserResponse) => {
      setUser(nextUser);
      setStatus("authenticated");
      setAuthError(null);
      void loadMemberships();
    },
    [loadMemberships]
  );

  const selectInstitution = useCallback(
    async (membershipId: string) => {
      await selectInstitutionalContext(membershipId);
      await refreshAuth();
    },
    [refreshAuth]
  );

  const clearInstitution = useCallback(async () => {
    await clearInstitutionalContext();
    await refreshAuth();
  }, [refreshAuth]);

  const acceptInvitation = useCallback(
    async (token: string) => {
      const res = await acceptInvitationToken(token);
      await refreshAuth();
      return res;
    },
    [refreshAuth]
  );

  const hasPermission = useCallback(
    (permissionCode: string) => {
      if (!user) return false;
      return (
        user.effective_permissions.includes(permissionCode) ||
        user.platform_permissions.includes(permissionCode)
      );
    },
    [user]
  );

  const logout = useCallback(async () => {
    setStatus("loading");
    try {
      await logoutSession();
    } finally {
      setUser(null);
      setMemberships([]);
      setStatus("unauthenticated");
    }
  }, []);

  const logoutAll = useCallback(async () => {
    setStatus("loading");
    try {
      await logoutAllSessions();
    } finally {
      setUser(null);
      setMemberships([]);
      setStatus("unauthenticated");
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      memberships,
      policy,
      authError,
      refreshAuth,
      setAuthenticatedUser,
      selectInstitution,
      clearInstitution,
      acceptInvitation,
      hasPermission,
      logout,
      logoutAll,
    }),
    [
      status,
      user,
      memberships,
      policy,
      authError,
      refreshAuth,
      setAuthenticatedUser,
      selectInstitution,
      clearInstitution,
      acceptInvitation,
      hasPermission,
      logout,
      logoutAll,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
