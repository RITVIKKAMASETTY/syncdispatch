import DarkNav from "../components/DarkNav";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ArrowRight, Check, PlayCircle, Printer } from "lucide-react";
import { useDemoOrder } from "../lib/demo";
import { DAYS, GST, PILOT_DAYS, PILOT_STORES, SAVINGS_SHARE, STORE_TIERS, estimate, saving, storeFee } from "../lib/pricing";

const rs = (v: number) => `₹${Math.round(v).toLocaleString("en-IN")}`;
const num = (v: number) => Math.round(v).toLocaleString("en-IN");
const pct = (v: number) => `${Math.round(v * 100)}%`;
/** Big amounts in lakh / crore, the way Indian finance teams read them. */
const big = (v: number) => {
  const a = Math.abs(v), s = v < 0 ? "−" : "";
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(2)} L`;
  return `${s}${rs(a)}`;
};

type PlanId = "store" | "share";

const PLANS = [
  { id: "pilot", name: "Pilot", price: "Free", unit: `${PILOT_DAYS} days, up to ${PILOT_STORES} stores`,
    points: ["Runs beside your current system", "Suggests decisions, changes nothing", "Ends with your measured saving per order"] },
  { id: "store", name: "Per store", price: rs(STORE_TIERS[0].price), unit: "per store per month",
    points: [`${rs(STORE_TIERS[1].price)} from store 11, ${rs(STORE_TIERS[2].price)} from store 51`, "Unlimited orders, no setup fee", "Best when stores are busy"] },
  { id: "share", name: "Pay from savings", price: pct(SAVINGS_SHARE), unit: "of the saving we measure",
    points: ["Nothing to pay in a month with no saving", "Measured against hours kept on your old system", "Best for new or quiet stores"] },
  { id: "enterprise", name: "Enterprise", price: "Custom", unit: "yearly contract",
    points: ["Runs in your own cloud", "ETA model trained on your orders", "Named engineer and uptime terms"] },
];

const FAQ = [
  ["What counts as a store?", "Each dark store SyncDispatch makes decisions for. Stores still on your old system are not billed."],
  ["How is the saving measured?", "During the pilot and on the savings plan, some hours stay on your current rules. We compare delivery cost per order between those hours and SyncDispatch's, in the same stores and week."],
  ["What if it saves nothing?", "On the savings plan you pay nothing for that month. On the per-store plan you can cancel at the end of any month."],
  ["Why are quiet hours counted as zero?", "When nothing is congested, both systems behave alike in our simulation, so we do not claim a saving there."],
  ["Can we switch plans?", "Yes, at the start of any month. The calculator shows which one costs you less."],
];

const STEPS = [
  ["Your system sends", "New orders, stock levels and rider locations."],
  ["SyncDispatch decides", "Store, picking order, batch, rider and arrival time."],
  ["Your system delivers", "Your app, payments, inventory and riders stay as they are. If we don't answer in time, your own rules take over."],
];

export default function Bill() {
  const demo = useDemoOrder();
  const [stores, setStores] = useState(10);
  const [perDay, setPerDay] = useState(800);
  const [rush, setRush] = useState(35);     // % of orders in rush hours
  const [quiet, setQuiet] = useState(25);   // % of orders in quiet hours
  const normal = 100 - rush - quiet;
  const e = estimate(stores, perDay, { rush: rush / 100, quiet: quiet / 100 });
  const [plan, setPlan] = useState<PlanId>(e.best);
  const [touched, setTouched] = useState(false);   // once the reader picks a plan, stop switching it for them
  useEffect(() => { if (!touched) setPlan(e.best); }, [e.best, touched]);
  const pick = (id: PlanId) => { setPlan(id); setTouched(true); };

  const fee = plan === "store" ? e.perStore : e.share;
  const keep = e.saved - fee;
  const setRushPct = (v: number) => { setRush(v); if (v + quiet > 100) setQuiet(100 - v); };
  const setQuietPct = (v: number) => { setQuiet(v); if (rush + v > 100) setRush(100 - v); };

  return (
    <div className="dark-app min-h-full print:bg-white">
      <DarkNav right={<button onClick={demo} className="pill flex items-center gap-1.5 border border-line hover:border-fg/40"><PlayCircle size={15} /> See it run</button>} />

      <main className="mx-auto max-w-6xl px-6 pb-16">
        <section className="rise pt-6 print:hidden">
          <h1 className="max-w-3xl text-balance text-4xl leading-tight font-semibold tracking-tight md:text-5xl">Pay per store, or only from what you save</h1>
          <p className="mt-4 max-w-2xl text-lg text-fg/65">SyncDispatch plugs into the ordering and rider apps you already use. Start with a free pilot that measures your saving, then pick the plan that costs you less.</p>
        </section>

        <section className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4 print:hidden">
          {PLANS.map((p) => {
            const on = p.id === plan;
            return (
              <div key={p.id} className={`relative rounded-[16px] p-6 transition-colors duration-300 ${on ? "bg-hs text-panel" : "card"}`}>
                {on && <span className="absolute top-4 right-4 rounded-full bg-panel/20 px-2.5 py-0.5 text-xs font-medium">Your estimate</span>}
                <h2 className="text-lg font-semibold">{p.name}</h2>
                <p className="num mt-3 text-4xl font-semibold">{p.price}</p>
                <p className={`text-sm ${on ? "text-panel/70" : "text-fg/60"}`}>{p.unit}</p>
                <ul className="mt-5 space-y-2 text-sm">
                  {p.points.map((x) => <li key={x} className="flex gap-2"><Check size={16} className="mt-0.5 shrink-0" />{x}</li>)}
                </ul>
              </div>
            );
          })}
        </section>
        <p className="mt-3 text-sm text-fg/55 print:hidden">Proposed prices, before 18% GST. No customer has tested them yet.</p>

        <section className="mt-14 grid items-start gap-6 lg:grid-cols-2 print:mt-0 print:block">
          <div className="min-w-0 print:hidden">
            <h2 className="text-2xl font-semibold">Estimate your month</h2>
            <Slider label="Dark stores" value={stores} min={1} max={100} step={1} onChange={setStores} />
            <Slider label="Orders per store per day" value={perDay} min={50} max={3000} step={50} onChange={setPerDay} />

            <div className="mt-8">
              <p className="text-fg/70">How your orders spread over the day</p>
              <div className="mt-3 flex h-3 overflow-hidden rounded-full bg-line" aria-hidden>
                <div className="bg-hs transition-[width] duration-300" style={{ width: `${rush}%` }} />
                <div className="bg-hs/45 transition-[width] duration-300" style={{ width: `${normal}%` }} />
                <div className="bg-fg/15 transition-[width] duration-300" style={{ width: `${quiet}%` }} />
              </div>
              <div className="num mt-2 grid grid-cols-3 gap-2 text-sm">
                <Legend tone="bg-hs" name="Rush" share={rush} note={`saves ${rs(saving("rush"))} an order`} />
                <Legend tone="bg-hs/45" name="Normal" share={normal} note={`saves ${rs(saving("normal"))} an order`} />
                <Legend tone="bg-fg/15" name="Quiet" share={quiet} note="counted as ₹0" />
              </div>
              <Slider label="Orders in rush hours" value={rush} min={0} max={100} step={5} onChange={setRushPct} unit="%" />
              <Slider label="Orders in quiet hours" value={quiet} min={0} max={100} step={5} onChange={setQuietPct} unit="%" />
            </div>

            <dl className="num mt-8 space-y-3">
              <Row k={`Orders this month (${DAYS} days)`} v={num(e.orders)} />
              <Row k="Average saving per order" v={`₹${e.perOrder.toFixed(2)}`} />
              <Row k="Delivery cost you save" v={big(e.saved)} />
            </dl>

            <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Plan">
              <PlanChoice id="store" title="Per store" fee={e.perStore} keep={e.saved - e.perStore} active={plan} best={e.best} onPick={pick} />
              <PlanChoice id="share" title="Pay from savings" fee={e.share} keep={e.saved - e.share} active={plan} best={e.best} onPick={pick} />
            </div>

            <div className="mt-6 flex flex-wrap items-baseline justify-between gap-x-4 border-t border-line pt-4">
              <span className="font-semibold">You keep each month</span>
              <span className={`num text-4xl font-semibold ${keep >= 0 ? "text-hs" : "text-tr"}`}>{big(keep)}</span>
            </div>
            <p className="num mt-1 text-right text-sm text-fg/60">
              {fee > 0 ? `Every ₹1 of fee brings back ₹${(e.saved / fee).toFixed(1)} in lower delivery cost` : "No fee this month"}
            </p>

            <p className="mt-5 text-sm text-fg/65">{insight(e, stores)}</p>
            <p className="mt-3 text-xs text-fg/50">
              Savings per order are measured in our simulation: evening peak ₹{SAVING_LINE.rush}, normal evening ₹{SAVING_LINE.normal}
              {" "}(clustered customers, 40 riders, 5 seeds). Your real number comes from the pilot.
            </p>
          </div>

          <Invoice plan={plan} stores={stores} orders={e.orders} saved={e.saved} />
        </section>

        <section className="mt-16 print:hidden">
          <h2 className="text-2xl font-semibold">Questions finance teams ask</h2>
          <dl className="mt-5 grid gap-x-10 gap-y-6 md:grid-cols-2">
            {FAQ.map(([q, a]) => (
              <div key={q} className="border-t border-line pt-4">
                <dt className="font-semibold">{q}</dt>
                <dd className="mt-1 text-sm text-fg/65">{a}</dd>
              </div>
            ))}
          </dl>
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
          <p className="mt-4 text-sm text-fg/55">
            The decision API is live on the <Link to="/integrate" className="underline underline-offset-2 hover:text-fg">Integrate</Link> page. Connecting it to your own system is pilot work; today's demo runs on simulated orders.
          </p>
          <button onClick={demo} className="btn-depth mt-8 inline-flex items-center gap-2 rounded-full bg-hs px-6 py-3 font-semibold text-panel">See it on a demo order <ArrowRight size={18} /></button>
        </section>
      </main>
    </div>
  );
}

const SAVING_LINE = { rush: saving("rush"), normal: saving("normal") };

/** One sentence that tells the reader what the numbers mean for them. */
function insight(e: ReturnType<typeof estimate>, stores: number): string {
  if (e.perOrder <= 0) return "With every order in quiet hours we claim no saving, so a per-store fee would cost more than it saves. Start with the free pilot or the savings plan.";
  const cross = Math.round(e.crossover), be = Math.ceil(e.breakEven);
  const avg = rs(e.perStore / stores);
  if (e.best === "share")
    return `At this volume, paying from savings costs less. Per store (${avg} a store here) becomes cheaper above about ${num(cross)} orders a store a day.`;
  return `At this volume, the per-store plan costs less than sharing ${pct(SAVINGS_SHARE)} of the saving; that flips below about ${num(cross)} orders a store a day. Its fee is covered from ${num(be)} orders a store a day.`;
}

function PlanChoice({ id, title, fee, keep, active, best, onPick }: {
  id: PlanId; title: string; fee: number; keep: number; active: PlanId; best: PlanId; onPick: (id: PlanId) => void;
}) {
  const on = id === active;
  return (
    <button role="radio" aria-checked={on} onClick={() => onPick(id)}
      className={`min-w-0 rounded-[14px] border-2 p-4 text-left transition-colors ${on ? "border-hs bg-panel" : "border-line hover:border-fg/30"}`}>
      <span className="flex items-center justify-between gap-2 text-sm">
        <span className="font-semibold">{title}</span>
        {id === best && <span className="shrink-0 rounded-full bg-hs px-2 py-0.5 text-[11px] font-medium text-panel">Costs less</span>}
      </span>
      <span className="num mt-2 block text-xl font-semibold">{big(fee)}</span>
      <span className="num block text-xs text-fg/60">fee · you keep {big(keep)}</span>
    </button>
  );
}

function Invoice({ plan, stores, orders, saved }: { plan: PlanId; stores: number; orders: number; saved: number }) {
  const tiers = storeFee(stores);
  const sub = plan === "store" ? tiers.total : saved * SAVINGS_SHARE;
  return (
    <div className="card min-w-0 p-6 sm:p-8 lg:sticky lg:top-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Sample invoice</h2>
          <p className="text-sm text-neutral-500">{plan === "store" ? "Per-store plan" : "Pay-from-savings plan"} · one month</p>
        </div>
        <button onClick={() => window.print()} className="pill flex items-center gap-1.5 border border-neutral-300 hover:bg-neutral-50 print:hidden"><Printer size={15} /> Print</button>
      </div>
      <dl className="mt-6 grid grid-cols-2 gap-4 text-sm">
        <div><dt className="text-neutral-500">From</dt><dd className="font-medium">SyncDispatch</dd></div>
        <div><dt className="text-neutral-500">Billed to</dt><dd className="font-medium">Your company</dd></div>
      </dl>
      <dl className="num mt-6 space-y-3 border-t border-neutral-300 pt-4 text-sm">
        {plan === "store" ? (
          <>
            {tiers.lines.map((l) => (
              <div key={l.from} className="flex justify-between gap-4">
                <dt><span className="font-medium">Stores {l.from === l.to ? l.from : `${l.from}–${l.to}`}</span>
                  <span className="block text-neutral-500">{num(l.count)} × {rs(l.price)}</span></dt>
                <dd>{rs(l.amount)}</dd>
              </div>
            ))}
            <p className="text-neutral-500">Unlimited orders ({num(orders)} this month)</p>
          </>
        ) : (
          <>
            <div className="flex justify-between gap-4">
              <dt><span className="font-medium">Measured saving</span><span className="block text-neutral-500">{num(orders)} orders, {num(stores)} stores</span></dt>
              <dd>{rs(saved)}</dd>
            </div>
            <div className="flex justify-between gap-4"><dt className="font-medium">SyncDispatch share</dt><dd>{pct(SAVINGS_SHARE)}</dd></div>
          </>
        )}
        <div className="flex justify-between border-t border-neutral-200 pt-3"><dt>Subtotal</dt><dd>{rs(sub)}</dd></div>
        <div className="flex justify-between"><dt>GST (18%)</dt><dd>{rs(sub * GST)}</dd></div>
        <div className="flex items-baseline justify-between border-t border-neutral-300 pt-4 text-xl font-semibold"><dt>Total</dt><dd>{rs(sub * (1 + GST))}</dd></div>
      </dl>
      <p className="mt-5 text-xs text-neutral-500">Example only, with proposed prices and your estimate. Not a tax invoice.</p>
    </div>
  );
}

function Legend({ tone, name, share, note }: { tone: string; name: string; share: number; note: string }) {
  return (
    <div className="min-w-0">
      <span className="flex items-center gap-1.5"><i className={`inline-block size-2.5 shrink-0 rounded-full ${tone}`} /><span className="font-medium">{name}</span><span className="text-fg/60">{share}%</span></span>
      <span className="block truncate text-xs text-fg/55">{note}</span>
    </div>
  );
}

function Slider({ label, value, min, max, step, onChange, unit = "" }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void; unit?: string }) {
  return (
    <label className="mt-6 block">
      <span className="flex items-baseline justify-between"><span className="text-fg/70">{label}</span><span className="num text-xl font-semibold">{num(value)}{unit}</span></span>
      <input type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(+e.target.value)} className="mt-2 w-full accent-hs" />
    </label>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between gap-4"><dt className="text-fg/70">{k}</dt><dd className="font-medium">{v}</dd></div>;
}
