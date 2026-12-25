import { useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";
import { Marker, Polyline } from "react-leaflet";
import { Bike, Check, ClipboardList, MapPin, Package, Pause, Play, ShoppingBasket, Store, Wifi, Zap } from "lucide-react";
import { api, type MyOrder } from "../api";
import MapBase from "../components/MapBase";
import { COLOR, homeIcon, riderIcon, storeIcon } from "../components/markers";
import { clock } from "../lib/format";
import { usePlayback } from "../lib/playback";
import { along, legPath, remaining, stageAt, stageIndex } from "../lib/sim";
import { STAGES, type Policy, type Stage } from "../types";

const NAME: Record<Policy, string> = { TRADITIONAL: "Traditional", HYPERSPEED: "HyperSpeed" };
const ICON: Record<Stage, typeof Check> = {
  PLACED: ClipboardList, STORE_ASSIGNED: Store, PICKING: ShoppingBasket, PACKED: Package,
  RIDER_ASSIGNED: Bike, OUT_FOR_DELIVERY: MapPin, DELIVERED: Check,
};
const hhmm = (t: number) => clock(t).slice(0, 5);

/** The customer's phone: one order, followed live, on the same clock as the big screen. */
export default function Phone() {
  const { runId = "" } = useParams();
  const [data, setData] = useState<MyOrder | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.mine(runId).then(setData).catch((e) => setErr(String(e.message ?? e))); }, [runId]);
  if (err) return <Splash text="Could not find this order" sub={err} />;
  if (!data) return <Splash text="Finding your order…" />;
  return <Live data={data} />;
}

function Splash({ text, sub }: { text: string; sub?: string }) {
  return (
    <div className="grid min-h-[100svh] place-items-center p-8 text-center">
      <div>
        <span className="phone-logo mx-auto grid h-16 w-16 place-items-center rounded-[22px] bg-fg text-white"><Zap size={28} fill="currentColor" /></span>
        <p className="mt-5 text-lg font-semibold">{text}</p>
        {sub && <p className="mt-1 text-sm text-fg/50">{sub}</p>}
      </div>
    </div>
  );
}

function Live({ data }: { data: MyOrder }) {
  const o = data.order;
  // the clock covers the whole evening, so the phone can wait for the moment the order goes in
  const pb = usePlayback(0, data.end, 20, data.runId);
  const [view, setView] = useState<Policy>("HYPERSPEED");
  // join the big screen's clock as soon as the page opens
  useEffect(() => { if (!pb.sync) pb.toggleSync?.(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);

  const t = pb.t;
  const rec = data.records[view];
  const other: Policy = view === "HYPERSPEED" ? "TRADITIONAL" : "HYPERSPEED";
  const st = stageAt(rec, t);
  const idx = stageIndex(st);
  const done = st === "DELIVERED";
  const color = COLOR[view];
  const store = data.stores.find((s) => s.id === rec.store_id);

  // a short buzz on each new stage (Android; iOS ignores it)
  const last = useRef(idx);
  useEffect(() => {
    const tapped = (navigator as Navigator & { userActivation?: { hasBeenActive: boolean } }).userActivation?.hasBeenActive;
    if (idx > last.current && tapped) navigator.vibrate?.(idx === 6 ? [40, 60, 40] : 25);
    last.current = idx;
  }, [idx]);

  const eta = useMemo(() => {
    let e = rec.eta_pred_t;
    for (const [at, v] of rec.eta_updates ?? []) if (at <= t) e = v;
    return e;
  }, [rec, t]);
  const minsLeft = eta !== null ? Math.max(0, (eta - t) / 60) : null;
  const total = done && rec.delivered_t !== null ? (rec.delivered_t - o.created_t) / 60 : null;
  const promise = o.created_t + data.slaMin * 60;
  const ring = t < o.created_t ? 0.02 : done ? 1 : eta ? Math.min(0.97, Math.max(0.02, (t - o.created_t) / Math.max(60, eta - o.created_t))) : 0.02;

  // rider position on the active leg
  const legs = data.legs[view];
  const leg = legs.find((l) => l.t0 <= t && t <= l.t1) ?? null;
  const showRider = idx >= 4 && !done;
  const riderPos: [number, number] | null = useMemo(() => {
    if (!showRider) return null;
    if (leg) return along(legPath(leg), leg.t1 > leg.t0 ? (t - leg.t0) / (leg.t1 - leg.t0) : 1).p;
    const prev = [...legs].reverse().find((l) => l.t1 <= t);
    return prev ? prev.to : store ? [store.lat, store.lng] : null;
  }, [showRider, leg, legs, t, store]);
  const bounds = useMemo(() => {
    const b: [number, number][] = [[o.lat, o.lng]];
    if (store) b.push([store.lat, store.lng]);
    return b;
  }, [o.lat, o.lng, store]);

  const before = t < o.created_t;
  const head = before ? { title: `Your order goes in at ${hhmm(o.created_t)}`, sub: `In ${Math.max(1, Math.ceil((o.created_t - t) / 60))} min of evening rush · the city is already busy` } : headline(view, st, rec, store?.name);
  const otherSt = stageAt(data.records[other], t);
  const otherDone = otherSt === "DELIVERED";
  const gap = (data.records.TRADITIONAL.delivered_t ?? 0) - (data.records.HYPERSPEED.delivered_t ?? 0);

  return (
    <div className="phone mx-auto min-h-[100svh] max-w-md px-4 pt-3 pb-28">
      {/* header */}
      <header className="sticky top-2 z-[1000] flex items-center justify-between">
        <div className="glass flex items-center gap-2 rounded-full py-1.5 pr-3.5 pl-1.5">
          <span className="grid h-7 w-7 place-items-center rounded-full bg-fg text-white"><Zap size={13} fill="currentColor" /></span>
          <span className="text-sm font-semibold tracking-tight">HyperSpeed</span>
        </div>
        <div className="glass flex rounded-full p-0.5 text-xs font-medium" role="group" aria-label="Which system">
          {(["HYPERSPEED", "TRADITIONAL"] as Policy[]).map((p) => (
            <button key={p} onClick={() => setView(p)} aria-pressed={view === p}
              className={`rounded-full px-3 py-1.5 transition-all duration-300 ${view === p ? "bg-white text-fg shadow-sm" : "text-fg/55"}`}>{NAME[p]}</button>
          ))}
        </div>
      </header>

      {/* status */}
      <section className="phone-in mt-4 rounded-[30px] p-5 text-white" style={{ background: done ? "linear-gradient(150deg,#0d8a4a,#30d158)" : view === "HYPERSPEED" ? "linear-gradient(150deg,#0a2a66,#0071e3 70%,#2997ff)" : "linear-gradient(150deg,#7a3a00,#d97706 70%,#ff9500)" }}>
        <div className="flex items-center justify-between text-xs text-white/70">
          <span>Order {o.id} · {o.items.reduce((n, i) => n + i.qty, 0)} items</span>
          <span className="flex items-center gap-1.5"><span className={`relative h-1.5 w-1.5 rounded-full ${pb.playing ? "bg-white" : "bg-white/40"}`}>{pb.playing && <span className="pulse absolute inset-0 rounded-full text-white/60" />}</span>{pb.playing ? "Live" : "Paused"}</span>
        </div>
        <div className="mt-4 flex items-center gap-4">
          <Ring f={ring} done={done} k={String(st)} icon={ICON[(st && st !== "CANCELLED" ? st : "PLACED") as Stage]} />
          <div className="min-w-0">
            <p key={head.title} className="swap-in text-[26px] leading-[1.05] font-semibold tracking-[-0.03em]">{head.title}</p>
            <p key={head.sub} className="swap-in mt-1 text-sm text-white/75">{head.sub}</p>
          </div>
        </div>
        <div className="mt-5 grid grid-cols-2 gap-2">
          <div className="rounded-2xl bg-white/12 px-3.5 py-2.5 backdrop-blur">
            <p className="text-[11px] text-white/65">{done ? "Delivered at" : "Arriving"}</p>
            <p className="num text-2xl font-semibold">{before ? "—" : done && rec.delivered_t ? hhmm(rec.delivered_t) : eta ? hhmm(eta) : "—"}</p>
          </div>
          <div className="rounded-2xl bg-white/12 px-3.5 py-2.5 backdrop-blur">
            <p className="text-[11px] text-white/65">{done ? "Door to door" : "Time left"}</p>
            <p className="num text-2xl font-semibold">{before ? "—" : done && total !== null ? `${total.toFixed(1)} min` : minsLeft !== null ? `${minsLeft < 1 ? "<1" : Math.round(minsLeft)} min` : "—"}</p>
          </div>
        </div>
        {done && rec.delivered_t !== null && (
          <p className="swap-in mt-3 text-sm text-white/85">{rec.delivered_t <= promise ? `On time: inside the ${data.slaMin}-minute promise.` : `${((rec.delivered_t - promise) / 60).toFixed(1)} min after the ${data.slaMin}-minute promise.`}</p>
        )}
      </section>

      {/* map */}
      <section className="phone-in card relative mt-3 h-64 overflow-hidden p-0" style={{ animationDelay: "80ms" }}>
        <MapBase theme="light" bounds={bounds} interactive={false} className="phone-map">
          {store && idx >= 1 && <Marker position={[store.lat, store.lng]} icon={storeIcon(color, true, store.id)} />}
          <Marker position={[o.lat, o.lng]} icon={homeIcon("#ff2d55", "You")} />
          {showRider && leg && <Polyline positions={remaining(leg, t)} pathOptions={{ color, weight: 5, opacity: 0.85 }} />}
          {riderPos && <Marker position={riderPos} icon={riderIcon(color, { big: true, label: rec.rider_id ?? "" })} />}
        </MapBase>
        <div className="glass absolute bottom-3 left-3 z-[500] rounded-full px-3 py-1.5 text-xs font-medium">
          {showRider ? `Rider ${rec.rider_id}${leg?.kind === "deliver" ? " · on the way to you" : " · going to the store"}` : done ? "Handed over at your door" : store ? `At ${store.name}` : "Choosing a store"}
        </div>
      </section>

      {/* the same order in the other system */}
      <section className="phone-in card mt-3 flex items-center gap-3 p-4" style={{ animationDelay: "140ms" }}>
        <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: COLOR[other] }} />
        <p key={`${otherSt}-${done}`} className="swap-in text-sm">
          {done && otherDone && Math.abs(gap) > 30
            ? gap > 0 ? <><b>HyperSpeed arrived {(gap / 60).toFixed(1)} min sooner</b> than Traditional for this order.</> : <><b>Traditional arrived {(-gap / 60).toFixed(1)} min sooner</b> for this order. It happens; over many orders HyperSpeed is faster on average.</>
            : <><span className="text-fg/55">Same order in {NAME[other]}:</span> <b>{otherSt ? STAGE_TEXT[otherSt as Stage | "CANCELLED"] : "not placed yet"}</b></>}
        </p>
      </section>

      {/* journey */}
      <section className="phone-in card mt-3 p-5" style={{ animationDelay: "200ms" }}>
        <p className="mb-4 text-[15px] font-semibold tracking-tight">Your order's journey</p>
        <ol className="relative">
          {STAGES.map((s, i) => {
            const at = rec.stage_t[s];
            const reached = i <= idx, current = i === idx && !done;
            const Icon = ICON[s];
            return (
              <li key={s} className="relative flex gap-3 pb-5 last:pb-0">
                {i < STAGES.length - 1 && (
                  <span className="absolute top-8 left-[15px] h-[calc(100%-26px)] w-[2px] overflow-hidden rounded-full bg-fg/10">
                    <span className="block w-full rounded-full transition-[height] duration-700 ease-out" style={{ height: i < idx ? "100%" : "0%", background: color }} />
                  </span>
                )}
                <span className={`relative z-10 grid h-8 w-8 shrink-0 place-items-center rounded-full transition-all duration-500 ${reached ? "text-white" : "bg-fg/[.06] text-fg/35"} ${current ? "scale-110" : ""}`}
                  style={reached ? { background: color } : undefined}>
                  {reached && !current ? <Check size={15} strokeWidth={3} className="pop-check" /> : <Icon size={15} />}
                  {current && <span className="pulse absolute inset-0 rounded-full" style={{ color: color + "66" }} />}
                </span>
                <div className="min-w-0 pt-1">
                  <p className={`text-sm transition-colors duration-500 ${reached ? "font-semibold text-fg" : "text-fg/40"}`}>{STAGE_TEXT[s]}</p>
                  {reached && at !== undefined && <p className="swap-in text-xs text-fg/50">{hhmm(at)}{detail(s, rec, data.stores) ? ` · ${detail(s, rec, data.stores)}` : ""}</p>}
                </div>
              </li>
            );
          })}
        </ol>
      </section>

      {/* items */}
      <section className="phone-in card mt-3 p-5" style={{ animationDelay: "260ms" }}>
        <p className="mb-3 text-[15px] font-semibold tracking-tight">In your bag</p>
        {o.items.map((i) => (
          <div key={i.sku} className={`flex items-center gap-3 py-1.5 text-sm ${rec.missing.includes(i.name) ? "text-fg/35 line-through" : ""}`}>
            <span className="text-lg">{i.emoji}</span><span className="flex-1">{i.name}</span><span className="text-fg/45">×{i.qty}</span>
          </div>
        ))}
      </section>

      {done && <Delivered key={view} color={color} />}

      {/* clock */}
      <div className="fixed inset-x-0 bottom-3 z-[1000] mx-auto max-w-md px-4">
        <div className="glass flex items-center gap-3 rounded-full py-2 pr-4 pl-2">
          <button onClick={() => { if (!pb.playing && (pb.t >= pb.end || pb.t < o.created_t - 60)) pb.seek(o.created_t - 20); pb.setPlaying(!pb.playing); }} aria-label={pb.playing ? "Pause" : "Play"}
            className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-fg text-white">{pb.playing ? <Pause size={16} fill="currentColor" /> : <Play size={16} fill="currentColor" className="ml-0.5" />}</button>
          <div className="min-w-0 flex-1">
            <div className="h-1.5 overflow-hidden rounded-full bg-fg/10"><div className="h-full rounded-full transition-[width] duration-200" style={{ width: `${Math.max(0, Math.min(100, (100 * (t - o.created_t)) / Math.max(1, data.end - o.created_t)))}%`, background: color }} /></div>
            <p className="mt-1 flex justify-between text-[11px] text-fg/55">
              <span className="num">{clock(t)}</span>
              <span className="flex items-center gap-1">{pb.sync ? <><Wifi size={11} /> {pb.viewers > 1 ? `Synced with ${pb.viewers - 1} screen${pb.viewers > 2 ? "s" : ""}` : "Synced"}</> : "This phone only"}</span>
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

const STAGE_TEXT: Record<Stage | "CANCELLED", string> = {
  PLACED: "Order placed", STORE_ASSIGNED: "Store chosen", PICKING: "Picking your items", PACKED: "Packed",
  RIDER_ASSIGNED: "Rider assigned", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered", CANCELLED: "Cancelled",
};

function headline(p: Policy, st: Stage | "CANCELLED" | null, rec: MyOrder["records"][Policy], storeName?: string) {
  const s = rec.stages;
  switch (st) {
    case "STORE_ASSIGNED": return { title: `Going to ${storeName ?? "the store"}`, sub: p === "HYPERSPEED" ? "Chosen for stock, queue and riders" : "The nearest store with your items" };
    case "PICKING": return { title: "Picking your items", sub: s.PICKING ? `${Math.round(s.PICKING.walkM)} m walk through the aisles` : "A picker is on it" };
    case "PACKED": return { title: "Packed and ready", sub: s.PACKED?.batch && s.PACKED.batch.length > 1 ? `Riding with ${s.PACKED.batch.length - 1} nearby order${s.PACKED.batch.length > 2 ? "s" : ""}` : "Waiting for a rider" };
    case "RIDER_ASSIGNED": return { title: `${rec.rider_id ?? "A rider"} is coming`, sub: s.RIDER_ASSIGNED ? `Reaches the store in ${s.RIDER_ASSIGNED.reachMin.toFixed(0)} min` : "Heading to the store" };
    case "OUT_FOR_DELIVERY": return { title: "On the way to you", sub: s.OUT_FOR_DELIVERY ? `${s.OUT_FOR_DELIVERY.routeKm.toFixed(1)} km · ${s.OUT_FOR_DELIVERY.stops.length} stop${s.OUT_FOR_DELIVERY.stops.length > 1 ? "s" : ""}` : "Your rider has left the store" };
    case "DELIVERED": return { title: "Delivered", sub: "Enjoy your order" };
    case "CANCELLED": return { title: "Order cancelled", sub: "Nothing will be charged" };
    default: return { title: "Order received", sub: "Checking stock at 3 stores" };
  }
}

function detail(s: Stage, rec: MyOrder["records"][Policy], stores: MyOrder["stores"]) {
  const g = rec.stages;
  if (s === "STORE_ASSIGNED") return stores.find((x) => x.id === rec.store_id)?.name ?? "";
  if (s === "PICKING" && g.PICKING) return `${Math.round(g.PICKING.walkM)} m walk`;
  if (s === "PACKED" && g.PACKED?.batch && g.PACKED.batch.length > 1) return `batch of ${g.PACKED.batch.length}`;
  if (s === "RIDER_ASSIGNED") return rec.rider_id ?? "";
  if (s === "OUT_FOR_DELIVERY" && g.OUT_FOR_DELIVERY) return `${g.OUT_FOR_DELIVERY.routeKm.toFixed(1)} km`;
  return "";
}

/** Progress ring around the current stage's icon. */
function Ring({ f, done, k, icon: Icon }: { f: number; done: boolean; k: string; icon: typeof Check }) {
  const r = 30, c = 2 * Math.PI * r;
  return (
    <div className="relative h-[76px] w-[76px] shrink-0">
      <svg viewBox="0 0 76 76" className="h-full w-full -rotate-90">
        <circle cx="38" cy="38" r={r} fill="none" stroke="rgba(255,255,255,.2)" strokeWidth="6" />
        <circle cx="38" cy="38" r={r} fill="none" stroke="#fff" strokeWidth="6" strokeLinecap="round" strokeDasharray={c} strokeDashoffset={c * (1 - f)}
          style={{ transition: "stroke-dashoffset .6s cubic-bezier(.22,1,.36,1)" }} />
      </svg>
      <span key={k} className="swap-in absolute inset-0 grid place-items-center"><Icon size={26} strokeWidth={done ? 3 : 2} /></span>
    </div>
  );
}

/** Delivered: a check that draws itself, once per system. */
function Delivered({ color }: { color: string }) {
  const [show, setShow] = useState(true);
  useEffect(() => { const id = setTimeout(() => setShow(false), 2600); return () => clearTimeout(id); }, []);
  if (!show) return null;
  return (
    <div className="delivered-veil pointer-events-none fixed inset-0 z-[2000] grid place-items-center">
      <div className="delivered-pop glass grid h-40 w-40 place-items-center rounded-[40px]">
        <svg viewBox="0 0 52 52" className="h-20 w-20">
          <circle cx="26" cy="26" r="23" fill="none" stroke={color} strokeWidth="3.5" className="draw-circle" />
          <path d="M15 27l7 7 15-16" fill="none" stroke={color} strokeWidth="4.5" strokeLinecap="round" strokeLinejoin="round" className="draw-check" />
        </svg>
      </div>
    </div>
  );
}
