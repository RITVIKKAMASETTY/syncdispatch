import { useMemo, useState, type ReactNode } from "react";
import { AlertTriangle, Clock, IndianRupee, PackageX, Store, Target, Timer, TrendingUp } from "lucide-react";
import { CountUp, Tilt } from "../lib/motion";
import { ORDERS_PER_DAY, SAVING_PER_STORE, pricePerStore, storeFee } from "../lib/pricing";

/**
 * Traditional vs SyncDispatch calculator. Every per-order figure is measured in this simulator
 * (compare/README.md: clustered customers, 40 riders, average of 5 seeds; disruptions at evening peak).
 * The calculator only multiplies those per-order averages by your order volume.
 */
type Side = { avg: number; onTime: number; cost: number; eta: number; complete: number };
const SCENARIOS: { id: string; label: string; hint: string; t: Side; h: Side }[] = [
  { id: "normal", label: "Normal evening", hint: "steady demand", t: { avg: 16.5, onTime: 74, cost: 103, eta: 5.8, complete: 98.8 }, h: { avg: 13.8, onTime: 93, cost: 90, eta: 0.9, complete: 99.8 } },
  { id: "peak", label: "Evening peak", hint: "the default benchmark", t: { avg: 20.0, onTime: 57, cost: 102, eta: 6.8, complete: 98.4 }, h: { avg: 16.5, onTime: 76, cost: 86, eta: 1.4, complete: 99.8 } },
  { id: "surge", label: "Surge", hint: "demand spike", t: { avg: 19.9, onTime: 58, cost: 104, eta: 6.7, complete: 98.8 }, h: { avg: 16.9, onTime: 75, cost: 88, eta: 1.7, complete: 99.6 } },
  { id: "rain", label: "Rain", hint: "slower roads, +50% orders", t: { avg: 33.6, onTime: 25, cost: 105, eta: 15.3, complete: 97.5 }, h: { avg: 27.2, onTime: 31, cost: 88, eta: 3.6, complete: 98.6 } },
  { id: "riders", label: "Rider shortage", hint: "half of one store offline", t: { avg: 24.8, onTime: 48, cost: 115, eta: 11.7, complete: 98.4 }, h: { avg: 19.2, onTime: 59, cost: 96, eta: 2.4, complete: 99.6 } },
  { id: "stockout", label: "Stock-out", hint: "top items run out", t: { avg: 23.4, onTime: 49, cost: 121, eta: 8.4, complete: 96.0 }, h: { avg: 17.1, onTime: 72, cost: 90, eta: 1.5, complete: 99.6 } },
  { id: "all", label: "All three", hint: "worst night", t: { avg: 41.0, onTime: 20, cost: 122, eta: 21.5, complete: 94.7 }, h: { avg: 31.7, onTime: 23, cost: 95, eta: 4.1, complete: 98.6 } },
];
const PERIODS = [{ id: "day", label: "Per day", days: 1 }, { id: "month", label: "Per month", days: 30 }, { id: "year", label: "Per year", days: 365 }] as const;
const PRESETS = [
  { label: "Local chain", stores: 5, orders: 3000 },
  { label: "City player", stores: 40, orders: 40000 },
  { label: "National", stores: 600, orders: 1000000 },
];
/** In the simulator: 100 orders an hour across 3 stores, about 33 per store per hour. */
const SIM_PER_STORE_HOUR = 33;

const inr = (v: number) => {
  const a = Math.abs(v), s = v < 0 ? "−" : "";
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(a >= 1e9 ? 0 : 2)} Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(2)} L`;
  return `${s}₹${Math.round(a).toLocaleString("en-IN")}`;
};
const n = (v: number) => Math.round(v).toLocaleString("en-IN");
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export default function Calculator() {
  const [stores, setStores] = useState(20);
  const [orders, setOrders] = useState(20000);
  const [scId, setScId] = useState("peak");
  const [periodId, setPeriodId] = useState<(typeof PERIODS)[number]["id"]>("month");
  const sc = SCENARIOS.find((s) => s.id === scId)!;
  const period = PERIODS.find((p) => p.id === periodId)!;

  const r = useMemo(() => {
    const o = orders * period.days;
    const side = (x: Side) => ({
      cost: o * x.cost,
      late: o * (1 - x.onTime / 100),
      waitHours: (o * x.avg) / 60,
      incomplete: o * (1 - x.complete / 100),
      eta: x.eta,
      avg: x.avg,
      onTime: x.onTime,
    });
    const t = side(sc.t), h = side(sc.h);
    const fee = storeFee(stores) * (period.days / 30);   // proposed per-store price, see /bill
    const saved = t.cost - h.cost;
    return { o, t, h, fee, saved };
  }, [orders, stores, sc, period]);

  const perStoreHour = orders / Math.max(1, stores) / 14; // ~14 delivery hours a day
  const outside = perStoreHour > SIM_PER_STORE_HOUR * 2.5 || perStoreHour < 2;

  return (
    <div className="calc relative overflow-hidden card p-6 sm:p-10">

      <div className="relative grid gap-10 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        {/* ------------------------------------------------ inputs */}
        <div>
          <p className="text-xs font-semibold tracking-[.2em] text-hs uppercase">Savings calculator</p>
          <h2 className="mt-2 text-3xl leading-tight font-semibold tracking-tight sm:text-4xl">Your numbers, <span className="text-tr-soft">Traditional</span> vs <span className="text-hs">SyncDispatch</span></h2>

          <div className="mt-6 flex flex-wrap gap-2">
            {PRESETS.map((p) => (
              <button key={p.label} onClick={() => { setStores(p.stores); setOrders(p.orders); }}
                className={`pill border ${stores === p.stores && orders === p.orders ? "border-hs bg-hs/10 text-hs" : "border-line text-fg/70 hover:border-neutral-400 hover:text-fg"}`}>
                {p.label}
              </button>
            ))}
          </div>

          <NumberField icon={<Store size={16} />} label="Dark stores" value={stores} min={1} max={2000} onChange={setStores} />
          <NumberField icon={<IndianRupee size={16} />} label="Orders per day (all stores)" value={orders} min={50} max={5_000_000} onChange={setOrders} />
          <p className="mt-2 text-xs text-fg/55">≈ {n(orders / Math.max(1, stores))} orders per store per day</p>

          <p className="mt-7 text-sm text-fg/70">Conditions</p>
          <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
            {SCENARIOS.map((s) => (
              <button key={s.id} onClick={() => setScId(s.id)} title={s.hint}
                className={`rounded-2xl border px-3 py-2 text-left text-sm transition ${s.id === scId ? "border-hs bg-hs/10 text-fg" : "border-line text-fg/70 hover:border-neutral-400 hover:text-fg"}`}>
                <span className="block font-medium">{s.label}</span>
                <span className="block text-[11px] text-fg/55">{s.hint}</span>
              </button>
            ))}
          </div>

          {outside && (
            <p className="mt-4 flex gap-2 rounded-2xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-800">
              <AlertTriangle size={15} className="mt-0.5 shrink-0" />
              About {n(perStoreHour)} orders per store per hour is far from the ~{SIM_PER_STORE_HOUR} we simulated. Treat these figures as a rough guide.
            </p>
          )}
        </div>

        {/* ------------------------------------------------ results */}
        <div>
          <div className="flex items-center justify-between gap-3">
            <div className="flex rounded-full border border-line bg-panel2 p-1">
              {PERIODS.map((p) => (
                <button key={p.id} onClick={() => setPeriodId(p.id)}
                  className={`pill ${p.id === periodId ? "bg-fg text-panel" : "text-fg/70 hover:text-fg"}`}>{p.label}</button>
              ))}
            </div>
            <span className="num text-xs text-fg/55">{n(r.o)} orders</span>
          </div>

          <Tilt className="mt-5 overflow-hidden rounded-[16px] bg-hs p-6 text-white" max={6} glare>
            <p className="pop-sm text-sm font-medium text-white/95">Delivery cost saved with SyncDispatch · {period.label.toLowerCase()}</p>
            <p className="pop num mt-1 text-5xl font-bold tracking-tight sm:text-6xl">
              <Money value={r.saved} />
            </p>
            <div className="pop-sm mt-4 grid grid-cols-3 gap-3 border-t border-white/25 pt-4 text-sm">
              <div><p className="text-white/90">SyncDispatch fee</p><p className="num font-semibold">{inr(r.fee)}</p></div>
              <div><p className="text-white/90">Price per store a month</p><p className="num font-semibold">{inr(pricePerStore(stores))}</p></div>
              <div><p className="text-white/90">Fee per order</p><p className="num font-semibold">₹{(r.fee / r.o).toFixed(2)}</p></div>
            </div>
          </Tilt>

          <div className="mt-5 space-y-3">
            <Versus icon={<IndianRupee size={15} />} label="Delivery cost" a={r.t.cost} b={r.h.cost} fmt={inr} sub={`₹${sc.t.cost} → ₹${sc.h.cost} per order`} />
            <Versus icon={<Timer size={15} />} label="Average delivery" a={r.t.avg} b={r.h.avg} fmt={(v) => `${v.toFixed(1)} min`} sub={`${((1 - sc.h.avg / sc.t.avg) * 100).toFixed(0)}% faster per order`} />
            <Versus icon={<Clock size={15} />} label="Late orders (over 20 min)" a={r.t.late} b={r.h.late} fmt={n} sub={`${n(r.t.late - r.h.late)} fewer late orders`} />
            <Versus icon={<TrendingUp size={15} />} label="Hours customers wait" a={r.t.waitHours} b={r.h.waitHours} fmt={n} sub={`${n(r.t.waitHours - r.h.waitHours)} hours given back to customers`} />
            <Versus icon={<Target size={15} />} label="Error in promised arrival" a={r.t.eta} b={r.h.eta} fmt={(v) => `${v.toFixed(1)} min`} sub="how far off the checkout promise is" />
            <Versus icon={<PackageX size={15} />} label="Orders missing an item" a={r.t.incomplete} b={r.h.incomplete} fmt={n} sub={`${sc.t.complete}% → ${sc.h.complete}% complete`} />
          </div>

          <p className="mt-5 text-xs leading-relaxed text-fg/55">
            Per-order figures are averages from our simulation (real Bengaluru roads, synthetic orders, 40 riders, 5 runs); the calculator scales them to your volume.
            Real results depend on your city, fleet and hours. The saving above assumes every order falls in the condition you picked. For a whole month, our pricing page plans on a lower figure: about ₹{SAVING_PER_STORE.low / 1e5}–{SAVING_PER_STORE.high / 1e5} lakh of rider cost per store at {n(ORDERS_PER_DAY)} orders a day. The fee is our proposed price before GST: ₹{n(pricePerStore(1))} a store a month, less for every store above 50 stores. The free 30-day pilot measures your real numbers.
          </p>
        </div>
      </div>
    </div>
  );
}

function Money({ value }: { value: number }) {
  // count in the unit shown, so the animation stays readable at crore scale
  const a = Math.abs(value);
  if (a >= 1e7) return <CountUp value={value / 1e7} decimals={2} prefix="₹" suffix=" Cr" duration={600} />;
  if (a >= 1e5) return <CountUp value={value / 1e5} decimals={2} prefix="₹" suffix=" L" duration={600} />;
  return <CountUp value={value} prefix="₹" duration={600} />;
}

function Versus({ icon, label, a, b, fmt, sub }: { icon: ReactNode; label: string; a: number; b: number; fmt: (v: number) => string; sub: string }) {
  const max = Math.max(a, b, 1e-9);
  return (
    <div className="rounded-2xl border border-line p-4">
      <div className="flex items-baseline justify-between gap-3">
        <p className="flex items-center gap-2 text-sm font-medium text-fg/80"><span className="text-fg/55">{icon}</span>{label}</p>
        <p className="text-[11px] text-hs">{sub}</p>
      </div>
      <Bar color="ember" pct={(a / max) * 100} value={fmt(a)} name="Traditional" />
      <Bar color="lime" pct={(b / max) * 100} value={fmt(b)} name="SyncDispatch" />
    </div>
  );
}

function Bar({ color, pct, value, name }: { color: "ember" | "lime"; pct: number; value: string; name: string }) {
  return (
    <div className="mt-2 flex items-center gap-3">
      <span className={`w-20 shrink-0 text-[11px] ${color === "lime" ? "text-hs" : "text-tr-soft"}`}>{name}</span>
      <div className="relative h-3.5 flex-1 overflow-hidden rounded-full bg-panel2">
        <div className={`bar3d bar3d-${color === "lime" ? "hs" : "tr"} absolute inset-y-0 left-0 rounded-full`} style={{ width: `${clamp(pct, 2, 100)}%` }} />
      </div>
      <span className="num w-24 shrink-0 text-right text-sm font-semibold">{value}</span>
    </div>
  );
}

/** Typed number with a log-scale slider beneath, so 1 and 1,000,000 are both reachable. */
function NumberField({ icon, label, value, min, max, onChange }: { icon: ReactNode; label: string; value: number; min: number; max: number; onChange: (v: number) => void }) {
  const toS = (v: number) => (Math.log(v) - Math.log(min)) / (Math.log(max) - Math.log(min));
  const fromS = (s: number) => {
    const v = Math.exp(Math.log(min) + s * (Math.log(max) - Math.log(min)));
    const mag = Math.pow(10, Math.max(0, Math.floor(Math.log10(v)) - 1));
    return clamp(Math.round(v / mag) * mag, min, max);
  };
  return (
    <label className="mt-6 block">
      <span className="flex items-center justify-between gap-3">
        <span className="flex items-center gap-2 text-sm text-fg/70"><span className="text-hs">{icon}</span>{label}</span>
        <input type="number" inputMode="numeric" min={min} max={max} value={value}
          onChange={(e) => { const v = Math.round(+e.target.value); if (Number.isFinite(v)) onChange(clamp(v, min, max)); }}
          className="num w-36 rounded-xl border border-line bg-panel2 px-3 py-2 text-right text-xl font-semibold outline-none focus:border-hs" />
      </span>
      <input type="range" min={0} max={1} step={0.001} value={toS(value)} onChange={(e) => onChange(fromS(+e.target.value))}
        className="range-hs mt-3 w-full" aria-label={label} />
    </label>
  );
}
