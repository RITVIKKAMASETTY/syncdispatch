// DEMO LOGIN ONLY: per-role sessions kept in localStorage so the four screens can be
// open side by side in one browser. Tokens are short-lived and bound to one subject.
import { useSyncExternalStore } from "react";
import type { LoginResponse, Role } from "../api/types";

export interface Session {
  token: string;
  role: Role;
  subjectId: string;
  displayName: string;
  expiresAt: string;
  devControls: boolean;
}

const key = (role: Role) => `hs.session.${role}`;
const listeners = new Set<() => void>();
const cache = new Map<Role, { raw: string | null; value: Session | null }>();

function emit() {
  listeners.forEach((l) => l());
}

window.addEventListener("storage", (e) => {
  if (e.key?.startsWith("hs.session.")) emit();
});

export function getSession(role: Role): Session | null {
  const raw = localStorage.getItem(key(role));
  const hit = cache.get(role);
  if (hit && hit.raw === raw) return hit.value;
  let value: Session | null = null;
  try {
    value = raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    value = null;
  }
  cache.set(role, { raw, value });
  return value;
}

export function saveSession(r: LoginResponse): Session {
  const s: Session = {
    token: r.token,
    role: r.role as Role,
    subjectId: r.subject_id,
    displayName: r.display_name,
    expiresAt: r.expires_at,
    devControls: r.dev_controls,
  };
  localStorage.setItem(key(s.role), JSON.stringify(s));
  emit();
  return s;
}

export function clearSession(role: Role) {
  localStorage.removeItem(key(role));
  emit();
}

export function useSession(role: Role): Session | null {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => getSession(role),
  );
}

export async function demoLogin(role: Role, subjectId: string): Promise<Session> {
  const res = await fetch("/api/v1/auth/demo-login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role, subject_id: subjectId }),
  });
  if (!res.ok) throw new Error(`Sign-in failed (${res.status})`);
  return saveSession((await res.json()) as LoginResponse);
}

/** Refresh the demo token shortly before it expires (same subject). */
export async function refreshIfNeeded(role: Role): Promise<Session | null> {
  const s = getSession(role);
  if (!s) return null;
  const msLeft = new Date(s.expiresAt).getTime() - Date.now();
  if (msLeft > 120_000) return s;
  try {
    return await demoLogin(role, s.subjectId);
  } catch {
    return s;
  }
}
