import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { CircleMarker, Marker, Polyline, Tooltip } from "react-leaflet";
import { BarChart3, Star } from "lucide-react";
import { useRun } from "../components/useRun";
import Loading from "../components/Loading";
import OrdersTimeline from "../components/OrdersTimeline";
import PhoneQR from "../components/PhoneQR";
import DarkNav from "../components/DarkNav";
import MapBase from "../components/MapBase";
import PlaybackBar from "../components/PlaybackBar";
import { COLOR, homeIcon, StoreMarker } from "../components/markers";
import { usePlayback } from "../lib/playback";
import { DisruptionBar, offlineAt, raining } from "../components/Disruptions";
import { liveKpis, makeRiderTracker, remaining, runEnd, stageAt } from "../lib/sim";
import { clock, mmss } from "../lib/format";
import { POLICIES, STAGES, STAGE_LABEL, type Policy, type Run } from "../types";
import { CountUp, Tilt } from "../lib/motion";
import { typing } from "../lib/presenter";
import { webglOk, type Map3DData } from "../components/map3d";

const CityMap3D = lazy(() => import("../components/CityMap3D"));
const MODE_KEY = "hs-map-mode";
function useMapMode(): ["3d" | "2d", (m: "3d" | "2d") => void] {
  const [mode, setMode] = useState<"3d" | "2d">(() => (localStorage.getItem(MODE_KEY) === "2d" || !webglOk() ? "2d" : "3d"));
  return [mode, (m) => { localStorage.setItem(MODE_KEY, m); setMode(m); }];
}

const NAME: Record<Policy, string> = { TRADITIONAL: "Traditional", HYPERSPEED: "SyncDispatch" };
// greys while waiting, then distinct hues; yellow and blue are kept for the two systems
const STAGE_COLORS = ["#c3c7ce", "#959ba5", "#30b0c7", "#10b981", "#a78bfa", "#7c3aed", "#2468e8"];

export default function Ops() {
  const { runId } = useParams();
  const { run, error } = useRun(runId);
  if (!run) return <Loading error={error} />;
  return <OpsInner run={run} />;
}

function OpsInner({ run }: { run: Run }) {
  const end = useMemo(() => runEnd(run), [run]);
  const pb = usePlayback(0, end, 30, run.runId);
  const [mode, setMode] = useMapMode();
  const nav = useNavigate();
  const k = { TRADITIONAL: liveKpis(run, run.policies.TRADITIONAL, pb.t), HYPERSPEED: liveKpis(run, run.policies.HYPERSPEED, pb.t) };
  const done = pb.t >= end - 1;
  // Space = play / pause, arrows = back / forward one simulated minute
  const pbRef = useRef(pb);
  pbRef.current = pb;
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (typing(e) || e.metaKey || e.ctrlKey || e.altKey) return;
      const p = pbRef.current;
      if (e.key === " ") { e.preventDefault(); if (!p.playing && p.t >= p.end) p.seek(p.start); p.setPlaying(!p.playing); }
      else if (e.key === "ArrowRight") { e.preventDefault(); p.seek(Math.min(p.end, p.t + 60)); }
      else if (e.key === "ArrowLeft") { e.preventDefault(); p.seek(Math.max(p.start, p.t - 60)); }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);

  return (
    <div className="dark-app min-h-full pb-8">
      <DarkNav tight runId={run.runId} right={
        <div className="flex items-center gap-2">
          {run.judgeOrderId && <span className="hidden sm:block"><PhoneQR runId={run.runId} pb={pb} compact /></span>}
          <Link to={`/results/${run.runId}`} className={`pill flex items-center gap-1.5 ${done ? "bg-hs text-panel" : "border border-line text-fg/80"}`}>
            <BarChart3 size={15} /> {done ? "See results" : "Results"}
          </Link>
        </div>} />
      <div className="grid grid-cols-1 gap-4 px-4 sm:px-6 lg:grid-cols-[320px_minmax(0,1fr)]">
        {/* left column */}
        <aside className="min-w-0 space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <Kpi title="Avg delivery" a={k.TRADITIONAL.avgMin} b={k.HYPERSPEED.avgMin} decimals={1} unit="min" hint="placed → at the door, orders delivered so far" />
            <Kpi title="On-time (so far)" a={k.TRADITIONAL.onTime} b={k.HYPERSPEED.onTime} unit="%" hint="share within the 20-min promise" />
            <Kpi title="Delivered" a={k.TRADITIONAL.delivered} b={k.HYPERSPEED.delivered} unit={`/ ${k.HYPERSPEED.placed}`} hint="handed over / placed so far" />
            <Kpi title="Active orders" a={k.TRADITIONAL.active} b={k.HYPERSPEED.active} unit="" hint="placed but not delivered: the backlog" />
          </div>
          <div className="card p-5">
            <p className="text-lg">Status overview</p>
            <p className="mb-3 text-xs text-fg/50">Every order placed so far, split by the stage it is in right now. A long &ldquo;Packed&rdquo; segment means bags are sitting on counters waiting for riders.</p>
            {POLICIES.map((p) => {
              const tot = Math.max(1, k[p].placed);
              return (
                <div key={p} className="mb-3">
                  <p className="mb-1 text-xs" style={{ color: COLOR[p] }}>{NAME[p]}</p>
                  <div className="flex h-4 gap-0.5 overflow-hidden rounded-full bg-panel2">
                    {STAGES.map((s, i) => (k[p].stages[s] ?? 0) > 0 && (
                      <div key={s} title={`${STAGE_LABEL[s]}: ${k[p].stages[s]}`} className="transition-[width] duration-500 ease-out" style={{ width: `${(100 * k[p].stages[s]) / tot}%`, background: STAGE_COLORS[i] }} />
                    ))}
                  </div>
                </div>
              );
            })}
            <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1">
              {STAGES.map((s, i) => <span key={s} className="flex items-center gap-1 text-[11px] text-fg/60"><span className="h-2 w-2 rounded-full" style={{ background: STAGE_COLORS[i] }} />{STAGE_LABEL[s]}</span>)}
            </div>
          </div>
          <EventFeed run={run} t={pb.t} />
          <div className="card p-4 text-xs text-fg/60">
            <p>Run <b className="text-fg">{run.runId}</b> · seed {run.config.seed}</p>
            <p>{run.config.order_count} orders{run.judgeOrderId ? " + yours" : ""} · {run.config.riders} riders · {run.config.demand} · {run.config.distribution}</p>
          </div>
        </aside>

        {/* right */}
        <main className="min-w-0 space-y-4">
          <PlaybackBar pb={pb} />
          <DisruptionBar run={run} t={pb.t} />
          <div className="flex flex-wrap items-center justify-between gap-2 px-2">
            <span className="text-sm text-fg/70">{mode === "3d" ? "3D city: each store's tower grows with the orders inside it. Press Your order to fly down to street level and see the buildings. Drag to pan, right-drag to tilt; both maps move together." : "Flat map"}</span>
            <div className="flex rounded-full border border-line bg-[#eceef1] p-0.5 text-sm" role="group" aria-label="Map view">
              {(["3d", "2d"] as const).map((m) => (
                <button key={m} onClick={() => setMode(m)} disabled={m === "3d" && !webglOk()} aria-pressed={mode === m}
                  className={`rounded-full px-3 py-1 ${mode === m ? "bg-white text-fg shadow-sm" : "text-fg/60 hover:text-fg"} disabled:opacity-40`}>{m === "3d" ? "3D map" : "2D map"}</button>
              ))}
            </div>
          </div>
          <p className="px-2 text-xs text-fg/55">
            <b className="text-fg/80">How to read the maps:</b> the same evening runs twice, Traditional on the left and SyncDispatch on the right.
            Small dots are customers waiting, coloured by stage (legend on the left). The number on each store is how many orders are inside it (queued, being picked or packed).
            Coloured riders are moving, with the road still to drive drawn as a line; grey riders are idle, and dark riders ringed in amber are offline (rider shortage). A blue streaked map means it is raining. Your order is the violet pin.
          </p>
          <div className="grid gap-4 xl:grid-cols-2">
            {POLICIES.map((p) => <CityMap key={p} run={run} policy={p} t={pb.t} active={k[p].active} delivered={k[p].delivered} mode={mode} />)}
          </div>
          <OrdersTimeline run={run} t={pb.t} start={pb.start} end={pb.end} onOpen={(id) => id === run.judgeOrderId && nav(`/track/${run.runId}`)} />
          <OrdersTable run={run} t={pb.t} onOpen={(id) => id === run.judgeOrderId && nav(`/track/${run.runId}`)} />
        </main>
      </div>
    </div>
  );
}

function Kpi({ title, a, b, decimals = 0, unit, hint }: { title: string; a: number; b: number; decimals?: number; unit: string; hint: string }) {
  return (
    <Tilt className={`rounded-[16px] p-4 card`} max={7}>
      <p className="text-sm opacity-80">{title}</p>
      <div className="mt-3 flex items-baseline gap-2">
        <span className="num pop-sm text-2xl font-medium text-tr-soft"><CountUp value={a} decimals={decimals} duration={450} /></span>
        <span className="text-xs opacity-50">→</span>
        <span className={`num pop text-2xl font-semibold text-hs`}><CountUp value={b} decimals={decimals} duration={450} /></span>
      </div>
      <p className="mt-0.5 text-[11px] opacity-50">{unit} · Trad → SD</p>
      <p className="mt-1 text-[11px] leading-tight opacity-60">{hint}</p>
    </Tilt>
  );
}

function CityMap({ run, policy, t, active, delivered, mode }: { run: Run; policy: Policy; t: number; active: number; delivered: number; mode: "3d" | "2d" }) {
  const res = run.policies[policy];
  const tracker = useMemo(() => makeRiderTracker(run, res), [run, res]);
  const riders = tracker(t);
  const offline = offlineAt(run, t);
  const color = COLOR[policy];
  const bounds = useMemo(() => {
    const [a, b, c, d] = run.world.bbox;
    return [[a, c], [b, d]] as [number, number][];
  }, [run]);
  const queue: Record<string, number> = {};
  const live = run.orders.filter((o) => {
    if (o.created_t > t) return false;
    const r = res.orders[o.id];
    const s = stageAt(r, t);
    if (s === "STORE_ASSIGNED" || s === "PICKING" || s === "PACKED") queue[r.store_id!] = (queue[r.store_id!] ?? 0) + 1;
    return s !== "DELIVERED" && s !== "CANCELLED";
  });
  const data3d: Map3DData = {
    stores: run.world.stores.map((s) => ({ id: s.id, name: s.name, lat: s.lat, lng: s.lng, queue: queue[s.id] ?? 0 })),
    orders: live.map((o) => {
      const s = stageAt(res.orders[o.id], t);
      const i = STAGES.indexOf(s as (typeof STAGES)[number]);
      return { id: o.id, lat: o.lat, lng: o.lng, judge: o.judge, color: STAGE_COLORS[i] ?? "#5b616b", tip: `${o.id}: ${s ? STAGE_LABEL[s as (typeof STAGES)[number]] : ""}` };
    }),
    routes: riders.filter((r) => r.moving && r.leg && (r.kind === "deliver" || r.kind === "to_store"))
      .map((r) => ({ coords: remaining(r.leg!, t) as [number, number][], opacity: r.kind === "deliver" ? 0.9 : 0.45 })),
    riders: riders.map((r) => offline.has(r.id) && !r.moving
      ? { id: r.id, lat: r.lat, lng: r.lng, fill: "#e6e8ec", stroke: "#f59e0b", r: 4, tip: `${r.id} (home ${r.home}) · offline (rider shortage)` }
      : { id: r.id, lat: r.lat, lng: r.lng, fill: r.moving ? color : "#c3c7ce", stroke: "#e6e8ec", r: r.moving ? 5.5 : 4,
          tip: `${r.id} (home ${r.home}) · ${r.moving ? (r.kind === "deliver" ? `delivering ${r.orders.join(", ")}` : r.kind) : "idle"}` }),
  };
  return (
    <div className={`card relative ${mode === "3d" ? "h-[520px]" : "h-[430px]"} overflow-hidden ${raining(run, t) ? "rain-fx" : ""}`}>
      <div className="absolute top-3 left-3 z-[500] flex items-center gap-2 rounded-full border border-line bg-white px-4 py-1.5 text-fg shadow-[0_4px_12px_rgba(0,0,0,.08)]">
        <span className="h-2.5 w-2.5 rounded-full" style={{ background: color, outline: "1px solid #0003" }} />
        <span className="font-semibold">{NAME[policy]}</span>
        <span className="text-sm text-fg/50">active {active} · delivered {delivered}</span>
        {raining(run, t) && <span className="rounded-full bg-blue-500 px-2 py-0.5 text-xs font-semibold text-white">raining</span>}
        {offline.size > 0 && <span className="rounded-full bg-amber-500 px-2 py-0.5 text-xs font-semibold text-fg">{offline.size} riders offline</span>}
      </div>
      {mode === "3d" ? (
        <Suspense fallback={<div className="grid h-full place-items-center text-sm text-fg/50">Loading 3D map…</div>}>
          <CityMap3D data={data3d} accent={color} bbox={run.world.bbox as [number, number, number, number]} group={`ops-${run.runId}`} focus={run.orders.find((o) => o.judge)} />
        </Suspense>
      ) : (
        <MapBase bounds={bounds}>
          {run.world.stores.map((s) => <StoreMarker key={s.id} lat={s.lat} lng={s.lng} name={`${s.name}: ${queue[s.id] ?? 0} in store`} color={color} label={`${queue[s.id] ?? 0}`} />)}
          {live.map((o) => {
            const s = stageAt(res.orders[o.id], t);
            const i = STAGES.indexOf(s as (typeof STAGES)[number]);
            return o.judge ? <Marker key={o.id} position={[o.lat, o.lng]} icon={homeIcon("#7c4dff", "You")} /> : (
              <CircleMarker key={o.id} center={[o.lat, o.lng]} radius={4} pathOptions={{ color: STAGE_COLORS[i] ?? "#5b616b", fillOpacity: 0.9, weight: 1 }}>
                <Tooltip>{o.id}: {s ? STAGE_LABEL[s as (typeof STAGES)[number]] : ""}</Tooltip>
              </CircleMarker>
            );
          })}
          {riders.filter((r) => r.moving && r.leg && (r.kind === "deliver" || r.kind === "to_store")).map((r) => (
            <Polyline key={r.id + "l"} positions={remaining(r.leg!, t)} pathOptions={{ color, weight: 2.5, opacity: r.kind === "deliver" ? 0.85 : 0.45 }} />
          ))}
          {riders.map((r) => offline.has(r.id) && !r.moving ? (
            <CircleMarker key={r.id} center={[r.lat, r.lng]} radius={4}
              pathOptions={{ color: "#f59e0b", weight: 2, dashArray: "2 2", fillColor: "#17191e", fillOpacity: 0.9 }}>
              <Tooltip>{r.id} (home {r.home}) · offline (rider shortage)</Tooltip>
            </CircleMarker>
          ) : (
            <CircleMarker key={r.id} center={[r.lat, r.lng]} radius={r.moving ? 5.5 : 4}
              pathOptions={{ color: "#17191e", weight: 1.5, fillColor: r.moving ? color : "#959ba5", fillOpacity: r.moving ? 1 : 0.7 }}>
              <Tooltip>{r.id} (home {r.home}) · {r.moving ? (r.kind === "deliver" ? `delivering ${r.orders.join(", ")}` : r.kind) : "idle"}</Tooltip>
            </CircleMarker>
          ))}
        </MapBase>
      )}
    </div>
  );
}

function EventFeed({ run, t }: { run: Run; t: number }) {
  const ev = useMemo(() => [...run.policies.TRADITIONAL.events, ...run.policies.HYPERSPEED.events]
    .filter((e) => e.type === "BATCH_CREATED" && !e.orderId || e.type === "REPOSITION" || e.type.startsWith("RESTOCK") || e.type === "RIDER_BREAK"
      || e.type === "DISRUPTION" || e.type === "TRANSFER_PLANNED"
      || (e.type === "STORE_ASSIGNED" && e.policy === "HYPERSPEED" && e.text.includes("farther")) || e.type === "CANCELLED")
    .sort((a, b) => a.t - b.t), [run]);
  const shown = ev.filter((e) => e.t <= t).slice(-7).reverse();
  return (
    <div className="card p-5">
      <p className="text-lg">Decisions & events</p>
      <p className="mb-3 text-xs text-fg/50">Disruptions and how each system answers them, moves only SyncDispatch makes (store switches, batches, rider repositioning, stock transfers, early restocks), and cancellations. Newest first.</p>
      <div className="space-y-2.5">
        {shown.map((e) => (
          <div key={`${e.policy}-${e.t}-${e.type}-${e.text}`} className="feed-in text-xs">
            <p className="flex items-center gap-1.5 text-fg/50">
              <span className="h-2 w-2 rounded-full" style={{ background: COLOR[e.policy] }} />{clock(e.t)} · {e.type.replace("_", " ").toLowerCase()}
            </p>
            <p className="mt-0.5 text-fg/85">{e.text}</p>
          </div>
        ))}
        {!shown.length && <p className="text-sm text-fg/60">Press play to start the evening.</p>}
      </div>
    </div>
  );
}

function OrdersTable({ run, t, onOpen }: { run: Run; t: number; onOpen: (id: string) => void }) {
  const [filter, setFilter] = useState<"all" | "mine" | "active" | "delivered">("all");
  const T = run.policies.TRADITIONAL.orders, H = run.policies.HYPERSPEED.orders;
  const rows = run.orders.filter((o) => o.created_t <= t).filter((o) => {
    if (filter === "mine") return o.judge;
    const st = stageAt(H[o.id], t), stt = stageAt(T[o.id], t);
    if (filter === "active") return st !== "DELIVERED" || stt !== "DELIVERED";
    if (filter === "delivered") return st === "DELIVERED" && stt === "DELIVERED";
    return true;
  }).sort((a, b) => Number(b.judge) - Number(a.judge) || b.created_t - a.created_t).slice(0, 60);
  const cell = (id: string, rec: typeof T[string], color: string) => {
    const s = stageAt(rec, t);
    const o = run.orders.find((x) => x.id === id)!;
    const dur = rec.delivered_t !== null && rec.delivered_t <= t ? rec.delivered_t - o.created_t : null;
    return (
      <td className="py-2.5">
        <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: s === "DELIVERED" ? color : s === "CANCELLED" ? "#ef4444" : "#5b616b" }} />
          {s === "CANCELLED" ? "Cancelled" : s ? STAGE_LABEL[s] : "—"}
          {dur !== null && <span className={`num text-xs ${dur <= o.promised_t - o.created_t ? "text-fg/50" : "text-red-700"}`}>{mmss(dur)}</span>}
          {rec.batch_id && rec.stage_t.RIDER_ASSIGNED !== undefined && rec.stage_t.RIDER_ASSIGNED <= t && <span className="rounded bg-fg/10 px-1 text-[10px]">{rec.batch_id}</span>}
        </span>
      </td>
    );
  };
  return (
    <div className="card p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <p className="text-2xl">Orders</p>
        <div className="flex flex-wrap gap-2">
          {(["all", "mine", "active", "delivered"] as const).map((f) => (
            <button key={f} onClick={() => setFilter(f)} className={`pill ${filter === f ? "bg-fg text-panel" : "bg-panel2 text-fg/80"}`}>
              {f === "mine" ? "Mine" : f[0].toUpperCase() + f.slice(1)}
            </button>
          ))}
        </div>
      </div>
      <div className="max-h-[440px] overflow-auto">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-panel text-left text-fg/60"><tr>
          <th className="py-2 font-normal">Order</th><th className="font-normal">Placed</th><th className="font-normal">Items</th>
          <th className="font-normal">Traditional</th><th className="font-normal">SyncDispatch</th></tr></thead>
        <tbody>
          {rows.map((o) => (
            <tr key={o.id} onClick={() => onOpen(o.id)} className={`border-t border-line ${o.judge ? "cursor-pointer bg-fg/5" : ""}`}>
              <td className="py-2.5">{o.judge && <Star size={13} className="mr-1 inline text-[#7c4dff]" fill="currentColor" />}{o.id}</td>
              <td className="num text-fg/60">{clock(o.created_t)}</td>
              <td className="text-fg/60">{o.items.map((i) => i.emoji).join("")}</td>
              {cell(o.id, T[o.id], COLOR.TRADITIONAL)}
              {cell(o.id, H[o.id], COLOR.HYPERSPEED)}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      {!rows.length && <p className="py-6 text-center text-fg/60">No orders yet at {clock(t)}.</p>}
    </div>
  );
}
