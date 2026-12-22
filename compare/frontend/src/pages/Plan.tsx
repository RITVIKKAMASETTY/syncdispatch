import { useEffect, useState } from "react";
import { Link } from "react-router";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { CloudRain, Download, FlaskConical, Loader2, TriangleAlert } from "lucide-react";
import { api, type DayPlan, type PlanCheck } from "../api";
import DarkNav from "../components/DarkNav";
import PlanTabs from "../components/PlanTabs";
import Loading from "../components/Loading";
import { CountUp, Reveal } from "../lib/motion";

const HS = "#c6f15a", TR = "#a996ff";
const RAIN_LABEL: Record<string, string> = { none: "No rain", evening: "Rain 5–10 pm", "all day": "Rain all day" };
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

export default function Plan() {
  const [rain, setRain] = useState("none");
  const [plan, setPlan] = useState<DayPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setError(null);
    api.plan(rain).then(setPlan).catch((e) => setError(String(e.message ?? e)));
  }, [rain]);
  if (!plan) return <Loading error={error} />;
  return <PlanInner plan={plan} rain={rain} setRain={setRain} loading={plan.rain !== rain} />;
}

function PlanInner({ plan, rain, setRain, loading }: { plan: DayPlan; rain: string; setRain: (r: string) => void; loading: boolean }) {
  const [store, setStore] = useState("all");
  const peak = plan.hours.find((h) => h.hour === plan.peakHour)!;
  const data = plan.hours.map((h) => {
    const s = store === "all" ? null : h.stores.find((x) => x.store === store)!;
    const pick = s ?? { orders: h.orders, low: h.stores.reduce((a, x) => a + x.low, 0), high: h.high, lastWeek: h.stores.reduce((a, x) => a + x.lastWeek, 0) };
    return { hour: hh(h.hour), Forecast: Math.round(pick.orders), range: [Math.round(pick.low), Math.round(pick.high)], "Same day last week": pick.lastWeek, rain: h.rain };
  });
  const acc = plan.accuracy.cityHourMae;
  const date = new Date(plan.date).toLocaleDateString("en-IN", { day: "numeric", month: "long" });

  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className={`space-y-4 px-6 transition-opacity ${loading ? "opacity-60" : ""}`}>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-3xl">Plan tomorrow</h1>
            <div className="my-2"><PlanTabs /></div>
            <p className="text-sm text-white/50">{plan.weekday}, {date} · forecast from {plan.historyDays / 7} weeks of order history · riders and pickers to cover it</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex items-center gap-1 text-sm text-white/60"><CloudRain size={15} /> Weather forecast</span>
            <div className="flex max-w-full overflow-x-auto rounded-full border border-line p-0.5 whitespace-nowrap">
              {plan.rainOptions.map((r) => (
                <button key={r} onClick={() => setRain(r)} className={`rounded-full px-3 py-1.5 text-sm ${rain === r ? "bg-white text-black" : "text-white/70 hover:text-white"}`}>{RAIN_LABEL[r]}</button>
              ))}
            </div>
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-4">
          <Stat label="Orders tomorrow" value={plan.totals.orders} note="all 3 stores, 6:00 to midnight" />
          <Stat label="Busiest hour" value={peak.hour} fmt={hh} note={`about ${Math.round(peak.orders)} orders, up to ${Math.round(peak.high)}`} />
          <Stat label="Riders at the busiest hour" value={plan.totals.peakRiders} note={`${plan.totals.riderHours} rider-hours over the day`} />
          <Stat label="Pickers at the busiest hour" value={peak.pickers} note={`${plan.totals.pickerHours} picker-hours over the day`} />
        </div>

        <div className="grid gap-4 xl:grid-cols-[1.6fr_1fr]">
          <div className="card min-w-0 p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-lg">Orders per hour</p>
              <div className="flex max-w-full overflow-x-auto rounded-full border border-line p-0.5 text-sm whitespace-nowrap">
                {[{ id: "all", name: "All stores" }, ...plan.stores].map((s) => (
                  <button key={s.id} onClick={() => setStore(s.id)} className={`rounded-full px-3 py-1 ${store === s.id ? "bg-white text-black" : "text-white/70 hover:text-white"}`}>{s.name}</button>
                ))}
              </div>
            </div>
            <p className="mb-3 text-xs text-white/50"><b className="text-white/70">How to read: </b>green bars are the expected orders, the thin grey bar on each is the likely range (8 days in 10 fall inside it), and the purple line is the same weekday last week.{rain !== "none" && " Rain hours expect more orders."}</p>
            <div className="h-72">
              <ResponsiveContainer>
                <ComposedChart data={data} barGap={-14}>
                  <CartesianGrid stroke="#262626" vertical={false} />
                  <XAxis dataKey="hour" stroke="#666" interval={1} fontSize={12} />
                  <YAxis stroke="#666" />
                  <Tooltip contentStyle={{ background: "#111", border: "1px solid #333" }} cursor={{ fill: "#ffffff08" }}
                    formatter={(v, name) => (Array.isArray(v) ? [`${v[0]}–${v[1]}`, "Likely range"] : [v, name])} />
                  <Legend />
                  <Bar dataKey="range" name="Likely range" fill="#ffffff22" barSize={14} radius={3} />
                  <Bar dataKey="Forecast" fill={HS} barSize={10} radius={[3, 3, 0, 0]} />
                  <Line dataKey="Same day last week" stroke={TR} dot={false} strokeWidth={2} />
                </ComposedChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card p-5">
            <p className="text-lg">How accurate is the forecast?</p>
            <p className="mb-4 text-xs text-white/50">The last {plan.accuracy.testDays} days of history were hidden from the model, then predicted. Average error in orders per hour, all stores together:</p>
            {([["Our model", acc.model, true], ["Average of the last 4 same weekdays", acc.fourWeekAverage, false], ["Same as last week", acc.sameAsLastWeek, false]] as const).map(([k, v, ours]) => {
              const max = Math.max(acc.model, acc.fourWeekAverage, acc.sameAsLastWeek);
              return (
                <div key={k} className="mb-3">
                  <div className="flex justify-between text-sm"><span className={ours ? "text-lime" : "text-white/70"}>{k}</span><span className="num">±{v}</span></div>
                  <div className="mt-1 h-2 rounded-full bg-white/5"><div className={`h-2 rounded-full ${ours ? "bg-lime" : "bg-white/30"}`} style={{ width: `${(v / max) * 100}%` }} /></div>
                </div>
              );
            })}
            <p className="mt-4 text-sm text-white/60">
              {acc.model < Math.min(acc.fourWeekAverage, acc.sameAsLastWeek)
                ? `${Math.round((1 - acc.model / Math.min(acc.fourWeekAverage, acc.sameAsLastWeek)) * 100)}% smaller error than the better simple rule. `
                : "The model does not beat the simple rules on this history. "}
              The likely range held the real number {plan.accuracy.rangeCoverage}% of the time.
            </p>
          </div>
        </div>

        {(plan.warnings.rainLimit || plan.warnings.beyond.length > 0) && (
          <div className="fade-up flex gap-3 rounded-[22px] border border-amber-400/40 bg-amber-400/10 p-4 text-sm text-amber-100">
            <TriangleAlert size={18} className="mt-0.5 shrink-0 text-amber-300" />
            <div>
              {plan.warnings.rainLimit && <p><b>Rain hours:</b> on wet roads {plan.staffing.targetOnTime}% within 20 minutes is at the limit. At some volumes the simulator reached only {plan.warnings.rainLimit.bestLow}–{plan.warnings.rainLimit.bestHigh}%, however many riders it had, because slower roads make far trips longer than 20 minutes. Rain rider numbers are where extra riders stop helping. Options: promise a longer time in rain, or limit orders.</p>}
              {plan.warnings.beyond.length > 0 && <p><b>{plan.warnings.beyond.map(hh).join(", ")}:</b> more orders than the simulator sweep measured, so the rider number is extended in a straight line. Check it in the simulator below.</p>}
            </div>
          </div>
        )}

        <Check plan={plan} rain={rain} />

        <Reveal className="card overflow-x-auto p-5">
          <p className="text-lg">Staff per hour</p>
          <p className="mb-3 text-xs text-white/50">Riders are sized for the high end of the likely range, using the simulator: the fewest riders at which HyperSpeed delivered {plan.staffing.targetOnTime}% of orders within 20 minutes at that volume, on dry or wet roads. Pickers: {plan.staffing.pickMinPerOrder} min of picking and packing per order, kept 75% busy.</p>
          <table className="num w-full min-w-[720px] text-sm">
            <thead className="text-left text-white/40">
              <tr><th className="py-1 font-normal">Hour</th><th className="font-normal">Orders (range)</th>
                {plan.stores.map((s) => <th key={s.id} className="font-normal">{s.name}<span className="block text-[11px]">riders · pickers</span></th>)}
                <th className="font-normal">Riders</th><th className="font-normal">Pickers</th></tr>
            </thead>
            <tbody>
              {plan.hours.map((h) => (
                <tr key={h.hour} className={`border-t border-line ${h.hour === plan.peakHour ? "bg-lime/10" : ""}`}>
                  <td className="py-1.5">{hh(h.hour)} {h.rain && <CloudRain size={13} className="inline text-sky-300" />} {h.note !== "ok" && <TriangleAlert size={13} className="inline text-amber-300" />}</td>
                  <td>{Math.round(h.orders)} <span className="text-white/40">({Math.round(h.stores.reduce((a, s) => a + s.low, 0))}–{Math.round(h.high)})</span></td>
                  {h.stores.map((s) => <td key={s.store}>{s.riders} · {s.pickers}</td>)}
                  <td className="font-semibold text-lime">{h.riders}</td><td className="font-semibold">{h.pickers}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Reveal>

        <Reveal className="card p-5 text-sm text-white/60">
          <p className="mb-1 text-base text-white">Where the numbers come from</p>
          <p>The order history is synthetic: we generated it with morning and evening peaks, busier weekends, about 50% more orders in rain, slow growth and day-to-day noise. The model is not told these rules; it learns them from the numbers.
            It is a LightGBM model using the hour, weekday, store, rain forecast, and orders yesterday, last week and over the last 4 weeks.
            The rider sweep spreads orders evenly over the hour; a sharper peak inside the hour needs more riders.
            A real deployment would read the company's own order history instead. <a href={api.planHistoryUrl} className="inline-flex items-center gap-1 text-white underline"><Download size={13} /> Download the history (CSV)</a></p>
        </Reveal>
      </main>
    </div>
  );
}

function Stat({ label, value, note, fmt }: { label: string; value: number; note: string; fmt?: (v: number) => string }) {
  return (
    <div className="card p-5">
      <p className="text-sm text-white/60">{label}</p>
      <p className="num mt-2 text-3xl font-semibold">{fmt ? fmt(value) : <CountUp value={value} duration={900} />}</p>
      <p className="mt-1 text-xs text-white/45">{note}</p>
    </div>
  );
}

/** Run the busiest hour in the simulator with the plan, and with the same riders spread evenly. */
function Check({ plan, rain }: { plan: DayPlan; rain: string }) {
  const [res, setRes] = useState<PlanCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setRes(null); }, [rain, plan.date]);
  const go = () => {
    setBusy(true); setError(null);
    api.planCheck(rain).then(setRes).catch((e) => setError(String(e.message ?? e))).finally(() => setBusy(false));
  };
  const name = Object.fromEntries(plan.stores.map((s) => [s.id, s.name]));
  return (
    <div className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-lg">Check the plan in the simulator</p>
          <p className="text-sm text-white/55">Runs tomorrow's busiest hour on the road network at the high end of the forecast, with the planned riders and pickers. For comparison, it also runs the same number of riders spread evenly over the stores.</p>
        </div>
        <button onClick={go} disabled={busy} className="btn-depth inline-flex items-center gap-2 rounded-full bg-lime px-5 py-2.5 font-semibold text-black disabled:opacity-70">
          {busy ? <Loader2 size={17} className="animate-spin" /> : <FlaskConical size={17} />} {busy ? "Simulating… (about a minute)" : res ? "Run again" : "Check in simulator"}
        </button>
      </div>
      {error && <p className="mt-3 text-sm text-red-400">{error}</p>}
      {res && (
        <div className="fade-up mt-4">
          <p className="mb-2 text-sm text-white/60">{hh(res.hour)}–{hh(res.hour + 1)} · {res.orders} orders · {res.riders} riders{res.rain ? " · heavy rain" : ""} · target {res.targetOnTime}% on time</p>
          <table className="num w-full text-sm">
            <thead className="text-left text-white/40"><tr><th className="py-1 font-normal">Riders per store</th><th className="font-normal">HyperSpeed on time</th><th className="font-normal">HyperSpeed avg</th><th className="font-normal">Traditional on time</th><th className="font-normal">Traditional avg</th><th /></tr></thead>
            <tbody>
              {res.runs.map((r) => {
                const h = r.kpis.HYPERSPEED, t = r.kpis.TRADITIONAL;
                return (
                  <tr key={r.label} className="border-t border-line">
                    <td className="py-2"><b className="text-white">{r.label === "plan" ? "Plan" : "Even split"}</b> <span className="text-white/50">{Object.entries(r.ridersByStore).map(([k, v]) => `${name[k]} ${v}`).join(" · ")}</span></td>
                    <td className={h.onTimeRate >= res.targetOnTime ? "text-lime" : "text-amber-300"}>{h.onTimeRate}%</td>
                    <td>{h.avgDeliveryMin} min</td>
                    <td className={t.onTimeRate >= res.targetOnTime ? "text-lime" : "text-amber-300"}>{t.onTimeRate}%</td>
                    <td>{t.avgDeliveryMin} min</td>
                    <td className="text-right"><Link to={`/results/${r.runId}`} className="underline">Results</Link> · <Link to={`/ops/${r.runId}`} className="underline">Watch</Link></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-3 text-xs text-white/45">One simulated hour; another day's orders would give somewhat different numbers.</p>
        </div>
      )}
    </div>
  );
}
