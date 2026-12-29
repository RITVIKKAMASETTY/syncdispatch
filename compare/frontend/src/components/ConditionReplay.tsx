import { useEffect, useMemo } from "react";
import { ArrowLeftRight, Bike, CloudRain, Package, Store, Truck, type LucideIcon } from "lucide-react";
import type { Condition, ReplayPolicy } from "../api";
import { usePlayback } from "../lib/playback";
import PlaybackBar from "./PlaybackBar";

/**
 * The condition, played as a film: both systems side by side on one schematic city.
 * Riders are coloured by their home store, so help arriving from another store is visible;
 * bags pile up at a store's counter while no rider takes them; homes go green (on time) or red (late).
 */

const HS = "#2468e8", TR = "#e07b12", OK = "#1f9d6b", LATE = "#d4405a";
const STORE_COLORS = ["#0e9bb0", "#c2417f", "#7a8c12", "#7c4a2d", "#5b6472"];
const W = 520, H = 330, PAD = 34;

/** One line on what to look for, per condition. */
const WATCH: Record<string, string> = {
  rush: "Watch the bag piles at the counters and the red rings: orders already past their promised time.",
  rain: "Rain slows riders the same in both. Watch who keeps the piles small and the red rings few.",
  riders: "Watch Ulsoor (pink). Left: its bags pile up with only its own riders left. Right: riders of other colours come to help.",
  stockout: "Watch Ulsoor's \"items out\" badge. Left: orders get sent across the city. Right: a van brings stock from another store.",
  normal: "A quiet hour: both keep up. The gap is small, as it should be.",
};
type P = "TRADITIONAL" | "HYPERSPEED";

function projector(points: [number, number][]) {
  const lats = points.map((p) => p[0]), lngs = points.map((p) => p[1]);
  const minLng = Math.min(...lngs), maxLat = Math.max(...lats);
  const k = Math.cos((((Math.max(...lats) + Math.min(...lats)) / 2) * Math.PI) / 180);
  const sx = (Math.max(...lngs) - minLng) * k || 1e-3, sy = maxLat - Math.min(...lats) || 1e-3;
  const s = Math.min((W - 2 * PAD) / sx, (H - 2 * PAD) / sy);
  const ox = (W - sx * s) / 2, oy = (H - sy * s) / 2;
  return (lat: number, lng: number): [number, number] => [ox + (lng - minLng) * k * s, oy + (maxLat - lat) * s];
}

export default function ConditionReplay({ c }: { c: Condition }) {
  const R = c.replay;
  const end = Math.ceil(R.end / 60) * 60 + 60;
  const pb = usePlayback(0, end, 60);
  // a new condition or day starts the film again
  useEffect(() => { pb.seek(Math.max(0, (c.window[0] - 4) * 60)); pb.setPlaying(true); }, [c.case, c.seed]); // eslint-disable-line react-hooks/exhaustive-deps

  const xy = useMemo(() => projector([...c.storePos.map((s) => [s.lat, s.lng] as [number, number]), ...R.orders.map((o) => [o.lat, o.lng] as [number, number])]), [c, R]);
  const storeColor = useMemo(() => Object.fromEntries(c.storePos.map((s, i) => [s.id, STORE_COLORS[i % STORE_COLORS.length]])), [c.storePos]);
  const rain = c.disruptions.filter((d) => d.type === "rain");
  const raining = rain.some((d) => d.t0 <= pb.t && pb.t < d.t1);
  const inWindow = pb.t >= c.window[0] * 60 && pb.t < c.window[1] * 60 && c.case !== "normal";

  return (
    <div className="card p-4 sm:p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <p className="text-lg">Watch it happen</p>
          {inWindow
            ? <span className="rounded-full bg-[#17191e] px-2.5 py-0.5 text-xs font-semibold text-white">{c.label} · now</span>
            : c.case !== "normal" && <span className="rounded-full bg-neutral-100 px-2.5 py-0.5 text-xs text-fg/55">{pb.t < c.window[0] * 60 ? `${c.label} at min ${c.window[0]}` : `${c.label} over`}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg/60">
          {c.storePos.map((s) => <span key={s.id} className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full" style={{ background: storeColor[s.id] }} />{s.name} rider</span>)}
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full" style={{ background: OK }} />on time</span>
          <span className="flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-full border-2" style={{ borderColor: LATE }} />late</span>
          <span className="flex items-center gap-1.5"><Package size={12} />bag waiting for a rider</span>
        </div>
      </div>
      <p className="mb-3 text-sm text-fg/70">{WATCH[c.case]}</p>
      <div>
        <div className="grid gap-3 lg:grid-cols-2">
          {([["TRADITIONAL", "Traditional", TR], ["HYPERSPEED", "SyncDispatch", HS]] as const).map(([p, name, color]) => (
            <Panel key={p} c={c} p={p} name={name} color={color} t={pb.t} xy={xy} storeColor={storeColor} raining={raining} />
          ))}
        </div>
      </div>
      <div className="mt-3">
        <PlaybackBar pb={pb} speeds={[30, 60, 120, 240]} />
      </div>
    </div>
  );
}

function Panel({ c, p, name, color, t, xy, storeColor, raining }: {
  c: Condition; p: P; name: string; color: string; t: number;
  xy: (lat: number, lng: number) => [number, number]; storeColor: Record<string, string>; raining: boolean;
}) {
  const R = c.replay;
  const pol: ReplayPolicy = R[p];
  const legsBy = useMemo(() => {
    const m = new Map<string, ReplayPolicy["legs"]>();
    for (const l of pol.legs) (m.get(l.r) ?? m.set(l.r, []).get(l.r)!).push(l);
    m.forEach((v) => v.sort((a, b) => a.t0 - b.t0));
    return m;
  }, [pol]);
  const recBy = useMemo(() => new Map(pol.orders.map((o) => [o.id, o])), [pol]);
  const offline = c.disruptions.filter((d) => d.type === "riders");

  // ---- state at t
  let delivered = 0, onTime = 0, lateOpen = 0, waiting = 0;
  const bags: Record<string, number> = {};
  const dots = R.orders.filter((o) => o.c <= t).map((o) => {
    const r = recBy.get(o.id)!;
    const done = r.d !== null && r.d <= t;
    const late = done ? r.d! > o.due : t > o.due;
    if (done) { delivered++; if (!late) onTime++; } else if (late) lateOpen++;
    const atCounter = r.p !== null && r.p <= t && (r.o === null || t < r.o);
    if (atCounter && r.s) { bags[r.s] = (bags[r.s] ?? 0) + 1; waiting++; }
    const out = r.o !== null && r.o <= t && !done;
    return { o, done, late, out };
  });
  const riders = R.riders.map((rd) => {
    const ls = legsBy.get(rd.id) ?? [];
    let pos: [number, number] = [rd.lat, rd.lng], moving = false, carrying = false;
    for (const l of ls) {
      if (l.t0 > t) break;
      if (t <= l.t1) {
        const f = l.t1 > l.t0 ? (t - l.t0) / (l.t1 - l.t0) : 1;
        pos = [l.a[0] + (l.b[0] - l.a[0]) * f, l.a[1] + (l.b[1] - l.a[1]) * f];
        moving = true;
        carrying = l.k === "deliver";
      } else pos = l.b;
    }
    const off = !moving && offline.some((d) => d.riders?.includes(rd.id) && d.t0 <= t && t < d.t1);
    return { rd, pos, moving, carrying, off };
  });
  const stockOut = (sid: string) => {
    let n = 0;
    for (const s of pol.stockOut) if (s.s === sid && s.t <= t) n = s.n;
    return n;
  };
  const vans = pol.captions.filter((x) => x.k === "transfer" && x.src && x.dst && x.t <= t && t < x.t + 900);
  const PRI: Record<string, number> = { disruption: 0, cross: 1, transfer: 1, batch: 2, store: 3 };
  const caps = pol.captions.filter((x) => x.t <= t && t - x.t < 150).sort((a, b) => PRI[a.k] - PRI[b.k] || b.t - a.t).slice(0, 2);
  const onTimePct = delivered ? Math.round((100 * onTime) / delivered) : null;

  return (
    <div className="min-w-0 rounded-xl border border-line p-2.5">
      <div className="mb-2 flex items-end justify-between gap-2 px-1">
        <span className="font-semibold" style={{ color }}>{name}</span>
        <div className="flex gap-4 text-right">
          <Stat v={waiting} label="bags waiting" color={waiting > 8 ? LATE : undefined} />
          <Stat v={lateOpen} label="running late" color={lateOpen ? LATE : undefined} />
          <Stat v={onTimePct === null ? "–" : `${onTimePct}%`} label="on time so far" color={color} />
        </div>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full rounded-lg bg-neutral-50" role="img" aria-label={`${name} at minute ${Math.floor(t / 60)}: ${waiting} bags waiting, ${lateOpen} orders running late`}>
        <defs>
          <pattern id={`rain-${p}`} width="14" height="14" patternUnits="userSpaceOnUse" patternTransform="rotate(18)">
            <line x1="0" y1="0" x2="0" y2="7" stroke="#3b82f6" strokeWidth="1.2" opacity="0.45" />
            <animateTransform attributeName="patternTransform" type="translate" from="0 0" to="0 14" dur="0.5s" repeatCount="indefinite" additive="sum" />
          </pattern>
        </defs>
        {/* customers */}
        {dots.map(({ o, done, late, out }) => (
          done
            ? <circle key={o.id} cx={xy(o.lat, o.lng)[0]} cy={xy(o.lat, o.lng)[1]} r={late ? 3.2 : 2.4} fill={late ? LATE : OK} opacity={late ? 0.8 : 0.45} />
            : <circle key={o.id} cx={xy(o.lat, o.lng)[0]} cy={xy(o.lat, o.lng)[1]} r={late ? 5.5 : 3.4} fill={late ? "#d4405a33" : "var(--color-panel)"}
                stroke={late ? LATE : out ? color : "var(--color-neutral-400)"} strokeWidth={late ? 2.6 : 1.5} />
        ))}
        {/* vans moving stock between stores */}
        {vans.map((v, i) => {
          const a = c.storePos.find((s) => s.id === v.src)!, b = c.storePos.find((s) => s.id === v.dst)!;
          const f = Math.min(1, (t - v.t) / 900);
          const [ax, ay] = xy(a.lat, a.lng), [bx, by] = xy(b.lat, b.lng);
          return (
            <g key={i}>
              <line x1={ax} y1={ay} x2={bx} y2={by} stroke="#7c4a2d" strokeWidth={1.5} strokeDasharray="3 4" opacity={0.6} />
              <g transform={`translate(${ax + (bx - ax) * f - 9},${ay + (by - ay) * f - 7})`}>
                <rect width={18} height={14} rx={3} fill="#7c4a2d" />
                <Truck x={2} y={1} size={12} color="#fff" />
              </g>
            </g>
          );
        })}
        {/* stores, with their counter of packed bags */}
        {c.storePos.map((s) => {
          const [x, y] = xy(s.lat, s.lng);
          const n = bags[s.id] ?? 0, out = stockOut(s.id);
          return (
            <g key={s.id}>
              <rect x={x - 13} y={y - 13} width={26} height={26} rx={7} fill={storeColor[s.id]} stroke="#fff" strokeWidth={2} />
              <Store x={x - 8} y={y - 8} size={16} color="#fff" />
              <text x={x} y={y + 27} textAnchor="middle" fontSize={11} fontWeight={600} fill="currentColor" opacity={0.7} paintOrder="stroke" stroke="var(--color-neutral-50)" strokeWidth={3}>{s.name}</text>
              {Array.from({ length: Math.min(n, 15) }, (_, i) => (
                <rect key={i} x={x + 17 + (i % 5) * 8} y={y + 5 - Math.floor(i / 5) * 9} width={6.5} height={7.5} rx={1.5} fill={n > 8 ? LATE : "#a8823c"} />
              ))}
              {n > 0 && <text x={x + 19 + Math.min(n, 5) * 8} y={y + 12} fontSize={11} fontWeight={700} fill={n > 8 ? LATE : "#a8823c"}
                paintOrder="stroke" stroke="var(--color-neutral-50)" strokeWidth={3}>{n}</text>}
              {out > 0 && (
                <g transform={`translate(${x - 26},${y + 33})`}>
                  <rect width={52} height={15} rx={7.5} fill={LATE} />
                  <text x={26} y={11} textAnchor="middle" fontSize={9.5} fontWeight={700} fill="#fff">{out} items out</text>
                </g>
              )}
            </g>
          );
        })}
        {/* riders */}
        {riders.map(({ rd, pos, moving, carrying, off }) => {
          const [x, y] = xy(pos[0], pos[1]);
          if (off) return <g key={rd.id} opacity={0.6}><circle cx={x - 18} cy={y - 16 + (parseInt(rd.id.slice(1)) % 4) * 5} r={3.2} fill="#959ba5" /></g>;
          if (!moving) return null;   // waiting at a store: hidden under the store
          return <circle key={rd.id} cx={x} cy={y} r={carrying ? 4.6 : 3.6} fill={storeColor[rd.home]} stroke="#fff" strokeWidth={1.4} opacity={carrying ? 1 : 0.7} />;
        })}
        {raining && <rect width={W} height={H} fill={`url(#rain-${p})`} pointerEvents="none" />}
      </svg>
      <div className="mt-2 min-h-[44px] space-y-1 px-1">
        {caps.map((x, i) => <Caption key={`${x.t}${i}`} k={x.k} text={x.text} />)}
      </div>
    </div>
  );
}

function Stat({ v, label, color }: { v: number | string; label: string; color?: string }) {
  return (
    <div>
      <p className="num text-lg font-semibold leading-none" style={{ color }}>{v}</p>
      <p className="text-[10px] text-fg/45">{label}</p>
    </div>
  );
}

const CAP_ICON: Record<string, LucideIcon> = { disruption: CloudRain, transfer: Truck, batch: Package, cross: Bike, store: ArrowLeftRight };

function Caption({ k, text }: { k: string; text: string }) {
  const Icon = CAP_ICON[k] ?? Store;
  return (
    <p className="fade-up flex items-start gap-1.5 text-xs text-fg/70">
      <Icon size={13} className="mt-0.5 shrink-0" />
      <span className="line-clamp-1">{text}</span>
    </p>
  );
}
