import { getApiBaseUrl } from "@/lib/api-client";
import {
  AuthPolicyResponse,
  AuthStatusMessage,
  AuthUserResponse,
  ChangePasswordPayload,
  LoginPayload,
  RegisterPayload,
  SessionsListResponse,
} from "@/types/api";

const CSRF_COOKIE_NAME = "campusos_csrf";

export class AuthApiError extends Error {
  status: number;
  code: string | null;

  constructor(message: string, status: number, code: string | null = null) {
    super(message);
    this.name = "AuthApiError";
    this.status = status;
    this.code = code;
  }
}

export function getCsrfTokenFromCookie(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const cookies = document.cookie ? document.cookie.split(";") : [];
  for (const rawCookie of cookies) {
    const trimmed = rawCookie.trim();
    if (!trimmed) continue;
    const eqIndex = trimmed.indexOf("=");
    if (eqIndex <= 0) continue;
    const name = trimmed.slice(0, eqIndex).trim();
    if (name === CSRF_COOKIE_NAME) {
      return decodeURIComponent(trimmed.slice(eqIndex + 1));
    }
  }
  return null;
}

function extractErrorMessage(body: unknown, fallback: string): { message: string; code: string | null } {
  if (!body || typeof body !== "object") {
    return { message: fallback, code: null };
  }
  const record = body as Record<string, unknown>;
  const code = typeof record.error_code === "string" ? record.error_code : null;

  if (typeof record.detail === "string" && record.detail.trim()) {
    return { message: record.detail, code };
  }
  if (Array.isArray(record.detail) && record.detail.length > 0) {
    const first = record.detail[0] as Record<string, unknown> | undefined;
    if (first && typeof first.msg === "string") {
      return { message: first.msg, code };
    }
  }
  if (typeof record.message === "string" && record.message.trim()) {
    return { message: record.message, code };
  }
  return { message: fallback, code };
}

async function authFetch<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
    body?: unknown;
    requireCsrf?: boolean;
  } = {}
): Promise<T> {
  const { method = "GET", body, requireCsrf = false } = options;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (requireCsrf) {
    const csrfToken = getCsrfTokenFromCookie();
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
  }

  let response: Response;
  try {
    response = await fetch(`${getApiBaseUrl()}${path}`, {
      method,
      headers,
      credentials: "include",
      cache: "no-store",
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    const detail = err instanceof Error ? err.message : "Network error";
    throw new AuthApiError(
      `Unable to reach CampusOS authentication service (${detail}).`,
      0,
      "SERVICE_UNREACHABLE"
    );
  }

  let parsedBody: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      parsedBody = JSON.parse(text);
    } catch {
      parsedBody = null;
    }
  }

  if (!response.ok) {
    const { message, code } = extractErrorMessage(
      parsedBody,
      `Authentication request failed with status ${response.status}.`
    );
    throw new AuthApiError(message, response.status, code);
  }

  return parsedBody as T;
}

export async function apiRequest<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
    body?: unknown;
    requireCsrf?: boolean;
  } = {}
): Promise<T> {
  return authFetch<T>(path, options);
}

export async function fetchAuthPolicy(): Promise<AuthPolicyResponse> {
  return authFetch<AuthPolicyResponse>("/auth/policy");
}

export async function fetchCurrentUser(): Promise<AuthUserResponse | null> {
  try {
    return await authFetch<AuthUserResponse>("/auth/me");
  } catch (err) {
    if (err instanceof AuthApiError && err.status === 401) {
      return null;
    }
    throw err;
  }
}

export async function registerUser(payload: RegisterPayload): Promise<AuthUserResponse> {
  return authFetch<AuthUserResponse>("/auth/register", {
    method: "POST",
    body: payload,
  });
}

export async function loginUser(payload: LoginPayload): Promise<AuthUserResponse> {
  return authFetch<AuthUserResponse>("/auth/login", {
    method: "POST",
    body: payload,
  });
}

export async function logoutSession(): Promise<AuthStatusMessage> {
  return authFetch<AuthStatusMessage>("/auth/logout", {
    method: "POST",
    requireCsrf: true,
  });
}

export async function logoutAllSessions(): Promise<AuthStatusMessage> {
  return authFetch<AuthStatusMessage>("/auth/logout-all", {
    method: "POST",
    requireCsrf: true,
  });
}

export async function fetchUserSessions(): Promise<SessionsListResponse> {
  return authFetch<SessionsListResponse>("/auth/sessions");
}

export async function revokeUserSession(sessionId: string): Promise<AuthStatusMessage> {
  return authFetch<AuthStatusMessage>(`/auth/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
    requireCsrf: true,
  });
}

export async function changeUserPassword(
  payload: ChangePasswordPayload
): Promise<AuthUserResponse> {
  return authFetch<AuthUserResponse>("/auth/change-password", {
    method: "POST",
    body: payload,
    requireCsrf: true,
  });
}
