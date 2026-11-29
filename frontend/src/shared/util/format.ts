// Display helpers. They never invent numbers: missing values render as an em dash.
export const DASH = "—";

export function money(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return DASH;
  return `₹${(paise / 100).toLocaleString("en-IN", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;
}

export function clock(iso: string | null | undefined): string {
  if (!iso) return DASH;
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });
}

export function clockSec(iso: string | null | undefined): string {
  if (!iso) return DASH;
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function minutesUntil(iso: string | null | undefined, now = nowMs()): number | null {
  if (!iso) return null;
  return Math.round((new Date(iso).getTime() - now) / 60000);
}

export function ago(iso: string | null | undefined, now = nowMs()): string {
  if (!iso) return DASH;
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m ago`;
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return DASH;
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h) return `${h}h ${m.toString().padStart(2, "0")}m`;
  if (m) return `${m}m ${(s % 60).toString().padStart(2, "0")}s`;
  return `${s}s`;
}

export const shortId = (id: string) => `#${id.slice(0, 6).toUpperCase()}`;

export function initials(name: string): string {
  return name
    .replace(/\(.*?\)/g, "")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join("");
}

const ORDER_LABEL: Record<string, string> = {
  HELD: "Held - confirm to order",
  CONFIRMED: "Confirmed",
  PICKING: "Picking",
  PACKED: "Packed",
  PICKED_UP: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};
export const orderLabel = (s: string) => ORDER_LABEL[s] ?? s;

const ASSIGN_LABEL: Record<string, string> = {
  OFFERED: "Offer sent",
  ACCEPTED: "Rider on the way",
  AT_STORE: "Rider at store",
  COLLECTED: "Collected",
  COMPLETED: "Completed",
  DECLINED: "Declined",
  EXPIRED: "Offer expired",
  CANCELLED: "Cancelled",
};
export const assignmentLabel = (s: string) => ASSIGN_LABEL[s] ?? s;

const RIDER_LABEL: Record<string, string> = {
  OFF_DUTY: "Off duty", IDLE: "Available", BUSY: "On a task", ON_BREAK: "On break", RETURNING: "Riding back to store",
};
export const riderLabel = (s: string) => RIDER_LABEL[s] ?? s;

const WAIT_LABEL: Record<string, string> = {
  NO_IDLE_RIDER: "No rider available",
  ONLY_DECLINED_RIDERS_IDLE: "Only riders who declined are free",
  ALL_RIDERS_BLOCKED_BY_SAFETY: "Free riders are blocked by safety limits",
  ROUTING_UNAVAILABLE: "Held: routing unavailable",
  // Step 4 smart dispatch (tentative plans are not sent to riders)
  TENTATIVE_UNTIL_RELEASE: "Tentative: rider called just in time",
  TENTATIVE_RIDER_FREE_LATER: "Tentative: rider finishing a trip",
  NO_RIDER_IDLE_NOW: "No rider free right now",
  NO_SAFE_RIDER: "No safe rider for this trip",
  RIDERS_USED_FOR_HIGHER_VALUE_TRIPS: "Riders used for more urgent trips",
  OUTSIDE_PROBLEM_SIZE_BOUND: "Queued (planning size limit)",
  BATCH_SPLIT_BAG_NOT_READY: "Batch split: bag not ready",
  BATCH_SPLIT_HEAVY_RAIN: "Batch split: heavy rain",
};
// Live replay: times are on the SHARED SIMULATED clock. nowMs() follows it when a run clock is active.
let simAnchor: { simMs: number; wallMs: number; speed: number; running: boolean } | null = null;
export function setSimClock(c: { sim_now?: string | null; speed?: number | null; state?: string | null } | null): void {
  simAnchor = c && c.sim_now
    ? { simMs: new Date(c.sim_now).getTime(), wallMs: Date.now(), speed: c.speed ?? 1, running: c.state === "running" }
    : null;
}
export function nowMs(): number {
  if (!simAnchor) return Date.now();
  return simAnchor.running ? simAnchor.simMs + (Date.now() - simAnchor.wallMs) * simAnchor.speed : simAnchor.simMs;
}
export const simActive = () => simAnchor !== null;
export const waitLabel = (s: string | null | undefined) => (s ? WAIT_LABEL[s] ?? s : DASH);

export type Tone = "ok" | "warn" | "bad" | "info" | "brand" | "dark" | "";
export function orderTone(s: string): Tone {
  return ({ HELD: "warn", CONFIRMED: "info", PICKING: "brand", PACKED: "warn", PICKED_UP: "brand", DELIVERED: "ok", CANCELLED: "bad" } as Record<string, Tone>)[s] ?? "";
}
export function riderTone(s: string): Tone {
  return ({ IDLE: "ok", BUSY: "brand", ON_BREAK: "warn", OFF_DUTY: "", RETURNING: "info" } as Record<string, Tone>)[s] ?? "";
}

export const MODE_TEXT: Record<string, { title: string; desc: string }> = {
  SUBSTITUTE: { title: "Substitute it", desc: "Swap for a product you choose for each item." },
  SEND_REST: { title: "Send the rest", desc: "Deliver what is available and refund the missing item." },
  CANCEL: { title: "Cancel the order", desc: "If anything is missing, cancel the whole order." },
  ASK_ME: { title: "Ask me first", desc: "We contact you. If you don't answer, use your backup choice." },
};
