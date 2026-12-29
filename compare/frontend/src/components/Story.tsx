import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ChevronLeft, ChevronRight, Pause, Play, RotateCcw } from "lucide-react";
import type { Condition, CondDecision } from "../api";

/**
 * A condition told as a short animated story in 4 scenes: the problem, what Traditional does,
 * what SyncDispatch does, the result. The scenes illustrate the rules (how many scooters and
 * houses are drawn is illustrative); every number written on screen comes from the simulated run.
 */

const HS = "#2468e8", TR = "#e07b12", OK = "#1f9d6b", LATE = "#d4405a", BAG = "#a8823c", INK = "#17191e", MUTED = "#5b6472";
const VW = 960, VH = 420;
const M = { x: 330, y: 215 }, A = { x: 790, y: 110 }, B = { x: 805, y: 320 };
const HOUSES = [{ x: 105, y: 78 }, { x: 72, y: 212 }, { x: 118, y: 348 }, { x: 262, y: 372 }, { x: 228, y: 52 }, { x: 440, y: 372 }];
const STORE_COLORS = ["#0e9bb0", "#c2417f", "#7a8c12"];

// ---------------------------------------------------------------- timing helpers
const clamp = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);
const ease = (x: number) => { const v = clamp(x); return v * v * (3 - 2 * v); };
const seg = (t: number, a: number, b: number) => ease((t - a) / (b - a));
const mix = (a: number, b: number, f: number) => a + (b - a) * f;
/** Position along keyframes [time, x, y]. */
function along(t: number, keys: [number, number, number][]): [number, number] {
  if (t <= keys[0][0]) return [keys[0][1], keys[0][2]];
  for (let i = 1; i < keys.length; i++) {
    const [t1, x1, y1] = keys[i], [t0, x0, y0] = keys[i - 1];
    if (t <= t1) { const f = ease((t - t0) / (t1 - t0 || 1)); return [mix(x0, x1, f), mix(y0, y1, f)]; }
  }
  const k = keys[keys.length - 1];
  return [k[1], k[2]];
}

// ---------------------------------------------------------------- drawing pieces
function Shop({ x, y, color, name, dim = false, label }: { x: number; y: number; color: string; name: string; dim?: boolean; label?: string }) {
  return (
    <g transform={`translate(${x},${y})`} opacity={dim ? 0.45 : 1}>
      <rect x={-38} y={-22} width={76} height={48} rx={4} fill="var(--color-panel)" stroke={color} strokeWidth={2.5} />
      <rect x={-42} y={-32} width={84} height={9} rx={2} fill={color} />
      {Array.from({ length: 6 }, (_, i) => (
        <path key={i} d={`M${-42 + i * 14} -23 h14 v6 a7 7 0 0 1 -14 0 z`} fill={i % 2 ? "var(--color-panel)" : color} stroke={color} strokeWidth={1} />
      ))}
      <rect x={-30} y={-4} width={16} height={12} rx={2} fill={color} opacity={0.25} />
      <rect x={14} y={-4} width={16} height={12} rx={2} fill={color} opacity={0.25} />
      <rect x={-8} y={4} width={16} height={22} rx={2} fill={color} opacity={0.85} />
      <text y={44} textAnchor="middle" fontSize={14} fontWeight={700} fill="currentColor">{name}</text>
      {label && <text y={60} textAnchor="middle" fontSize={11.5} fill="currentColor" opacity={0.6}>{label}</text>}
    </g>
  );
}

function Bag({ x, y, color = BAG }: { x: number; y: number; color?: string }) {
  return (
    <g transform={`translate(${x},${y})`}>
      <path d="M-2.5 -4 a2.5 3 0 0 1 5 0" stroke={color} strokeWidth={1.4} fill="none" />
      <rect x={-5} y={-4} width={10} height={11} rx={2} fill={color} />
    </g>
  );
}

/** Packed bags on the counter, growing upward in rows of five. */
function Pile({ x, y, n, warn = 8 }: { x: number; y: number; n: number; warn?: number }) {
  const k = Math.max(0, Math.round(n));
  const red = k >= warn;
  return (
    <g>
      {Array.from({ length: Math.min(k, 20) }, (_, i) => <Bag key={i} x={x + (i % 5) * 13} y={y - Math.floor(i / 5) * 14} color={red ? LATE : BAG} />)}
      {k > 0 && <text x={x + 66} y={y + 5} fontSize={14} fontWeight={800} fill={red ? LATE : BAG}>{k}</text>}
    </g>
  );
}

function Scooter({ x, y, color, grey = false, bag = 0, flip = false, s = 1, glow = false }: { x: number; y: number; color: string; grey?: boolean; bag?: number; flip?: boolean; s?: number; glow?: boolean }) {
  const c = grey ? "#b8bec9" : color;
  return (
    <g transform={`translate(${x},${y}) scale(${flip ? -s : s},${s})`}>
      {glow && <circle r={22} fill={color} opacity={0.18} />}
      <circle cx={-10} cy={8} r={5.5} fill={grey ? "#b8bec9" : INK} />
      <circle cx={11} cy={8} r={5.5} fill={grey ? "#b8bec9" : INK} />
      <path d="M-14 3 H6 L11 -7 H15" stroke={c} strokeWidth={4.5} fill="none" strokeLinecap="round" strokeLinejoin="round" />
      <path d="M1 -11 L-2 -1" stroke={c} strokeWidth={5} strokeLinecap="round" />
      <circle cx={2} cy={-16} r={5} fill={c} />
      {Array.from({ length: bag }, (_, i) => <rect key={i} x={-17} y={-9 - i * 9} width={10} height={9} rx={2} fill={BAG} stroke="var(--color-panel)" strokeWidth={1} />)}
    </g>
  );
}

/** A customer's home with a countdown ring: green with time to spare, orange close to the promise, red when late; a tick once delivered. */
function House({ x, y, timer = 0, done = false, show = 1 }: { x: number; y: number; timer?: number; done?: boolean; show?: number }) {
  if (show <= 0) return null;
  const late = timer >= 1;
  const color = done ? OK : late ? LATE : timer > 0.65 ? "#f59e0b" : OK;
  const C = 2 * Math.PI * 10;
  return (
    <g transform={`translate(${x},${y}) scale(${0.6 + 0.4 * show})`} opacity={show}>
      <path d="M-17 0 L0 -15 L17 0 V17 H-17 Z" fill={late && !done ? "#d4405a22" : "var(--color-panel)"} stroke={late && !done ? LATE : MUTED} strokeWidth={2} strokeLinejoin="round" />
      <rect x={-4} y={6} width={8} height={11} fill={late && !done ? LATE : MUTED} />
      <g transform="translate(0,-29)">
        <circle r={10} fill="var(--color-panel)" stroke="#e3e6ea" strokeWidth={3.5} />
        {done
          ? <><circle r={10} fill={OK} /><path d="M-4.5 0 L-1.2 3.5 L4.8 -3.5" stroke="#fff" strokeWidth={2.4} fill="none" strokeLinecap="round" strokeLinejoin="round" /></>
          : <circle r={10} fill="none" stroke={color} strokeWidth={3.5} strokeDasharray={`${C * Math.min(1, timer)} ${C}`} transform="rotate(-90)" strokeLinecap="round" />}
        {late && !done && <text y={4.5} textAnchor="middle" fontSize={12} fontWeight={900} fill={LATE}>!</text>}
      </g>
    </g>
  );
}

function Arrow({ x1, y1, x2, y2, p = 1, color, dashed = false, w = 2.5 }: { x1: number; y1: number; x2: number; y2: number; p?: number; color: string; dashed?: boolean; w?: number }) {
  if (p <= 0) return null;
  const x = mix(x1, x2, p), y = mix(y1, y2, p);
  const a = Math.atan2(y2 - y1, x2 - x1);
  return (
    <g>
      <line x1={x1} y1={y1} x2={x} y2={y} stroke={color} strokeWidth={w} strokeDasharray={dashed ? "6 6" : undefined} strokeLinecap="round" />
      <path d="M0 0 L-10 -5.5 L-10 5.5 Z" fill={color} transform={`translate(${x},${y}) rotate(${(a * 180) / Math.PI})`} />
    </g>
  );
}

/** A label box. `show` 0..1 fades it in. */
function Callout({ x, y, text, color = INK, show = 1, size = 14, anchor = "middle" }: { x: number; y: number; text: string; color?: string; show?: number; size?: number; anchor?: "start" | "middle" | "end" }) {
  if (show <= 0) return null;
  const w = text.length * size * 0.53 + 22, h = size + 14;
  const x0 = anchor === "middle" ? x - w / 2 : anchor === "end" ? x - w : x;
  return (
    <g opacity={show} transform={`translate(0,${(1 - show) * 8})`}>
      <rect x={x0} y={y - h / 2} width={w} height={h} rx={h / 2} fill={color} />
      <text x={x0 + w / 2} y={y + size * 0.36} textAnchor="middle" fontSize={size} fontWeight={700} fill="#fff">{text}</text>
    </g>
  );
}

function Rain({ show }: { show: number }) {
  if (show <= 0) return null;
  return (
    <g opacity={show} pointerEvents="none">
      <defs>
        <pattern id="story-rain" width="18" height="18" patternUnits="userSpaceOnUse" patternTransform="rotate(16)">
          <line x1="0" y1="0" x2="0" y2="9" stroke="#3b82f6" strokeWidth="1.6" opacity="0.5" />
          <animateTransform attributeName="patternTransform" type="translate" from="0 0" to="0 18" dur="0.45s" repeatCount="indefinite" additive="sum" />
        </pattern>
      </defs>
      <rect width={VW} height={VH} fill="url(#story-rain)" />
    </g>
  );
}

/** A metric with Traditional and SyncDispatch bars growing in. */
function ResultRow({ y, label, a, b, fmt, p, max }: { y: number; label: string; a: number; b: number; fmt: (n: number) => string; p: number; max?: number }) {
  const m = max ?? Math.max(a, b, 1e-9), L = 330, Wb = 470;
  return (
    <g opacity={clamp(p * 3)}>
      <text x={60} y={y + 6} fontSize={19} fontWeight={700} fill="currentColor">{label}</text>
      {([[a, TR, "Traditional", 0], [b, HS, "SyncDispatch", 34]] as const).map(([v, col, who, dy]) => (
        <g key={who}>
          <text x={L - 12} y={y - 10 + dy + 5} textAnchor="end" fontSize={13} fill={col} fontWeight={600}>{who}</text>
          <rect x={L} y={y - 22 + dy} width={Wb} height={24} rx={12} fill="var(--color-neutral-100)" />
          <rect x={L} y={y - 22 + dy} width={Math.max(14, (Wb * v * ease(p)) / m)} height={24} rx={12} fill={col} />
          <text x={L + Wb + 14} y={y - 4 + dy} fontSize={18} fontWeight={800} fill={col}>{fmt(v * ease(p))}</text>
        </g>
      ))}
    </g>
  );
}

// ---------------------------------------------------------------- the stories
export interface Scene { tag: "Problem" | "Traditional" | "SyncDispatch" | "Result"; title: string; dur: number; draw: (t: number) => ReactNode; still?: number }

const TAG_COLOR: Record<Scene["tag"], string> = { Problem: LATE, Traditional: TR, SyncDispatch: HS, Result: INK };

function names(c: Condition, mainId: string) {
  const main = c.storePos.find((s) => s.id === mainId) ?? c.storePos[0];
  const others = c.storePos.filter((s) => s.id !== main.id);
  const color = Object.fromEntries(c.storePos.map((s, i) => [s.id, STORE_COLORS[i % 3]]));
  return { main, others, color };
}

/** The three stores in their story positions. */
function Town({ n, dimOthers = false, mainLabel, aLabel, bLabel }: { n: ReturnType<typeof names>; dimOthers?: boolean; mainLabel?: string; aLabel?: string; bLabel?: string }) {
  return (
    <g>
      <Shop x={M.x} y={M.y} color={n.color[n.main.id]} name={n.main.name} label={mainLabel} />
      {n.others[0] && <Shop x={A.x} y={A.y} color={n.color[n.others[0].id]} name={n.others[0].name} dim={dimOthers} label={aLabel} />}
      {n.others[1] && <Shop x={B.x} y={B.y} color={n.color[n.others[1].id]} name={n.others[1].name} dim={dimOthers} label={bLabel} />}
    </g>
  );
}

const PILE = { x: M.x + 50, y: M.y + 18 };
const min1 = (v: number) => `${v.toFixed(1)} min`;
const pct = (v: number) => `${Math.round(v)}%`;

function riderStory(c: Condition): Scene[] {
  const d = c.disruptions.find((x) => x.type === "riders")!;
  const n = names(c, d.store ?? "S2");
  const total = c.setup.stores.find((s) => s.id === n.main.id)?.riders ?? 13;
  const k = d.riders?.length ?? Math.ceil(total / 2);
  const left = total - k;
  const t = c.policies.TRADITIONAL.window, h = c.policies.HYPERSPEED.window;
  const mc = n.color[n.main.id], ac = n.color[n.others[0].id], bc = n.color[n.others[1].id];
  const slots = Array.from({ length: total }, (_, i) => ({ x: M.x + 10 + (i % 7) * 28, y: M.y + 92 + Math.floor(i / 7) * 32 }));
  return [
    {
      tag: "Problem", dur: 8, title: `Minute ${c.window[0]}: ${k} of ${n.main.name}'s ${total} riders log off, and orders keep coming`,
      draw: (s) => {
        const gone = seg(s, 1.2, 3.2);
        return (
          <g>
            <Town n={n} dimOthers />
            {slots.map((p, i) => {
              const leaving = i < k;
              const [x, y] = leaving ? [p.x + gone * 30, p.y + gone * 20] : [p.x, p.y];
              return <g key={i} opacity={leaving ? 1 - gone * 0.75 : 1}><Scooter x={x} y={y} color={mc} grey={leaving && gone > 0.2} s={0.72} /></g>;
            })}
            <Callout x={M.x + 260} y={M.y + 108} text={`${k} riders log off`} color={LATE} show={seg(s, 1.8, 2.5)} />
            {HOUSES.slice(0, 5).map((p, i) => <House key={i} {...p} show={seg(s, 3.4 + i * 0.6, 3.9 + i * 0.6)} timer={clamp((s - 3.6 - i * 0.6) / 9)} />)}
            <Pile {...PILE} n={seg(s, 3.6, 7.6) * 7} />
          </g>
        );
      },
    },
    {
      tag: "Traditional", dur: 10, still: 0.66, title: `Only ${n.main.name}'s own ${left} riders may take its bags. The pile grows and homes go late`,
      draw: (s) => {
        // three riders shuttle one bag each; the rest of the homes wait
        const trips = [0, 1, 2].map((i) => {
          const t0 = 0.6 + i * 1.3, house = HOUSES[i];
          const pos = along(s, [[t0, M.x - 62, M.y + 18], [t0 + 2.2, house.x + 26, house.y + 6], [t0 + 2.6, house.x + 26, house.y + 6], [t0 + 4.8, M.x - 62, M.y + 18], [t0 + 9, M.x - 62, M.y + 18]]);
          return { pos, done: s > t0 + 2.2, out: s > t0 && s < t0 + 2.2, back: s > t0 + 2.6 && s < t0 + 4.8, house: i };
        });
        const pile = 7 + seg(s, 0, 9) * 8 - trips.filter((x) => s > 0.6 + x.house * 1.3).length;
        return (
          <g>
            <Town n={n} aLabel="free riders wait here" bLabel="free riders wait here" />
            {[0, 1, 2].map((i) => <Scooter key={`a${i}`} x={A.x - 30 + i * 30} y={A.y + 82} color={ac} s={0.72} />)}
            {[0, 1, 2].map((i) => <Scooter key={`b${i}`} x={B.x - 30 + i * 30} y={B.y + 82} color={bc} s={0.72} />)}
            <Callout x={(A.x + B.x) / 2 - 10} y={232} text="Not allowed to help another store" color={TR} show={seg(s, 2.5, 3.2)} size={13} />
            {HOUSES.slice(0, 5).map((p, i) => <House key={i} {...p} timer={0.45 + s / 9} done={i < 3 && trips[i].done} />)}
            {trips.map((x, i) => (s > 0.6 + i * 1.3 && s < 0.6 + i * 1.3 + 4.8)
              ? <Scooter key={i} x={x.pos[0]} y={x.pos[1]} color={mc} bag={x.out ? 1 : 0} flip={x.out} />
              : null)}
            <Pile {...PILE} n={pile} />
            <Callout x={M.x} y={M.y - 70} text={`Bags wait ${min1(t.stages.rider)} for a rider`} color={TR} show={seg(s, 5.5, 6.2)} />
          </g>
        );
      },
    },
    {
      tag: "SyncDispatch", dur: 10, still: 0.8, title: "It sees free riders at every store. Riders from other stores come to help; nearby orders share a trip",
      draw: (s) => {
        const scan = seg(s, 0.4, 1.8);
        const helpers = [
          { from: [A.x - 30, A.y + 82], color: ac, start: 2.0, house: 0 },
          { from: [A.x, A.y + 82], color: ac, start: 2.3, house: 2 },
          { from: [B.x - 30, B.y + 82], color: bc, start: 2.1, house: 3 },
        ];
        const pile = 7 - seg(s, 4.0, 4.8) * 5 + seg(s, 6, 9) * 2;
        return (
          <g>
            <Town n={n} />
            {scan > 0 && scan < 1 && <circle cx={M.x} cy={M.y} r={scan * 520} fill="none" stroke={HS} strokeWidth={3} opacity={1 - scan} />}
            {[0, 1, 2].map((i) => i > 1 || s < 2 ? <Scooter key={`a${i}`} x={A.x - 30 + i * 30} y={A.y + 82} color={ac} s={0.72} glow={s > 1.4} /> : null)}
            {[0, 1, 2].map((i) => i > 0 || s < 2.1 ? <Scooter key={`b${i}`} x={B.x - 30 + i * 30} y={B.y + 82} color={bc} s={0.72} glow={s > 1.4} /> : null)}
            <Arrow x1={A.x - 60} y1={A.y + 60} x2={M.x + 60} y2={M.y - 10} p={seg(s, 1.6, 2.4)} color={HS} dashed />
            <Arrow x1={B.x - 60} y1={B.y + 60} x2={M.x + 60} y2={M.y + 40} p={seg(s, 1.7, 2.5)} color={HS} dashed />
            {HOUSES.slice(0, 5).map((p, i) => {
              const hp = helpers.find((x) => x.house === i || (x.house === 0 && i === 1));
              const arrive = hp ? hp.start + 4.4 + (i === 1 ? 0.8 : 0) : 99;
              return <House key={i} {...p} timer={0.45 + s / 30} done={s > arrive || (i === 4 && s > 8.5)} />;
            })}
            {helpers.map((x, i) => {
              const house = HOUSES[x.house];
              const batch = i === 0;
              const keys: [number, number, number][] = [[x.start, x.from[0], x.from[1]], [x.start + 1.9, M.x + 20 - i * 18, M.y + 40], [x.start + 2.4, M.x + 20 - i * 18, M.y + 40],
                [x.start + 4.4, house.x + 26, house.y + 6]];
              if (batch) keys.push([x.start + 5.2, HOUSES[1].x + 26, HOUSES[1].y + 6]);
              keys.push([x.start + 7.2, M.x - 10, M.y + 60]);
              const p = along(s, keys);
              const loaded = s > x.start + 2.2 && s < x.start + (batch ? 5.2 : 4.4);
              return s > x.start ? <Scooter key={i} x={p[0]} y={p[1]} color={x.color} bag={loaded ? (batch && s < x.start + 4.4 ? 2 : 1) : 0} flip={s > x.start + 2.2 && s < x.start + 5.2} /> : null;
            })}
            <Callout x={HOUSES[0].x + 70} y={HOUSES[0].y + 70} text="2 orders, one trip" color={HS} show={seg(s, 4.6, 5.2) * (1 - seg(s, 7.5, 8))} size={12.5} />
            <Pile {...PILE} n={pile} />
            <Callout x={M.x} y={M.y - 70} text={`Bags wait ${min1(h.stages.rider)} for a rider`} color={HS} show={seg(s, 5.5, 6.2)} />
            <Callout x={M.x + 230} y={M.y + 165} text={`${h.decisions.crossStoreRiders} orders carried by riders from other stores`} color={HS} show={seg(s, 7, 7.6)} size={12.5} />
          </g>
        );
      },
    },
    {
      tag: "Result", dur: 7, title: `Orders placed during the shortage (${t.orders} orders, same for both)`,
      draw: (s) => (
        <g>
          <ResultRow y={110} label="Wait for a rider" a={t.stages.rider} b={h.stages.rider} fmt={min1} p={seg(s, 0.3, 1.6)} />
          <ResultRow y={220} label="Delivered on time" a={t.onTimePct} b={h.onTimePct} fmt={pct} p={seg(s, 1.4, 2.7)} max={100} />
          <ResultRow y={330} label="Average delivery" a={t.avgMin} b={h.avgMin} fmt={min1} p={seg(s, 2.5, 3.8)} />
        </g>
      ),
    },
  ];
}

function rainStory(c: Condition): Scene[] {
  const n = names(c, "S2");
  const t = c.policies.TRADITIONAL.window, h = c.policies.HYPERSPEED.window;
  const ex = c.example;
  const et = ex?.TRADITIONAL, eh = ex?.HYPERSPEED;
  const mc = n.color[n.main.id];
  const house = HOUSES[1];
  const promise = (who: string, d: CondDecision | undefined, color: string, s: number, reasons: string[]) => {
    if (!d || d.etaMin == null) return null;
    const scale = 300 / Math.max(et?.totalMin ?? 60, eh?.totalMin ?? 60, et?.etaMin ?? 0, 60);
    const real = seg(s, 2, 7.5) * d.totalMin;
    const late = real > d.etaMin;
    const X = 520, Y = 120;
    return (
      <g>
        <rect x={X - 20} y={Y - 50} width={420} height={210} rx={18} fill="var(--color-panel)" stroke="var(--color-line)" />
        <text x={X} y={Y - 20} fontSize={15} fontWeight={700} fill={color}>{who}: what the customer is told</text>
        <text x={X} y={Y + 12} fontSize={30} fontWeight={800} fill="currentColor">Arrives in {d.etaMin.toFixed(0)} min</text>
        {reasons.map((r, i) => <Callout key={r} x={X} y={Y + 42 + i * 0} text={r} color={color} show={seg(s, 0.5 + i * 0.4, 1 + i * 0.4)} size={12} anchor="start" />)}
        <rect x={X} y={Y + 80} width={360} height={22} rx={11} fill="var(--color-neutral-100)" />
        <rect x={X} y={Y + 80} width={Math.min(360, real * scale)} height={22} rx={11} fill={late ? LATE : OK} />
        <line x1={X + d.etaMin * scale} y1={Y + 70} x2={X + d.etaMin * scale} y2={Y + 112} stroke={INK} strokeWidth={2.5} />
        <text x={X + d.etaMin * scale} y={Y + 128} textAnchor="middle" fontSize={11.5} fill="currentColor" opacity={0.7}>promised</text>
        <text x={X} y={Y + 150} fontSize={15} fontWeight={700} fill={late ? LATE : OK} opacity={seg(s, 7.4, 7.9)}>
          Took {d.totalMin.toFixed(0)} min: {Math.abs(d.totalMin - d.etaMin) < 1 ? "as promised" : `${Math.abs(d.totalMin - d.etaMin).toFixed(0)} min ${d.totalMin > d.etaMin ? "later" : "earlier"} than promised`}
        </text>
      </g>
    );
  };
  const ride = (s: number, color: string, d: CondDecision | undefined) => {
    const p = along(s, [[2, M.x - 30, M.y + 30], [7.5, house.x + 28, house.y + 8]]);
    const real = seg(s, 2, 7.5) * (d?.totalMin ?? 0);
    return (
      <g>
        <House {...house} timer={d?.etaMin ? real / d.etaMin : 0} done={s > 7.5 && (d?.totalMin ?? 0) <= (d?.etaMin ?? 0)} />
        {s > 2 && s < 7.6 && <Scooter x={p[0]} y={p[1]} color={color} bag={1} flip />}
      </g>
    );
  };
  return [
    {
      tag: "Problem", dur: 8, title: `Minute ${c.window[0]}: heavy rain. Riders slow down and more people order`,
      draw: (s) => {
        const sp = mix(28, 20, seg(s, 1.5, 3.5));
        const p = along(s, [[0, M.x - 40, M.y + 40], [8, HOUSES[1].x + 30, HOUSES[1].y + 10]]);
        return (
          <g>
            <Town n={n} dimOthers />
            {HOUSES.map((q, i) => <House key={i} {...q} show={seg(s, 3.6 + i * 0.4, 4 + i * 0.4)} timer={0.3} />)}
            <Scooter x={p[0]} y={p[1]} color={mc} bag={1} flip />
            <g transform="translate(640,250)">
              <path d="M-70 0 A70 70 0 0 1 70 0" fill="none" stroke="var(--color-neutral-200)" strokeWidth={12} strokeLinecap="round" />
              <path d="M-70 0 A70 70 0 0 1 70 0" fill="none" stroke={sp < 24 ? "#3b82f6" : OK} strokeWidth={12} strokeLinecap="round" strokeDasharray={`${(Math.PI * 70 * sp) / 30} 999`} />
              <text y={-14} textAnchor="middle" fontSize={30} fontWeight={800} fill="currentColor">{sp.toFixed(0)}</text>
              <text y={8} textAnchor="middle" fontSize={12} fill="currentColor" opacity={0.6}>top speed, km/h</text>
            </g>
            <Callout x={640} y={320} text="Same slow roads for both systems" color={INK} show={seg(s, 3.5, 4.1)} size={13} />
            <Callout x={M.x} y={M.y - 75} text="+50% orders while it rains" color={LATE} show={seg(s, 4.2, 4.8)} />
            <Rain show={seg(s, 0.6, 1.6)} />
          </g>
        );
      },
    },
    {
      tag: "Traditional", dur: 9, still: 0.96, title: "Its promise is a fixed formula, 15 min + 2 min per km. It doesn't know it's raining",
      draw: (s) => (
        <g>
          <Shop x={M.x} y={M.y} color={mc} name={n.main.name} />
          {ride(s, mc, et)}
          {promise("Traditional", et, TR, s, ["15 min + 2 min per km"])}
          <Rain show={1} />
        </g>
      ),
    },
    {
      tag: "SyncDispatch", dur: 9, still: 0.96, title: "Its promise reads the rain, the queue and how busy riders are, so the customer is told the truth",
      draw: (s) => (
        <g>
          <Shop x={M.x} y={M.y} color={mc} name={n.main.name} />
          {ride(s, mc, eh)}
          {promise("SyncDispatch", eh, HS, s, ["rain in the next hour · riders busy · queue"])}
          <Callout x={M.x} y={M.y - 75} text={`${h.decisions.batchedOrders} orders shared a trip; riders are scarce`} color={HS} show={seg(s, 3, 3.6)} size={12.5} />
          <Rain show={1} />
        </g>
      ),
    },
    {
      tag: "Result", dur: 7, title: `Orders placed while it rained (${t.orders} orders, same for both)`,
      draw: (s) => (
        <g>
          <ResultRow y={110} label="Promise missed by" a={t.etaErrMin} b={h.etaErrMin} fmt={min1} p={seg(s, 0.3, 1.6)} />
          <ResultRow y={220} label="Delivered on time" a={t.onTimePct} b={h.onTimePct} fmt={pct} p={seg(s, 1.4, 2.7)} max={100} />
          <ResultRow y={330} label="Average delivery" a={t.avgMin} b={h.avgMin} fmt={min1} p={seg(s, 2.5, 3.8)} />
        </g>
      ),
    },
  ];
}

function rushStory(c: Condition): Scene[] {
  const n = names(c, "S2");
  const t = c.policies.TRADITIONAL.window, h = c.policies.HYPERSPEED.window;
  const mc = n.color[n.main.id], ac = n.color[n.others[0].id];
  const burst = HOUSES.concat([{ x: 180, y: 150 }, { x: 175, y: 285 }, { x: 395, y: 60 }, { x: 485, y: 120 }]);
  const wait = (w: typeof t) => w.stages.queue + w.stages.rider;
  return [
    {
      tag: "Problem", dur: 7, title: `Minutes ${c.window[0]}–${c.window[1]}: a burst of orders, almost all near ${n.main.name}`,
      draw: (s) => (
        <g>
          <Town n={n} aLabel="quiet" bLabel="quiet" />
          {burst.map((q, i) => <House key={i} {...q} show={seg(s, 0.8 + i * 0.35, 1.2 + i * 0.35)} timer={clamp((s - 1 - i * 0.35) / 10)} />)}
          {burst.map((q, i) => <Arrow key={i} x1={q.x + 18} y1={q.y} x2={M.x - 42} y2={M.y + (i % 5) * 6 - 12} p={seg(s, 1 + i * 0.35, 1.6 + i * 0.35)} color="#959ba5" w={1.5} />)}
          <Pile {...PILE} n={seg(s, 2, 6.5) * 10} />
          <Callout x={M.x} y={M.y - 75} text={`${c.arrivals.slice(c.window[0], c.window[1]).reduce((a, b) => a + b, 0)} orders in ${c.window[1] - c.window[0]} minutes`} color={LATE} show={seg(s, 4, 4.6)} />
        </g>
      ),
    },
    {
      tag: "Traditional", dur: 9, still: 0.7, title: "Every order goes to the nearest store, and one bag per rider trip. The other stores stay quiet",
      draw: (s) => {
        const p = (i: number) => along(s, [[0.8 + i * 1.6, M.x - 30, M.y + 30], [3 + i * 1.6, burst[i].x + 26, burst[i].y + 8], [5.2 + i * 1.6, M.x - 30, M.y + 30]]);
        return (
          <g>
            <Town n={n} aLabel="pickers and riders idle" bLabel="pickers and riders idle" />
            {burst.map((q, i) => <House key={i} {...q} timer={0.35 + s / 8} done={i < 3 && s > 3 + i * 1.6} />)}
            {[0, 1, 2].map((i) => s > 0.8 + i * 1.6 && s < 5.2 + i * 1.6 ? <Scooter key={i} x={p(i)[0]} y={p(i)[1]} color={mc} bag={s < 3 + i * 1.6 ? 1 : 0} flip={s < 3 + i * 1.6} /> : null)}
            <Pile {...PILE} n={10 + seg(s, 0, 8) * 6 - (s > 0.8 ? 1 : 0) - (s > 2.4 ? 1 : 0) - (s > 4 ? 1 : 0)} />
            <Callout x={590} y={330} text={`${min1(wait(t))} waiting for a picker and a rider`} color={TR} show={seg(s, 5, 5.6)} />
          </g>
        );
      },
    },
    {
      tag: "SyncDispatch", dur: 9, still: 0.8, title: "It compares all stores on real delivery time, lends riders across stores and shares trips",
      draw: (s) => {
        const helper = along(s, [[1.6, A.x - 30, A.y + 82], [3.4, M.x + 30, M.y + 40], [3.8, M.x + 30, M.y + 40], [5.6, burst[7].x + 26, burst[7].y + 8], [6.4, burst[8].x + 26, burst[8].y + 8]]);
        const own = along(s, [[1, M.x - 30, M.y + 30], [3.2, burst[0].x + 26, burst[0].y + 8], [3.9, burst[4].x + 26, burst[4].y + 8], [6.2, M.x - 30, M.y + 30]]);
        const toA = [6, 9];
        return (
          <g>
            <Town n={n} />
            {toA.map((i, k) => <Arrow key={i} x1={burst[i].x + 18} y1={burst[i].y} x2={A.x - 44} y2={A.y + 10 + k * 14} p={seg(s, 0.4 + k * 0.3, 1.3 + k * 0.3)} color={HS} dashed />)}
            <Callout x={A.x - 140} y={A.y - 52} text="faster from here" color={HS} show={seg(s, 1.2, 1.8)} size={12.5} />
            {burst.map((q, i) => <House key={i} {...q} timer={0.35 + s / 25} done={(i === 0 && s > 3.2) || (i === 4 && s > 3.9) || (i === 7 && s > 5.6) || (i === 8 && s > 6.4) || (toA.includes(i) && s > 7)} />)}
            {s > 1 && s < 6.2 && <Scooter x={own[0]} y={own[1]} color={mc} bag={s < 3.2 ? 2 : s < 3.9 ? 1 : 0} flip={s < 3.9} />}
            {s > 1.6 && <Scooter x={helper[0]} y={helper[1]} color={ac} bag={s > 3.6 && s < 5.6 ? 2 : s > 3.6 && s < 6.4 ? 1 : 0} flip={s > 3.6} glow={s < 3.4} />}
            <Pile {...PILE} n={10 - seg(s, 1, 4) * 5 + seg(s, 4, 9) * 2} />
            <Callout x={590} y={330} text={`${min1(wait(h))} waiting for a picker and a rider`} color={HS} show={seg(s, 5, 5.6)} />
            <Callout x={590} y={385} text={`${h.decisions.batchedOrders} shared trips · ${h.decisions.crossStoreRiders} riders from other stores`} color={HS} show={seg(s, 6.6, 7.2)} size={12.5} />
          </g>
        );
      },
    },
    {
      tag: "Result", dur: 7, title: `Orders placed in the rush (${t.orders} orders, same for both)`,
      draw: (s) => (
        <g>
          <ResultRow y={110} label="Delivered on time" a={t.onTimePct} b={h.onTimePct} fmt={pct} p={seg(s, 0.3, 1.6)} max={100} />
          <ResultRow y={220} label="Average delivery" a={t.avgMin} b={h.avgMin} fmt={min1} p={seg(s, 1.4, 2.7)} />
          <ResultRow y={330} label="Promise missed by" a={t.etaErrMin} b={h.etaErrMin} fmt={min1} p={seg(s, 2.5, 3.8)} />
        </g>
      ),
    },
  ];
}

function stockStory(c: Condition): Scene[] {
  const d = c.disruptions.find((x) => x.type === "stockout")!;
  const n = names(c, d.store ?? "S2");
  const t = c.policies.TRADITIONAL.window, h = c.policies.HYPERSPEED.window;
  const ex = c.example;
  const mc = n.color[n.main.id];
  const items = (d.detail.split(": ")[1] ?? "").replace(/ run out.*$/, "").split(", ").filter(Boolean).slice(0, 4);
  const house = { x: 190, y: 360 };
  const caps = c.replay.HYPERSPEED.captions.filter((x) => x.k === "transfer");
  const back = (it: string, s: number) => s > 3.6 && caps.some((x) => x.text.includes(it));
  const far = ex && ex.TRADITIONAL.storeId !== n.main.id ? ex.TRADITIONAL : null;
  const farPos = far ? (n.others[0]?.id === far.storeId ? A : B) : A;
  const farColor = far ? n.color[far.storeId] : n.color[n.others[0].id];
  const donor = c.replay.HYPERSPEED.captions.find((x) => x.k === "transfer")?.src;
  const donorPos = donor && n.others[1]?.id === donor ? B : A;
  return [
    {
      tag: "Problem", dur: 7, title: `Minute ${c.window[0]}: the supplier truck is late, and popular items run out at ${n.main.name}`,
      draw: (s) => {
        const truck = mix(560, 470, seg(s, 0.3, 2));
        return (
          <g>
            <Town n={n} dimOthers />
            <g transform={`translate(${truck},60)`}>
              <rect x={-30} y={-16} width={44} height={28} rx={4} fill={MUTED} />
              <rect x={14} y={-8} width={18} height={20} rx={4} fill={MUTED} />
              <circle cx={-18} cy={14} r={6} fill={INK} /><circle cx={22} cy={14} r={6} fill={INK} />
            </g>
            <Callout x={470} y={22} text="Supplier truck: late" color={LATE} show={seg(s, 1.5, 2.1)} size={13} />
            {items.map((it, i) => (
              <g key={it} opacity={seg(s, 2.2 + i * 0.4, 2.6 + i * 0.4)}>
                <rect x={M.x - 150} y={M.y - 140 + i * 28} width={130} height={22} rx={11} fill="#d4405a1f" stroke={LATE} />
                <text x={M.x - 85} y={M.y - 125 + i * 28} textAnchor="middle" fontSize={12} fill={LATE} fontWeight={700}>{it}: 0</text>
              </g>
            ))}
            <House {...house} show={seg(s, 4.5, 5)} timer={0.1} />
            <Callout x={house.x - 20} y={house.y + 42} text={`orders ${items.find((it) => ex?.items.some((x) => x.includes(it))) ?? items[0] ?? "it"}`} color={INK} show={seg(s, 5, 5.5)} size={12.5} anchor="start" />
          </g>
        );
      },
    },
    {
      tag: "Traditional", dur: 9, still: 0.96, title: far
        ? `${n.main.name} is out, so the order goes to the next store with everything: ${far.store}, ${far.storeKm?.toFixed(1)} km away`
        : "The shelf stays empty until the late truck arrives; missing items are removed from orders",
      draw: (s) => {
        const p = along(s, [[2.2, farPos.x - 30, farPos.y + 40], [7.6, house.x + 28, house.y + 8]]);
        return (
          <g>
            <Town n={n} />
            <Arrow x1={house.x + 20} y1={house.y - 10} x2={M.x - 45} y2={M.y - 5} p={seg(s, 0.2, 0.9)} color="#959ba5" />
            <g opacity={seg(s, 0.9, 1.2)} transform={`translate(${(house.x + M.x) / 2 - 10},${(house.y + M.y) / 2 - 8})`}>
              <circle r={13} fill={LATE} /><path d="M-5 -5 L5 5 M5 -5 L-5 5" stroke="#fff" strokeWidth={3} strokeLinecap="round" />
            </g>
            <Arrow x1={house.x + 24} y1={house.y + 20} x2={farPos.x - 45} y2={farPos.y + 10} p={seg(s, 1.2, 2.2)} color={TR} dashed />
            {far?.storeKm != null && <Callout x={(house.x + farPos.x) / 2} y={(house.y + farPos.y) / 2 + 38} text={`${far.storeKm.toFixed(1)} km`} color={TR} show={seg(s, 2, 2.5)} />}
            <House {...house} timer={0.2 + s / 7} done={s > 7.6 && (far?.totalMin ?? 99) < 25} />
            {s > 2.2 && s < 7.7 && <Scooter x={p[0]} y={p[1]} color={farColor} bag={1} flip />}
            {far && <Callout x={house.x + 150} y={house.y + 40} text={`Took ${far.totalMin.toFixed(0)} min`} color={far.totalMin > 25 ? LATE : OK} show={seg(s, 7.6, 8.1)} />}
          </g>
        );
      },
    },
    {
      tag: "SyncDispatch", dur: 9, still: 0.96, title: `It moves stock by van from another store (${c.policies.HYPERSPEED.events.transfers} transfers, 15 min) and offers a close substitute, so the order stays near`,
      draw: (s) => {
        const van = along(s, [[0.5, donorPos.x - 40, donorPos.y], [3.5, M.x + 50, M.y - 10]]);
        const hd = ex?.HYPERSPEED;
        const p = along(s, [[4.6, M.x - 30, M.y + 30], [7, house.x + 28, house.y + 8]]);
        const sub = hd?.substitutions[0];
        return (
          <g>
            <Town n={n} />
            <Arrow x1={donorPos.x - 40} y1={donorPos.y} x2={M.x + 50} y2={M.y - 10} p={seg(s, 0.2, 1)} color="#7c4a2d" dashed />
            {s > 0.5 && s < 3.6 && (
              <g transform={`translate(${van[0]},${van[1]})`}>
                <rect x={-20} y={-12} width={40} height={24} rx={5} fill="#7c4a2d" />
                <text y={4} textAnchor="middle" fontSize={11} fontWeight={700} fill="#fff">stock</text>
              </g>
            )}
            {items.map((it, i) => (
              <g key={it}>
                <rect x={M.x - 150} y={M.y - 140 + i * 28} width={130} height={22} rx={11} fill={back(it, s) ? "#1f9d6b1f" : "#d4405a1f"} stroke={back(it, s) ? OK : LATE} />
                <text x={M.x - 85} y={M.y - 125 + i * 28} textAnchor="middle" fontSize={12} fill={back(it, s) ? OK : LATE} fontWeight={700}>{it}: {back(it, s) ? "back" : "0"}</text>
              </g>
            ))}
            {sub && <Callout x={M.x} y={M.y + 95} text={`${sub.from} → ${sub.to}`} color={HS} show={seg(s, 4, 4.5)} size={12.5} />}
            <House {...house} timer={0.2 + s / 25} done={s > 7} />
            {s > 4.6 && s < 7.1 && <Scooter x={p[0]} y={p[1]} color={mc} bag={1} flip />}
            {hd && <Callout x={house.x + 170} y={house.y + 40} text={`${hd.store}, ${hd.storeKm?.toFixed(1)} km · took ${hd.totalMin.toFixed(0)} min`} color={OK} show={seg(s, 7, 7.5)} />}
          </g>
        );
      },
    },
    {
      tag: "Result", dur: 7, title: `Orders placed during the stock-out (${t.orders} orders, same for both)`,
      draw: (s) => (
        <g>
          <ResultRow y={110} label="Average delivery" a={t.avgMin} b={h.avgMin} fmt={min1} p={seg(s, 0.3, 1.6)} />
          <ResultRow y={220} label="Delivered on time" a={t.onTimePct} b={h.onTimePct} fmt={pct} p={seg(s, 1.4, 2.7)} max={100} />
          <ResultRow y={330} label="Slowest 1 in 10" a={t.p90Min} b={h.p90Min} fmt={min1} p={seg(s, 2.5, 3.8)} />
        </g>
      ),
    },
  ];
}

export function buildStory(c: Condition): Scene[] | null {
  if (c.case === "riders") return riderStory(c);
  if (c.case === "rain") return rainStory(c);
  if (c.case === "rush") return rushStory(c);
  if (c.case === "stockout") return stockStory(c);
  return null;
}

// ---------------------------------------------------------------- player
export function SceneFrame({ scene, t, compact = false }: { scene: Scene; t: number; compact?: boolean }) {
  return (
    <div className="min-w-0">
      <div className={`flex items-start gap-2 ${compact ? "mb-1" : "mb-2"}`}>
        <span className="mt-0.5 shrink-0 rounded-full px-2.5 py-0.5 text-xs font-bold text-white" style={{ background: TAG_COLOR[scene.tag] }}>{scene.tag}</span>
        <p className={compact ? "text-sm font-semibold leading-snug" : "text-lg font-semibold leading-snug sm:text-xl"}>{scene.title}</p>
      </div>
      <svg viewBox={`0 0 ${VW} ${VH}`} className="w-full rounded-xl bg-neutral-50 text-fg" role="img" aria-label={`${scene.tag}: ${scene.title}`}>
        {scene.draw(t)}
      </svg>
    </div>
  );
}

/** Plays the 4 scenes. `freeze` = [scene index, fraction of that scene] shows one still frame. */
export default function StoryPlayer({ c, autoPlay = true, loop = false, freeze, onDone, bare = false }: {
  c: Condition; autoPlay?: boolean; loop?: boolean; freeze?: [number, number]; onDone?: () => void; bare?: boolean;
}) {
  const scenes = useMemo(() => buildStory(c), [c]);
  const starts = useMemo(() => (scenes ?? []).reduce<number[]>((acc, _s, i) => [...acc, i ? acc[i - 1] + scenes![i - 1].dur : 0], []), [scenes]);
  const total = scenes ? starts[starts.length - 1] + scenes[scenes.length - 1].dur : 0;
  const init = freeze && scenes ? starts[freeze[0]] + freeze[1] * scenes[freeze[0]].dur : 0;
  const [T, setT] = useState(init);
  const [playing, setPlaying] = useState(autoPlay && !freeze);
  const last = useRef(0);
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => { setT(freeze && scenes ? starts[freeze[0]] + freeze[1] * scenes[freeze[0]].dur : 0); setPlaying(autoPlay && !freeze); }, [c.case, c.seed]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    last.current = performance.now();
    const tick = (now: number) => {
      const dt = (now - last.current) / 1000;
      last.current = now;
      setT((x) => {
        const v = x + dt;
        if (v >= total) {
          if (loop) return 0;
          setPlaying(false);
          done.current?.();
          return total;
        }
        return v;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, total, loop]);

  if (!scenes) return null;
  let i = starts.findIndex((s, k) => T >= s && (k === starts.length - 1 || T < starts[k + 1]));
  if (i < 0) i = scenes.length - 1;
  const local = Math.min(scenes[i].dur, T - starts[i]);
  const go = (k: number) => { setT(starts[Math.max(0, Math.min(scenes.length - 1, k))] + 0.001); };

  return (
    <div>
      <SceneFrame scene={scenes[i]} t={local} />
      {!bare && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button onClick={() => { if (T >= total) setT(0); setPlaying(!playing); }} className="grid h-10 w-10 place-items-center rounded-full bg-hs text-white" aria-label={playing ? "Pause" : "Play"}>
            {playing ? <Pause size={18} /> : <Play size={18} />}
          </button>
          <button onClick={() => { setT(0); setPlaying(true); }} className="grid h-9 w-9 place-items-center rounded-full text-fg/60 hover:text-fg" aria-label="Start again"><RotateCcw size={16} /></button>
          <button onClick={() => go(i - 1)} className="grid h-9 w-9 place-items-center rounded-full text-fg/60 hover:text-fg" aria-label="Previous scene"><ChevronLeft size={18} /></button>
          <div className="flex flex-1 gap-1.5">
            {scenes.map((s, k) => (
              <button key={k} onClick={() => go(k)} className="group min-w-0 flex-1 text-left" aria-label={`Scene ${k + 1}: ${s.tag}`}>
                <span className="block h-1.5 overflow-hidden rounded-full bg-neutral-200">
                  <span className="block h-full rounded-full" style={{ width: `${k < i ? 100 : k > i ? 0 : (100 * local) / s.dur}%`, background: TAG_COLOR[s.tag] }} />
                </span>
                <span className={`mt-1 block truncate text-xs ${k === i ? "font-semibold text-fg" : "text-fg/50 group-hover:text-fg"}`}>{k + 1}. {s.tag}</span>
              </button>
            ))}
          </div>
          <button onClick={() => go(i + 1)} className="grid h-9 w-9 place-items-center rounded-full text-fg/60 hover:text-fg" aria-label="Next scene"><ChevronRight size={18} /></button>
        </div>
      )}
    </div>
  );
}
