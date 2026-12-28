import { useMemo } from "react";

export interface Geometry { aisles: number; bays: number; aisleGap: number; bayGap: number; pack: [number, number]; length: number }
interface Item { sku: string; name: string; category: string }

const PX = 26;              // pixels per metre in the drawing's own coordinates
const PAD = 26;

/**
 * Top-down floor plan of one store format, in metres: aisles of bays coloured by category, the
 * pick/pack station on the front cross-aisle, and optional picking walks (SyncDispatch vs list order).
 */
export default function FloorPlan({ g, placement, products, colors, walks, stops, className = "" }: {
  g: Geometry; placement: Record<string, [number, number]>; products: Item[]; colors: Record<string, string>;
  walks?: { hs?: [number, number][]; list?: [number, number][] }; stops?: string[]; className?: string;
}) {
  const width = (g.aisles + 1) * g.aisleGap;
  const W = width * PX + PAD * 2, H = g.length * PX + PAD * 2 + 18;
  const X = (x: number) => PAD + x * PX;
  const Y = (y: number) => PAD + 12 + (g.length - y) * PX;     // front (y = 0) at the bottom
  const byBay = useMemo(() => {
    const name = new Map(products.map((p) => [p.sku, p]));
    const m = new Map<string, Item[]>();
    for (const [sku, [a, b]] of Object.entries(placement)) {
      const p = name.get(sku);
      if (!p) continue;
      const k = `${a}:${b}`;
      m.set(k, [...(m.get(k) ?? []), p]);
    }
    return m;
  }, [placement, products]);
  const rackW = Math.min(0.9, g.aisleGap * 0.3) * PX, cell = g.bayGap * PX;
  const line = (pts: [number, number][]) => pts.map(([x, y]) => `${X(x).toFixed(1)},${Y(y).toFixed(1)}`).join(" ");
  const stopXY = (sku: string) => { const ab = placement[sku]; return ab ? [X(ab[0] * g.aisleGap), Y(1.5 + ab[1] * g.bayGap)] : null; };

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className={`block w-full ${className}`} role="img" aria-label={`Floor plan: ${g.aisles} aisles of ${g.bays} bays`}>
      <rect x={X(0) - 8} y={Y(g.length) - 8} width={width * PX + 16} height={g.length * PX + 16} rx={14} fill="#fff" stroke="#dfe2e7" />
      {/* cross-aisles */}
      <text x={X(width / 2)} y={Y(g.length) - 12} textAnchor="middle" fontSize="10" fill="#959ba5">back cross-aisle</text>
      <text x={X(width / 2)} y={Y(0) + 22} textAnchor="middle" fontSize="10" fill="#959ba5">front cross-aisle</text>
      {Array.from({ length: g.aisles }, (_, i) => {
        const a = i + 1, cx = X(a * g.aisleGap);
        return (
          <g key={a}>
            <line x1={cx} x2={cx} y1={Y(g.length - 0.4)} y2={Y(0.4)} stroke="#eef0f3" strokeWidth={2} strokeDasharray="3 5" />
            {Array.from({ length: g.bays }, (_, b) => {
              const items = byBay.get(`${a}:${b}`) ?? [];
              const color = items[0] ? colors[items[0].category] ?? "#9aa0a8" : "#e9ebef";
              const cy = Y(1.5 + b * g.bayGap);
              return (
                <g key={b}>
                  <title>{items.length ? `Aisle ${a}, bay ${b + 1}: ${items.map((p) => p.name).join(", ")}` : `Aisle ${a}, bay ${b + 1}: empty`}</title>
                  {[-1, 1].map((side) => (
                    <rect key={side} x={cx + side * (rackW / 2 + 5) - rackW / 2} y={cy - cell / 2 + 1.5} width={rackW} height={Math.max(4, cell - 3)} rx={3}
                      fill={color} fillOpacity={items.length ? 0.85 : 1} />
                  ))}
                  {items.length > 1 && cell >= 16 && (
                    <text x={cx + rackW + 9} y={cy + 3} fontSize="8" fill="#5b6472">{items.length}</text>
                  )}
                </g>
              );
            })}
            <text x={cx} y={Y(g.length) + 4} textAnchor="middle" fontSize="10" fontWeight={600} fill="#5b6472">A{a}</text>
          </g>
        );
      })}
      {/* Both walks use the same corridors, so drawn on the same line the blue one hides this one. Every segment is
          horizontal or vertical, so a small diagonal shift runs it alongside instead (inside the gap between the racks). */}
      {walks?.list && <polyline points={line(walks.list)} transform="translate(3.4 3.4)" fill="none" stroke="#e07b12" strokeWidth={2.4} strokeDasharray="6 4" strokeLinejoin="round" />}
      {walks?.hs && <polyline points={line(walks.hs)} fill="none" stroke="#2468e8" strokeWidth={3.2} strokeLinejoin="round" strokeLinecap="round" pathLength={1} className="walk-draw" key={line(walks.hs)} />}
      {stops?.map((sku, i) => {
        const p = stopXY(sku);
        return p && (
          <g key={sku}>
            <circle cx={p[0]} cy={p[1]} r={8.5} fill="#2468e8" stroke="#fff" strokeWidth={2} />
            <text x={p[0]} y={p[1] + 3.5} textAnchor="middle" fontSize="9.5" fontWeight={700} fill="#fff">{i + 1}</text>
          </g>
        );
      })}
      <g>
        <rect x={X(g.pack[0]) - 20} y={Y(0) - 9} width={40} height={18} rx={9} fill="#17191e" />
        <text x={X(g.pack[0])} y={Y(0) + 3.5} textAnchor="middle" fontSize="9.5" fontWeight={600} fill="#fff">Pack</text>
      </g>
    </svg>
  );
}
