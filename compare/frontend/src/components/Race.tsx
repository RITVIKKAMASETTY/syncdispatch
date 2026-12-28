import { useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";
import { reducedMotion } from "../lib/motion";
import { HS, TR } from "../theme";

/** Measured evening averages (README "Measured results": 100 orders, clustered peak, 40 riders, 5 seeds). */
const TR_MIN = 20.0, HS_MIN = 16.5;
const STAGES = ["Placed", "Store", "Picking", "Packed", "Rider", "On the way", "Delivered"];
const RUN_S = 9;      // real seconds for the slower system to arrive
const HOLD_S = 3.2;   // pause on the result before the loop restarts

// Two hand-drawn routes from a store to the same door: Traditional's is the long way round.
const ROUTE = {
  TRADITIONAL: "M30 70 C 70 70, 80 20, 130 22 S 190 88, 240 74 S 300 18, 340 40 S 380 70, 410 52",
  HYPERSPEED: "M30 52 C 110 52, 170 30, 250 40 S 360 56, 410 52",
};

const mmss = (min: number) => `${Math.floor(min)}:${String(Math.floor((min % 1) * 60)).padStart(2, "0")}`;

/**
 * The same order, delivered by both systems side by side, at the measured average times.
 * An illustration of the averages, not a replay of one run: stage dots advance evenly.
 */
export default function Race() {
  const [sim, setSim] = useState(reducedMotion() ? TR_MIN : 0); // simulated minutes since the order was placed
  const raf = useRef(0);
  useEffect(() => {
    if (reducedMotion()) return;
    let t0 = 0;
    const tick = (now: number) => {
      if (!t0) t0 = now;
      const s = ((now - t0) / 1000) % (RUN_S + HOLD_S);
      setSim(Math.min(TR_MIN, (s / RUN_S) * TR_MIN));
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
  }, []);

  const gap = TR_MIN - HS_MIN;
  const hsDone = sim >= HS_MIN, trDone = sim >= TR_MIN;
  return (
    <div className="glass rounded-[36px] p-2.5">
      <div className="grid gap-2.5 md:grid-cols-2">
        <Lane name="Traditional" desc="Nearest store · first free rider · one trip per order" color={TR} total={TR_MIN} sim={sim} route={ROUTE.TRADITIONAL} />
        <Lane name="SyncDispatch" desc="Stock- and queue-aware store · batching · joint dispatch" color={HS} total={HS_MIN} sim={sim} route={ROUTE.HYPERSPEED} />
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-3 pb-1.5 text-sm">
        <p className={`font-medium transition-all duration-500 ${hsDone ? "opacity-100" : "opacity-40"}`}>
          {trDone ? <>SyncDispatch arrived <span className="text-hs">{gap.toFixed(1)} min sooner</span>, on average.</>
            : hsDone ? <>SyncDispatch has delivered. Traditional is still on the way…</> : <>Both systems got the order at the same second.</>}
        </p>
        <p className="text-xs text-fg/60">Shown at the measured averages: 100 orders, evening rush, 40 riders, 5 seeds</p>
      </div>
    </div>
  );
}

function Lane({ name, desc, color, total, sim, route }: { name: string; desc: string; color: string; total: number; sim: number; route: string }) {
  const p = Math.min(1, sim / total);
  const done = p >= 1;
  const path = useRef<SVGPathElement>(null);
  const [pt, setPt] = useState({ x: 30, y: 60 });
  useEffect(() => {
    const el = path.current;
    if (!el) return;
    const q = el.getPointAtLength(el.getTotalLength() * p);
    setPt({ x: q.x, y: q.y });
  }, [p]);
  const stage = Math.min(STAGES.length - 1, Math.floor(p * (STAGES.length - 1) + 1e-9));
  return (
    <div className="relative overflow-hidden rounded-[28px] bg-white/80 p-5 shadow-[0_0_0_1px_rgba(0,0,0,.04)] sm:p-6">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="flex items-center gap-2 text-[15px] font-semibold"><span className="h-2.5 w-2.5 rounded-full" style={{ background: color }} />{name}</p>
          <p className="mt-0.5 text-xs text-fg/50">{desc}</p>
        </div>
        <span className={`flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-medium transition-all duration-500 ${done ? "scale-100 opacity-100" : "scale-90 opacity-0"}`}
          style={{ background: color + "1f", color: name === "SyncDispatch" ? "#0058b0" : "#b25000" }}>
          <Check size={13} strokeWidth={2.5} /> Delivered
        </span>
      </div>
      <p className="num mt-5 text-[clamp(44px,6vw,68px)] leading-none font-semibold tracking-[-0.04em]" style={{ color: done ? color : "#1d1d1f" }}>
        {mmss(Math.min(sim, total))}<span className="ml-1.5 text-lg font-normal text-fg/60">min</span>
      </p>
      <svg viewBox="0 0 440 96" className="mt-4 w-full" aria-hidden="true">
        <path d={route} fill="none" stroke="#e5e5ea" strokeWidth="10" strokeLinecap="round" />
        <path ref={path} d={route} fill="none" stroke={color} strokeWidth="4" strokeLinecap="round" pathLength={1} strokeDasharray="1" strokeDashoffset={1 - p} />
        <rect x="14" y={route.startsWith("M30 70") ? 56 : 38} width="28" height="28" rx="8" fill="#1d1d1f" />
        <path d={`M410 ${52 - 20}c-7 0-12 5-12 12 0 9 12 20 12 20s12-11 12-20c0-7-5-12-12-12z`} fill="#ff2d55" />
        <circle cx="410" cy={52 - 8} r="4" fill="#fff" />
        <circle cx={pt.x} cy={pt.y} r="9" fill="#fff" stroke={color} strokeWidth="4" />
      </svg>
      <div className="mt-3 flex gap-1">
        {STAGES.map((s, i) => (
          <div key={s} className="min-w-0 flex-1">
            <div className="h-1.5 rounded-full transition-colors duration-300" style={{ background: i <= stage ? color : "#e5e5ea" }} />
            <p className={`mt-1.5 truncate text-[10.5px] ${i === stage ? "font-semibold text-fg" : "text-fg/60"}`}>{s}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
