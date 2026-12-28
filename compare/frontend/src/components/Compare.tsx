import { useMemo } from "react";
import { POLICIES, type Order, type OrderRecord, type Policy, type Run } from "../types";
import { LIGHT } from "../stages/StageViews";
import { stageAt } from "../lib/sim";

/** Where an order's minutes went, split at the stage timestamps the engine records. */
const SEGMENTS: { key: string; label: string; color: string; span: (r: OrderRecord, created: number) => [number | undefined, number | undefined] }[] = [
  { key: "queue", label: "Waiting for a picker", color: "#f59e0b", span: (r, c) => [c, r.stages.PICKING?.start] },
  { key: "pick", label: "Picking & packing", color: "#34d399", span: (r) => [r.stages.PICKING?.start, r.stage_t.PACKED] },
  { key: "rider", label: "Waiting for a rider", color: "#ef4444", span: (r) => [r.stage_t.PACKED, r.stage_t.RIDER_ASSIGNED] },
  { key: "pickup", label: "Rider to store & pickup", color: "#a78bfa", span: (r) => [r.stage_t.RIDER_ASSIGNED, r.stages.OUT_FOR_DELIVERY?.depart] },
  { key: "road", label: "On the road", color: "#22c55e", span: (r) => [r.stages.OUT_FOR_DELIVERY?.depart, r.delivered_t ?? undefined] },
];

function durations(r: OrderRecord, created: number, t: number) {
  return SEGMENTS.map((s) => {
    const [a, b] = s.span(r, created);
    if (a === undefined || a > t) return null;              // not started yet
    return Math.max(0, Math.min(b ?? t, t) - a);            // running segments grow with the clock
  });
}

export function TimeBreakdown({ recs, order, t }: { recs: Record<Policy, OrderRecord>; order: Order; t: number }) {
  const d = { TRADITIONAL: durations(recs.TRADITIONAL, order.created_t, t), HYPERSPEED: durations(recs.HYPERSPEED, order.created_t, t) };
  const final = POLICIES.map((p) => (recs[p].delivered_t ?? order.created_t) - order.created_t);
  const scale = Math.max(60, ...final);
  return (
    <div className="card-light p-5">
      <div className="mb-3 flex items-baseline justify-between">
        <h3 className="font-semibold">Where your order&apos;s time went</h3>
        <span className="text-xs text-neutral-500">grows as the clock runs</span>
      </div>
      <div className="space-y-2.5">
        {POLICIES.map((p) => {
          const total = d[p].reduce<number>((a, b) => a + (b ?? 0), 0);
          return (
            <div key={p} className="flex items-center gap-3">
              <span className={`w-24 text-xs font-semibold ${LIGHT[p].text}`}>{LIGHT[p].name}</span>
              <div className="flex h-6 flex-1 overflow-hidden rounded-full bg-neutral-100">
                {d[p].map((v, i) => v ? (
                  <div key={i} title={`${SEGMENTS[i].label}: ${(v / 60).toFixed(1)} min`} className="h-full transition-[width] duration-300"
                    style={{ width: `${(100 * v) / scale}%`, background: SEGMENTS[i].color }} />
                ) : null)}
              </div>
              <span className="num w-16 text-right text-sm font-semibold">{(total / 60).toFixed(1)} min</span>
            </div>
          );
        })}
      </div>
      <table className="mt-4 w-full text-xs">
        <thead className="text-neutral-500"><tr className="text-left">
          <th className="py-1 font-medium">Step</th><th className="text-right font-medium">Traditional</th>
          <th className="text-right font-medium">SyncDispatch</th><th className="text-right font-medium">Saved</th></tr></thead>
        <tbody>
          {SEGMENTS.map((s, i) => {
            const a = d.TRADITIONAL[i], b = d.HYPERSPEED[i];
            if (a === null && b === null) return null;
            const diff = a !== null && b !== null ? (a - b) / 60 : null;
            return (
              <tr key={s.key} className="border-t">
                <td className="py-1.5"><span className="mr-1.5 inline-block h-2.5 w-2.5 rounded-sm align-middle" style={{ background: s.color }} />{s.label}</td>
                <td className="num text-right">{a === null ? "—" : (a / 60).toFixed(1)}</td>
                <td className="num text-right">{b === null ? "—" : (b / 60).toFixed(1)}</td>
                <td className={`num text-right font-semibold ${diff === null || Math.abs(diff) < 0.05 ? "text-neutral-400" : diff > 0 ? "text-green-700" : "text-red-600"}`}>
                  {diff === null ? "" : Math.abs(diff) < 0.05 ? "same" : `${diff > 0 ? "−" : "+"}${Math.abs(diff).toFixed(1)} min`}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The city around the judge's order: how busy each system is right now, and how neighbours fared. */
export function CityPulse({ run, order, t }: { run: Run; order: Order; t: number }) {
  const near = useMemo(() => run.orders.filter((o) => !o.judge && Math.abs(o.created_t - order.created_t) <= 10 * 60), [run, order]);
  const rows = POLICIES.map((p) => {
    const res = run.policies[p];
    let placed = 0, waitingPicker = 0, picking = 0, waitingRider = 0, road = 0;
    for (const o of run.orders) {
      if (o.created_t > t) continue;
      placed++;
      const r = res.orders[o.id];
      const s = stageAt(r, t);
      if (s === "STORE_ASSIGNED") waitingPicker++;
      else if (s === "PICKING") picking++;
      else if (s === "PACKED") waitingRider++;
      else if (s === "RIDER_ASSIGNED" || s === "OUT_FOR_DELIVERY") road++;
    }
    let sum = 0, n = 0, late = 0;
    for (const o of near) {
      const r = res.orders[o.id];
      if (r.delivered_t === null) continue;
      n++; sum += r.delivered_t - o.created_t;
      if (r.delivered_t > o.promised_t) late++;
    }
    return { p, placed, waitingPicker, picking, waitingRider, road, avg: n ? sum / n / 60 : 0, late, n };
  });
  const [tr, hs] = rows;
  const gain = tr.avg - hs.avg;
  return (
    <div className="card-light p-5">
      <div className="mb-3 flex items-baseline justify-between">
        <h3 className="font-semibold">The city around your order</h3>
        <span className="text-xs text-neutral-500">{run.orders.length - 1} other customers this hour</span>
      </div>
      <table className="w-full text-xs">
        <thead className="text-neutral-500"><tr className="text-left">
          <th className="py-1 font-medium">Right now</th><th className="text-right font-medium">Traditional</th><th className="text-right font-medium">SyncDispatch</th></tr></thead>
        <tbody>
          {([["Orders placed so far", "placed"], ["Queued for a picker", "waitingPicker"], ["Being picked", "picking"],
            ["Packed, waiting for a rider", "waitingRider"], ["With a rider", "road"]] as const).map(([label, k]) => (
            <tr key={k} className="border-t">
              <td className="py-1.5">{label}</td>
              <td className={`num text-right ${k === "waitingRider" && tr[k] > hs[k] ? "font-semibold text-red-600" : ""}`}>{tr[k]}</td>
              <td className={`num text-right ${k === "waitingRider" && hs[k] < tr[k] ? "font-semibold text-green-700" : ""}`}>{hs[k]}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-4 rounded-2xl bg-neutral-50 p-3">
        <p className="text-xs text-neutral-500">{near.length} orders placed within 10 min of yours, final result</p>
        <div className="mt-1 grid grid-cols-2 gap-2">
          {rows.map((r) => (
            <div key={r.p}>
              <p className={`text-[11px] font-semibold ${LIGHT[r.p].text}`}>{LIGHT[r.p].name}</p>
              <p className="num text-lg font-semibold">{r.avg.toFixed(1)} min <span className="text-xs font-normal text-neutral-500">avg</span></p>
              <p className="text-[11px] text-neutral-500">{r.late} of {r.n} late</p>
            </div>
          ))}
        </div>
        <p className="mt-2 text-xs">
          {gain >= 0.05 ? <>SyncDispatch delivers the rush <b>{gain.toFixed(1)} min faster</b> on average.</>
            : gain <= -0.05 ? <>Traditional was {(-gain).toFixed(1)} min faster for these orders.</> : <>Both systems are level for these orders.</>}
        </p>
      </div>
    </div>
  );
}
