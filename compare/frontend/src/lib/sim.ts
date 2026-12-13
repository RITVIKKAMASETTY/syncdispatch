import type { Leg, OrderRecord, PolicyResult, Run, Stage } from "../types";
import { STAGES } from "../types";

export function stageAt(rec: OrderRecord | undefined, t: number): Stage | "CANCELLED" | null {
  if (!rec) return null;
  if (rec.stage_t.CANCELLED !== undefined && rec.stage_t.CANCELLED <= t) return "CANCELLED";
  let cur: Stage | null = null;
  for (const s of STAGES) {
    const st = rec.stage_t[s];
    if (st !== undefined && st <= t) cur = s;
  }
  return cur;
}

export function stageIndex(s: Stage | "CANCELLED" | null): number {
  return s && s !== "CANCELLED" ? STAGES.indexOf(s) : -1;
}

export interface RiderState { id: string; home: string; lat: number; lng: number; moving: boolean; kind: string | null; orders: string[]; leg: Leg | null }

const segLen = (a: [number, number], b: [number, number]) => Math.hypot(a[0] - b[0], (a[1] - b[1]) * Math.cos((a[0] * Math.PI) / 180));

/** Point at fraction f (0..1) of a polyline, and the index of the segment it falls in. */
export function along(path: [number, number][], f: number): { p: [number, number]; i: number } {
  if (path.length < 2) return { p: path[0], i: 0 };
  const lens = path.slice(1).map((q, i) => segLen(path[i], q));
  const total = lens.reduce((a, b) => a + b, 0);
  let left = Math.max(0, Math.min(1, f)) * total;
  for (let i = 0; i < lens.length; i++) {
    if (left <= lens[i] || i === lens.length - 1) {
      const g = lens[i] ? Math.min(1, left / lens[i]) : 0;
      return { p: [path[i][0] + (path[i + 1][0] - path[i][0]) * g, path[i][1] + (path[i + 1][1] - path[i][1]) * g], i };
    }
    left -= lens[i];
  }
  return { p: path[path.length - 1], i: lens.length - 1 };
}

export const legPath = (l: Leg): [number, number][] => l.path ?? [l.from, l.to];

/** Remaining road from the rider's position to the end of the leg. */
export function remaining(l: Leg, t: number): [number, number][] {
  const path = legPath(l);
  const f = l.t1 > l.t0 ? (t - l.t0) / (l.t1 - l.t0) : 1;
  const { p, i } = along(path, f);
  return [p, ...path.slice(i + 1)];
}

/** Index legs per rider once; position at t by moving along the active leg's road shape. */
export function makeRiderTracker(run: Run, res: PolicyResult) {
  const byRider = new Map<string, Leg[]>();
  for (const l of res.legs) {
    if (!byRider.has(l.rider)) byRider.set(l.rider, []);
    byRider.get(l.rider)!.push(l);
  }
  return (t: number): RiderState[] =>
    run.world.riders.map((r) => {
      const legs = byRider.get(r.id) ?? [];
      let pos: [number, number] = [r.lat, r.lng];
      let moving = false, kind: string | null = null, orders: string[] = [], leg: Leg | null = null;
      for (const l of legs) {
        if (l.t0 > t) break;
        if (t <= l.t1) {
          const f = l.t1 > l.t0 ? (t - l.t0) / (l.t1 - l.t0) : 1;
          pos = along(legPath(l), f).p;
          moving = true; kind = l.kind; orders = l.orders; leg = l;
          break;
        }
        pos = l.to;
      }
      return { id: r.id, home: r.home, lat: pos[0], lng: pos[1], moving, kind, orders, leg };
    });
}

export function runEnd(run: Run): number {
  let end = 0;
  for (const p of Object.values(run.policies))
    for (const r of Object.values(p.orders)) end = Math.max(end, r.delivered_t ?? 0);
  return end + 60;
}

/** Live KPIs at time t (only orders delivered so far). */
export function liveKpis(run: Run, res: PolicyResult, t: number) {
  const byId = new Map(run.orders.map((o) => [o.id, o]));
  let delivered = 0, ontime = 0, sum = 0, active = 0, placed = 0, km = 0;
  const stages: Record<string, number> = {};
  for (const r of Object.values(res.orders)) {
    const o = byId.get(r.id)!;
    if (o.created_t > t) continue;
    placed++;
    const s = stageAt(r, t);
    if (s) stages[s] = (stages[s] ?? 0) + 1;
    if (r.delivered_t !== null && r.delivered_t <= t) {
      delivered++; sum += r.delivered_t - o.created_t; km += r.dist_km;
      if (r.delivered_t <= o.promised_t) ontime++;
    } else if (s !== "CANCELLED") active++;
  }
  return { delivered, placed, active, stages, avgMin: delivered ? sum / delivered / 60 : 0, onTime: delivered ? (100 * ontime) / delivered : 0, km };
}
