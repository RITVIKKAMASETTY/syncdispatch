import { CloudRain, PackageX, UserX, type LucideIcon } from "lucide-react";
import { mmss } from "../lib/format";
import { POLICIES, type Disruption, type DisruptionType, type Policy, type Run } from "../types";

export const DISRUPTION_META: Record<DisruptionType, { icon: LucideIcon; color: string; name: string; pick: string }> = {
  rain: { icon: CloudRain, color: "#3b82f6", name: "Heavy rain", pick: "Minutes 15–50: roads at most 20 km/h, ~50% more orders." },
  riders: { icon: UserX, color: "#f59e0b", name: "Rider shortage", pick: "Minutes 20–55: half the riders of your nearest store log off." },
  stockout: { icon: PackageX, color: "#ef4444", name: "Stock-out", pick: "Minutes 10–60: supplier truck late, popular items run out at your nearest store." },
};
export const DISRUPTION_TYPES: DisruptionType[] = ["rain", "riders", "stockout"];

export const activeAt = (run: Run, t: number) => (run.disruptions ?? []).filter((d) => d.t0 <= t && t < d.t1);
export const raining = (run: Run, t: number) => activeAt(run, t).some((d) => d.type === "rain");

/** Riders logged off at t (from the rider-shortage disruption). */
export function offlineAt(run: Run, t: number): Set<string> {
  const out = new Set<string>();
  for (const d of activeAt(run, t)) if (d.type === "riders") d.riders?.forEach((r) => out.add(r));
  return out;
}

const minute = (s: number) => `min ${Math.round(s / 60)}`;

/** Toggle chips used at checkout and in the bulk dialog. */
export function DisruptionPicker({ value, onChange }: { value: DisruptionType[]; onChange: (v: DisruptionType[]) => void }) {
  return (
    <div className="space-y-1.5">
      {DISRUPTION_TYPES.map((k) => {
        const m = DISRUPTION_META[k];
        const on = value.includes(k);
        const Icon = m.icon;
        return (
          <button key={k} type="button" onClick={() => onChange(on ? value.filter((x) => x !== k) : [...value, k])}
            className={`flex w-full items-start gap-2.5 rounded-2xl border px-3 py-2 text-left text-xs transition ${on ? "border-black bg-white shadow-[0_8px_18px_-12px_rgba(0,0,0,.6)]" : "border-neutral-200 bg-white/60 hover:border-neutral-400"}`}>
            <span className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full transition-colors duration-300 ${on ? "node-flip" : ""}`} key={on ? "on" : "off"} style={{ background: on ? m.color : "#e5e5e5", color: on ? "#fff" : "#737373" }}><Icon size={14} /></span>
            <span className="flex-1">
              <b className="text-sm">{m.name}</b>
              <span className="block text-neutral-500">{m.pick}</span>
            </span>
            <span className={`mt-1 h-4 w-7 shrink-0 rounded-full p-0.5 transition-colors duration-300 ${on ? "bg-black" : "bg-neutral-300"}`}>
              <span className={`block h-3 w-3 rounded-full bg-white transition-transform duration-300 ease-[cubic-bezier(.34,1.56,.64,1)] ${on ? "translate-x-3" : ""}`} />
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** One chip per disruption in this run; the ones happening at t glow. */
export function DisruptionBar({ run, t, dark = false }: { run: Run; t: number; dark?: boolean }) {
  const list = run.disruptions ?? [];
  if (!list.length) return null;
  return (
    <div className={`flex flex-wrap items-stretch gap-2 rounded-[20px] px-3 py-2 ${dark ? "card" : "card-light"}`}>
      <span className={`self-center px-1 text-xs font-semibold uppercase tracking-wide ${dark ? "text-white/50" : "text-neutral-500"}`}>Disruptions</span>
      {list.map((d, i) => <Chip key={i} d={d} t={t} dark={dark} />)}
    </div>
  );
}

function Chip({ d, t, dark }: { d: Disruption; t: number; dark: boolean }) {
  const m = DISRUPTION_META[d.type];
  const Icon = m.icon;
  const now = d.t0 <= t && t < d.t1;
  const past = t >= d.t1;
  return (
    <div title={d.detail} className={`flex max-w-md items-center gap-2 rounded-2xl border px-3 py-1.5 text-xs transition-colors ${now ? "" : "opacity-60"}`}
      style={{ borderColor: now ? m.color : dark ? "#333" : "#e5e5e5", background: now ? m.color + (dark ? "33" : "1a") : "transparent" }}>
      <span className="relative grid h-6 w-6 shrink-0 place-items-center rounded-full text-white" style={{ background: m.color }}>
        <Icon size={13} />
        {now && <span className="pulse absolute inset-0 rounded-full" style={{ color: m.color + "66" }} />}
      </span>
      <span>
        <b className={dark ? "text-white" : ""}>{d.label}</b>
        <span className={dark ? "text-white/60" : "text-neutral-500"}> · {minute(d.t0)}–{Math.round(d.t1 / 60)} · {now ? "happening now" : past ? "over" : "coming"}</span>
        <span className={`block ${dark ? "text-white/70" : "text-neutral-600"}`}>{d.detail}</span>
      </span>
    </div>
  );
}

/** Results: what each disruption did to orders placed while it lasted. */
export function DisruptionImpact({ run }: { run: Run }) {
  const list = run.disruptions ?? [];
  if (!list.length) return null;
  const created = new Map(run.orders.map((o) => [o.id, o]));
  const stats = (p: Policy, d: Disruption) => {
    let n = 0, sum = 0, ontime = 0, etaErr = 0, etaN = 0, removed = 0;
    for (const r of Object.values(run.policies[p].orders)) {
      const o = created.get(r.id)!;
      if (o.created_t < d.t0 || o.created_t >= d.t1) continue;
      removed += r.missing.length;
      if (r.delivered_t === null) continue;
      n++; sum += r.delivered_t - o.created_t;
      if (r.delivered_t <= o.promised_t) ontime++;
      if (r.eta_pred_t) { etaErr += Math.abs(r.delivered_t - r.eta_pred_t); etaN++; }
    }
    const ev = run.policies[p].events.filter((e) => e.t >= d.t0 && e.t < d.t1);
    return {
      n, avg: n ? sum / n / 60 : 0, onTime: n ? (100 * ontime) / n : 0, eta: etaN ? etaErr / etaN / 60 : 0, removed,
      transfers: ev.filter((e) => e.type === "TRANSFER_PLANNED").length,
      cross: ev.filter((e) => e.type === "RIDER_ASSIGNED" && e.text.includes("Cross-store")).length,
      subs: Object.values(run.policies[p].orders).filter((r) => { const o = created.get(r.id)!; return o.created_t >= d.t0 && o.created_t < d.t1 && r.substitutions.length; }).length,
    };
  };
  return (
    <div className="card p-5">
      <p className="text-lg">Disruptions: what they did and how each system reacted</p>
      <p className="mb-4 text-xs text-white/50"><b className="text-white/70">How to read: </b>each row covers only the orders placed while that disruption lasted. Both systems faced exactly the same rain, riders and stock.</p>
      <div className="grid gap-3 lg:grid-cols-3">
        {list.map((d, i) => {
          const m = DISRUPTION_META[d.type];
          const Icon = m.icon;
          const [tr, hs] = POLICIES.map((p) => stats(p, d));
          const gain = tr.avg - hs.avg;
          const rows: [string, string, string][] = [
            ["Orders placed", `${tr.n}`, `${hs.n}`],
            ["Avg delivery", `${tr.avg.toFixed(1)} min`, `${hs.avg.toFixed(1)} min`],
            ["On time", `${tr.onTime.toFixed(0)}%`, `${hs.onTime.toFixed(0)}%`],
            ["ETA error", `${tr.eta.toFixed(1)} min`, `${hs.eta.toFixed(1)} min`],
            ["Items removed at checkout", `${tr.removed}`, `${hs.removed}`],
          ];
          const reactions = d.type === "rain" ? `HyperSpeed re-planned with wet-road times; its ETA stayed within ${hs.eta.toFixed(1)} min while Traditional's fixed formula was off by ${tr.eta.toFixed(1)} min.`
            : d.type === "riders" ? `HyperSpeed covered with ${hs.cross} cross-store rider assignment${hs.cross === 1 ? "" : "s"}; Traditional's orders at that store waited for the riders left.`
              : `HyperSpeed moved stock between stores ${hs.transfers}× and substituted in ${hs.subs} order${hs.subs === 1 ? "" : "s"}; Traditional waited for the late supplier truck.`;
          return (
            <div key={i} className="rise rounded-2xl border border-line p-4 transition-colors hover:border-white/25" style={{ "--d": `${i * 100}ms` } as React.CSSProperties}>
              <p className="flex items-center gap-2"><span className="grid h-7 w-7 place-items-center rounded-full text-white" style={{ background: m.color }}><Icon size={15} /></span>
                <b>{d.label}</b><span className="text-xs text-white/50">{mmss(d.t0)}–{mmss(d.t1)}</span></p>
              <p className="mt-1 text-xs text-white/60">{d.detail}</p>
              <table className="mt-3 w-full text-xs">
                <thead className="text-left text-white/40"><tr><th className="py-1 font-normal" /><th className="font-normal">Traditional</th><th className="font-normal">HyperSpeed</th></tr></thead>
                <tbody>{rows.map(([l, a, b]) => <tr key={l} className="border-t border-line"><td className="py-1 text-white/60">{l}</td><td className="num text-[#a996ff]">{a}</td><td className="num text-lime">{b}</td></tr>)}</tbody>
              </table>
              <p className="mt-3 rounded-xl bg-lime/10 px-3 py-2 text-xs text-lime">
                {gain >= 0.05 ? `${gain.toFixed(1)} min faster with HyperSpeed. ` : gain <= -0.05 ? `Traditional ${(-gain).toFixed(1)} min faster here. ` : ""}{reactions}
              </p>
            </div>
          );
        })}
      </div>
    </div>
  );
}
