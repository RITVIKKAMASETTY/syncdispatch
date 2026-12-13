import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { CircleMarker, Marker, Polyline, Tooltip } from "react-leaflet";
import { BarChart3, Star } from "lucide-react";
import { useRun } from "../components/useRun";
import Loading from "../components/Loading";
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

const NAME: Record<Policy, string> = { TRADITIONAL: "Traditional", HYPERSPEED: "HyperSpeed" };
const STAGE_COLORS = ["#555", "#777", "#f59e0b", "#38bdf8", "#c9bcff", "#7b5cff", "#c6f15a"];

export default function Ops() {
  const { runId } = useParams();
  const { run, error } = useRun(runId);
  if (!run) return <Loading error={error} />;
  return <OpsInner run={run} />;
}

function OpsInner({ run }: { run: Run }) {
  const end = useMemo(() => runEnd(run), [run]);
  const pb = usePlayback(0, end, 30, run.runId);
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
      <DarkNav runId={run.runId} right={
        <Link to={`/results/${run.runId}`} className={`pill flex items-center gap-1.5 ${done ? "bg-lime text-black" : "border border-line text-white/80"}`}>
          <BarChart3 size={15} /> {done ? "See results" : "Results"}
        </Link>} />
      <div className="grid gap-4 px-6 lg:grid-cols-[320px_1fr]">
        {/* left column */}
        <aside className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <Kpi title="Avg delivery" a={k.TRADITIONAL.avgMin} b={k.HYPERSPEED.avgMin} decimals={1} unit="min" hint="placed → at the door, orders delivered so far" highlight />
            <Kpi title="On-time (so far)" a={k.TRADITIONAL.onTime} b={k.HYPERSPEED.onTime} unit="%" hint="share within the 20-min promise" />
            <Kpi title="Delivered" a={k.TRADITIONAL.delivered} b={k.HYPERSPEED.delivered} unit={`/ ${k.HYPERSPEED.placed}`} hint="handed over / placed so far" />
            <Kpi title="Active orders" a={k.TRADITIONAL.active} b={k.HYPERSPEED.active} unit="" hint="placed but not delivered: the backlog" />
          </div>
          <div className="card p-5">
            <p className="text-lg">Status overview</p>
            <p className="mb-3 text-xs text-white/50">Every order placed so far, split by the stage it is in right now. A long &ldquo;Packed&rdquo; segment means bags are sitting on counters waiting for riders.</p>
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
              {STAGES.map((s, i) => <span key={s} className="flex items-center gap-1 text-[11px] text-white/60"><span className="h-2 w-2 rounded-full" style={{ background: STAGE_COLORS[i] }} />{STAGE_LABEL[s]}</span>)}
            </div>
          </div>
          <EventFeed run={run} t={pb.t} />
          <div className="card p-4 text-xs text-white/60">
            <p>Run <b className="text-white">{run.runId}</b> · seed {run.config.seed}</p>
            <p>{run.config.order_count} orders{run.judgeOrderId ? " + yours" : ""} · {run.config.riders} riders · {run.config.demand} · {run.config.distribution}</p>
          </div>
        </aside>

        {/* right */}
        <main className="space-y-4">
          <PlaybackBar pb={pb} />
          <DisruptionBar run={run} t={pb.t} dark />
          <p className="px-2 text-xs text-white/55">
            <b className="text-white/80">How to read the maps:</b> the same evening runs twice, Traditional on the left and HyperSpeed on the right.
            Small dots are customers waiting, coloured by stage (legend on the left). The number on each store is how many orders are inside it (queued, being picked or packed).
            Coloured riders are moving, with the road still to drive drawn as a line; grey riders are idle, and dark riders ringed in amber are offline (rider shortage). A blue streaked map means it is raining. Your order is the pink pin.
          </p>
          <div className="grid gap-4 xl:grid-cols-2">
            {POLICIES.map((p) => <CityMap key={p} run={run} policy={p} t={pb.t} active={k[p].active} delivered={k[p].delivered} />)}
          </div>
          <OrdersTable run={run} t={pb.t} onOpen={(id) => id === run.judgeOrderId && nav(`/track/${run.runId}`)} />
        </main>
      </div>
    </div>
  );
}

function Kpi({ title, a, b, decimals = 0, unit, hint, highlight }: { title: string; a: number; b: number; decimals?: number; unit: string; hint: string; highlight?: boolean }) {
  return (
    <Tilt className={`rounded-[20px] p-4 ${highlight ? "bg-white text-black" : "card"}`} max={7}>
      <p className="text-sm opacity-80">{title}</p>
      <div className="mt-3 flex items-baseline gap-2">
        <span className="num pop-sm text-2xl font-medium text-[#7b5cff]"><CountUp value={a} decimals={decimals} duration={450} /></span>
        <span className="text-xs opacity-50">→</span>
        <span className={`num pop text-2xl font-semibold ${highlight ? "rounded-md bg-black px-1.5 text-lime" : "text-lime"}`}><CountUp value={b} decimals={decimals} duration={450} /></span>
      </div>
      <p className="mt-0.5 text-[11px] opacity-50">{unit} · Trad → HS</p>
      <p className="mt-1 text-[11px] leading-tight opacity-60">{hint}</p>
    </Tilt>
  );
}

function CityMap({ run, policy, t, active, delivered }: { run: Run; policy: Policy; t: number; active: number; delivered: number }) {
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
  return (
    <div className={`card relative h-[430px] overflow-hidden ${raining(run, t) ? "rain-fx" : ""}`}>
      <div className="absolute top-3 left-3 z-[500] flex items-center gap-2 rounded-full bg-white px-4 py-1.5 text-black">
        <span className="h-2.5 w-2.5 rounded-full" style={{ background: color, outline: "1px solid #0003" }} />
        <span className="font-semibold">{NAME[policy]}</span>
        <span className="text-sm text-black/60">active {active} · delivered {delivered}</span>
        {raining(run, t) && <span className="rounded-full bg-blue-500 px-2 py-0.5 text-xs font-semibold text-white">raining</span>}
        {offline.size > 0 && <span className="rounded-full bg-amber-500 px-2 py-0.5 text-xs font-semibold text-white">{offline.size} riders offline</span>}
      </div>
      <MapBase bounds={bounds}>
        {run.world.stores.map((s) => <StoreMarker key={s.id} lat={s.lat} lng={s.lng} name={`${s.name}: ${queue[s.id] ?? 0} in store`} color={color} label={`${queue[s.id] ?? 0}`} />)}
        {live.map((o) => {
          const s = stageAt(res.orders[o.id], t);
          const i = STAGES.indexOf(s as (typeof STAGES)[number]);
          return o.judge ? <Marker key={o.id} position={[o.lat, o.lng]} icon={homeIcon("#ff5d8f", "You")} /> : (
            <CircleMarker key={o.id} center={[o.lat, o.lng]} radius={4} pathOptions={{ color: STAGE_COLORS[i] ?? "#888", fillOpacity: 0.9, weight: 1 }}>
              <Tooltip>{o.id}: {s ? STAGE_LABEL[s as (typeof STAGES)[number]] : ""}</Tooltip>
            </CircleMarker>
          );
        })}
        {riders.filter((r) => r.moving && r.leg && (r.kind === "deliver" || r.kind === "to_store")).map((r) => (
          <Polyline key={r.id + "l"} positions={remaining(r.leg!, t)} pathOptions={{ color, weight: 2.5, opacity: r.kind === "deliver" ? 0.85 : 0.45 }} />
        ))}
        {riders.map((r) => offline.has(r.id) && !r.moving ? (
          <CircleMarker key={r.id} center={[r.lat, r.lng]} radius={4}
            pathOptions={{ color: "#f59e0b", weight: 2, dashArray: "2 2", fillColor: "#111", fillOpacity: 0.9 }}>
            <Tooltip>{r.id} (home {r.home}) · offline (rider shortage)</Tooltip>
          </CircleMarker>
        ) : (
          <CircleMarker key={r.id} center={[r.lat, r.lng]} radius={r.moving ? 5.5 : 4}
            pathOptions={{ color: "#000", weight: 1.5, fillColor: r.moving ? color : "#9ca3af", fillOpacity: r.moving ? 1 : 0.7 }}>
            <Tooltip>{r.id} (home {r.home}) · {r.moving ? (r.kind === "deliver" ? `delivering ${r.orders.join(", ")}` : r.kind) : "idle"}</Tooltip>
          </CircleMarker>
        ))}
      </MapBase>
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
      <p className="mb-3 text-xs text-white/50">Disruptions and how each system answers them, moves only HyperSpeed makes (store switches, batches, rider repositioning, stock transfers, early restocks), and cancellations. Newest first.</p>
      <div className="space-y-2.5">
        {shown.map((e) => (
          <div key={`${e.policy}-${e.t}-${e.type}-${e.text}`} className="feed-in text-xs">
            <p className="flex items-center gap-1.5 text-white/50">
              <span className="h-2 w-2 rounded-full" style={{ background: COLOR[e.policy] }} />{clock(e.t)} · {e.type.replace("_", " ").toLowerCase()}
            </p>
            <p className="mt-0.5 text-white/85">{e.text}</p>
          </div>
        ))}
        {!shown.length && <p className="text-sm text-white/40">Press play to start the evening.</p>}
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
        <span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full" style={{ background: s === "DELIVERED" ? color : s === "CANCELLED" ? "#ef4444" : "#666" }} />
          {s === "CANCELLED" ? "Cancelled" : s ? STAGE_LABEL[s] : "—"}
          {dur !== null && <span className={`num text-xs ${dur <= o.promised_t - o.created_t ? "text-white/50" : "text-red-400"}`}>{mmss(dur)}</span>}
          {rec.batch_id && rec.stage_t.RIDER_ASSIGNED !== undefined && rec.stage_t.RIDER_ASSIGNED <= t && <span className="rounded bg-white/10 px-1 text-[10px]">{rec.batch_id}</span>}
        </span>
      </td>
    );
  };
  return (
    <div className="card p-5">
      <div className="mb-3 flex items-center justify-between">
        <p className="text-2xl">Orders</p>
        <div className="flex gap-2">
          {(["all", "mine", "active", "delivered"] as const).map((f) => (
            <button key={f} onClick={() => setFilter(f)} className={`pill ${filter === f ? "bg-white text-black" : "bg-panel2 text-white/80"}`}>
              {f === "mine" ? "Mine" : f[0].toUpperCase() + f.slice(1)}
            </button>
          ))}
        </div>
      </div>
      <div className="max-h-[440px] overflow-auto">
      <table className="w-full text-sm">
        <thead className="sticky top-0 bg-panel text-left text-white/40"><tr>
          <th className="py-2 font-normal">Order</th><th className="font-normal">Placed</th><th className="font-normal">Items</th>
          <th className="font-normal">Traditional</th><th className="font-normal">HyperSpeed</th></tr></thead>
        <tbody>
          {rows.map((o) => (
            <tr key={o.id} onClick={() => onOpen(o.id)} className={`border-t border-line ${o.judge ? "cursor-pointer bg-white/5" : ""}`}>
              <td className="py-2.5">{o.judge && <Star size={13} className="mr-1 inline text-pink-400" fill="currentColor" />}{o.id}</td>
              <td className="num text-white/60">{clock(o.created_t)}</td>
              <td className="text-white/60">{o.items.map((i) => i.emoji).join("")}</td>
              {cell(o.id, T[o.id], COLOR.TRADITIONAL)}
              {cell(o.id, H[o.id], COLOR.HYPERSPEED)}
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      {!rows.length && <p className="py-6 text-center text-white/40">No orders yet at {clock(t)}.</p>}
    </div>
  );
}
