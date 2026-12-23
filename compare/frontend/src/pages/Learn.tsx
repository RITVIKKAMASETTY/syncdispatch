import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { BellRing, Check, X } from "lucide-react";
import { api, type Learning } from "../api";
import DarkNav from "../components/DarkNav";
import Loading from "../components/Loading";
import { CountUp, Reveal } from "../lib/motion";

const HS = "#c6f15a", TR = "#a996ff";
const METRICS = {
  mae: { label: "Average error", unit: "min", frozen: "frozenMae", learning: "learningMae", note: "How far the ETA shown was from the real delivery time, in minutes, averaged over the day's orders." },
  late: { label: "Late by 5+ min", unit: "%", frozen: "frozenLate", learning: "learningLate", note: "Share of orders that arrived more than 5 minutes after the ETA the customer was shown." },
  bias: { label: "ETA too early by", unit: "min", frozen: "frozenBias", learning: "learningBias", note: "Average of real minus shown time. Above zero, the ETA promises too early; the alarm watches this." },
} as const;
type Metric = keyof typeof METRICS;

export default function Learn() {
  const [data, setData] = useState<Learning | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.learning().then(setData).catch((e) => setError(String(e.message ?? e))); }, []);
  if (!data) return <Loading error={error} />;
  return <Inner d={data} />;
}

function Inner({ d }: { d: Learning }) {
  const [metric, setMetric] = useState<Metric>("mae");
  const m = METRICS[metric];
  const s = d.summary.last2Weeks;
  const rows = d.days.map((x) => ({ day: x.day, "Never retrained": x[m.frozen], "Learning from deliveries": x[m.learning], version: x.version }));
  const promoted = d.versions.filter((v) => v.promoted && v.afterDay);
  const tried = d.versions.length - 1;

  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className="space-y-4 px-6">
        <div>
          <h1 className="text-3xl">The ETA keeps learning</h1>
          <p className="mt-1 max-w-3xl text-sm text-white/55">
            The ETA model was trained on simulated history before going live. Real cities change, so a fixed model slowly goes wrong. Here, 7 simulated weeks of deliveries
            ({d.summary.orders.toLocaleString("en-IN")} orders) feed back into it: every week a new version is trained on what the live one got wrong, and it goes live only if it is better.
          </p>
        </div>

        <div className="rounded-[22px] border border-violet-soft/40 bg-violet-soft/10 p-4 text-sm">
          <p className="mb-1 font-semibold text-violet-soft">On day {d.changeDay}, the city changes, and the map and the ETA formula don't know:</p>
          <ul className="list-disc pl-5 text-white/75">{d.changeText.map((t) => <li key={t}>{t}</li>)}</ul>
        </div>

        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          <Stat label="ETA error before the change" value={d.summary.before.mae} decimals={2} prefix="±" suffix=" min" note="week 0, normal city" />
          <Stat label="ETA error, last 2 weeks" value={s.learningMae} decimals={2} prefix="±" suffix=" min" note={`learning · never retrained: ±${s.frozenMae.toFixed(2)} min`} good />
          <Stat label="Orders 5+ min later than shown" value={s.learningLate} decimals={1} suffix="%" note={`last 2 weeks · never retrained: ${s.frozenLate.toFixed(1)}%`} good />
          <Stat label="Alarm raised" value={d.alarmDay ?? 0} prefix="day "
            note={d.alarmDay ? `${d.alarmDay - d.changeDay} day(s) after the change · ${promoted.length} of ${tried} new versions went live` : ""} />
        </div>

        <div className="card min-w-0 p-5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-lg">Day by day</p>
            <div className="flex max-w-full overflow-x-auto rounded-full border border-line p-0.5 text-sm whitespace-nowrap">
              {(Object.keys(METRICS) as Metric[]).map((k) => (
                <button key={k} onClick={() => setMetric(k)} className={`rounded-full px-3 py-1 ${metric === k ? "bg-white text-black" : "text-white/70 hover:text-white"}`}>{METRICS[k].label}</button>
              ))}
            </div>
          </div>
          <p className="mb-3 text-xs text-white/50">{m.note} Lime dashes: the first day a new version was live.</p>
          <div className="h-72">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={rows}>
                <CartesianGrid stroke="#262626" vertical={false} />
                <XAxis dataKey="day" stroke="#666" fontSize={12} />
                <YAxis stroke="#666" fontSize={12} unit={m.unit === "%" ? "%" : ""} />
                <Tooltip contentStyle={{ background: "#111", border: "1px solid #333" }} labelFormatter={(v) => `Day ${v}`}
                  formatter={(v, name) => [`${v}${m.unit === "%" ? "%" : " min"}`, name]} />
                <Legend />
                {metric === "bias" && <ReferenceLine y={0} stroke="#555" />}
                <ReferenceLine x={d.changeDay} stroke={TR} strokeDasharray="4 3" label={{ value: "City changes", fill: TR, fontSize: 11, position: "insideTopLeft" }} />
                {promoted.map((v) => (
                  <ReferenceLine key={v.version} x={v.afterDay! + 1} stroke={HS} strokeDasharray="2 3" label={{ value: `v${v.version}`, fill: HS, fontSize: 11, position: "insideTopRight" }} />
                ))}
                <Line dataKey="Never retrained" stroke={TR} dot={false} strokeWidth={2} />
                <Line dataKey="Learning from deliveries" stroke={HS} dot={false} strokeWidth={2} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
          <div className="card min-w-0 p-5">
            <p className="text-lg">Versions</p>
            <p className="mb-3 text-xs text-white/50">
              Every 7th day a challenger is trained on the last {d.rules.windowDays / 7} weeks of deliveries (a week-old delivery counts half), then tested on the last {d.rules.holdoutDays} days, which it never saw.
              It goes live only if its error there is at least {d.rules.minGainPct}% lower than the live version's.
            </p>
            <div className="overflow-x-auto">
              <table className="num w-full min-w-[520px] text-sm">
                <thead className="text-left text-white/40">
                  <tr><th className="py-1 font-normal">Version</th><th className="font-normal">Trained on</th><th className="font-normal">Error on held-back days</th><th className="font-normal">Live?</th></tr>
                </thead>
                <tbody>
                  {d.versions.map((v) => (
                    <tr key={v.version} className="border-t border-line">
                      <td className="py-1.5 font-semibold">v{v.version}</td>
                      <td className="text-white/70">{v.trainedOn}{v.rows ? ` · ${v.rows.toLocaleString("en-IN")} orders` : ""}</td>
                      <td>{v.championMae != null ? <>live ±{v.championMae} → <span className={v.promoted ? "text-lime" : ""}>new ±{v.challengerMae}</span></> : "—"}</td>
                      <td>{v.promoted
                        ? <span className="inline-flex items-center gap-1 text-lime"><Check size={14} /> {v.afterDay ? `from day ${v.afterDay + 1}` : "at launch"}</span>
                        : <span className="inline-flex items-center gap-1 text-white/45"><X size={14} /> not better enough</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="space-y-4">
            <div className="card p-5">
              <p className="text-lg">Where it learned most</p>
              <p className="mb-3 text-xs text-white/50">Average ETA error, last 2 weeks.</p>
              {d.byZoneLast2Weeks.map((z) => (
                <div key={z.zone} className="mb-2 flex items-center justify-between gap-2 text-sm">
                  <span className="text-white/70">{z.zone} <span className="text-white/40">({z.orders} orders)</span></span>
                  <span className="num"><span className="text-violet-soft">±{z.frozenMae}</span> → <span className="font-semibold text-lime">±{z.learningMae}</span></span>
                </div>
              ))}
            </div>
            <div className="card flex gap-3 p-5 text-sm text-white/70">
              <BellRing size={18} className="mt-0.5 shrink-0 text-amber-300" />
              <p>The alarm watches whether ETAs are consistently too early: more than {d.rules.alarmMin} min on average over {d.rules.alarmDays} days.
                {d.alarmDay ? ` It fired on day ${d.alarmDay}, before any retraining.` : ""} A team would look at it the same day; the weekly retrain fixes it without anyone changing code.</p>
            </div>
          </div>
        </div>

        <Reveal className="card p-5 text-sm text-white/60">
          <p className="mb-2 text-base text-white">In a real company</p>
          <ol className="list-decimal space-y-1 pl-5">
            <li>At checkout, save the ETA's inputs (the 17 numbers it already uses). At delivery, save the time it really took.</li>
            <li>Once a week, train a new version on the last 4 weeks. It starts from the live model and only adds corrections, so it keeps what it knew.</li>
            <li>Test both on the last 2 days, which neither has trained on. Keep the old version if the new one isn't clearly better.</li>
            <li>Keep every version, so going back is one switch.</li>
          </ol>
          <p className="mt-3">
            <span className="text-white">Honest notes.</span> The deliveries and the city change are simulated, and we chose the change. After it the error doesn't return to ±{d.summary.before.mae}: slower roads also make the fleet busier and less predictable.
            The ETA only changes what the customer is told; dispatch never reads it, so retraining can't change the deliveries it learns from.
          </p>
        </Reveal>
      </main>
    </div>
  );
}

function Stat({ label, value, note, good, ...fmt }: { label: string; value: number; note: string; good?: boolean; decimals?: number; prefix?: string; suffix?: string }) {
  return (
    <div className="card p-5">
      <p className="text-sm text-white/60">{label}</p>
      <p className={`num mt-2 text-3xl font-semibold ${good ? "text-lime" : ""}`}><CountUp value={value} duration={900} {...fmt} /></p>
      <p className="mt-1 text-xs text-white/45">{note}</p>
    </div>
  );
}
