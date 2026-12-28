import { useEffect, useRef, useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Line, LineChart, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import {
  Bike, Boxes, Clock, CloudRain, Dices, Flame, Footprints, Info, MapPin, Navigation, Package, PackageX, Route, ShoppingBag, Store, Sun, Users, UserX,
  type LucideIcon,
} from "lucide-react";
import { api, type Condition, type ConditionCase, type CondPolicy, type CondDecision, type CondStages } from "../api";
import DarkNav from "../components/DarkNav";
import Loading from "../components/Loading";
import ConditionReplay from "../components/ConditionReplay";
import StoryPlayer from "../components/Story";
import { Link } from "react-router";
import { Maximize2 } from "lucide-react";

const HS = "#2468e8", TR = "#e07b12";
const T = "TRADITIONAL" as const, H = "HYPERSPEED" as const;
type P = typeof T | typeof H;
const SIDES: [P, string, string][] = [[T, "Traditional", TR], [H, "SyncDispatch", HS]];
const tip = { contentStyle: { background: "#17191e", border: "1px solid #353941", color: "#eef0f4", borderRadius: 8 } };

const CASES: { id: ConditionCase; name: string; icon: LucideIcon; color: string }[] = [
  { id: "rush", name: "Rush hour", icon: Flame, color: "#d4405a" },
  { id: "rain", name: "Heavy rain", icon: CloudRain, color: "#3b82f6" },
  { id: "riders", name: "Rider shortage", icon: UserX, color: "#f59e0b" },
  { id: "stockout", name: "Stock-out", icon: PackageX, color: "#ef4444" },
  { id: "normal", name: "Normal hour", icon: Sun, color: "#1f9d6b" },
];

function oneLine(c: Condition): string {
  const d = c.disruptions[0];
  if (c.case === "normal") return `${c.setup.orders} orders spread over the hour. Nothing goes wrong.`;
  if (c.case === "rush") return `${c.setup.orders} orders; almost half land in 5 minutes, mostly around Ulsoor.`;
  if (c.case === "rain") return "Roads capped at 20 km/h and 50% more orders.";
  if (c.case === "riders") return d?.detail ?? "";
  return d?.detail?.replace("Supplier truck late at", "Late supplier truck at") ?? "";
}

const SAME: [LucideIcon, string][] = [[ShoppingBag, "Orders"], [Boxes, "Stock"], [Bike, "Riders"], [Route, "Roads"], [CloudRain, "Weather"], [Users, "Pickers"]];

interface Rule {
  id: string; icon: LucideIcon; decision: string; focus: ConditionCase[];
  trad: string; hs: string; tradLong: string; hsLong: string;
  extra?: Partial<Record<ConditionCase, { trad?: string; hs?: string }>>;
  measure: (p: CondPolicy) => number; fmt: (n: number) => string; label: string;
}

const SCARCE = "+5 min allowed when riders are short";
const RULES: Rule[] = [
  {
    id: "store", icon: Store, decision: "Which store", focus: ["rush", "stockout"],
    trad: "Nearest store with every item", hs: "Fastest store: queue, riders, roads",
    tradLong: "The nearest store that has every item. It never looks at how many orders are queued there or whether it has a free rider.",
    hsLong: "Estimates the delivery time from every store: picking queue, riders free there, and road time. A missing item counts as 25 min. It leaves the nearest store only if another is at least 3 min faster.",
    extra: { rain: { trad: "still by distance", hs: "uses wet-road times" }, stockout: { trad: "out of stock → next store, however far", hs: "a substitute keeps it close" } },
    measure: (p) => p.window.decisions.storeNotNearest, fmt: String, label: "orders not sent to the nearest store",
  },
  {
    id: "rider", icon: Bike, decision: "Which rider", focus: ["rush", "rain", "riders"],
    trad: "First free rider of that store", hs: "Best rider from any store",
    tradLong: "The rider at this store who has been free longest. Riders only ever serve their own store.",
    hsLong: "Matches all waiting bags to all free riders at once, across stores. Bags that can still arrive on time go first; a bag waiting over 6 min jumps the queue. Each store keeps 1–3 riders back.",
    extra: { riders: { trad: "short store waits for who's left", hs: "other stores cover" } },
    measure: (p) => p.window.decisions.crossStoreRiders, fmt: String, label: "orders carried by a rider from another store",
  },
  {
    id: "batch", icon: Package, decision: "Bags per trip", focus: ["rush", "rain", "riders"],
    trad: "One order per trip", hs: "Up to 3 nearby orders per trip",
    tradLong: "One order per trip.",
    hsLong: "Up to 3 orders in one trip when the homes are within 2 km of each other, at most 16 items, and no order arrives more than 2.5 min later than alone (5 min when riders are short).",
    extra: { rush: { hs: SCARCE }, rain: { hs: SCARCE }, riders: { hs: SCARCE } },
    measure: (p) => p.window.decisions.batchedOrders, fmt: String, label: "orders that shared a trip",
  },
  {
    id: "after", icon: Navigation, decision: "After a delivery", focus: ["riders", "rush"],
    trad: "Rides back to home store", hs: "Goes where riders are needed",
    tradLong: "The rider rides back to their home store.",
    hsLong: "The rider heads to whichever store needs riders most, and can be redirected on the way.",
    measure: (p) => p.events.repositions, fmt: String, label: "riders sent to another store",
  },
  {
    id: "eta", icon: Clock, decision: "Promised time", focus: ["rain", "rush", "riders"],
    trad: "15 min + 2 min per km", hs: "Learned from live conditions",
    tradLong: "15 min + 2 min per km, whatever is happening.",
    hsLong: "A model trained on past deliveries. It reads the picking queue, free and busy riders, orders waiting across the city, rain in the next hour and riders offline.",
    measure: (p) => p.window.etaErrMin, fmt: (n) => `±${n.toFixed(1)}m`, label: "average miss vs the real time",
  },
  {
    id: "stock", icon: Boxes, decision: "Low stock", focus: ["stockout"],
    trad: "Reorder when empty (40 min)", hs: "Reorder early (15 min) + substitute",
    tradLong: "Reorders only when the shelf is empty; it arrives in 40 min. Until then, missing items are removed from orders.",
    hsLong: "Forecasts the next 30 min of demand and reorders early (15 min). Offers an accepted substitute for an item that's gone.",
    extra: { stockout: { trad: "waits for the late truck", hs: "van from another store, 15 min" } },
    measure: (p) => p.window.decisions.missingItems, fmt: String, label: "items missing from orders",
  },
  {
    id: "pick", icon: Footprints, decision: "Picking route", focus: [],
    trad: "Items in list order", hs: "Shortest aisle route",
    tradLong: "Items in the order they appear on the list.", hsLong: "The shortest route through the aisles.",
    measure: (p) => p.window.stages.pick, fmt: (n) => `${n.toFixed(1)}m`, label: "picking and packing per order",
  },
];

export default function Conditions() {
  const [kase, setKase] = useState<ConditionCase>("rush");
  const [seed, setSeed] = useState(42);
  const [data, setData] = useState<Condition | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cache = useRef(new Map<string, Condition>());

  useEffect(() => {
    const key = `${kase}:${seed}`;
    const hit = cache.current.get(key);
    if (hit) { setData(hit); return; }
    let live = true;
    setBusy(true);
    api.condition(kase, seed)
      .then((d) => { cache.current.set(key, d); if (live) { setData(d); setError(null); } })
      .catch((e) => live && setError(String(e.message ?? e)))
      .finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [kase, seed]);

  if (!data) return <Loading error={error} />;
  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className="space-y-4 px-4 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-3xl">Same hour, two rulebooks</h1>
            <p className="mt-1 text-sm text-fg/55">Identical orders, riders, stock and weather. Only the decision rules differ.</p>
          </div>
          <Legend2 />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div role="tablist" aria-label="Condition" className="flex max-w-full gap-1 overflow-x-auto rounded-full border border-line p-1 no-scrollbar">
            {CASES.map(({ id, name, icon: Icon, color }) => (
              <button key={id} role="tab" aria-selected={kase === id} onClick={() => setKase(id)}
                className={`flex shrink-0 items-center gap-2 rounded-full px-3.5 py-1.5 text-sm transition-colors ${kase === id ? "bg-fg text-panel" : "text-fg/70 hover:text-fg"}`}>
                <Icon size={15} style={{ color: kase === id ? undefined : color }} />{name}
              </button>
            ))}
          </div>
          <button onClick={() => setSeed(1 + Math.floor(Math.random() * 9999))}
            className="flex items-center gap-2 rounded-full border border-line px-3.5 py-1.5 text-sm text-fg/70 hover:text-fg">
            <Dices size={15} />Another day
          </button>
          <span className="num text-xs text-fg/45">day #{data.seed}{seed !== 42 && <button className="ml-2 underline" onClick={() => setSeed(42)}>back to #42</button>}</span>
          {busy && <span className="text-xs text-fg/45">running both systems…</span>}
          {error && <span className="text-xs text-red-600">{error}</span>}
        </div>

        <div className={`space-y-4 transition-opacity ${busy ? "opacity-50" : ""}`}>
          <Situation c={data} />
          {data.case !== "normal" && (
            <div className="card p-4 sm:p-5">
              <div className="mb-2 flex items-center justify-between gap-2">
                <p className="text-xs font-semibold uppercase tracking-wide text-fg/45">The story in 4 scenes</p>
                <Link to={`/story/${data.case}${data.seed !== 42 ? `?seed=${data.seed}` : ""}`} className="flex items-center gap-1.5 rounded-full border border-line px-3 py-1 text-xs text-fg/70 hover:text-fg"><Maximize2 size={13} />Full screen</Link>
              </div>
              <StoryPlayer c={data} />
            </div>
          )}
          <ConditionReplay c={data} />
          <div className="grid gap-4 xl:grid-cols-[1.5fr_1fr]">
            <Minutes c={data} />
            <Scores c={data} />
          </div>
          <Rules c={data} />
          {data.example && <Example c={data} />}
          <div className="grid gap-4 xl:grid-cols-2">
            <Histogram c={data} />
            <OverTime c={data} />
          </div>
          <Swimlanes c={data} />
          <p className="max-w-4xl text-xs text-fg/45">
            Simulated: synthetic orders on real Bengaluru roads ({data.routing === "osrm" ? "OSRM road times" : "straight-line estimate"}{data.rainRouting ? `; rain: ${data.rainRouting === "osrm-rain" ? "wet-road network" : "dry times × 1.4"}` : ""}).
            One seeded day per run; nothing is tuned per condition.
          </p>
        </div>
      </main>
    </div>
  );
}

function Legend2() {
  return (
    <div className="flex gap-4 text-sm">
      {SIDES.map(([p, name, color]) => <span key={p} className="flex items-center gap-1.5"><span className="h-3 w-3 rounded-full" style={{ background: color }} />{name}</span>)}
    </div>
  );
}

/* ------------------------------------------------------------------ situation */
function Situation({ c }: { c: Condition }) {
  const meta = CASES.find((x) => x.id === c.case)!;
  const Icon = meta.icon;
  const [a, b] = c.window;
  const max = Math.max(1, ...c.arrivals);
  return (
    <div className="card grid items-center gap-5 p-5 lg:grid-cols-[minmax(240px,0.8fr)_1.6fr_auto]">
      <div className="flex items-center gap-3">
        <span className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl text-white" style={{ background: meta.color }}><Icon size={24} /></span>
        <div>
          <p className="text-xl">{c.label}</p>
          <p className="text-sm text-fg/60">{oneLine(c)}</p>
        </div>
      </div>
      <div>
        <div className="relative flex h-16 items-end gap-px" aria-label="Orders placed per minute">
          {c.case !== "normal" && (
            <div className="absolute inset-y-0 rounded-md" style={{ left: `${(a / 60) * 100}%`, width: `${((b - a) / 60) * 100}%`, background: meta.color + "22", border: `1px dashed ${meta.color}` }} />
          )}
          {c.arrivals.map((n, i) => (
            <span key={i} className="relative flex-1 rounded-t-sm" title={`minute ${i}: ${n} orders`}
              style={{ height: `${(n / max) * 100}%`, minHeight: n ? 2 : 0, background: c.case !== "normal" && i >= a && i < b ? meta.color : "var(--color-neutral-300)" }} />
          ))}
        </div>
        <div className="mt-1 flex justify-between text-[11px] text-fg/45"><span>min 0</span><span>orders per minute{c.case !== "normal" && <> · <b style={{ color: meta.color }}>min {a}–{b}</b></>}</span><span>min 60</span></div>
      </div>
      <div>
        <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg/45">Same for both</p>
        <div className="flex flex-wrap gap-1.5 lg:grid lg:grid-cols-3">
          {SAME.map(([I, s]) => <span key={s} className="flex items-center gap-1 rounded-full bg-neutral-100 px-2 py-1 text-xs text-fg/70"><I size={12} />{s}</span>)}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- minutes + scores */
const STAGE_META: { k: keyof CondStages; name: string; color: string }[] = [
  { k: "queue", name: "Waiting for a picker", color: "#a8823c" },
  { k: "pick", name: "Picking + packing", color: "#0e9bb0" },
  { k: "rider", name: "Waiting for a rider", color: "#d4405a" },
  { k: "ride", name: "On the road", color: "#5b6472" },
];
const total = (s: CondStages) => s.queue + s.pick + s.rider + s.ride;

function StageBar({ s, max, h = 36 }: { s: CondStages; max: number; h?: number }) {
  return (
    <div className="flex overflow-hidden rounded-lg" style={{ width: `${(100 * total(s)) / max}%`, height: h }}>
      {STAGE_META.map(({ k, name, color }) => (
        <span key={k} title={`${name}: ${s[k].toFixed(1)} min`} className="num grid place-items-center overflow-hidden text-xs font-semibold text-white"
          style={{ width: `${(100 * s[k]) / (total(s) || 1)}%`, background: color }}>
          {s[k] >= 2.5 ? s[k].toFixed(1) : ""}
        </span>
      ))}
    </div>
  );
}

function Minutes({ c }: { c: Condition }) {
  const t = c.policies[T].window.stages, h = c.policies[H].window.stages;
  const max = Math.max(total(t), total(h));
  const best = STAGE_META.map((m) => ({ ...m, gain: t[m.k] - h[m.k] })).sort((x, y) => y.gain - x.gain)[0];
  return (
    <div className="card min-w-0 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-lg">Where an order's minutes go</p>
        <p className="text-xs text-fg/45">{c.policies[T].window.orders} orders placed {c.case === "normal" ? "in the hour" : `in min ${c.window[0]}–${c.window[1]}`}</p>
      </div>
      <div className="mt-4 space-y-4">
        {SIDES.map(([p, name, color]) => {
          const s = c.policies[p].window.stages;
          return (
            <div key={p}>
              <p className="mb-1 flex items-baseline justify-between text-sm"><span style={{ color }} className="font-semibold">{name}</span><span className="num text-xl font-semibold" style={{ color }}>{total(s).toFixed(1)} min</span></p>
              <StageBar s={s} max={max} h={40} />
            </div>
          );
        })}
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg/60">
          {STAGE_META.map((m) => <span key={m.k} className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm" style={{ background: m.color }} />{m.name}</span>)}
        </div>
        {best.gain > 0.3 && (
          <span className="rounded-full px-3 py-1 text-xs font-medium text-white" style={{ background: best.color }}>
            biggest cut: {best.name.toLowerCase()} −{best.gain.toFixed(1)} min
          </span>
        )}
      </div>
    </div>
  );
}

function Scores({ c }: { c: Condition }) {
  const t = c.policies[T].window, h = c.policies[H].window;
  const rows: { label: string; a: number; b: number; fmt: (n: number) => string; max?: number; lower: boolean }[] = [
    { label: "On time", a: t.onTimePct, b: h.onTimePct, fmt: (n) => `${n.toFixed(0)}%`, max: 100, lower: false },
    { label: "Average delivery", a: t.avgMin, b: h.avgMin, fmt: (n) => `${n.toFixed(1)} min`, lower: true },
    { label: "Slowest 1 in 10", a: t.p90Min, b: h.p90Min, fmt: (n) => `${n.toFixed(0)} min`, lower: true },
    { label: "Promise missed by", a: t.etaErrMin, b: h.etaErrMin, fmt: (n) => `±${n.toFixed(1)} min`, lower: true },
  ];
  return (
    <div className="card p-5">
      <p className="mb-3 text-lg">Scorecard</p>
      <div className="space-y-3.5">
        {rows.map((r) => <DualBar key={r.label} {...r} />)}
      </div>
    </div>
  );
}

function DualBar({ label, a, b, fmt, max, lower }: { label: string; a: number; b: number; fmt: (n: number) => string; max?: number; lower: boolean }) {
  const m = max ?? Math.max(a, b, 1e-9);
  const better = lower ? b < a : b > a;
  return (
    <div>
      <p className="mb-1 flex justify-between text-xs text-fg/55"><span>{label}</span>
        {Math.abs(a - b) > 0.05 && <span className={better ? "text-hs" : "text-tr-soft"}>{better ? "better" : "worse"}</span>}</p>
      {([[a, TR], [b, HS]] as const).map(([v, color], i) => (
        <div key={i} className="mb-1 flex items-center gap-2">
          <div className="h-3.5 flex-1 rounded-full bg-neutral-100">
            <div className="h-full rounded-full transition-[width] duration-700" style={{ width: `${Math.max(2, (100 * v) / m)}%`, background: color }} />
          </div>
          <span className="num w-[68px] text-right text-sm font-semibold" style={{ color }}>{fmt(v)}</span>
        </div>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------------- rules */
function Rules({ c }: { c: Condition }) {
  const rows = [...RULES].sort((a, b) => Number(b.focus.includes(c.case)) - Number(a.focus.includes(c.case)));
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-lg">The rules, decision by decision</p>
        <p className="text-xs text-fg/45">blue ring: matters most here · <Info size={11} className="inline" /> the full rule</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {rows.map((r) => <RuleCard key={r.id} r={r} c={c} />)}
      </div>
    </div>
  );
}

function RuleCard({ r, c }: { r: Rule; c: Condition }) {
  const [open, setOpen] = useState(false);
  const key = r.focus.includes(c.case);
  const ex = r.extra?.[c.case];
  const a = r.measure(c.policies[T]), b = r.measure(c.policies[H]);
  const m = Math.max(a, b, 1e-9);
  const Icon = r.icon;
  return (
    <div className={`card flex flex-col p-4 ${key ? "ring-2 ring-hs/60" : ""}`}>
      <div className="mb-3 flex items-center gap-2">
        <span className={`grid h-8 w-8 place-items-center rounded-xl ${key ? "bg-hs text-white" : "bg-neutral-100 text-fg/60"}`}><Icon size={16} /></span>
        <p className="flex-1 font-semibold">{r.decision}</p>
        <button onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={`Full rule: ${r.decision}`} className={`rounded-full p-1 ${open ? "bg-fg text-panel" : "text-fg/40 hover:text-fg"}`}><Info size={15} /></button>
      </div>
      {([[r.trad, r.tradLong, ex?.trad, TR], [r.hs, r.hsLong, ex?.hs, HS]] as const).map(([short, long, extra, color], i) => (
        <div key={i} className="mb-2 flex gap-2 text-sm">
          <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
          <div>
            <p className="font-medium" style={{ color: i ? HS : undefined }}>{short}</p>
            {extra && <p className="mt-0.5 inline-block rounded-md px-1.5 py-0.5 text-[11px] font-medium" style={{ background: color + "1f", color: i ? HS : "var(--color-tr-soft)" }}>{extra}</p>}
            {open && <p className="mt-1 text-xs text-fg/60">{long}</p>}
          </div>
        </div>
      ))}
      <div className="mt-auto border-t border-line pt-3">
        {([[a, TR], [b, HS]] as const).map(([v, color], i) => (
          <div key={i} className="mb-1 flex items-center gap-2">
            <div className="h-2.5 flex-1 rounded-full bg-neutral-100"><div className="h-full rounded-full transition-[width] duration-700" style={{ width: `${v ? Math.max(3, (100 * v) / m) : 0}%`, background: color }} /></div>
            <span className="num w-12 text-right text-sm font-semibold" style={{ color }}>{r.fmt(v)}</span>
          </div>
        ))}
        <p className="text-[11px] text-fg/45">{r.label}</p>
      </div>
    </div>
  );
}

/* -------------------------------------------------------------------- example */
function Example({ c }: { c: Condition }) {
  const ex = c.example!;
  const max = Math.max(total(ex[T].stages), total(ex[H].stages));
  const pts: [number, number][] = [...c.storePos.map((s) => [s.lat, s.lng] as [number, number]), [ex.lat, ex.lng],
    ...SIDES.map(([p]) => ex[p].riderFrom).filter((x) => x[0] != null)];
  return (
    <div className="card p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-lg">One order, both systems</p>
        <p className="text-xs text-fg/45">{ex.orderId} · placed min {ex.placedMin} · {ex.items.length} items · the biggest gap among orders this condition hit</p>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {SIDES.map(([p, name, color]) => (
          <div key={p} className="rounded-xl border border-line p-3">
            <p className="mb-1 flex items-baseline justify-between"><span className="font-semibold" style={{ color }}>{name}</span><span className="num text-2xl font-semibold" style={{ color }}>{ex[p].totalMin} min</span></p>
            <MiniMap c={c} d={ex[p]} lat={ex.lat} lng={ex.lng} color={color} pts={pts} />
            <Facts d={ex[p]} color={color} />
            <div className="mt-3"><StageBar s={ex[p].stages} max={max} h={26} /></div>
          </div>
        ))}
      </div>
    </div>
  );
}

function MiniMap({ c, d, lat, lng, color, pts }: { c: Condition; d: CondDecision; lat: number; lng: number; color: string; pts: [number, number][] }) {
  const W = 420, Hh = 170, pad = 30;
  const lats = pts.map((p) => p[0]), lngs = pts.map((p) => p[1]);
  const minLng = Math.min(...lngs), maxLat = Math.max(...lats);
  const k = Math.cos((12.97 * Math.PI) / 180);
  const spanX = (Math.max(...lngs) - minLng) * k || 1e-3, spanY = maxLat - Math.min(...lats) || 1e-3;
  const s = Math.min((W - 2 * pad) / spanX, (Hh - 2 * pad) / spanY);
  const ox = (W - spanX * s) / 2, oy = (Hh - spanY * s) / 2;
  const xy = (la: number, lo: number): [number, number] => [ox + (lo - minLng) * k * s, oy + (maxLat - la) * s];
  const home = xy(lat, lng);
  const st = c.storePos.find((x) => x.id === d.storeId)!;
  const sp = xy(st.lat, st.lng);
  const rf = d.riderFrom[0] != null ? xy(d.riderFrom[0], d.riderFrom[1]) : null;
  const riderMoved = rf !== null && Math.hypot(rf[0] - sp[0], rf[1] - sp[1]) > 6;
  return (
    <svg viewBox={`0 0 ${W} ${Hh}`} className="h-[170px] w-full rounded-lg bg-neutral-50" role="img" aria-label={`Packed at ${d.store}, ${d.storeKm ?? "?"} km away; rider ${d.rider}`}>
      {riderMoved && <line x1={rf[0]} y1={rf[1]} x2={sp[0]} y2={sp[1]} stroke={color} strokeWidth={2} strokeDasharray="4 4" opacity={0.7} />}
      <line x1={sp[0]} y1={sp[1]} x2={home[0]} y2={home[1]} stroke={color} strokeWidth={3.5} strokeLinecap="round" />
      {c.storePos.map((x) => {
        const [px, py] = xy(x.lat, x.lng);
        const chosen = x.id === d.storeId, nearest = x.id === d.nearestId;
        return (
          <g key={x.id}>
            <rect x={px - 9} y={py - 9} width={18} height={18} rx={4} fill={chosen ? color : "var(--color-panel)"} stroke={chosen ? color : "var(--color-neutral-400)"} strokeWidth={2} />
            <text x={px} y={py - 14} textAnchor="middle" fontSize={11} fill={chosen ? color : "currentColor"} opacity={chosen ? 1 : 0.55} fontWeight={chosen ? 700 : 400}
              paintOrder="stroke" stroke="var(--color-neutral-50)" strokeWidth={3}>{x.name}{nearest ? " (nearest)" : ""}</text>
          </g>
        );
      })}
      {riderMoved && (
        <g>
          <circle cx={rf[0]} cy={rf[1]} r={6} fill="var(--color-panel)" stroke={color} strokeWidth={2.5} />
          <text x={rf[0]} y={rf[1] + 18} textAnchor="middle" fontSize={10} fill={color} fontWeight={600} paintOrder="stroke" stroke="var(--color-neutral-50)" strokeWidth={3}>rider {d.rider}</text>
        </g>
      )}
      <g transform={`translate(${home[0]},${home[1]})`}>
        <circle r={11} fill="#17191e" stroke="var(--color-neutral-50)" strokeWidth={2} />
        <path d="M-5 1 L0 -4 L5 1 M-3.5 0 V5 H3.5 V0" stroke="#fff" strokeWidth={1.6} fill="none" strokeLinejoin="round" />
      </g>
    </svg>
  );
}

function Facts({ d, color }: { d: CondDecision; color: string }) {
  const chips: [LucideIcon, string, boolean][] = [
    [Store, `${d.store === d.nearest ? `${d.store} (nearest)` : `${d.store}, not nearest`}${d.storeKm != null ? ` · ${d.storeKm.toFixed(1)} km` : ""}`, d.store !== d.nearest],
    [Bike, `${d.rider}${d.crossStore ? " · other store" : ""} · waited ${d.stages.rider}m`, d.crossStore],
    [Package, d.batch > 1 ? `shared trip (${d.batch} bags)` : "own trip", d.batch > 1],
    [d.missing.length ? PackageX : Boxes, d.missing.length ? `${d.missing.length} item(s) removed` : d.substitutions.length ? `${d.substitutions.length} substitute(s)` : "all items", d.missing.length > 0 || d.substitutions.length > 0],
    [Clock, d.etaMin != null ? `promised ${d.etaMin}m · off by ${Math.abs(d.totalMin - d.etaMin).toFixed(1)}m` : "no promise", false],
    [MapPin, `${d.walkM} m picking walk`, false],
  ];
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {chips.map(([I, text, hl], i) => (
        <span key={i} className="flex items-center gap-1 rounded-full px-2 py-1 text-xs" style={{ background: hl ? color + "1f" : "var(--color-neutral-100)", color: hl ? color : undefined }}>
          <I size={12} />{text}
        </span>
      ))}
    </div>
  );
}

/* --------------------------------------------------------------- distribution */
const BIN_LABELS = ["≤−10", "−10…−5", "−5…−1", "±1", "1…5", "5…10", "10…20", "20+"];
// same boundaries as the server's spread: within ±1 min counts as the same
const bin = (d: number) => (d <= -10 ? 0 : d <= -5 ? 1 : d < -1 ? 2 : d <= 1 ? 3 : d <= 5 ? 4 : d <= 10 ? 5 : d <= 20 ? 6 : 7);

function Histogram({ c }: { c: Condition }) {
  const counts = BIN_LABELS.map(() => 0);
  c.diffs.forEach((d) => counts[bin(d)]++);
  const data = BIN_LABELS.map((label, i) => ({ label, i, n: counts[i] }));
  const { hsFaster, hsSlower, same } = c.spread;
  return (
    <div className="card min-w-0 p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-lg">Order by order</p>
        <p className="num text-sm"><b className="text-hs">{hsFaster} faster</b> · {same} same · <b className="text-tr-soft">{hsSlower} slower</b></p>
      </div>
      <p className="mb-2 text-xs text-fg/50">Minutes SyncDispatch saved on each order. Orange: Traditional was faster.</p>
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 16 }}>
            <CartesianGrid stroke="#e3e6ea" vertical={false} />
            <XAxis dataKey="label" stroke="#5b616b" fontSize={11} interval={0} />
            <YAxis stroke="#5b616b" fontSize={12} allowDecimals={false} />
            <Tooltip {...tip} cursor={{ fill: "rgba(0,0,0,.04)" }} formatter={(v) => [`${v} orders`, "orders"]} labelFormatter={(l) => `${l} min saved`} />
            <Bar dataKey="n" radius={[4, 4, 0, 0]} label={{ position: "top", fontSize: 11, fill: "#5b616b" }}>
              {data.map((x) => <Cell key={x.label} fill={x.i < 3 ? TR : x.i === 3 ? "#959ba5" : HS} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function OverTime({ c }: { c: Condition }) {
  const st = c.policies[T].series, sh = c.policies[H].series;
  const n = Math.max(st.length, sh.length);
  const lines = Array.from({ length: n }, (_, i) => ({ min: i, Traditional: st[i]?.waiting ?? 0, SyncDispatch: sh[i]?.waiting ?? 0 }));
  const meta = CASES.find((x) => x.id === c.case)!;
  return (
    <div className="card min-w-0 p-5">
      <p className="text-lg">Bags stuck waiting for a rider</p>
      <p className="mb-2 text-xs text-fg/50">Packed bags at all counters with no rider yet, minute by minute. Shaded: the condition.</p>
      <div className="h-56">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={lines}>
            <CartesianGrid stroke="#e3e6ea" vertical={false} />
            <XAxis dataKey="min" type="number" domain={[0, "dataMax"]} stroke="#5b616b" fontSize={12} unit="m" />
            <YAxis stroke="#5b616b" fontSize={12} allowDecimals={false} />
            {c.case !== "normal" && <ReferenceArea x1={c.window[0]} x2={c.window[1]} fill={meta.color} fillOpacity={0.1} />}
            <Tooltip {...tip} labelFormatter={(v) => `Minute ${v}`} formatter={(v, name) => [`${v} bags`, name]} />
            <Line dataKey="Traditional" stroke={TR} dot={false} strokeWidth={2.5} />
            <Line dataKey="SyncDispatch" stroke={HS} dot={false} strokeWidth={2.5} />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ swimlanes */
const MOVES: Record<string, { name: string; short: string; color: string; icon: LucideIcon }> = {
  DISRUPTION: { name: "Condition starts / ends", short: "", color: "#17191e", icon: Flame },
  REPOSITION: { name: "Rider sent where needed", short: "rider moves", color: "#0e9bb0", icon: Navigation },
  TRANSFER_PLANNED: { name: "Stock moved between stores", short: "van transfers", color: "#7c4a2d", icon: Route },
  RESTOCK_PLANNED: { name: "Reorder placed", short: "reorders", color: "#a8823c", icon: Boxes },
};

function Swimlanes({ c }: { c: Condition }) {
  const [hover, setHover] = useState<string | null>(null);
  const meta = CASES.find((x) => x.id === c.case)!;
  const x = (t: number) => `${(Math.min(60, Math.max(0, t / 60)) / 60) * 100}%`;
  return (
    <div className="card p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-lg">System moves during the hour</p>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-fg/60">
          {Object.entries(MOVES).map(([k, m]) => <span key={k} className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full" style={{ background: m.color }} />{m.name}</span>)}
        </div>
      </div>
      <div className="space-y-2">
        {SIDES.map(([p, name, color]) => {
          const ev = c.policies[p].timeline;
          const stackAt = new Map<number, number>();
          const counts = Object.keys(MOVES).filter((k) => k !== "DISRUPTION").map((k) => [k, ev.filter((e) => e.type === k).length] as const).filter(([, n]) => n);
          return (
            <div key={p} className="grid grid-cols-[96px_1fr] items-center gap-3">
              <div>
                <p className="text-sm font-semibold" style={{ color }}>{name}</p>
                <p className="num text-[11px] text-fg/45">{counts.length ? counts.map(([k, n]) => `${n} ${MOVES[k].short}`).join(" · ") : "no moves"}</p>
              </div>
              <div className="relative h-16 rounded-lg bg-neutral-100">
                {c.case !== "normal" && <div className="absolute inset-y-0" style={{ left: x(c.window[0] * 60), width: `${((c.window[1] - c.window[0]) / 60) * 100}%`, background: meta.color + "1c" }} />}
                {ev.map((e, i) => {
                  const m = MOVES[e.type];
                  if (!m) return null;
                  const slot = Math.round(e.t / 60);
                  const k = stackAt.get(slot) ?? 0;
                  stackAt.set(slot, k + 1);
                  if (k > 3) return null;
                  const id = `${p}${i}`;
                  const Icon = m.icon;
                  return (
                    <button key={id} onMouseEnter={() => setHover(id)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(id)} onBlur={() => setHover(null)}
                      aria-label={e.text}
                      className="absolute grid h-5 w-5 -translate-x-1/2 place-items-center rounded-full text-white shadow-sm"
                      style={{ left: x(e.t), top: 4 + k * 14, background: m.color, zIndex: hover === id ? 5 : 1 }}>
                      <Icon size={11} />
                      {hover === id && (
                        <span className="pointer-events-none absolute bottom-6 left-1/2 w-64 -translate-x-1/2 rounded-lg bg-[#17191e] px-2.5 py-1.5 text-left text-xs font-normal text-white shadow-lg">
                          <b>min {Math.floor(e.t / 60)}</b> · {e.text}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}
        <div className="grid grid-cols-[96px_1fr] gap-3">
          <span />
          <div className="flex justify-between text-[11px] text-fg/45">{[0, 10, 20, 30, 40, 50, 60].map((m) => <span key={m}>{m}m</span>)}</div>
        </div>
      </div>
    </div>
  );
}
