import type { Disruption, Leg, Order, OrderRecord, Policy, Product, Run, StoreInfo } from "./types";

export interface Catalog { categories: string[]; products: Product[]; stores: StoreInfo[]; bbox: [number, number, number, number]; slaMin: number; hotspots?: { lat: number; lng: number; radiusKm: number }[] }
export interface RunRequest {
  seed?: number; order_count?: number; window_min?: number; riders?: number; demand?: string; distribution?: string;
  customer_order?: { items: { sku: string; qty: number }[]; lat: number; lng: number } | null;
  local_rush?: number;
  disruptions?: { type: string; start_min?: number; end_min?: number; store?: string; share?: number }[];
}
export interface RunSummary { runId: string; createdAt: number; judgeOrderId: string | null; config: Run["config"]; comparison: Run["comparison"]; kpis: Record<string, Record<string, number>> }

export type ConditionCase = "normal" | "rush" | "rain" | "riders" | "stockout";
export interface CondStages { queue: number; pick: number; rider: number; ride: number }
export interface CondWindow {
  orders: number; delivered: number; cancelled: number; avgMin: number; p90Min: number; onTimePct: number; late: number; etaErrMin: number;
  stages: CondStages;
  decisions: { storeNotNearest: number; crossStoreRiders: number; batchedOrders: number; substitutions: number; missingItems: number };
}
export interface CondPolicy {
  window: CondWindow;
  events: { transfers: number; restocks: number; repositions: number; batches: number };
  log: { t: number; type: string; text: string }[];
  timeline: { t: number; type: string; text: string }[];
  series: { min: number; waiting: number; open: number }[];
  buckets: { from: number; orders: number; avg: number }[];
  hour: { avgMin: number; onTimePct: number; costPerOrder: number; etaErrMin: number; km: number; completePct: number; riderSpread: number; busiestRider: number };
}
export interface CondDecision {
  store: string; nearest: string; storeId: string; nearestId: string; storeKm: number | null; riderFrom: [number, number]; riderHome: string | null; storeReason: string; rider: string; riderReason: string; crossStore: boolean; batch: number; walkM: number;
  missing: string[]; substitutions: { from: string; to: string }[]; etaMin: number | null; totalMin: number; stages: CondStages;
}
export interface ReplayPolicy {
  legs: { r: string; k: string; t0: number; t1: number; a: [number, number]; b: [number, number] }[];
  orders: { id: string; s: string | null; p: number | null; o: number | null; d: number | null; x: boolean; b: string | null }[];
  captions: { t: number; k: "disruption" | "transfer" | "batch" | "cross" | "store"; text: string; src?: string; dst?: string }[];
  stockOut: { t: number; s: string; n: number }[];
}
export interface Condition {
  case: ConditionCase; label: string; seed: number; window: [number, number]; routing: string; rainRouting: string | null;
  setup: { orders: number; riders: number; demand: string; distribution: string; stores: { id: string; name: string; pickers: number; riders: number }[] };
  disruptions: Disruption[];
  policies: Record<Policy, CondPolicy>;
  example: ({ orderId: string; placedMin: number; zone: string; lat: number; lng: number; items: string[] } & Record<Policy, CondDecision>) | null;
  spread: { hsFaster: number; hsSlower: number; same: number };
  diffs: number[]; arrivals: number[]; storePos: { id: string; name: string; lat: number; lng: number }[];
  replay: {
    orders: { id: string; lat: number; lng: number; c: number; due: number }[];
    riders: { id: string; home: string; lat: number; lng: number }[];
    end: number;
  } & Record<Policy, ReplayPolicy>;
}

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

export interface StockItem { sku: string; name: string; emoji: string; category: string; demand: number; low: number; high: number; current: number; plan: number; shortNow: number; shortPlan: number }
export interface StockPlan {
  date: string; weekday: string; rain: string; window: number[]; shortNow: number; shortPlan: number;
  stores: { id: string; name: string; orders: number; units: number; unitsWanted: number; shortNow: number; shortPlan: number; tastes: { category: string; vsCity: number }[]; items: StockItem[] }[];
  moves: { sku: string; name: string; from: string; to: string; units: number }[];
  accuracy: { testDays: number; unitMae: { model: number; oneList: number; sameAsLastWeek: number } };
}
type StockKpi = { completeOrderRate: number; stockoutItems: number; substitutions: number; onTimeRate: number; avgDeliveryMin: number; restocks: number; fartherStorePct: number; transfers: number };
export interface LearnDay { day: number; week: number; changed: boolean; orders: number; frozenMae: number; learningMae: number; frozenLate: number; learningLate: number; frozenBias: number; learningBias: number; version: number; alarm: boolean; retrained: boolean }
export interface LearnVersion { version: number; trainedOn: string; rows: number | null; afterDay: number | null; promoted: boolean; championMae: number | null; challengerMae: number | null; newTrees: number | null }
export interface Learning {
  changeText: string[]; changeDay: number; alarmDay: number | null; days: LearnDay[]; versions: LearnVersion[];
  byZoneLast2Weeks: { zone: string; orders: number; frozenMae: number; learningMae: number }[];
  summary: { before: { mae: number }; last2Weeks: { frozenMae: number; learningMae: number; frozenLate: number; learningLate: number; frozenBias: number; learningBias: number }; orders: number; promotions: number };
  rules: { windowDays: number; halfLifeDays: number; holdoutDays: number; minGainPct: number; alarmMin: number; alarmDays: number; lateMin: number };
}
export interface StockCheck { orders: number; riders: number; rain: boolean; window: number[]; runs: { label: "current" | "plan"; runId: string; kpis: { TRADITIONAL: StockKpi; HYPERSPEED: StockKpi } }[] }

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
  learning: () => fetch("/api/eta/learning").then(j<Learning>),
  condition: (c: ConditionCase, seed: number) => fetch(`/api/conditions/${c}?seed=${seed}`).then(j<Condition>),
  stock: (rain: string) => fetch(`/api/stock?rain=${encodeURIComponent(rain)}`).then(j<StockPlan>),
  stockCheck: (rain: string) =>
    fetch("/api/stock/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ rain }) }).then(j<StockCheck>),
  share: () => fetch("/api/share").then(j<{ url: string | null; kind: "public" | "lan" }>),
  mine: (runId: string, order?: string) => fetch(`/api/runs/${runId}/mine${order ? `?order=${encodeURIComponent(order)}` : ""}`).then(j<MyOrder>),
  decide: (body: object) =>
    fetch("/api/v1/decide", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(j<Record<string, unknown>>),
};

/** One order and what the phone needs to follow it (GET /api/runs/{id}/mine). */
export interface MyOrder {
  runId: string; order: Order; records: Record<Policy, OrderRecord>; legs: Record<Policy, Leg[]>;
  stores: StoreInfo[]; disruptions: Disruption[]; slaMin: number; end: number; routing: string;
}

const cache = new Map<string, Promise<Run>>();
export function loadRun(id: string): Promise<Run> {
  if (!cache.has(id)) cache.set(id, api.run(id).catch((e) => { cache.delete(id); throw e; }));
  return cache.get(id)!;
}
