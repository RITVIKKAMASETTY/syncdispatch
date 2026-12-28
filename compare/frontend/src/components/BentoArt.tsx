/** Small diagrams for the landing bento grid. Orange = Traditional, blue = SyncDispatch. */
import { HS, TR } from "../theme";

const INK = "#1d1d1f", LINE = "#e5e5ea";

/** Three stores: the nearest has a long queue, SyncDispatch sends the order to one with room. */
export function StoreArt() {
  const stores = [
    { x: 70, q: 9, name: "Nearest", tag: "Long queue" },
    { x: 210, q: 2, name: "A little farther", tag: "Room now" },
    { x: 350, q: 5, name: "Farthest", tag: "Busy" },
  ];
  return (
    <svg viewBox="0 0 420 215" className="w-full" aria-hidden="true">
      <path d="M70 116 Q 92 196 196 202" fill="none" stroke={TR} strokeWidth="3" strokeDasharray="5 6" strokeLinecap="round" />
      <path d="M210 116 L 210 190" fill="none" stroke={HS} strokeWidth="4" strokeLinecap="round" />
      <circle cx="210" cy="202" r="9" fill="#ff2d55" />
      <text x="232" y="206" fontSize="11" fill="#6e6e73">You</text>
      {stores.map((s) => {
        const on = s.q === 2;
        return (
          <g key={s.x}>
            <text x={s.x} y={24} textAnchor="middle" fontSize="11" fill="#6e6e73">{s.name}</text>
            {Array.from({ length: s.q }, (_, i) => (
              <rect key={i} x={s.x - (s.q * 7 - 2) / 2 + i * 7} y={36} width="5" height="10" rx="2" fill={s.q > 6 ? TR : "#c7c7cc"} />
            ))}
            <rect x={s.x - 52} y={56} width="104" height="60" rx="14" fill={on ? HS : "#fff"} stroke={on ? HS : LINE} strokeWidth="1.5" />
            <text x={s.x} y={91} textAnchor="middle" fontSize="13" fontWeight="600" fill={on ? "#fff" : INK}>{s.tag}</text>
          </g>
        );
      })}
    </svg>
  );
}

/** Aisle walk: list order zig-zags, the shortest route sweeps once. */
export function PickArt() {
  const aisles = [40, 90, 140, 190, 240];
  return (
    <svg viewBox="0 0 280 160" className="w-full" aria-hidden="true">
      {aisles.map((x) => <rect key={x} x={x - 8} y="20" width="16" height="110" rx="5" fill="#f2f2f5" />)}
      <path d="M20 145 L 60 145 L 60 40 L 160 40 L 160 120 L 110 120 L 110 60 L 210 60 L 210 140 L 60 140" fill="none" stroke={TR} strokeWidth="3" strokeDasharray="5 5" strokeLinejoin="round" opacity=".85" />
      <path d="M20 150 L 60 150 L 60 50 L 110 50 L 110 110 L 160 110 L 160 70 L 210 70 L 210 150 L 260 150" fill="none" stroke={HS} strokeWidth="3.5" strokeLinejoin="round" strokeLinecap="round" />
      {[[60, 50], [110, 110], [160, 70], [210, 120]].map(([x, y]) => <circle key={`${x}${y}`} cx={x} cy={y} r="5" fill="#fff" stroke={INK} strokeWidth="2" />)}
    </svg>
  );
}

/** One rider, three nearby drops. */
export function BatchArt() {
  return (
    <svg viewBox="0 0 280 160" className="w-full" aria-hidden="true">
      <path d="M40 120 C 90 120, 100 60, 140 60 S 190 100, 220 70 S 250 40, 250 40" fill="none" stroke={HS} strokeWidth="3.5" strokeLinecap="round" />
      <rect x="22" y="104" width="32" height="32" rx="9" fill={INK} />
      {[[140, 60], [205, 82], [250, 40]].map(([x, y], i) => (
        <g key={i}><circle cx={x} cy={y} r="11" fill="#fff" stroke={HS} strokeWidth="3" /><text x={x} y={y + 4} textAnchor="middle" fontSize="11" fontWeight="700" fill={HS}>{i + 1}</text></g>
      ))}
    </svg>
  );
}

/** Every free rider against every waiting order, solved together. */
export function MatchArt() {
  const riders = [30, 70, 110, 150], orders = [40, 85, 130];
  const pick: [number, number][] = [[0, 1], [2, 0], [3, 2]];
  return (
    <svg viewBox="0 0 280 180" className="w-full" aria-hidden="true">
      {riders.map((ry, i) => orders.map((oy, j) => (
        <line key={`${i}${j}`} x1="56" y1={ry} x2="224" y2={oy} stroke={pick.some(([a, b]) => a === i && b === j) ? HS : LINE} strokeWidth={pick.some(([a, b]) => a === i && b === j) ? 3 : 1.2} />
      )))}
      {riders.map((y) => <circle key={y} cx="46" cy={y} r="10" fill={INK} />)}
      {orders.map((y) => <rect key={y} x="224" y={y - 10} width="20" height="20" rx="6" fill="#fff" stroke={INK} strokeWidth="2" />)}
    </svg>
  );
}

/** Checkout promise vs real arrival: average error, measured. */
export function EtaArt() {
  const rows = [{ l: "Traditional", v: 6.8, c: TR }, { l: "SyncDispatch", v: 1.4, c: HS }];
  return (
    <div className="space-y-4">
      {rows.map((r) => (
        <div key={r.l}>
          <div className="mb-1.5 flex justify-between text-sm"><span className="text-fg/60">{r.l}</span><span className="num font-semibold">±{r.v} min</span></div>
          <div className="h-3 rounded-full bg-[#f2f2f5]"><div className="h-3 rounded-full" style={{ width: `${(r.v / 7) * 100}%`, background: r.c }} /></div>
        </div>
      ))}
    </div>
  );
}
