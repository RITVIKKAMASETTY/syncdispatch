import { useState } from "react";
import { Link } from "react-router";
import { ArrowRight, Check, PlayCircle, Printer, Zap } from "lucide-react";
import { useDemoOrder } from "../lib/demo";

/** Measured: README "Measured results", clustered evening peak, 40 riders, 5 seeds. */
const COST_BEFORE = 102, COST_AFTER = 86;
/** Proposed prices, not measured numbers. */
const FEE = 15000, GST = 0.18, DAYS = 30;

const rs = (v: number) => `₹${Math.round(v).toLocaleString("en-IN")}`;
const num = (v: number) => v.toLocaleString("en-IN");

const PLANS = [
  { name: "Pilot", price: "Free", unit: "30 days, one store", points: ["Runs beside your current system", "Suggests decisions, changes nothing", "Report comparing both at the end"] },
  { name: "Growth", price: rs(FEE), unit: "per store per month", points: ["Store choice, picking, batching, riders and ETA", "Live dashboard for every store", "Unlimited orders, no setup fee"] },
  { name: "Enterprise", price: "Custom", unit: "yearly contract", points: ["Volume pricing", "Runs in your own cloud", "ETA model trained on your orders"] },
];

const STEPS = [
  ["Your system sends", "New orders, stock levels and rider locations."],
  ["HyperSpeed decides", "Store, picking order, batch, rider and arrival time."],
  ["Your system delivers", "Your app, payments, inventory and riders stay as they are. If we don't answer in time, your own rules take over."],
];

export default function Bill() {
  const demo = useDemoOrder();
  const [stores, setStores] = useState(10);
  const [perDay, setPerDay] = useState(1000);
  const orders = stores * perDay * DAYS;
  const fee = stores * FEE, saved = orders * (COST_BEFORE - COST_AFTER);

  return (
    <div className="dark-app min-h-full print:bg-fg">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5 print:hidden">
        <Link to="/" className="glass flex items-center gap-2 rounded-full py-1.5 pr-4 pl-1.5">
          <span className="grid h-8 w-8 place-items-center rounded-full bg-fg text-white"><Zap size={15} fill="currentColor" /></span>
          <span className="text-[15px] font-semibold tracking-tight">HyperSpeed</span>
        </Link>
        <button onClick={demo} className="pill flex items-center gap-1.5 border border-line hover:border-fg/40"><PlayCircle size={15} /> See it run</button>
      </header>

      <main className="mx-auto max-w-6xl px-6 pb-16">
        <section className="rise pt-6 print:hidden">
          <h1 className="max-w-3xl text-4xl leading-tight font-semibold tracking-tight md:text-5xl">Cut delivery cost without replacing your system</h1>
          <p className="mt-4 max-w-2xl text-lg text-fg/65">HyperSpeed plugs into the ordering and rider apps you already use. One flat price per store, however many orders you deliver.</p>
        </section>

        <section className="mt-10 grid gap-4 md:grid-cols-3 print:hidden">
          {PLANS.map((p, i) => (
            <div key={p.name} className={`rounded-[24px] p-6 ${i === 1 ? "bg-hs text-panel" : "card"}`}>
              <h2 className="text-lg font-semibold">{p.name}</h2>
              <p className="mt-3 text-4xl font-semibold">{p.price}</p>
              <p className={`text-sm ${i === 1 ? "text-panel/70" : "text-fg/60"}`}>{p.unit}</p>
              <ul className="mt-5 space-y-2 text-sm">
                {p.points.map((x) => <li key={x} className="flex gap-2"><Check size={16} className="mt-0.5 shrink-0" />{x}</li>)}
              </ul>
            </div>
          ))}
        </section>

        <section className="mt-14 grid items-start gap-6 lg:grid-cols-2 print:mt-0 print:block">
          <div className="print:hidden">
            <h2 className="text-2xl font-semibold">Estimate your monthly bill</h2>
            <Slider label="Dark stores" value={stores} min={1} max={100} step={1} onChange={setStores} />
            <Slider label="Orders per store per day" value={perDay} min={100} max={3000} step={100} onChange={setPerDay} />
            <dl className="num mt-8 space-y-3">
              <Row k="Delivery cost you save" v={rs(saved)} />
              <Row k="HyperSpeed fee, before GST" v={`−${rs(fee)}`} />
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 border-t border-line pt-4">
                <dt className="font-semibold">You keep each month</dt><dd className="text-4xl font-semibold text-hs">{rs(saved - fee)}</dd>
              </div>
            </dl>
            <p className="mt-4 text-sm text-fg/55">
              Based on ₹{COST_BEFORE} → ₹{COST_AFTER} per order in our evening-peak simulation. Quieter hours will save less. The free pilot measures your real number.
            </p>
          </div>

          <div className="rounded-[24px] bg-fg p-6 text-panel sm:p-8">
            <div className="flex items-start justify-between gap-4">
              <div><h2 className="text-2xl font-semibold">Sample invoice</h2><p className="text-sm text-neutral-500">Growth plan · one month</p></div>
              <button onClick={() => window.print()} className="pill flex items-center gap-1.5 border border-neutral-300 hover:bg-neutral-50 print:hidden"><Printer size={15} /> Print</button>
            </div>
            <dl className="mt-6 grid grid-cols-2 gap-4 text-sm">
              <div><dt className="text-neutral-500">From</dt><dd className="font-medium">HyperSpeed</dd></div>
              <div><dt className="text-neutral-500">Billed to</dt><dd className="font-medium">Your company</dd></div>
            </dl>
            <dl className="num mt-6 space-y-3 border-t border-neutral-300 pt-4 text-sm">
              <div className="flex justify-between gap-4">
                <dt><span className="font-medium">Dark stores</span><span className="block text-neutral-500">Unlimited orders ({num(orders)} this month)</span></dt>
                <dd>{num(stores)}</dd>
              </div>
              <div className="flex justify-between"><dt className="font-medium">Price per store</dt><dd>{rs(FEE)}</dd></div>
              <div className="flex justify-between border-t border-neutral-200 pt-3"><dt>Subtotal</dt><dd>{rs(fee)}</dd></div>
              <div className="flex justify-between"><dt>GST (18%)</dt><dd>{rs(fee * GST)}</dd></div>
              <div className="flex items-baseline justify-between border-t border-neutral-300 pt-4 text-xl font-semibold"><dt>Total</dt><dd>{rs(fee * (1 + GST))}</dd></div>
            </dl>
            <p className="mt-5 text-xs text-neutral-500">Example only, with proposed prices. Not a tax invoice.</p>
          </div>
        </section>

        <section className="mt-16 print:hidden">
          <h2 className="text-2xl font-semibold">How it fits your system</h2>
          <ol className="mt-5 grid gap-6 md:grid-cols-3">
            {STEPS.map(([t, d], i) => (
              <li key={t} className="border-t border-line pt-4">
                <p className="font-semibold"><span className="text-hs">{i + 1}.</span> {t}</p>
                <p className="mt-1 text-sm text-fg/65">{d}</p>
              </li>
            ))}
          </ol>
          <p className="mt-4 text-sm text-fg/55">This connection is planned for the pilot. Today's demo runs on simulated orders.</p>
          <button onClick={demo} className="btn-depth mt-8 inline-flex items-center gap-2 rounded-full bg-hs px-6 py-3 font-semibold text-panel">See it on a demo order <ArrowRight size={18} /></button>
        </section>
      </main>
    </div>
  );
}

function Slider({ label, value, min, max, step, onChange }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (
    <label className="mt-6 block">
      <span className="flex items-baseline justify-between"><span className="text-fg/70">{label}</span><span className="num text-xl font-semibold">{num(value)}</span></span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(+e.target.value)} className="mt-2 w-full accent-hs" />
    </label>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between gap-4"><dt className="text-fg/70">{k}</dt><dd className="font-medium">{v}</dd></div>;
}
