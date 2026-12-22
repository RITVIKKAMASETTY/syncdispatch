import type { Product, Run, StoreInfo } from "./types";

export interface Catalog { categories: string[]; products: Product[]; stores: StoreInfo[]; bbox: [number, number, number, number]; slaMin: number; hotspots?: { lat: number; lng: number; radiusKm: number }[] }
export interface RunRequest {
  seed?: number; order_count?: number; window_min?: number; riders?: number; demand?: string; distribution?: string;
  customer_order?: { items: { sku: string; qty: number }[]; lat: number; lng: number } | null;
  local_rush?: number;
  disruptions?: { type: string; start_min?: number; end_min?: number; store?: string; share?: number }[];
}
export interface RunSummary { runId: string; createdAt: number; judgeOrderId: string | null; config: Run["config"]; comparison: Run["comparison"]; kpis: Record<string, Record<string, number>> }

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail ?? msg; } catch { /* keep status text */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return r.json();
}

export interface StorePlan { store: string; orders: number; low: number; high: number; lastWeek: number; riders: number; pickers: number }
export interface HourPlan { hour: number; rain: boolean; note: "ok" | "beyond"; stores: StorePlan[]; orders: number; high: number; riders: number; pickers: number }
type Mae = { model: number; sameAsLastWeek: number; fourWeekAverage: number };
export interface DayPlan {
  date: string; weekday: string; rain: string; rainOptions: string[]; stores: { id: string; name: string }[];
  hours: HourPlan[]; peakHour: number; historyDays: number;
  totals: { orders: number; riderHours: number; pickerHours: number; peakRiders: number };
  warnings: { beyond: number[]; rainLimit: { bestLow: number; bestHigh: number; volumes: number[] } | null };
  accuracy: { testDays: number; trainDays: number; storeHourMae: Mae; cityHourMae: Mae; rangeCoverage: number };
  staffing: { targetOnTime: number; pickMinPerOrder: number };
}
type Kpi = { onTimeRate: number; avgDeliveryMin: number; costPerOrder: number };
export interface PlanCheck {
  hour: number; orders: number; riders: number; rain: boolean; targetOnTime: number; pickersByStore: Record<string, number>;
  runs: { label: "plan" | "even"; runId: string; ridersByStore: Record<string, number>; kpis: { TRADITIONAL: Kpi; HYPERSPEED: Kpi } }[];
}

export const api = {
  catalog: () => fetch("/api/catalog").then(j<Catalog>),
  health: () => fetch("/api/health").then(j<{ ok: boolean; routing: string; rainRouting: string; sync: string }>),
  createRun: (body: RunRequest) =>
    fetch("/api/runs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(j<RunSummary>),
  runs: () => fetch("/api/runs").then(j<RunSummary[]>),
  run: (id: string) => fetch(`/api/runs/${id}`).then(j<Run>),
  csvUrl: (id: string) => `/api/runs/${id}/kpis.csv`,
  plan: (rain: string) => fetch(`/api/plan?rain=${encodeURIComponent(rain)}`).then(j<DayPlan>),
  planCheck: (rain: string) =>
    fetch("/api/plan/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rain }) }).then(j<PlanCheck>),
  planHistoryUrl: "/api/plan/history.csv",
};

const cache = new Map<string, Promise<Run>>();
export function loadRun(id: string): Promise<Run> {
  if (!cache.has(id)) cache.set(id, api.run(id).catch((e) => { cache.delete(id); throw e; }));
  return cache.get(id)!;
}
