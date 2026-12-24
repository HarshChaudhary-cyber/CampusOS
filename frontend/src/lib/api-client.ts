import { ApiProbeState, HealthResponse, ReadinessResponse } from "@/types/api";

const DEFAULT_API_BASE = "http://localhost:8000/api/v1";

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (configured) {
    return configured;
  }
  if (typeof window !== "undefined" && window.location.hostname === "127.0.0.1") {
    return "http://127.0.0.1:8000/api/v1";
  }
  return DEFAULT_API_BASE;
}

export async function probeBackendFoundation(
  signal?: AbortSignal
): Promise<ApiProbeState> {
  const baseUrl = getApiBaseUrl();

  try {
    const healthRes = await fetch(`${baseUrl}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal,
    });

    if (!healthRes.ok) {
      return {
        state: "unreachable",
        health: null,
        readiness: null,
        errorMessage: `Health endpoint returned HTTP ${healthRes.status}.`,
      };
    }

    const health = (await healthRes.json()) as HealthResponse;

    const readyRes = await fetch(`${baseUrl}/ready`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal,
    });

    const readiness = (await readyRes.json()) as ReadinessResponse;

    return {
      state: readyRes.ok ? "connected" : "degraded",
      health,
      readiness,
      errorMessage: null,
    };
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    return {
      state: "unreachable",
      health: null,
      readiness: null,
      errorMessage: "Backend API is not currently reachable at the configured URL.",
    };
  }
}
