"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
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

export function getInstitutionScopeKey(user: AuthUserResponse | null): string {
  return `${user?.id ?? "anon"}:${user?.tenant_id ?? "none"}:${user?.active_membership_id ?? "none"}`;
}

interface AuthContextValue {
  status: AuthStatus;
  user: AuthUserResponse | null;
  memberships: UserMembershipSummary[];
  policy: AuthPolicyResponse | null;
  authError: string | null;
  isSwitchingInstitution: boolean;
  switchError: string | null;
  clearSwitchError: () => void;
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
  const [isSwitchingInstitution, setIsSwitchingInstitution] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const authGenerationRef = useRef(0);
  const pendingSwitchCountRef = useRef(0);
  const switchQueueRef = useRef<Promise<void>>(Promise.resolve());

  const clearSwitchError = useCallback(() => {
    setSwitchError(null);
  }, []);

  const loadMemberships = useCallback(async (expectedGen?: number) => {
    try {
      const items = await fetchMyMemberships();
      if (expectedGen !== undefined && expectedGen !== authGenerationRef.current) {
        return;
      }
      setMemberships(items);
    } catch {
      if (expectedGen !== undefined && expectedGen !== authGenerationRef.current) {
        return;
      }
      setMemberships([]);
    }
  }, []);

  const performRefreshAuth = useCallback(
    async (expectedGen: number) => {
      setAuthError(null);
      const [policyResult, meResult] = await Promise.allSettled([
        fetchAuthPolicy(),
        fetchCurrentUser(),
      ]);

      if (expectedGen !== authGenerationRef.current) {
        return;
      }

      if (policyResult.status === "fulfilled") {
        setPolicy(policyResult.value);
      }

      if (meResult.status === "fulfilled") {
        if (meResult.value) {
          setUser(meResult.value);
          setStatus("authenticated");
          await loadMemberships(expectedGen);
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
    },
    [loadMemberships]
  );

  const refreshAuth = useCallback(async () => {
    const gen = ++authGenerationRef.current;
    await performRefreshAuth(gen);
  }, [performRefreshAuth]);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const setAuthenticatedUser = useCallback(
    (nextUser: AuthUserResponse) => {
      const gen = ++authGenerationRef.current;
      setUser(nextUser);
      setStatus("authenticated");
      setAuthError(null);
      setSwitchError(null);
      void loadMemberships(gen);
    },
    [loadMemberships]
  );

  const runContextMutation = useCallback(
    async (mutation: () => Promise<unknown>, fallbackErrorMessage: string) => {
      const opGen = ++authGenerationRef.current;
      pendingSwitchCountRef.current += 1;
      setIsSwitchingInstitution(true);
      setSwitchError(null);

      const runTask = async () => {
        // Older queued switches skip intermediate refresh work once a newer switch is queued,
        // while serialization preserves backend session ordering.
        if (opGen !== authGenerationRef.current) {
          return;
        }
        await mutation();
        if (opGen !== authGenerationRef.current) {
          return;
        }
        await performRefreshAuth(opGen);
      };

      const queuedTask = switchQueueRef.current.then(runTask, runTask);
      switchQueueRef.current = queuedTask.catch(() => undefined);

      try {
        await queuedTask;
      } catch (err) {
        if (opGen === authGenerationRef.current) {
          const message = err instanceof Error ? err.message : fallbackErrorMessage;
          setSwitchError(message);
        }
        throw err;
      } finally {
        pendingSwitchCountRef.current = Math.max(0, pendingSwitchCountRef.current - 1);
        if (pendingSwitchCountRef.current === 0) {
          setIsSwitchingInstitution(false);
        }
      }
    },
    [performRefreshAuth]
  );

  const selectInstitution = useCallback(
    async (membershipId: string) => {
      await runContextMutation(
        () => selectInstitutionalContext(membershipId),
        "Failed to switch institutional context."
      );
    },
    [runContextMutation]
  );

  const clearInstitution = useCallback(async () => {
    await runContextMutation(
      () => clearInstitutionalContext(),
      "Failed to clear institutional context."
    );
  }, [runContextMutation]);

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
    authGenerationRef.current += 1;
    pendingSwitchCountRef.current = 0;
    setIsSwitchingInstitution(false);
    setSwitchError(null);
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
    authGenerationRef.current += 1;
    pendingSwitchCountRef.current = 0;
    setIsSwitchingInstitution(false);
    setSwitchError(null);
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
      isSwitchingInstitution,
      switchError,
      clearSwitchError,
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
      isSwitchingInstitution,
      switchError,
      clearSwitchError,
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
