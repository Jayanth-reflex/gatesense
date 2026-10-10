import type {
  AppConfig,
  ClosureWindow,
  CrowdReportResult,
  GateStatus,
  PatternsResponse,
  SubscribeBody,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

export const GATE_ID = process.env.NEXT_PUBLIC_GATE_ID || "LC-250";

export class ApiError extends Error {
  status: number;
  retryAfterS: number | null;
  constructor(message: string, status: number, retryAfterS: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterS = retryAfterS;
  }
}

async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    signal,
    headers: { Accept: "application/json" },
    cache: "no-store",
  });
  if (!res.ok) {
    throw new ApiError(`GET ${path} failed`, res.status);
  }
  return (await res.json()) as T;
}

export function getConfig(signal?: AbortSignal): Promise<AppConfig> {
  return getJSON<AppConfig>(`/api/v1/config`, signal);
}

export function getStatus(gateId: string, signal?: AbortSignal): Promise<GateStatus> {
  return getJSON<GateStatus>(`/api/v1/gates/${encodeURIComponent(gateId)}/status`, signal);
}

export function getClosures(
  gateId: string,
  window = "2h",
  signal?: AbortSignal,
): Promise<ClosureWindow[]> {
  return getJSON<ClosureWindow[]>(
    `/api/v1/gates/${encodeURIComponent(gateId)}/closures?window=${encodeURIComponent(window)}`,
    signal,
  );
}

export function getPatterns(gateId: string, signal?: AbortSignal): Promise<PatternsResponse> {
  return getJSON<PatternsResponse>(
    `/api/v1/gates/${encodeURIComponent(gateId)}/patterns`,
    signal,
  );
}

export async function postReport(
  gateId: string,
  deviceId: string,
  event: "DOWN" | "UP",
): Promise<CrowdReportResult> {
  const res = await fetch(`${API_BASE}/api/v1/gates/${encodeURIComponent(gateId)}/report`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ device_id: deviceId, event }),
  });

  if (res.status === 429) {
    const header = res.headers.get("Retry-After");
    let retryAfter = header ? parseInt(header, 10) : null;
    // Body may also carry retry_after_s; prefer whichever is present.
    try {
      const body = (await res.json()) as CrowdReportResult;
      if (retryAfter == null && body?.retry_after_s != null) retryAfter = body.retry_after_s;
    } catch {
      /* ignore non-JSON body */
    }
    throw new ApiError("rate limited", 429, Number.isFinite(retryAfter) ? retryAfter : null);
  }

  if (!res.ok) {
    throw new ApiError(`report failed`, res.status);
  }
  return (await res.json()) as CrowdReportResult;
}

export async function subscribe(body: SubscribeBody): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/subscribe`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new ApiError(`subscribe failed`, res.status);
  }
}
