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

export const api = {
  catalog: () => fetch("/api/catalog").then(j<Catalog>),
  health: () => fetch("/api/health").then(j<{ ok: boolean; routing: string; rainRouting: string; sync: string }>),
  createRun: (body: RunRequest) =>
    fetch("/api/runs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then(j<RunSummary>),
  runs: () => fetch("/api/runs").then(j<RunSummary[]>),
  run: (id: string) => fetch(`/api/runs/${id}`).then(j<Run>),
  csvUrl: (id: string) => `/api/runs/${id}/kpis.csv`,
};

const cache = new Map<string, Promise<Run>>();
export function loadRun(id: string): Promise<Run> {
  if (!cache.has(id)) cache.set(id, api.run(id).catch((e) => { cache.delete(id); throw e; }));
  return cache.get(id)!;
}
