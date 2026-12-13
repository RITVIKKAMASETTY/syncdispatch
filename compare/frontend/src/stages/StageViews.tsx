import { useMemo } from "react";
import { Marker, Polyline } from "react-leaflet";
import { AlertTriangle, ArrowRightLeft, Check, Clock, Package, TrendingDown, TrendingUp, X } from "lucide-react";
import MapBase from "../components/MapBase";
import { homeIcon, riderIcon, stopIcon, StoreMarker } from "../components/markers";
import { legPath, makeRiderTracker } from "../lib/sim";
import { mmss } from "../lib/format";
import { offlineAt, raining } from "../components/Disruptions";
import type { Order, OrderRecord, Policy, Run, Stage } from "../types";

/** Colours that read well on the light customer theme. */
export const LIGHT: Record<Policy, { main: string; soft: string; text: string; name: string }> = {
  TRADITIONAL: { main: "#6d4aff", soft: "#ece7ff", text: "text-[#5b3bf0]", name: "Traditional" },
  HYPERSPEED: { main: "#65a30d", soft: "#eefbd2", text: "text-[#4d7c0f]", name: "HyperSpeed" },
};

export interface StageCtx { run: Run; policy: Policy; rec: OrderRecord; order: Order; t: number }

const storeName = (run: Run, id: string | null | undefined) => run.world.stores.find((s) => s.id === id)?.name ?? id ?? "";
const storePos = (run: Run, id: string): [number, number] => {
  const s = run.world.stores.find((x) => x.id === id)!;
  return [s.lat, s.lng];
};

/** Delivery legs of the trip that carries this order (road shapes when OSRM was up). */
function tripLegs(run: Run, policy: Policy, rec: OrderRecord) {
  const d = rec.stages.OUT_FOR_DELIVERY;
  if (!d) return [];
  const last = d.stops[d.stops.length - 1].arrive;
  return run.policies[policy].legs.filter((l) => l.rider === d.rider && l.kind === "deliver" && l.t0 >= d.depart - 1 && l.t1 <= last + 1);
}

function Stat({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div className="rounded-2xl bg-neutral-50 px-3 py-2">
      <p className="text-[11px] text-neutral-500">{label}</p>
      <p className="num text-lg font-semibold">{value}</p>
      {hint && <p className="text-[10px] text-neutral-400">{hint}</p>}
    </div>
  );
}

/* ---------------- 1. PLACED ---------------- */
function Placed({ run, policy, rec }: StageCtx) {
  const d = rec.stages.PLACED!;
  const hs = policy === "HYPERSPEED";
  const stores = run.world.stores;
  return (
    <div className="space-y-3">
      <div className="space-y-1.5">
        {d.items.map((i) => (
          <div key={i.sku} className="flex items-center gap-2 rounded-xl bg-neutral-50 px-3 py-2">
            <span className="text-xl">{i.emoji}</span>
            <span className="flex-1 text-sm">{i.name} <span className="text-neutral-400">× {i.qty}</span></span>
            {hs ? stores.map((s) => {
              const n = i.stock[s.id] ?? 0;
              const ok = n >= i.qty;
              return (
                <span key={s.id} title={`${s.name}: ${n} units`}
                  className={`flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${ok ? "bg-lime/50 text-neutral-800" : "bg-red-100 text-red-700"}`}>
                  {ok ? <Check size={10} /> : <X size={10} />}{s.id}
                </span>
              );
            }) : Object.entries(i.stock).map(([sid, n]) => (
              <span key={sid} className="rounded-md bg-neutral-200 px-1.5 py-0.5 text-[10px] text-neutral-600">{sid}: {n}</span>
            ))}
          </div>
        ))}
      </div>
      {hs && d.demand ? (
        <div className="grid grid-cols-[1fr_1.3fr] gap-2">
          <div className="rounded-2xl bg-neutral-50 p-3">
            <p className="text-[11px] text-neutral-500">Zone {d.demand.zone} demand (orders / 15 min)</p>
            <div className="mt-2 flex h-16 items-end gap-2">
              {[["Prev", d.demand.prev15], ["Last", d.demand.last15], ["Next*", d.demand.forecast15]].map(([l, v]) => {
                const max = Math.max(1, d.demand!.prev15, d.demand!.last15, d.demand!.forecast15);
                return (
                  <div key={l as string} className="flex flex-1 flex-col items-center gap-1">
                    <div className={`w-full rounded-md ${l === "Next*" ? "bg-[#65a30d]/40 outline-1 outline-dashed outline-[#65a30d]" : "bg-[#65a30d]"}`}
                      style={{ height: `${Math.max(6, ((v as number) / max) * 52)}px` }} />
                    <span className="text-[10px] text-neutral-500">{l} {v as number}</span>
                  </div>
                );
              })}
            </div>
            <p className="mt-1 flex items-center gap-1 text-xs font-medium">
              {d.demand.trend === "rising" ? <TrendingUp size={13} className="text-amber-600" /> : <TrendingDown size={13} />} {d.demand.trend}
            </p>
          </div>
          <div className="rounded-2xl bg-neutral-50 p-3">
            <p className="text-[11px] text-neutral-500">Stock-out risk (stock vs 30-min forecast)</p>
            <div className="mt-1 space-y-1">
              {(d.risks ?? []).slice(0, 4).map((r) => (
                <p key={r.store + r.sku} className="flex items-center gap-1 text-xs"><AlertTriangle size={12} className="text-amber-600" />
                  {r.name} @ {r.store}: {r.stock} left, needs ~{r.forecast30.toFixed(0)}</p>
              ))}
              {!d.risks?.length && <p className="text-xs text-neutral-500">No risks for these items.</p>}
            </div>
          </div>
        </div>
      ) : (
        <div className="rounded-2xl bg-neutral-50 p-3 text-sm text-neutral-600">
          Added to the incoming queue at position <b>{d.queuePosition}</b>. Only the nearest store&apos;s shelf count is visible; no demand forecast.
        </div>
      )}
    </div>
  );
}

/* ---------------- 2. STORE_ASSIGNED ---------------- */
function StoreAssigned({ run, policy, rec, order }: StageCtx) {
  const d = rec.stages.STORE_ASSIGNED!;
  const c = LIGHT[policy];
  const cust: [number, number] = [order.lat, order.lng];
  return (
    <div className="space-y-3">
      <div className="h-44 overflow-hidden rounded-2xl">
        <MapBase theme="light" interactive={false} bounds={[cust, ...run.world.stores.map((s) => [s.lat, s.lng] as [number, number])]}>
          {run.world.stores.map((s) => (
            <span key={s.id}>
              <Polyline positions={run.judgeRoutes?.[s.id] ?? [[s.lat, s.lng], cust]} pathOptions={s.id === d.chosen
                ? { color: c.main, weight: 5 } : { color: "#525252", weight: 3, opacity: 0.75, dashArray: "5 7" }} />
              <StoreMarker lat={s.lat} lng={s.lng} name={s.name} color={s.id === d.chosen ? c.main : "#9ca3af"} active={s.id === d.chosen} label={s.id} />
            </span>
          ))}
          <Marker position={cust} icon={homeIcon("#ff5d8f", "You")} />
        </MapBase>
      </div>
      <table className="w-full text-xs">
        <thead className="text-neutral-500"><tr className="text-left">
          <th className="py-1 font-medium">Store</th><th className="font-medium">Dist</th><th className="font-medium">Items</th>
          <th className="font-medium">Queue</th><th className="font-medium">Exp. min</th></tr></thead>
        <tbody>
          {d.candidates.map((s) => (
            <tr key={s.store} className={`border-t ${s.store === d.chosen ? "font-semibold" : "text-neutral-500"}`} style={s.store === d.chosen ? { background: c.soft } : {}}>
              <td className="py-1.5 pl-1">{s.store === d.chosen ? "✓ " : ""}{s.name}{s.store === d.nearest ? <span className="ml-1 text-[10px] text-neutral-400">nearest</span> : null}</td>
              <td className="num">{s.distKm} km</td>
              <td className={`num ${s.itemsAvailable < s.itemsTotal ? "text-red-600" : ""}`}>{s.itemsAvailable}/{s.itemsTotal}</td>
              <td className="num">{s.queue}</td>
              <td className="num">{policy === "HYPERSPEED" ? s.expectedMin : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {(d.missing.length > 0 || d.substitutions.length > 0) && (
        <div className="rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">
          {d.missing.length > 0 && <p>Out of stock at every store it checked, removed at checkout (you are told before paying): <b>{d.missing.join(", ")}</b></p>}
          {d.substitutions.map((s) => <p key={s.from}>Substituted: {s.from} → <b>{s.to}</b></p>)}
        </div>
      )}
    </div>
  );
}

/* ---------------- 3. PICKING ---------------- */
export function FloorPlan({ run, rec, policy, t }: StageCtx) {
  const p = rec.stages.PICKING!;
  const L = run.world.layout;
  const W = (L.aisles + 1) * L.aisleGap + 1.5, H = L.aisleLen;
  const sx = 300 / W, sy = 200 / H;
  const X = (x: number) => 12 + x * sx, Y = (y: number) => 200 - y * sy + 8;
  const c = LIGHT[policy].main;
  const prods = new Map(run.world.products.map((x) => [x.sku, x]));
  // worker position along the path by elapsed picking time (walk share of total pick time)
  const prog = Math.max(0, Math.min(1, (t - p.start) / Math.max(1, p.end - p.start)));
  const segs = p.path.slice(1).map((q, i) => Math.abs(q[0] - p.path[i][0]) + Math.abs(q[1] - p.path[i][1]));
  const total = segs.reduce((a, b) => a + b, 0);
  let left = prog * total, wx = p.path[0][0], wy = p.path[0][1], reached = 0;
  for (let i = 0; i < segs.length; i++) {
    if (left <= segs[i]) {
      const f = segs[i] ? left / segs[i] : 0;
      wx = p.path[i][0] + (p.path[i + 1][0] - p.path[i][0]) * f;
      wy = p.path[i][1] + (p.path[i + 1][1] - p.path[i][1]) * f;
      break;
    }
    left -= segs[i];
    wx = p.path[i + 1][0]; wy = p.path[i + 1][1];
  }
  const picked = new Set<string>();
  p.skus.forEach((s) => {
    const pr = prods.get(s)!;
    const sxp = pr.aisle * L.aisleGap, syp = 1.5 + pr.slot * 1.8;
    // a shelf counts as picked once the walked distance passes the first visit
    let acc = 0;
    for (let i = 0; i < segs.length; i++) {
      acc += segs[i];
      if (Math.abs(p.path[i + 1][0] - sxp) < 0.01 && Math.abs(p.path[i + 1][1] - syp) < 0.01) {
        if (acc <= prog * total + 0.01) picked.add(s);
        break;
      }
    }
  });
  reached = picked.size;
  const elapsed = Math.max(0, Math.min(t, p.end) - p.start);
  return (
    <div className="space-y-2">
      <svg viewBox="0 0 330 220" className="w-full rounded-2xl bg-neutral-50">
        {Array.from({ length: L.aisles }, (_, a) => (
          <g key={a}>
            <rect x={X((a + 1) * L.aisleGap) - 9} y={Y(L.aisleLen - 1.2)} width={6} height={Y(1) - Y(L.aisleLen - 1.2)} rx={2} fill="#e5e7eb" />
            <rect x={X((a + 1) * L.aisleGap) + 3} y={Y(L.aisleLen - 1.2)} width={6} height={Y(1) - Y(L.aisleLen - 1.2)} rx={2} fill="#e5e7eb" />
            <text x={X((a + 1) * L.aisleGap)} y={Y(L.aisleLen) + 2} textAnchor="middle" fontSize="8" fill="#9ca3af">A{a + 1}</text>
          </g>
        ))}
        <rect x={X(0) - 8} y={Y(0) - 8} width={16} height={12} rx={3} fill="#111" />
        <text x={X(0) + 12} y={Y(0) + 2} fontSize="8" fill="#111">Pack</text>
        <polyline points={p.path.map(([x, y]) => `${X(x)},${Y(y)}`).join(" ")} fill="none" stroke={c} strokeWidth={2.5} strokeOpacity={0.35} strokeLinejoin="round" />
        {p.skus.map((s, i) => {
          const pr = prods.get(s)!;
          const x = X(pr.aisle * L.aisleGap), y = Y(1.5 + pr.slot * 1.8);
          return (
            <g key={s}>
              <circle cx={x} cy={y} r={8} fill={picked.has(s) ? c : "#fff"} stroke={c} strokeWidth={1.5} />
              <text x={x} y={y + 3} textAnchor="middle" fontSize="8">{pr.emoji}</text>
              <text x={x + 10} y={y - 6} fontSize="7" fill="#555">{i + 1}</text>
            </g>
          );
        })}
        <circle cx={X(wx)} cy={Y(wy)} r={6} fill="#ff5d8f" stroke="#111" strokeWidth={1.5} />
      </svg>
      <div className="grid grid-cols-4 gap-2">
        <Stat label="Walk" value={`${p.walkM.toFixed(0)} m`} hint={`other method ${p.otherMethodWalkM.toFixed(0)} m`} />
        <Stat label="Pick timer" value={mmss(elapsed)} hint={`of ${mmss(p.pickS)}`} />
        <Stat label="Picked" value={`${reached}/${p.skus.length}`} />
        <Stat label="Queue wait" value={`${p.queueWaitMin} min`} hint={p.picker} />
      </div>
      <p className="text-xs text-neutral-500">Route: {p.sequence.join(" → ")}</p>
    </div>
  );
}

/* ---------------- 4. PACKED ---------------- */
function Packed({ run, policy, rec, order, t }: StageCtx) {
  const d = rec.stages.PACKED!;
  const c = LIGHT[policy];
  const assigned = rec.stage_t.RIDER_ASSIGNED !== undefined && rec.stage_t.RIDER_ASSIGNED <= t;
  const waited = (assigned ? rec.stage_t.RIDER_ASSIGNED! : t) - d.packedAt;
  const store = rec.store_id!;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {(assigned && d.batch.length ? d.batch : [{ orderId: order.id, judge: true, lat: order.lat, lng: order.lng }]).map((b, i) => (
          <div key={b.orderId} className={`flex items-center gap-2 rounded-2xl border-2 px-3 py-2 ${b.judge ? "border-pink-400 bg-pink-50" : "border-neutral-200 bg-white"}`}>
            <Package size={18} style={{ color: c.main }} />
            <div>
              <p className="text-xs font-semibold">{b.judge ? "Your bag" : b.orderId}</p>
              {assigned && d.batch.length > 1 && <p className="text-[10px] text-neutral-500">stop {d.sequence.indexOf(b.orderId) + 1}</p>}
            </div>
            {i < d.batch.length - 1 && assigned && <span className="text-neutral-300">+</span>}
          </div>
        ))}
      </div>
      {assigned && d.batchId ? (
        <>
          <div className="rounded-2xl px-3 py-2 text-sm" style={{ background: c.soft }}>
            <b>{d.batchId}</b>: {d.batch.length} orders in one trip. Each keeps its own deadline and SLA result.
          </div>
          <div className="h-48 overflow-hidden rounded-2xl">
            <MapBase theme="light" interactive={false} bounds={[storePos(run, store), ...d.batch.map((b) => [b.lat, b.lng] as [number, number])]}>
              <StoreMarker lat={storePos(run, store)[0]} lng={storePos(run, store)[1]} name={storeName(run, store)} color={c.main} />
              {(() => {
                const legs = tripLegs(run, policy, rec);
                return legs.length ? legs.map((l, i) => <Polyline key={i} positions={legPath(l)} pathOptions={{ color: c.main, weight: 4, opacity: 0.85 }} />)
                  : <Polyline positions={[storePos(run, store), ...d.sequence.map((id) => { const b = d.batch.find((x) => x.orderId === id)!; return [b.lat, b.lng] as [number, number]; })]}
                    pathOptions={{ color: c.main, weight: 3, dashArray: "6 6" }} />;
              })()}
              {d.sequence.map((id, i) => { const b = d.batch.find((x) => x.orderId === id)!; return <Marker key={id} position={[b.lat, b.lng]} icon={stopIcon(i + 1, c.main, b.judge)} />; })}
            </MapBase>
          </div>
        </>
      ) : (
        <div className="rounded-2xl bg-neutral-50 px-3 py-2 text-sm text-neutral-600">
          {policy === "HYPERSPEED"
            ? (assigned ? "No compatible order nearby within the deadline rules, so it goes alone." : "Looking for compatible orders going the same way…")
            : "Packed in its own bag. Orders are never combined."}
        </div>
      )}
      <div className="grid grid-cols-2 gap-2">
        <Stat label="Packed at" value={`+${mmss(d.packedAt - order.created_t)}`} hint="after you ordered" />
        <Stat label={assigned ? "Waited for rider" : "Waiting for rider"} value={mmss(Math.max(0, waited))} />
      </div>
    </div>
  );
}

/* ---------------- 5. RIDER_ASSIGNED ---------------- */
function RiderAssigned({ run, policy, rec, order }: StageCtx) {
  const d = rec.stages.RIDER_ASSIGNED!;
  const at = rec.stage_t.RIDER_ASSIGNED!;
  const c = LIGHT[policy];
  const hs = policy === "HYPERSPEED";
  const sid = rec.store_id!;
  const sp = storePos(run, sid);
  const cust: [number, number] = [order.lat, order.lng];
  const chosen = d.candidates.find((x) => x.rider === d.chosen);
  const from: [number, number] = [d.fromLat, d.fromLng];
  const tracker = useMemo(() => makeRiderTracker(run, run.policies[policy]), [run, policy]);
  // the whole fleet a moment before the decision (so the chosen rider is still where it was picked from)
  const fleet = useMemo(() => tracker(at - 0.1), [tracker, at]);
  const busy = (r: (typeof fleet)[number]) => r.moving && (r.kind === "deliver" || r.kind === "to_store" || (!hs && r.kind === "return"));
  const allowed = (r: (typeof fleet)[number]) => hs || r.home === sid;
  const off = offlineAt(run, at);
  const isOff = (r: (typeof fleet)[number]) => off.has(r.id) && !r.moving;
  const free = fleet.filter((r) => !busy(r) && !isOff(r));
  const usable = free.filter(allowed);
  const toStore = run.policies[policy].legs.find((x) => x.rider === d.chosen && x.kind === "to_store" && x.orders.includes(rec.id));
  const trip = tripLegs(run, policy, rec);
  const waited = (at - rec.stage_t.PACKED!) / 60;
  return (
    <div className="space-y-3">
      <div className="h-60 overflow-hidden rounded-2xl">
        <MapBase theme="light" interactive={false} bounds={[sp, from, cust, ...run.world.stores.map((s) => [s.lat, s.lng] as [number, number])]}>
          {run.world.stores.map((s) => <StoreMarker key={s.id} lat={s.lat} lng={s.lng} name={s.name} color={s.id === sid ? c.main : "#9ca3af"} label={s.id} />)}
          {trip.map((l, i) => <Polyline key={i} positions={legPath(l)} pathOptions={{ color: c.main, weight: 3, opacity: 0.35 }} />)}
          {fleet.filter((r) => r.id !== d.chosen).map((r) => (
            <Marker key={r.id} position={[r.lat, r.lng]}
              icon={riderIcon(isOff(r) ? "#f59e0b" : busy(r) ? "#d4d4d4" : allowed(r) ? c.main : "#9ca3af", { dim: isOff(r) || busy(r) || !allowed(r) })} />
          ))}
          {toStore && <Polyline positions={legPath(toStore)} pathOptions={{ color: c.main, weight: 5, dashArray: "6 6" }} />}
          <Marker position={cust} icon={homeIcon("#ff5d8f", "You")} />
          <Marker position={from} icon={riderIcon(c.main, { big: true, label: d.chosen })} />
        </MapBase>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-neutral-600">
        <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-full border border-black" style={{ background: c.main }} /> free, can be used ({usable.length})</span>
        {!hs && <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-full border border-black bg-neutral-400 opacity-40" /> free but based at another store ({free.length - usable.length})</span>}
        <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-full border border-black bg-neutral-300 opacity-40" /> busy ({fleet.filter(busy).length})</span>
        {off.size > 0 && <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-full border border-black bg-amber-500 opacity-40" /> offline, rider shortage ({fleet.filter(isOff).length})</span>}
      </div>
      <div className="grid grid-cols-3 gap-2">
        <Stat label="Waited for a rider" value={`${waited.toFixed(1)} min`} hint="after the bag was packed" />
        <Stat label="Riders it could use" value={`${usable.length} of ${fleet.length}`} hint={hs ? "any store, any free rider" : `only ${storeName(run, sid)} riders`} />
        <Stat label="Rider reaches store" value={d.reachMin > 0 ? `${d.reachMin} min` : "already there"} />
      </div>
      {d.crossStore && (
        <p className="flex items-center gap-1.5 rounded-xl bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
          <ArrowRightLeft size={13} /> Cross-store dispatch: {d.chosen} is based at {storeName(run, chosen?.home)}, now serving {storeName(run, rec.store_id)}.
        </p>
      )}
      <table className="w-full text-xs">
        <thead className="text-neutral-500"><tr className="text-left">
          <th className="py-1 font-medium">Rider</th><th className="font-medium">Where</th><th className="font-medium">Reach</th>
          <th className="font-medium">Done</th><th className="font-medium">{hs ? "Score" : "Status"}</th></tr></thead>
        <tbody>
          {d.candidates.slice(0, 5).map((x) => (
            <tr key={x.rider} className={`border-t ${x.rider === d.chosen ? "font-semibold" : "text-neutral-500"}`} style={x.rider === d.chosen ? { background: c.soft } : {}}>
              <td className="py-1.5 pl-1">{x.rider === d.chosen ? "✓ " : ""}{x.rider}</td>
              <td>{x.where}</td><td className="num">{x.reachMin} min</td><td className="num">{x.deliveries}</td>
              <td className="num">{hs ? x.score?.toFixed(1) : x.status}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------------- 6. OUT_FOR_DELIVERY ---------------- */
function OutForDelivery({ run, policy, rec, order, t }: StageCtx) {
  const d = rec.stages.OUT_FOR_DELIVERY!;
  const c = LIGHT[policy];
  const sp = storePos(run, d.store);
  const tracker = useMemo(() => makeRiderTracker(run, run.policies[policy]), [run, policy]);
  const me = tracker(t).find((r) => r.id === d.rider)!;
  const mine = d.stops.find((s) => s.orderId === order.id)!;
  const pts: [number, number][] = [sp, ...d.stops.map((s) => [s.lat, s.lng] as [number, number])];
  const left = mine.delivered - t;
  const trip = tripLegs(run, policy, rec);
  return (
    <div className="space-y-3">
      <div className={`relative h-52 overflow-hidden rounded-2xl ${raining(run, t) ? "rain-fx" : ""}`}>
        <MapBase theme="light" interactive={false} bounds={pts}>
          <StoreMarker lat={sp[0]} lng={sp[1]} name={storeName(run, d.store)} color={c.main} />
          {trip.length ? trip.map((l, i) => (
            <Polyline key={i} positions={legPath(l)} pathOptions={{ color: c.main, weight: 5, opacity: t >= l.t1 ? 0.35 : 0.9 }} />
          )) : <Polyline positions={pts} pathOptions={{ color: c.main, weight: 4, opacity: 0.8 }} />}
          {d.stops.map((s, i) => <Marker key={s.orderId} position={[s.lat, s.lng]} icon={stopIcon(i + 1, c.main, s.orderId === order.id)} />)}
          {t >= d.depart && t <= mine.delivered + 60 && <Marker position={[me.lat, me.lng]} icon={riderIcon(c.main, { big: true, label: d.rider })} />}
        </MapBase>
      </div>
      <div className="grid grid-cols-3 gap-2">
        <Stat label={left > 0 ? "Arriving in" : "Arrived"} value={left > 0 ? mmss(left) : "✓"} />
        <Stat label="Your stop" value={`${d.stopIndex} of ${d.stops.length}`} />
        <Stat label="Route" value={`${d.routeKm} km`} hint={d.stops.length > 1 ? "shared trip" : "single trip"} />
      </div>
    </div>
  );
}

/* ---------------- 7. DELIVERED ---------------- */
function Delivered({ rec, order }: StageCtx) {
  const actual = (rec.delivered_t! - order.created_t) / 60;
  const promised = (order.promised_t - order.created_t) / 60;
  const ok = rec.delivered_t! <= order.promised_t;
  const etaErr = rec.eta_pred_t ? Math.abs(rec.delivered_t! - rec.eta_pred_t) / 60 : null;
  return (
    <div className="space-y-3">
      <div className={`flex items-center gap-3 rounded-2xl px-4 py-3 ${ok ? "bg-lime/40" : "bg-red-50"}`}>
        {ok ? <Check className="text-green-700" /> : <Clock className="text-red-600" />}
        <div>
          <p className="text-2xl font-semibold num">{actual.toFixed(1)} min</p>
          <p className="text-xs text-neutral-600">{ok ? "Delivered within the promise" : `${(actual - promised).toFixed(1)} min late`} ({promised} min promised)</p>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <Stat label="Rider distance (your share)" value={`${rec.dist_km.toFixed(2)} km`} />
        <Stat label="Delivery cost (your share)" value={`₹${rec.cost.toFixed(0)}`} hint="rider time + km + picking" />
        <Stat label="ETA shown at checkout" value={rec.eta_pred_t ? `${((rec.eta_pred_t - order.created_t) / 60).toFixed(1)} min` : "—"} />
        <Stat label="ETA error" value={etaErr !== null ? `${etaErr.toFixed(1)} min` : "—"} />
      </div>
      {rec.missing.length > 0 && <p className="rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">Removed at checkout, out of stock: {rec.missing.join(", ")}</p>}
    </div>
  );
}

export function StageBody(props: StageCtx & { stage: Stage }) {
  const { rec, stage, t } = props;
  if (rec.status === "CANCELLED" && stage !== "PLACED" && stage !== "STORE_ASSIGNED")
    return <p className="rounded-2xl bg-red-50 p-4 text-sm text-red-700">Cancelled at checkout: no store had any of these items.</p>;
  const at = rec.stage_t[stage];
  if (at === undefined || at > t || !rec.stages[stage as keyof OrderRecord["stages"]] && stage !== "DELIVERED")
    return (
      <div className="grid h-56 place-items-center rounded-2xl border-2 border-dashed border-neutral-200 text-sm text-neutral-400">
        <div className="text-center"><Clock className="mx-auto mb-1" /> Not reached yet</div>
      </div>
    );
  switch (stage) {
    case "PLACED": return <Placed {...props} />;
    case "STORE_ASSIGNED": return <StoreAssigned {...props} />;
    case "PICKING": return <FloorPlan {...props} />;
    case "PACKED": return <Packed {...props} />;
    case "RIDER_ASSIGNED": return <RiderAssigned {...props} />;
    case "OUT_FOR_DELIVERY": return <OutForDelivery {...props} />;
    case "DELIVERED": return <Delivered {...props} />;
  }
}

/** One-line explanation of what this policy did at this stage. */
export function stageReason(run: Run, rec: OrderRecord, stage: Stage, policy: Policy): string {
  const hs = policy === "HYPERSPEED";
  switch (stage) {
    case "PLACED": return hs ? "Checks every item at all stores, reads zone demand trend and flags stock-out risks." : "Queues the order and checks stock store by store, nearest first; no demand forecast.";
    case "STORE_ASSIGNED": return rec.stages.STORE_ASSIGNED?.reason ?? "";
    case "PICKING": {
      const p = rec.stages.PICKING; if (!p) return "";
      return hs ? `Shortest aisle route: ${p.walkM.toFixed(0)} m walked (list order would be ${p.otherMethodWalkM.toFixed(0)} m).`
        : `Items picked in list order: ${p.walkM.toFixed(0)} m walked.`;
    }
    case "PACKED": {
      const p = rec.stages.PACKED; if (!p) return "";
      if (!hs) return "One bag, one trip; waits for a free rider from the same store.";
      return p.batchId ? `Combined into ${p.batchId} with ${p.batch.length - 1} nearby order(s) without breaking anyone's deadline.` : "No safe batch partner, ships alone.";
    }
    case "RIDER_ASSIGNED": return rec.stages.RIDER_ASSIGNED?.reason ?? "";
    case "OUT_FOR_DELIVERY": {
      const d = rec.stages.OUT_FOR_DELIVERY; if (!d) return "";
      return hs ? `Stop order chosen to minimise total waiting across the trip (${d.stops.length} stop${d.stops.length > 1 ? "s" : ""}, ${d.routeKm} km).`
        : `Direct trip to your door (${d.routeKm} km), rider returns to ${storeName(run, d.store)} after.`;
    }
    case "DELIVERED": return hs ? "Delivery, ETA error, distance and cost recorded with the full decision history." : "Delivery time recorded.";
  }
}
