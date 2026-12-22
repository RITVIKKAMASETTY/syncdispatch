import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ArrowRight, CloudRain, FlaskConical, Loader2, TriangleAlert } from "lucide-react";
import { api, type StockCheck, type StockPlan as Plan } from "../api";
import DarkNav from "../components/DarkNav";
import Loading from "../components/Loading";
import PlanTabs from "../components/PlanTabs";
import { CountUp, Reveal } from "../lib/motion";

const RAIN_LABEL: Record<string, string> = { none: "No rain", evening: "Rain 5–10 pm", "all day": "Rain all day" };
const RAIN = ["none", "evening", "all day"];

export default function StockPlan() {
  const [rain, setRain] = useState("none");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setError(null);
    api.stock(rain).then(setPlan).catch((e) => setError(String(e.message ?? e)));
  }, [rain]);
  if (!plan) return <Loading error={error} />;
  return <Inner plan={plan} rain={rain} setRain={setRain} loading={plan.rain !== rain} />;
}

function Inner({ plan, rain, setRain, loading }: { plan: Plan; rain: string; setRain: (r: string) => void; loading: boolean }) {
  const [sid, setSid] = useState(plan.stores[1]?.id ?? plan.stores[0].id);
  const store = plan.stores.find((s) => s.id === sid)!;
  const name = Object.fromEntries(plan.stores.map((s) => [s.id, s.name]));
  const date = new Date(plan.date).toLocaleDateString("en-IN", { day: "numeric", month: "long" });
  const acc = plan.accuracy.unitMae;
  const tight = plan.stores.filter((s) => s.unitsWanted > s.units);
  const changed = store.items.filter((i) => i.plan !== i.current);

  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className={`space-y-4 px-6 transition-opacity ${loading ? "opacity-60" : ""}`}>
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-3xl">Plan tomorrow</h1>
            <div className="my-2"><PlanTabs /></div>
            <p className="text-sm text-white/50">{plan.weekday}, {date} · what to have on the shelves for the 7–10 pm rush · each store keeps the same shelf space</p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="flex items-center gap-1 text-sm text-white/60"><CloudRain size={15} /> Weather forecast</span>
            <div className="flex max-w-full overflow-x-auto rounded-full border border-line p-0.5 whitespace-nowrap">
              {RAIN.map((r) => (
                <button key={r} onClick={() => setRain(r)} className={`rounded-full px-3 py-1.5 text-sm ${rain === r ? "bg-white text-black" : "text-white/70 hover:text-white"}`}>{RAIN_LABEL[r]}</button>
              ))}
            </div>
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-3">
          <div className="card p-5 md:col-span-1">
            <p className="text-sm text-white/60">Items customers want but can't get, expected</p>
            <p className="num mt-2 text-3xl font-semibold"><span className="text-violet-soft">{Math.round(plan.shortNow)}</span> <span className="text-base text-white/40">→</span> <span className="text-lime"><CountUp value={Math.round(plan.shortPlan)} duration={900} /></span></p>
            <p className="mt-1 text-xs text-white/45">same mix at every store → stocked for each neighbourhood, 7–10 pm, all stores</p>
          </div>
          <div className="card p-5 md:col-span-2">
            <p className="text-sm text-white/60">How accurate is the item forecast?</p>
            <p className="mb-3 text-xs text-white/45">Last {plan.accuracy.testDays} days held back. Average error in units of one item at one store, 7–10 pm:</p>
            <div className="grid gap-2 sm:grid-cols-3">
              {([["Each store's own mix", acc.model, true], ["One list for every store", acc.oneList, false], ["Same as last week", acc.sameAsLastWeek, false]] as const).map(([k, v, ours]) => (
                <div key={k} className={`rounded-xl px-3 py-2 ${ours ? "bg-lime/10" : "bg-white/5"}`}>
                  <p className={`text-xs ${ours ? "text-lime" : "text-white/60"}`}>{k}</p>
                  <p className="num text-xl font-semibold">±{v}</p>
                </div>
              ))}
            </div>
          </div>
        </div>

        {tight.length > 0 && (
          <div className="flex gap-3 rounded-[22px] border border-amber-400/40 bg-amber-400/10 p-4 text-sm text-amber-100">
            <TriangleAlert size={18} className="mt-0.5 shrink-0 text-amber-300" />
            <p>{tight.map((s) => `${s.name} expects to sell about ${s.unitsWanted} units but holds ${s.units}`).join("; ")}. Placing stock better helps, but no mix fits in that space: plan a restock delivery during the evening.</p>
          </div>
        )}

        <div className="grid gap-4 xl:grid-cols-[1.5fr_1fr]">
          <div className="card min-w-0 p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-lg">Stock per item</p>
              <div className="flex max-w-full overflow-x-auto rounded-full border border-line p-0.5 text-sm whitespace-nowrap">
                {plan.stores.map((s) => (
                  <button key={s.id} onClick={() => setSid(s.id)} className={`rounded-full px-3 py-1 ${sid === s.id ? "bg-white text-black" : "text-white/70 hover:text-white"}`}>{s.name}</button>
                ))}
              </div>
            </div>
            <p className="mb-3 text-xs text-white/50">{store.name}: about {store.orders} orders and {store.unitsWanted} units wanted, in {store.units} units of shelf space. Expected units short: {Math.round(store.shortNow)} → {Math.round(store.shortPlan)}. Biggest changes first.</p>
            <div className="max-h-[440px] overflow-auto">
              <table className="num w-full min-w-[560px] text-sm">
                <thead className="sticky top-0 bg-panel text-left text-white/40">
                  <tr><th className="py-1 font-normal">Item</th><th className="font-normal">Likely sales</th><th className="font-normal">Same mix</th><th className="font-normal">Plan</th><th className="font-normal">Change</th></tr>
                </thead>
                <tbody>
                  {changed.map((i) => {
                    const d = i.plan - i.current;
                    const risk = i.current < i.high;
                    return (
                      <tr key={i.sku} className="border-t border-line">
                        <td className="py-1.5">{i.emoji} {i.name}</td>
                        <td>{Math.round(i.demand)} <span className="text-white/40">({i.low}–{i.high})</span></td>
                        <td className={risk ? "text-amber-300" : ""}>{i.current}</td>
                        <td className="font-semibold">{i.plan}</td>
                        <td className={d > 0 ? "text-lime" : "text-white/50"}>{d > 0 ? `+${d}` : d}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-white/45">Amber: the same-mix stock is below a busy evening's sales (90th percentile).</p>
          </div>

          <div className="space-y-4">
            <div className="card p-5">
              <p className="text-lg">What sells more here</p>
              <p className="mb-3 text-xs text-white/50">{store.name} against the city average, from the last 4 weeks.</p>
              {store.tastes.map((t) => {
                const pct = Math.round((t.vsCity - 1) * 100);
                return (
                  <div key={t.category} className="mb-2 flex items-center gap-2 text-sm">
                    <span className="w-40 shrink-0 text-white/70">{t.category}</span>
                    <div className="relative h-2 flex-1 rounded-full bg-white/5">
                      <div className={`absolute top-0 h-2 rounded-full ${pct >= 0 ? "left-1/2 bg-lime" : "right-1/2 bg-violet-soft"}`} style={{ width: `${Math.min(50, Math.abs(pct) / 2)}%` }} />
                      <div className="absolute top-[-3px] left-1/2 h-3.5 w-px bg-white/30" />
                    </div>
                    <span className="num w-12 text-right">{pct > 0 ? "+" : ""}{pct}%</span>
                  </div>
                );
              })}
            </div>
            <div className="card p-5">
              <p className="text-lg">Move today</p>
              <p className="mb-3 text-xs text-white/50">Items that would run short in one store and are spare in another.</p>
              {plan.moves.length === 0 ? <p className="text-sm text-white/60">Nothing to move.</p> : (
                <ul className="space-y-1.5 text-sm">
                  {plan.moves.slice(0, 8).map((m) => (
                    <li key={m.sku + m.from + m.to} className="flex items-center gap-2">
                      <span className="num w-8 text-right font-semibold text-lime">{m.units}</span>
                      <span className="flex-1">{m.name}</span>
                      <span className="flex items-center gap-1 text-xs text-white/55">{name[m.from]} <ArrowRight size={12} /> {name[m.to]}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>

        <Check rain={rain} date={plan.date} />

        <Reveal className="card p-5 text-sm text-white/60">
          <p className="mb-1 text-base text-white">Where the numbers come from</p>
          <p>Item sales history is synthetic, like the order history. We gave each neighbourhood its own tastes (Sadashivanagar buys more fresh food and household goods, Ulsoor more snacks and drinks, Basavanagudi more dairy); the forecast is not told them and learns them from each store's last 4 weeks.
            "Same mix" is what a chain does without local data: every store gets the city-wide mix in its own shelf space. The plan uses exactly the same number of units per store, giving each unit to the item most likely to sell it.
            A real deployment would read the company's own sales and shelf space.</p>
        </Reveal>
      </main>
    </div>
  );
}

function Check({ rain, date }: { rain: string; date: string }) {
  const [res, setRes] = useState<StockCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setRes(null); }, [rain, date]);
  const go = () => {
    setBusy(true); setError(null);
    api.stockCheck(rain).then(setRes).catch((e) => setError(String(e.message ?? e))).finally(() => setBusy(false));
  };
  const rows: [string, keyof StockCheck["runs"][number]["kpis"]["HYPERSPEED"], (v: number) => string, boolean][] = [
    ["Average delivery", "avgDeliveryMin", (v) => `${v} min`, true],
    ["On time", "onTimeRate", (v) => `${v}%`, false],
    ["Orders sent to a farther store", "fartherStorePct", (v) => `${v}%`, true],
    ["Orders with every item", "completeOrderRate", (v) => `${v}%`, false],
  ];
  return (
    <div className="card p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-lg">Check in the simulator</p>
          <p className="text-sm text-white/55">Runs tomorrow's 7–10 pm rush on the road network with each neighbourhood's tastes: once with the same mix at every store, once with the plan. Same orders, riders and pickers.</p>
        </div>
        <button onClick={go} disabled={busy} className="btn-depth inline-flex items-center gap-2 rounded-full bg-lime px-5 py-2.5 font-semibold text-black disabled:opacity-70">
          {busy ? <Loader2 size={17} className="animate-spin" /> : <FlaskConical size={17} />} {busy ? "Simulating… (about a minute)" : res ? "Run again" : "Check in simulator"}
        </button>
      </div>
      {error && <p className="mt-3 text-sm text-red-400">{error}</p>}
      {res && (
        <div className="fade-up mt-4 overflow-x-auto">
          <p className="mb-2 text-sm text-white/60">7–10 pm · {res.orders} orders · {res.riders} riders{res.rain ? " · heavy rain" : ""}</p>
          <table className="num w-full min-w-[560px] text-sm">
            <thead className="text-left text-white/40">
              <tr><th className="py-1 font-normal" /><th className="font-normal" colSpan={2}>Traditional</th><th className="font-normal" colSpan={2}>HyperSpeed</th></tr>
              <tr><th /><th className="font-normal">Same mix</th><th className="font-normal">Plan</th><th className="font-normal">Same mix</th><th className="font-normal">Plan</th></tr>
            </thead>
            <tbody>
              {rows.map(([label, k, f, lower]) => {
                const [cur, pl] = res.runs;
                const cell = (pol: "TRADITIONAL" | "HYPERSPEED") => {
                  const a = cur.kpis[pol][k], b = pl.kpis[pol][k];
                  const better = lower ? b < a : b > a;
                  return [<td key="a">{f(a)}</td>, <td key="b" className={a === b ? "" : better ? "font-semibold text-lime" : "text-amber-300"}>{f(b)}</td>];
                };
                return <tr key={k} className="border-t border-line"><td className="py-1.5 text-white/70">{label}</td>{cell("TRADITIONAL")}{cell("HYPERSPEED")}</tr>;
              })}
            </tbody>
          </table>
          <p className="mt-3 text-xs text-white/45">
            Watch: <Link to={`/ops/${res.runs[0].runId}`} className="underline">same mix</Link> · <Link to={`/ops/${res.runs[1].runId}`} className="underline">plan</Link>.
            When the nearest store lacks an item, Traditional sends the whole order to a store that has everything, so poor stock shows up as slower delivery rather than missing items.
            HyperSpeed moves stock between stores during the evening, so it needs a good plan less. One simulated evening; another day would differ somewhat.
          </p>
        </div>
      )}
    </div>
  );
}
