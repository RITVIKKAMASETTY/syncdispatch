// Schematic location view (NOT a real map). Riders are drawn at their saved location:
// Step 1 has no live movement, and we do not invent any.
import { useState } from "react";
import type { OpsMap } from "../api/types";

const W = 640;
const H = 420;
const PAD = 28;
const RIDER_COLOR: Record<string, string> = { IDLE: "#12a26a", BUSY: "#5b4cf0", ON_BREAK: "#c77700", OFF_DUTY: "#b4b8cc" };

export function SchematicMap({ data }: { data: OpsMap }) {
  const [hover, setHover] = useState<string | null>(null);
  const b = data.bounds;
  if (!b) return <p className="small muted">No locations.</p>;
  const latSpan = Math.max(1e-6, b.max_lat - b.min_lat);
  const lngSpan = Math.max(1e-6, b.max_lng - b.min_lng);
  const x = (lng: number) => PAD + ((lng - b.min_lng) / lngSpan) * (W - PAD * 2);
  const y = (lat: number) => H - PAD - ((lat - b.min_lat) / latSpan) * (H - PAD * 2);
  const storeById = Object.fromEntries(data.stores.map((s) => [s.id, s]));

  return (
    <div className="stack-sm">
      <div className="map-wrap">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Schematic view of stores, riders and customers">
          <defs>
            <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
              <path d="M40 0H0V40" fill="none" stroke="#eef0f6" strokeWidth="1" />
            </pattern>
          </defs>
          <rect width={W} height={H} fill="url(#grid)" />
          {data.orders.map((o) => {
            const s = storeById[o.store_id];
            return s ? (
              <line key={`l-${o.id}`} x1={x(s.lng)} y1={y(s.lat)} x2={x(o.lng)} y2={y(o.lat)}
                stroke="#5b4cf0" strokeOpacity="0.35" strokeWidth="2" strokeDasharray="5 5" />
            ) : null;
          })}
          {data.customers.map((c) => (
            <g key={c.id} onMouseEnter={() => setHover(`${c.name} (${c.id})`)} onMouseLeave={() => setHover(null)}>
              <rect x={x(c.lng) - 4} y={y(c.lat) - 4} width="8" height="8" rx="2" fill="#2876d8" fillOpacity="0.55" />
            </g>
          ))}
          {data.orders.map((o) => (
            <circle key={`o-${o.id}`} cx={x(o.lng)} cy={y(o.lat)} r="7" fill="none" stroke="#5b4cf0" strokeWidth="2" />
          ))}
          {data.riders.map((r) => (
            <g key={r.id} onMouseEnter={() => setHover(`${r.name} · ${r.status.replace("_", " ").toLowerCase()}`)} onMouseLeave={() => setHover(null)}>
              <circle cx={x(r.lng)} cy={y(r.lat)} r="5" fill={RIDER_COLOR[r.status] ?? "#999"} stroke="#fff" strokeWidth="1.5" />
            </g>
          ))}
          {data.stores.map((s) => (
            <g key={s.id} onMouseEnter={() => setHover(s.name)} onMouseLeave={() => setHover(null)}>
              <rect x={x(s.lng) - 13} y={y(s.lat) - 13} width="26" height="26" rx="7" fill="#0f1222" />
              <text x={x(s.lng)} y={y(s.lat) + 4} textAnchor="middle" fontSize="11" fontWeight="800" fill="#d8ff5c">{s.id}</text>
            </g>
          ))}
        </svg>
      </div>
      <div className="row between wrap">
        <div className="legend">
          <span><i style={{ background: "#0f1222" }} />Store</span>
          <span><i style={{ background: "#12a26a", borderRadius: 999 }} />Rider free</span>
          <span><i style={{ background: "#5b4cf0", borderRadius: 999 }} />Rider busy</span>
          <span><i style={{ background: "#c77700", borderRadius: 999 }} />On break</span>
          <span><i style={{ background: "#b4b8cc", borderRadius: 999 }} />Off duty</span>
          <span><i style={{ background: "#2876d8", opacity: 0.55 }} />Customer location</span>
          <span><i style={{ border: "2px solid #5b4cf0", background: "transparent", borderRadius: 999 }} />Open order</span>
        </div>
        <span className="tiny muted">{hover ?? data.note}</span>
      </div>
    </div>
  );
}
