// Small typed fetch client. Every state-changing call carries an Idempotency-Key; network
// failures are retried with the SAME key (safe to repeat), with capped backoff and jitter.
import type { Role } from "./types";
import { clearSession, demoLogin, getSession, refreshIfNeeded } from "../auth/session";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  traceId?: string;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}, traceId?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.traceId = traceId;
  }
}

export function newKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}-${Math.random().toString(36).slice(2)}`;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function once(method: string, path: string, role: Role, body: unknown, key?: string): Promise<Response> {
  const s = (await refreshIfNeeded(role)) ?? getSession(role);
  const headers: Record<string, string> = { Accept: "application/json" };
  if (s) headers.Authorization = `Bearer ${s.token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (key) headers["Idempotency-Key"] = key;
  return fetch(`/api/v1${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

async function toError(res: Response): Promise<ApiError> {
  let code = "HTTP_" + res.status;
  let message = res.statusText || "Request failed";
  let details: Record<string, unknown> = {};
  try {
    const j = await res.json();
    if (j?.error) {
      code = j.error.code ?? code;
      message = j.error.message ?? message;
      details = j.error.details ?? {};
    }
  } catch {
    /* not JSON */
  }
  if (res.status === 502 || res.status === 503 || res.status === 504) message = "The server is not reachable right now.";
  return new ApiError(res.status, code, message, details, res.headers.get("X-Trace-Id") ?? undefined);
}

async function request<T>(method: string, path: string, role: Role, body?: unknown, key?: string): Promise<T> {
  let attempt = 0;
  let relogged = false;
  for (;;) {
    let res: Response;
    try {
      res = await once(method, path, role, body, key);
    } catch {
      // network error: retry (GET always; commands only because the key makes them safe)
      if (attempt < 3) {
        await sleep(Math.random() * Math.min(4000, 300 * 2 ** attempt++));
        continue;
      }
      throw new ApiError(0, "NETWORK", "Cannot reach the server. Check that HyperSpeed is running.");
    }
    if (res.status === 401 && !relogged) {
      const s = getSession(role);
      relogged = true;
      if (s) {
        try {
          await demoLogin(role, s.subjectId);
          continue;
        } catch {
          clearSession(role);
        }
      }
    }
    if ((res.status === 502 || res.status === 503 || res.status === 504) && attempt < 3) {
      await sleep(Math.random() * Math.min(4000, 300 * 2 ** attempt++));
      continue;
    }
    if (!res.ok) throw await toError(res);
    return (await res.json()) as T;
  }
}

export const api = {
  get: <T>(path: string, role: Role) => request<T>("GET", path, role),
  /** A state-changing command. Pass a stable key to make a user action safe to repeat. */
  cmd: <T>(path: string, role: Role, body?: unknown, key: string = newKey()) =>
    request<T>("POST", path, role, body ?? {}, key),
};

export async function publicGet<T>(path: string): Promise<T> {
  const res = await fetch(`/api/v1${path}`);
  if (!res.ok) throw await toError(res);
  return (await res.json()) as T;
}
