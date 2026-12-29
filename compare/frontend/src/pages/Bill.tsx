import DarkNav from "../components/DarkNav";
import { useState } from "react";
import { Link } from "react-router";
import { ArrowRight, Check, PlayCircle, Printer } from "lucide-react";
import { useDemoOrder } from "../lib/demo";
import { DAYS, GST, ORDERS_PER_DAY, PILOT_DAYS, PILOT_STORES, SALES_SHARE, SAVING_PER_STORE, SIZES, SUPPORT_PER_STORE, economics, estimate } from "../lib/pricing";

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

const range = (r: { low: number; high: number }) => `${big(r.low)} to ${big(r.high)}`;
const LAKH = `₹${(SAVING_PER_STORE.low / 1e5).toFixed(1)}–${(SAVING_PER_STORE.high / 1e5).toFixed(1)} lakh`;

const [S, M, L] = SIZES;
const PLANS = [
  { id: "pilot", name: "Pilot", price: 0, unit: `${PILOT_DAYS} days, up to ${PILOT_STORES} stores`,
    points: ["Starts beside your current system", "Then switches on step by step", "Ends with your measured saving per order"] },
  { id: "s", name: `Up to ${S.stores} stores`, price: S.price, unit: "per store per month",
    points: ["The same price for every store", "Unlimited orders, no setup fee"] },
  { id: "m", name: `${M.stores} stores`, price: M.price, unit: "per store per month",
    points: [`Falls with each store you add after ${S.stores}`, "The lower price covers all your stores"] },
  { id: "l", name: `${L.stores} stores or more`, price: L.price, unit: "per store per month",
    points: [`Costed for ${L.stores} stores in ${L.cities} cities`, "Our lowest price per store"] },
];

const COSTS = SIZES.map(economics);
const COST_ROWS: { label: string; get: (c: (typeof COSTS)[number]) => number; bold?: boolean }[] = [
  { label: "Team and office", get: (c) => c.team },
  { label: "Cloud servers", get: (c) => c.cloud },
  { label: `Support (${rs(SUPPORT_PER_STORE)} a store)`, get: (c) => c.support },
  { label: `Sales (${pct(SALES_SHARE)} of revenue)`, get: (c) => c.sales },
  { label: "Total cost", get: (c) => c.cost, bold: true },
  { label: "Cost per store", get: (c) => c.costPerStore },
  { label: "Price per store (before GST)", get: (c) => c.price, bold: true },
  { label: "Profit (about 20% of revenue)", get: (c) => c.profit },
];

const FAQ = [
  ["What counts as a store?", "Each dark store SyncDispatch makes decisions for. Stores still on your old system are not billed."],
  ["How is the saving measured?", "During the pilot, some hours stay on your current rules. We compare delivery cost per order between those hours and SyncDispatch's, in the same stores and week."],
  ["What if it saves nothing?", "The pilot is free, so you see your own saving before you pay. After it, you can cancel at the end of any month."],
  ["Why does the price fall with more stores?", "Our team and servers cost far less per store when more stores share them. The table above shows the full costs."],
  ["What if we have, say, 100 stores?", `The price moves in a straight line between the sizes shown, so ${S.stores} to ${M.stores} stores falls gradually from ${rs(S.price)} to ${rs(M.price)}. Adding a store never lowers your total bill or raises the price of the others.`],
];

const STEPS = [
  ["Your system sends", "New orders, stock levels and rider locations."],
  ["SyncDispatch decides", "Store, picking order, batch, rider and arrival time."],
  ["Your system delivers", "Your app, payments, inventory and riders stay as they are. If we don't answer in time, your own rules take over."],
];

export default function Bill() {
  const demo = useDemoOrder();
  const [stores, setStores] = useState<number>(S.stores);
  const [perDay, setPerDay] = useState(ORDERS_PER_DAY);
  const e = estimate(stores, perDay);

  return (
    <div className="dark-app min-h-full print:bg-white">
      <DarkNav right={<button onClick={demo} className="pill flex items-center gap-1.5 border border-line hover:border-fg/40"><PlayCircle size={15} /> See it run</button>} />

      <main className="mx-auto max-w-6xl px-6 pb-16">
        <section className="rise pt-6 print:hidden">
          <h1 className="max-w-3xl text-balance text-4xl leading-tight font-semibold tracking-tight md:text-5xl">More stores, lower price per store</h1>
          <p className="mt-4 max-w-2xl text-lg text-fg/65">SyncDispatch plugs into the ordering and rider apps you already use. Start with a free pilot that measures your saving, then pay one monthly price per store.</p>
        </section>

        <section className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4 print:hidden">
          {PLANS.map((p) => {
            const on = p.price === e.price;
            return (
              <div key={p.id} className={`relative rounded-[16px] p-6 transition-colors duration-300 ${on ? "bg-hs text-panel" : "card"}`}>
                {on && <span className="absolute top-4 right-4 rounded-full bg-panel/20 px-2.5 py-0.5 text-xs font-medium">Your estimate</span>}
                <h2 className="text-lg font-semibold">{p.name}</h2>
                <p className="num mt-3 text-4xl font-semibold">{p.price ? rs(p.price) : "Free"}</p>
                <p className={`text-sm ${on ? "text-panel/70" : "text-fg/60"}`}>{p.unit}</p>
                <ul className="mt-5 space-y-2 text-sm">
                  {p.points.map((x) => <li key={x} className="flex gap-2"><Check size={16} className="mt-0.5 shrink-0" />{x}</li>)}
                </ul>
              </div>
            );
          })}
        </section>
        <p className="mt-3 text-sm text-fg/55 print:hidden">Proposed prices, before 18% GST. No customer has tested them yet.</p>

        <section className="mt-14 print:hidden">
          <h2 className="text-2xl font-semibold">What it costs us, and what you pay</h2>
          <p className="mt-1 text-sm text-fg/65">All costs and price, at {num(ORDERS_PER_DAY)} orders a day per store.</p>
          <div className="mt-5 overflow-x-auto">
            <table className="num w-full min-w-[640px] text-left">
              <thead>
                <tr className="border-b-2 border-fg/70 text-sm text-hs">
                  <th scope="col" className="py-3 pr-4 font-semibold">Per month</th>
                  {COSTS.map((c) => <th key={c.stores} scope="col" className="py-3 pr-4 font-semibold">{c.stores} stores{c.cities > 1 ? ` (${c.cities} cities)` : ""}</th>)}
                </tr>
              </thead>
              <tbody>
                {COST_ROWS.map((r) => (
                  <tr key={r.label} className={`border-b border-line ${r.bold ? "font-semibold" : ""}`}>
                    <th scope="row" className={`py-2.5 pr-4 ${r.bold ? "font-semibold" : "font-normal"}`}>{r.label}</th>
                    {COSTS.map((c) => <td key={c.stores} className="py-2.5 pr-4">{rs(r.get(c))}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-sm text-fg/55">Each store saves about {LAKH} a month in rider cost (simulator estimate). Orders per store: DAM Capital estimate for Zepto, Jan–Mar 2026.</p>
        </section>

        <section className="mt-14 grid items-start gap-6 lg:grid-cols-2 print:mt-0 print:block">
          <div className="min-w-0 print:hidden">
            <h2 className="text-2xl font-semibold">Estimate your month</h2>
            <Slider label="Dark stores" value={stores} min={1} max={600} step={1} onChange={setStores} />
            <Slider label="Orders per store per day" value={perDay} min={100} max={3000} step={20} onChange={setPerDay} />

            <dl className="num mt-8 space-y-3">
              <Row k={`Orders this month (${DAYS} days)`} v={num(e.orders)} />
              <Row k="Price per store" v={rs(e.price)} />
              <Row k="Monthly fee, before GST" v={big(e.fee)} />
              <Row k="Rider cost you save (estimate)" v={range(e.saved)} />
            </dl>

            <div className="mt-6 flex flex-wrap items-baseline justify-between gap-x-4 border-t border-line pt-4">
              <span className="font-semibold">You keep each month</span>
              <span className={`num text-2xl font-semibold sm:text-3xl ${e.keep.low >= 0 ? "text-hs" : "text-tr"}`}>{range(e.keep)}</span>
            </div>
            <p className="num mt-1 text-right text-sm text-fg/60">
              Every ₹1 of fee brings back ₹{(e.saved.low / e.fee).toFixed(1)} to ₹{(e.saved.high / e.fee).toFixed(1)} in lower rider cost
            </p>

            <p className="mt-5 text-sm text-fg/65">At this size, even the low estimate covers the fee from about {num(Math.ceil(e.breakEven))} orders a store a day.</p>
            <p className="mt-3 text-xs text-fg/50">
              Based on {LAKH} saved per store a month at {num(ORDERS_PER_DAY)} orders a day (simulator estimate), scaled in proportion to your orders. Your real number comes from the pilot.
            </p>
          </div>

          <Invoice stores={stores} orders={e.orders} price={e.price} sub={e.fee} />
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

function Invoice({ stores, orders, price, sub }: { stores: number; orders: number; price: number; sub: number }) {
  return (
    <div className="card min-w-0 p-6 sm:p-8 lg:sticky lg:top-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold">Sample invoice</h2>
          <p className="text-sm text-neutral-500">Price per store · one month</p>
        </div>
        <button onClick={() => window.print()} className="pill flex items-center gap-1.5 border border-neutral-300 hover:bg-neutral-50 print:hidden"><Printer size={15} /> Print</button>
      </div>
      <dl className="mt-6 grid grid-cols-2 gap-4 text-sm">
        <div><dt className="text-neutral-500">From</dt><dd className="font-medium">SyncDispatch</dd></div>
        <div><dt className="text-neutral-500">Billed to</dt><dd className="font-medium">Your company</dd></div>
      </dl>
      <dl className="num mt-6 space-y-3 border-t border-neutral-300 pt-4 text-sm">
        <div className="flex justify-between gap-4">
          <dt><span className="font-medium">Dark stores</span><span className="block text-neutral-500">{num(stores)} × {rs(price)}</span></dt>
          <dd>{rs(sub)}</dd>
        </div>
        <p className="text-neutral-500">Unlimited orders ({num(orders)} this month)</p>
        <div className="flex justify-between border-t border-neutral-200 pt-3"><dt>Subtotal</dt><dd>{rs(sub)}</dd></div>
        <div className="flex justify-between"><dt>GST (18%)</dt><dd>{rs(sub * GST)}</dd></div>
        <div className="flex items-baseline justify-between border-t border-neutral-300 pt-4 text-xl font-semibold"><dt>Total</dt><dd>{rs(sub * (1 + GST))}</dd></div>
      </dl>
      <p className="mt-5 text-xs text-neutral-500">Example only, with proposed prices and your estimate. Not a tax invoice.</p>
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
