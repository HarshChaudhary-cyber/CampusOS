"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { AuthPolicyResponse, AuthUserResponse } from "@/types/api";
import {
  AuthApiError,
  fetchAuthPolicy,
  fetchCurrentUser,
  logoutAllSessions,
  logoutSession,
} from "@/lib/auth-client";

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  status: AuthStatus;
  user: AuthUserResponse | null;
  policy: AuthPolicyResponse | null;
  authError: string | null;
  refreshAuth: () => Promise<void>;
  setAuthenticatedUser: (user: AuthUserResponse) => void;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthUserResponse | null>(null);
  const [policy, setPolicy] = useState<AuthPolicyResponse | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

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
      } else {
        setUser(null);
        setStatus("unauthenticated");
      }
      return;
    }

    // Fail closed if the session verification endpoint is unreachable or errored.
    setUser(null);
    setStatus("unauthenticated");
    const reason = meResult.reason;
    if (reason instanceof AuthApiError) {
      setAuthError(reason.message);
    } else if (reason instanceof Error) {
      setAuthError(reason.message);
    } else {
      setAuthError("Unable to verify session status.");
    }
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const setAuthenticatedUser = useCallback((nextUser: AuthUserResponse) => {
    setUser(nextUser);
    setStatus("authenticated");
    setAuthError(null);
  }, []);

  const logout = useCallback(async () => {
    try {
      await logoutSession();
    } finally {
      setUser(null);
      setStatus("unauthenticated");
    }
  }, []);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllSessions();
    } finally {
      setUser(null);
      setStatus("unauthenticated");
    }
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      policy,
      authError,
      refreshAuth,
      setAuthenticatedUser,
      logout,
      logoutAll,
    }),
    [status, user, policy, authError, refreshAuth, setAuthenticatedUser, logout, logoutAll]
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
