export type Policy = "TRADITIONAL" | "HYPERSPEED";
export const POLICIES: Policy[] = ["TRADITIONAL", "HYPERSPEED"];
export const STAGES = ["PLACED", "STORE_ASSIGNED", "PICKING", "PACKED", "RIDER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED"] as const;
export type Stage = (typeof STAGES)[number];
export const STAGE_LABEL: Record<Stage, string> = {
  PLACED: "Placed", STORE_ASSIGNED: "Store", PICKING: "Picking", PACKED: "Packed",
  RIDER_ASSIGNED: "Rider", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered",
};

export interface Product { sku: string; name: string; category: string; aisle: number; slot: number; price: number; emoji: string; popularity: number; inStock?: number }
export interface StoreInfo { id: string; name: string; lat: number; lng: number; pickers: number }
export interface OrderItem { sku: string; name: string; emoji: string; qty: number; price: number }
export interface Order { id: string; judge: boolean; created_t: number; promised_t: number; lat: number; lng: number; zone: string; items: OrderItem[] }

export interface StoreCandidate { store: string; name: string; distKm: number; itemsAvailable: number; itemsTotal: number; substitutable: number; queue: number; queueWaitMin: number; pickMin: number; expectedMin: number }
export interface RiderCandidate { rider: string; home: string; status: string; where: string; reachMin: number; deliveries: number; activeMin: number; lat: number; lng: number; score?: number; fairPenaltyMin?: number; fatiguePenaltyMin?: number }
export interface Stop { orderId: string; lat: number; lng: number; arrive: number; delivered: number }

export interface OrderRecord {
  id: string; status: "DELIVERED" | "CANCELLED" | "PLACED";
  stage_t: Partial<Record<Stage | "CANCELLED", number>>;
  store_id: string | null; missing: string[]; substitutions: { from: string; to: string }[];
  rider_id: string | null; batch_id: string | null; eta_pred_t: number | null; eta_updates: [number, number][];
  delivered_t: number | null; cost: number; dist_km: number;
  stages: {
    PLACED?: { items: (OrderItem & { stock: Record<string, number> })[]; demand?: { zone: string; last15: number; prev15: number; forecast15: number; trend: string }; risks?: { store: string; sku: string; name: string; stock: number; forecast30: number }[]; queuePosition?: number };
    STORE_ASSIGNED?: { candidates: StoreCandidate[]; chosen: string; nearest: string; reason: string; missing: string[]; substitutions: { from: string; to: string }[] };
    PICKING?: { sequence: string[]; skus: string[]; path: [number, number][]; walkM: number; pickS: number; packS: number; start: number; end: number; queueWaitMin: number; picker: string; otherMethodWalkM: number };
    PACKED?: { packedAt: number; batchId: string | null; batch: { orderId: string; lat: number; lng: number; judge: boolean }[]; sequence: string[]; readyAt?: number };
    RIDER_ASSIGNED?: { candidates: RiderCandidate[]; chosen: string; crossStore: boolean; score: number | null; reason: string; reachMin: number; arriveStore: number; fromLat: number; fromLng: number };
    OUT_FOR_DELIVERY?: { rider: string; depart: number; stops: Stop[]; store: string; stopIndex: number; routeKm: number };
  };
}

export interface Leg { rider: string; kind: string; t0: number; t1: number; from: [number, number]; to: [number, number]; orders: string[]; path?: [number, number][] }
export interface SimEvent { t: number; policy: Policy; orderId: string | null; type: string; text: string; meta?: { store?: string; rider?: string; orders?: string[] } }
export interface Kpis { [k: string]: number | Record<string, number> }
export interface PolicyResult {
  policy: Policy; orders: Record<string, OrderRecord>; events: SimEvent[]; legs: Leg[];
  riders: { id: string; home: string; deliveries: number; activeMin: number; distKm: number }[];
  kpis: Kpis; timeline: { t: number; delivered: number; breaches: number; active: number; placed: number }[];
}
export type DisruptionType = "rain" | "riders" | "stockout";
export interface Disruption { type: DisruptionType; t0: number; t1: number; label: string; detail: string; store?: string; riders?: string[]; skus?: string[]; demandBoost?: number }

export interface Run {
  runId: string; createdAt: number; policyVersion: string; judgeOrderId: string | null;
  config: { seed: number; order_count: number; window_min: number; riders: number; demand: string; distribution: string };
  world: { stores: StoreInfo[]; bbox: [number, number, number, number]; riders: { id: string; home: string; lat: number; lng: number }[]; products: Product[]; layout: { aisles: number; aisleGap: number; aisleLen: number; pack: [number, number] } };
  assumptions: Record<string, unknown>;
  orders: Order[];
  judgeRoutes?: Record<string, [number, number][]>;
  disruptions?: Disruption[];
  policies: Record<Policy, PolicyResult>;
  comparison: Record<string, number | null | Record<string, boolean>>;
}
