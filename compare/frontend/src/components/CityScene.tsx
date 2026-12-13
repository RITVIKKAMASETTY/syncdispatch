import { useRef, type CSSProperties } from "react";
import { reducedMotion } from "../lib/motion";

/**
 * Decorative 3D isometric city for the landing page, in plain CSS 3D (no WebGL):
 * three dark stores as extruded blocks, houses, roads, your pin, and two riders driving to it.
 * The violet (Traditional) rider comes from the nearest store the long way; the lime (HyperSpeed)
 * rider from a store with a free rider. Illustrative only: no numbers are shown.
 */
const SIZE = 360;

function Box({ x, y, w, d, h, top, front, side, glow }: {
  x: number; y: number; w: number; d: number; h: number; top: string; front: string; side: string; glow?: string;
}) {
  return (
    <div className="box" style={{ left: x, top: y, width: w, height: d }}>
      {/* glow as a halo on the ground: a shadow on the roof itself breaks the browser's 3D depth sorting */}
      {glow && <i style={{ left: -w * 0.6, top: -d * 0.6, width: w * 2.2, height: d * 2.2, borderRadius: "50%",
        background: `radial-gradient(closest-side, ${glow}, transparent)` }} />}
      <i style={{ left: 0, top: 0, width: w, height: h, background: front, transformOrigin: "top", transform: "rotateX(90deg)" }} />
      <i style={{ left: 0, top: d, width: w, height: h, background: front, transformOrigin: "top", transform: "rotateX(90deg)" }} />
      <i style={{ left: 0, top: 0, width: h, height: d, background: side, transformOrigin: "left", transform: "rotateY(-90deg)" }} />
      <i style={{ left: w, top: 0, width: h, height: d, background: side, transformOrigin: "left", transform: "rotateY(-90deg)" }} />
      <i style={{ left: 0, top: 0, width: w, height: d, background: top, transform: `translateZ(${h}px)`, borderRadius: 3 }} />
    </div>
  );
}

const STORE = { top: "#c6f15a", front: "#7f9f33", side: "#a3c94a", glow: "rgba(198,241,90,.45)" };
const HOUSE = { top: "#3a3a3a", front: "#1d1d1d", side: "#2a2a2a" };
const HOUSES: [number, number, number, number, number][] = [
  [150, 28, 24, 24, 18], [205, 36, 20, 30, 28], [300, 30, 28, 24, 22], [36, 140, 26, 22, 14], [150, 140, 32, 30, 32],
  [205, 186, 22, 22, 20], [150, 200, 22, 26, 12], [36, 200, 24, 26, 22], [36, 300, 26, 24, 16], [205, 300, 26, 26, 24],
  [290, 196, 22, 26, 16],
];
// rider routes, in plane pixels (roads run along x=100, x=260, y=100, y=260)
const TRAD = "M100 86 L100 260 L318 260 L318 312";
const HS = "M260 176 L260 260 L318 260 L318 312";

export default function CityScene() {
  const tilt = useRef<HTMLDivElement>(null);
  const move = (e: React.PointerEvent) => {
    const el = tilt.current;
    if (!el || reducedMotion()) return;
    const r = e.currentTarget.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
    el.style.setProperty("--sx", `${(-y * 10).toFixed(2)}deg`);
    el.style.setProperty("--sz", `${(x * 12).toFixed(2)}deg`);
  };
  const leave = () => { tilt.current?.style.setProperty("--sx", "0deg"); tilt.current?.style.setProperty("--sz", "0deg"); };

  return (
    <div className="scene relative grid h-[440px] place-items-center select-none" onPointerMove={move} onPointerLeave={leave} aria-hidden>
      <div className="pointer-events-none absolute inset-x-10 bottom-6 h-24 rounded-[50%] bg-lime/10 blur-3xl" />
      <div ref={tilt} className="scene-tilt">
        <div className="scene-float">
          <div className="plane" style={{ width: SIZE, height: SIZE }}>
            <svg width={SIZE} height={SIZE} style={{ left: 0, top: 0 }}>
              {[100, 260].map((v) => (
                <g key={v} stroke="#262626" strokeWidth={16} strokeLinecap="round">
                  <line x1={v} y1={14} x2={v} y2={SIZE - 14} /><line x1={14} y1={v} x2={SIZE - 14} y2={v} />
                </g>
              ))}
              <line x1={318} y1={260} x2={318} y2={318} stroke="#262626" strokeWidth={12} strokeLinecap="round" />
              <path d={TRAD} fill="none" stroke="#7b5cff" strokeWidth={3} strokeLinecap="round" className="route-dash" opacity={0.85} />
              <path d={HS} fill="none" stroke="#c6f15a" strokeWidth={3} strokeLinecap="round" className="route-dash" />
            </svg>
            {HOUSES.map(([x, y, w, d, h], i) => <Box key={i} x={x} y={y} w={w} d={d} h={h} {...HOUSE} />)}
            <Box x={40} y={36} w={46} h={46} d={46} {...STORE} />
            <Box x={274} y={128} w={46} h={60} d={46} {...STORE} />
            <Box x={118} y={278} w={46} h={38} d={46} {...STORE} />
            {/* your pin */}
            <div style={{ left: 309, top: 309, width: 18, height: 18 }}>
              <span className="beacon absolute inset-0 bg-[#ff5d8f]" />
              <span className="absolute inset-0 rounded-full border-2 border-black bg-[#ff5d8f]" style={{ transform: "translateZ(14px)" }} />
            </div>
            <div className="rider" style={{ offsetPath: `path("${TRAD}")`, "--dur": "7.5s" } as CSSProperties}>
              <b style={{ background: "#7b5cff", boxShadow: "0 0 14px #7b5cff" }} />
            </div>
            <div className="rider" style={{ offsetPath: `path("${HS}")`, "--dur": "4.2s" } as CSSProperties}>
              <b style={{ background: "#c6f15a", boxShadow: "0 0 16px #c6f15a" }} />
            </div>
          </div>
        </div>
      </div>
      <div className="pointer-events-none absolute bottom-0 left-1/2 flex -translate-x-1/2 gap-2 text-xs whitespace-nowrap">
        <span className="flex items-center gap-1.5 rounded-full border border-line bg-black/70 px-3 py-1.5 text-white/80 backdrop-blur">
          <span className="h-2.5 w-2.5 rounded-full bg-violet" /> Traditional rider</span>
        <span className="flex items-center gap-1.5 rounded-full border border-line bg-black/70 px-3 py-1.5 text-white/80 backdrop-blur">
          <span className="h-2.5 w-2.5 rounded-full bg-lime" /> HyperSpeed rider</span>
        <span className="flex items-center gap-1.5 rounded-full border border-line bg-black/70 px-3 py-1.5 text-white/80 backdrop-blur">
          <span className="h-2.5 w-2.5 rounded-full bg-[#ff5d8f]" /> You</span>
      </div>
    </div>
  );
}
