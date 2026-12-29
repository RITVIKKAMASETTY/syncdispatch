import { useMemo } from "react";
import { Link, useParams } from "react-router";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Check, Download, PlayCircle, X } from "lucide-react";
import { api } from "../api";
import { DisruptionImpact } from "../components/Disruptions";
import { useRun } from "../components/useRun";
import Loading from "../components/Loading";
import DarkNav from "../components/DarkNav";
import type { Run } from "../types";
import { CountUp, Reveal, Tilt, useInView } from "../lib/motion";

const TR = "#e07b12", HS = "#2468e8";

const HINTS: Record<string, string> = {
  "Average delivery": "order placed → bag at the door, all orders, Traditional → SyncDispatch",
  "On-time delivery": "share of orders delivered within the 20-min promise",
  "Cost per order": "rider + picker pay and fuel, divided by delivered orders",
  "ETA error (MAE)": "how far the arrival time shown at checkout was off, on average",
};

export default function Results() {
  const { runId } = useParams();
  const { run, error } = useRun(runId);
  if (!run) return <Loading error={error} />;
  return <ResultsInner run={run} />;
}

type K = Record<string, number>;
function ResultsInner({ run }: { run: Run }) {
  const t = run.policies.TRADITIONAL.kpis as unknown as K, h = run.policies.HYPERSPEED.kpis as unknown as K;
  const cmp = run.comparison as Record<string, number> & { targets: Record<string, boolean> };

  const timeline = useMemo(() => {
    const a = run.policies.TRADITIONAL.timeline, b = run.policies.HYPERSPEED.timeline;
    const n = Math.max(a.length, b.length);
    return Array.from({ length: n }, (_, i) => ({
      min: i, tradDelivered: (a[Math.min(i, a.length - 1)]).delivered, hsDelivered: (b[Math.min(i, b.length - 1)]).delivered,
      tradBreaches: (a[Math.min(i, a.length - 1)]).breaches, hsBreaches: (b[Math.min(i, b.length - 1)]).breaches,
    }));
  }, [run]);

  const storeLoad = run.world.stores.map((s) => ({
    store: s.name, Traditional: (t.storeLoad as unknown as K)[s.id], SyncDispatch: (h.storeLoad as unknown as K)[s.id],
  }));

  const distribution = useMemo(() => {
    const bins = [0, 10, 15, 20, 25, 30, 40, 60, 999];
    const lab = ["<10", "10–15", "15–20", "20–25", "25–30", "30–40", "40–60", "60+"];
    const created = new Map(run.orders.map((o) => [o.id, o.created_t]));
    const count = (p: "TRADITIONAL" | "HYPERSPEED") => {
      const c = new Array(lab.length).fill(0);
      for (const r of Object.values(run.policies[p].orders)) {
        if (r.delivered_t === null) continue;
        const m = (r.delivered_t - created.get(r.id)!) / 60;
        const i = bins.findIndex((b, k) => m >= b && m < bins[k + 1]);
        if (i >= 0) c[i]++;
      }
      return c;
    };
    const a = count("TRADITIONAL"), b = count("HYPERSPEED");
    return lab.map((l, i) => ({ bucket: l, Traditional: a[i], SyncDispatch: b[i] }));
  }, [run]);

  const riderBars = useMemo(() => {
    const per = (p: "TRADITIONAL" | "HYPERSPEED") => run.policies[p].riders.map((r) => r.deliveries).sort((x, y) => y - x);
    const a = per("TRADITIONAL"), b = per("HYPERSPEED");
    return a.map((_, i) => ({ rank: i + 1, Traditional: a[i], SyncDispatch: b[i] }));
  }, [run]);

  const rows: [string, string, boolean, (v: number) => string][] = [
    ["avgDeliveryMin", "Average delivery time", true, (v) => `${v} min`],
    ["p90DeliveryMin", "90th percentile delivery", true, (v) => `${v} min`],
    ["onTimeRate", `On-time rate (≤ ${run.assumptions.slaMin} min, all orders)`, false, (v) => `${v}%`],
    ["slaBreaches", "SLA breaches", true, (v) => `${v}`],
    ["costPerOrder", "Cost per delivered order", true, (v) => `₹${v}`],
    ["ordersPerRiderHour", "Orders per rider-hour", false, (v) => `${v}`],
    ["riderUtilisation", "Rider utilisation (active / paid time)", false, (v) => `${v}%`],
    ["totalKm", "Total rider distance", true, (v) => `${v} km`],
    ["avgPickMin", "Average picking time", true, (v) => `${v} min`],
    ["avgWalkM", "Average picker walk", true, (v) => `${v} m`],
    ["avgPickQueueMin", "Average wait for a picker", true, (v) => `${v} min`],
    ["avgRiderWaitMin", "Average packed → dispatched", true, (v) => `${v} min`],
    ["etaMaeMin", "ETA error (MAE, checkout estimate)", true, (v) => `${v} min`],
    ["completeOrderRate", "Orders delivered complete", false, (v) => `${v}%`],
    ["stockoutItems", "Items removed at checkout (out of stock)", true, (v) => `${v}`],
    ["cancelled", "Cancelled orders", true, (v) => `${v}`],
    ["batches", "Batches (avg size)", false, (v) => `${v}`],
    ["crossStoreAssignments", "Cross-store rider assignments", false, (v) => `${v}`],
    ["msPerOrder", "Decision compute per order", true, (v) => `${v} ms`],
  ];

  // [title, Traditional, SyncDispatch, decimals, prefix, suffix, % change, word]
  const big: [string, number, number, number, string, string, number | null, string][] = [
    ["Average delivery", t.avgDeliveryMin, h.avgDeliveryMin, 2, "", " min", cmp.deliveryTimeImprovementPct, "faster"],
    ["On-time delivery", t.onTimeRate, h.onTimeRate, 1, "", "%", cmp.onTimeRelativeImprovementPct, "relative gain"],
    ["Cost per order", t.costPerOrder, h.costPerOrder, 2, "₹", "", cmp.costPerOrderChangePct, "cheaper"],
    ["ETA error (MAE)", t.etaMaeMin, h.etaMaeMin, 2, "", " min", cmp.etaMaeReductionPct, "lower"],
  ];
  // one plain sentence per chart, computed from this run
  const take = (() => {
    let best = { gap: 0, min: 0, tr: 0, hs: 0 };
    for (const r of timeline) if (r.hsDelivered - r.tradDelivered > best.gap) best = { gap: r.hsDelivered - r.tradDelivered, min: r.min, tr: r.tradDelivered, hs: r.hsDelivered };
    const last = timeline[timeline.length - 1];
    const over20 = (k: "Traditional" | "SyncDispatch") => distribution.slice(3).reduce((a, b) => a + b[k], 0);
    const share = (k: "Traditional" | "SyncDispatch") => {
      const tot = storeLoad.reduce((a, b) => a + (b[k] ?? 0), 0) || 1;
      const top = storeLoad.reduce((a, b) => ((b[k] ?? 0) > (a[k] ?? 0) ? b : a));
      return { name: top.store, pct: Math.round((100 * (top[k] ?? 0)) / tot) };
    };
    const riders = (k: "Traditional" | "SyncDispatch") => ({ max: Math.max(...riderBars.map((r) => r[k])), idle: riderBars.filter((r) => r[k] === 0).length });
    const st = share("Traditional"), sh = share("SyncDispatch"), rt = riders("Traditional"), rh = riders("SyncDispatch");
    return {
      delivered: best.gap > 0 ? `At minute ${best.min}, SyncDispatch had delivered ${best.gap} more orders (${best.hs} vs ${best.tr}). Same orders, just earlier.` : "Both lines overlap: in this run neither system delivered noticeably earlier.",
      breaches: `Late orders by the end: Traditional ${last.tradBreaches}, SyncDispatch ${last.hsBreaches}.`,
      distribution: `Orders that took over 20 min: Traditional ${over20("Traditional")}, SyncDispatch ${over20("SyncDispatch")}.`,
      stores: `Traditional's busiest store (${st.name}) took ${st.pct}% of all orders; SyncDispatch's busiest (${sh.name}) took ${sh.pct}%.`,
      riders: `Busiest rider: ${rt.max} trips (Traditional) vs ${rh.max} (SyncDispatch). Riders never used: ${rt.idle} vs ${rh.idle}.`,
    };
  })();

  const targets: [string, boolean][] = [
    ["≥ 15% lower average delivery time", cmp.targets.deliveryTime15pct],
    ["≥ 20% higher on-time rate (relative)", cmp.targets.onTime20pctRelative],
    ["No increase in cost per order", cmp.targets.costNotHigher],
    ["ETA MAE below 2 minutes", cmp.targets.etaMaeBelow2],
  ];

  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav tight runId={run.runId} right={
        <div className="flex gap-2">
          <a href={api.csvUrl(run.runId)} className="pill flex items-center gap-1.5 border border-line"><Download size={15} /> CSV</a>
          <Link to={`/ops/${run.runId}`} className="pill flex items-center gap-1.5 bg-hs text-panel"><PlayCircle size={15} /> Replay</Link>
        </div>} />
      <main className="space-y-4 px-4 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-3xl">Results</h1>
            <p className="text-sm text-fg/50">Run {run.runId} · seed {run.config.seed} · {run.orders.length} orders · {run.config.riders} riders · {run.config.demand} demand · {run.config.distribution} customers · policy {run.policyVersion}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {targets.map(([l, ok], i) => (
              <span key={l} style={{ "--d": `${300 + i * 110}ms` } as React.CSSProperties} className={`rise flex items-center gap-1 rounded-full px-3 py-1 text-xs ${ok ? "bg-hs/15 text-hs" : "bg-fg/5 text-fg/50"}`}>
                {ok ? <Check size={13} /> : <X size={13} />}{l}
              </span>
            ))}
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-4">
          {big.map(([title, a, b, dec, pre, suf, pct, word], i) => (
            <div key={title} className="rise" style={{ "--d": `${i * 90}ms` } as React.CSSProperties}>
            <Tilt className={`h-full rounded-[16px] p-5 card`} max={9}>
              <p className="text-sm opacity-70">{title}</p>
              <p className="num pop mt-3 text-2xl font-medium">
                <CountUp value={a} decimals={dec} prefix={pre} suffix={suf} duration={1100} /> → <CountUp value={b} decimals={dec} prefix={pre} suffix={suf} duration={1300} />
              </p>
              <p className="mt-0.5 text-[11px] opacity-50">{HINTS[title]}</p>
              <p className={`pop-sm mt-1 text-sm font-semibold ${pct !== null && pct >= 0 ? (i === 0 ? "text-green-700" : "text-hs") : "text-red-700"}`}>
                {pct === null ? "—" : <>{pct >= 0 ? "" : "−"}<CountUp value={Math.abs(pct)} decimals={1} duration={1300} />% {pct >= 0 ? word : "worse"}</>}
              </p>
            </Tilt>
            </div>
          ))}
        </div>

        <Reveal><DisruptionImpact run={run} /></Reveal>

        <div className="grid gap-4 xl:grid-cols-2">
          <Chart title="Orders delivered over time" how="Running total of delivered orders, minute by minute. The higher line is ahead: at any minute, it has already handed over more bags." takeaway={take.delivered}>
            <LineChart data={timeline}>
              <CartesianGrid stroke="#e3e6ea" vertical={false} />
              <XAxis dataKey="min" stroke="#5b616b" tickFormatter={(v) => `${v}m`} />
              <YAxis stroke="#5b616b" />
              <Tooltip contentStyle={{ background: "var(--color-panel)", border: "1px solid var(--color-line)", color: "var(--color-fg)" }} labelFormatter={(v) => `minute ${v}`} />
              <Legend />
              <Line dataKey="tradDelivered" name="Traditional" stroke={TR} strokeDasharray="6 5" dot={false} strokeWidth={2} />
              <Line dataKey="hsDelivered" name="SyncDispatch" stroke={HS} dot={false} strokeWidth={2.5} />
            </LineChart>
          </Chart>
          <Chart title="Late orders over time (cumulative)" how="Running total of orders that missed the 20-minute promise. Flatter and lower is better; a steep climb means the system is falling behind the rush." takeaway={take.breaches}>
            <LineChart data={timeline}>
              <CartesianGrid stroke="#e3e6ea" vertical={false} />
              <XAxis dataKey="min" stroke="#5b616b" tickFormatter={(v) => `${v}m`} />
              <YAxis stroke="#5b616b" />
              <Tooltip contentStyle={{ background: "var(--color-panel)", border: "1px solid var(--color-line)", color: "var(--color-fg)" }} labelFormatter={(v) => `minute ${v}`} />
              <Legend />
              <Line dataKey="tradBreaches" name="Traditional" stroke={TR} strokeDasharray="6 5" dot={false} strokeWidth={2} />
              <Line dataKey="hsBreaches" name="SyncDispatch" stroke={HS} dot={false} strokeWidth={2.5} />
            </LineChart>
          </Chart>
          <Chart title="How long orders took" how="Each pair of bars counts orders by delivery time (minutes). Bars bunched to the left mean fast deliveries; bars on the right are customers who waited too long." takeaway={take.distribution}>
            <BarChart data={distribution}>
              <CartesianGrid stroke="#e3e6ea" vertical={false} />
              <XAxis dataKey="bucket" stroke="#5b616b" /><YAxis stroke="#5b616b" />
              <Tooltip contentStyle={{ background: "var(--color-panel)", border: "1px solid var(--color-line)", color: "var(--color-fg)" }} cursor={{ fill: "#ffffff08" }} />
              <Legend />
              <Bar dataKey="Traditional" fill={TR} radius={[4, 4, 0, 0]} /><Bar dataKey="SyncDispatch" fill={HS} radius={[4, 4, 0, 0]} />
            </BarChart>
          </Chart>
          <Chart title="Orders sent to each store" how="How many orders each dark store packed. Traditional always uses the nearest store, so the store in the busy area gets swamped; SyncDispatch shifts some orders to stores with spare pickers and stock." takeaway={take.stores}>
            <BarChart data={storeLoad}>
              <CartesianGrid stroke="#e3e6ea" vertical={false} />
              <XAxis dataKey="store" stroke="#5b616b" /><YAxis stroke="#5b616b" />
              <Tooltip contentStyle={{ background: "var(--color-panel)", border: "1px solid var(--color-line)", color: "var(--color-fg)" }} cursor={{ fill: "#ffffff08" }} />
              <Legend />
              <Bar dataKey="Traditional" fill={TR} radius={[4, 4, 0, 0]} /><Bar dataKey="SyncDispatch" fill={HS} radius={[4, 4, 0, 0]} />
            </BarChart>
          </Chart>
          <Chart title="Trips per rider (busiest first)" how="One bar per rider, sorted from busiest to least busy. A steep left edge and a long zero tail mean a few riders were overloaded while others stood idle at quiet stores." takeaway={take.riders}>
            <BarChart data={riderBars}>
              <CartesianGrid stroke="#e3e6ea" vertical={false} />
              <XAxis dataKey="rank" stroke="#5b616b" /><YAxis stroke="#5b616b" />
              <Tooltip contentStyle={{ background: "var(--color-panel)", border: "1px solid var(--color-line)", color: "var(--color-fg)" }} cursor={{ fill: "#ffffff08" }} />
              <Legend />
              <Bar dataKey="Traditional" fill={TR} /><Bar dataKey="SyncDispatch" fill={HS} />
            </BarChart>
          </Chart>
          <Reveal className="card p-5">
            <p className="mb-3 text-lg">All metrics</p>
            <table className="w-full text-sm">
              <thead className="text-left text-fg/60"><tr><th className="py-1 font-normal">Metric</th><th className="font-normal">Traditional</th><th className="font-normal">SyncDispatch</th></tr></thead>
              <tbody>
                {rows.map(([k, label, lower, f]) => {
                  const better = lower ? h[k] < t[k] : h[k] > t[k];
                  const extra = k === "batches" ? ` (${h.avgBatchSize})` : "";
                  return (
                    <tr key={k} className="border-t border-line transition-colors hover:bg-fg/[.03]">
                      <td className="py-1.5 text-fg/70">{label}</td>
                      <td className="num text-tr-soft">{f(t[k])}</td>
                      <td className={`num ${better ? "text-hs" : h[k] === t[k] ? "" : "text-fg/60"}`}>{f(h[k])}{extra}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Reveal>
        </div>

        <Reveal className="card p-5 text-sm text-fg/60">
          <p className="mb-1 text-base text-fg">Assumptions & limits</p>
          <p>Central Bengaluru road network (OpenStreetMap), 3 dark stores with 4 pickers each, customers at real road points; customers, baskets and stock are synthetic (seed {run.config.seed}).
            Travel: {run.assumptions.routing === "osrm" ? `OSRM two-wheeler road times × ${String(run.assumptions.trafficFactor)} evening traffic` : "straight-line fallback (OSRM was not reachable)"}, with per-customer variation identical in both systems, capped at 28 km/h.
            Riders and pickers are paid for the whole run; cost = rider hours × ₹110 + picker hours × ₹90 + ₹3.5/km. On-time uses all orders as the denominator, so cancellations count as late.
            SyncDispatch ETA uses a LightGBM model trained on simulated seeds 100–249 and tested on 250–279; demo seeds are separate. Simulated gains do not by themselves prove real-world performance.</p>
        </Reveal>
      </main>
    </div>
  );
}

/** A chart card that slides in when scrolled to; the chart mounts then, so its lines and bars draw on screen. */
function Chart({ title, how, takeaway, children }: { title: string; how: string; takeaway: string; children: React.ReactElement }) {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`reveal card flex flex-col p-5 transition-[border-color] hover:border-fg/20 ${inView ? "in" : ""}`}>
      <p className="text-lg">{title}</p>
      <p className="mb-3 text-xs text-fg/50"><b className="text-fg/70">How to read: </b>{how}</p>
      <div className="h-60">{inView && <ResponsiveContainer>{children}</ResponsiveContainer>}</div>
      <p className={`mt-3 rounded-xl bg-hs/10 px-3 py-2 text-sm text-hs ${inView ? "fade-up" : "opacity-0"}`} style={{ animationDelay: "600ms" }}>{takeaway}</p>
    </div>
  );
}
