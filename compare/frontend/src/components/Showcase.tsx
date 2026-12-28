import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ArrowRight, Bike, Boxes, ChartLine, Clock, CloudRain, Footprints, Layers, PackageX, Route, Store, Sun, TrendingUp, Users, type LucideIcon } from "lucide-react";
import { CountUp, Reveal, useInView } from "../lib/motion";

/* Every number here is from compare/README.md. The two small drawings are illustrations and say so. */

function Heading({ eyebrow, title, children }: { eyebrow: string; title: ReactNode; children: ReactNode }) {
  return (
    <Reveal className="mb-10 max-w-2xl">
      <p className="text-sm font-medium text-hs">{eyebrow}</p>
      <h2 className="text-4xl leading-[1.08] font-semibold tracking-tight sm:text-5xl">{title}</h2>
      <p className="mt-4 text-lg text-fg/70">{children}</p>
    </Reveal>
  );
}

/* ------------------------------------------------------------------ the 3D city */

/** Two stills of the same minute from /city, dry and raining. The live scene only loads on its own page. */
export function CityTeaser() {
  const [rain, setRain] = useState(false);
  return (
    <section className="mx-auto max-w-7xl px-5 pt-24 sm:px-8">
      <Heading eyebrow="you control the weather" title={<>A whole city.<br />Your <span className="hl">bad ideas.</span></>}>
        Watch every order move through a 3D Bengaluru. Then make it rain, send riders home or empty the shelves, and see both systems re-plan.
      </Heading>
      <Reveal>
        <div className="card relative overflow-hidden">
          <img src="/city/clear.jpg" alt="3D model city on a dry evening, with riders, stores and waiting customers" loading="lazy" width={1448} height={898} className="block aspect-[4/3] w-full object-cover sm:aspect-[16/9]" />
          <img src="/city/rain.jpg" alt="The same minute in heavy rain, with dark clouds and wet roads" loading="lazy" width={1448} height={898}
            className={`absolute inset-0 h-full w-full object-cover transition-opacity duration-1000 ${rain ? "opacity-100" : "opacity-0"}`} />
          <div className="absolute inset-x-4 bottom-4 flex flex-wrap justify-between gap-2">
            <button onClick={() => setRain(!rain)} aria-pressed={rain} className="btn-soft">{rain ? <Sun size={18} /> : <CloudRain size={18} />} {rain ? "Clear the sky" : "Make it rain"}</button>
            <Link to="/city" className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim">Open the live city <ArrowRight size={18} /></Link>
          </div>
        </div>
      </Reveal>
    </section>
  );
}

/* ------------------------------------------------------------------ headline numbers */

const STATS = [
  { label: "Average delivery", value: 16.5, decimals: 1, prefix: "", suffix: " min", was: "20.0 min" },
  { label: "Delivered within 20 min", value: 76, decimals: 0, prefix: "", suffix: "%", was: "57%" },
  { label: "Delivery cost per order", value: 86, decimals: 0, prefix: "₹", suffix: "", was: "₹102" },
  { label: "Arrival-time error", value: 1.4, decimals: 1, prefix: "", suffix: " min", was: "6.8 min" },
];

export function Numbers() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <section ref={ref} className="mx-3 mt-3">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {STATS.map((s) => (
          <div key={s.label} className="card p-5 sm:p-6">
            <p className="text-sm text-muted">{s.label}</p>
            <p className="num mt-2 text-4xl font-semibold text-hs sm:text-5xl">
              {inView ? <CountUp value={s.value} decimals={s.decimals} prefix={s.prefix} suffix={s.suffix} duration={1400} /> : "—"}
            </p>
            <p className="mt-2 text-sm text-muted">Traditional: <span className="text-tr-soft line-through">{s.was}</span></p>
          </div>
        ))}
      </div>
      <p className="px-2 pt-2 text-xs text-muted">Simulated evening peak: 100 orders, 40 riders, average of 5 runs, real Bengaluru roads, synthetic orders.</p>
    </section>
  );
}

/* ------------------------------------------------------------------ the engine */

const RIDERS = [30, 70, 110, 150];
/** Which order each rider takes: one at a time, then all matched together. */
const GREEDY = [2, 0, 3, 1];
const MATCHED = [0, 1, 2, 3];

function Matching() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`mt-5 ${inView ? "draw-in" : ""}`}>
      <svg viewBox="0 0 360 180" className="w-full" role="img" aria-label="Illustration: riders and orders matched one at a time, then all together">
        {GREEDY.map((o, r) => <path key={`g${r}`} d={`M46 ${RIDERS[r]} L314 ${RIDERS[o]}`} className="match-old" />)}
        {MATCHED.map((o, r) => <path key={`m${r}`} d={`M46 ${RIDERS[r]} L314 ${RIDERS[o]}`} pathLength={1} className="match-new" style={{ animationDelay: `${r * 180}ms` }} />)}
        {RIDERS.map((y) => <circle key={`r${y}`} cx={36} cy={y} r={10} fill="var(--color-hs)" />)}
        {RIDERS.map((y) => <rect key={`o${y}`} x={314} y={y - 10} width={20} height={20} rx={6} fill="#7c4dff" />)}
      </svg>
      <p className="flex justify-between text-xs text-muted"><span>riders</span><span>illustration: <span className="text-tr-soft">one by one</span> vs <span className="text-hs">all together</span></span><span>orders</span></p>
    </div>
  );
}

const SHELVES = [0, 1, 2, 3, 4].map((i) => 40 + i * 64);

function Walk() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`mt-5 ${inView ? "draw-in" : ""}`}>
      <svg viewBox="0 0 360 180" className="w-full" role="img" aria-label="Illustration: a picker's shortest walk through the aisles">
        {SHELVES.map((x) => <rect key={x} x={x} y={36} width={24} height={108} rx={6} fill="#e4e7ec" />)}
        <path d="M16 174 H290 V8 H74 V174 H226 V8 H162 V174 H24" className="match-old" fill="none" />
        <path d="M16 162 H86 V18 H150 V162 H214 V18 H278 V162 H24" pathLength={1} className="match-new" fill="none" />
        {[[86, 60], [150, 110], [214, 80], [278, 130]].map(([x, y]) => <circle key={x} cx={x} cy={y} r={7} fill="#7c4dff" />)}
      </svg>
      <p className="text-center text-xs text-muted">illustration: <span className="text-tr-soft">list order</span> vs <span className="text-hs">shortest walk</span></p>
    </div>
  );
}

function Decision({ n, icon: Icon, stage, title, method, children, className = "" }: {
  n: number; icon: LucideIcon; stage: string; title: string; method: string; children?: ReactNode; className?: string;
}) {
  return (
    <Reveal delay={(n % 4) * 90} className={className}>
      <div className="card lift flex h-full flex-col p-6">
        <div className="flex items-center justify-between">
          <span className="grid h-11 w-11 place-items-center rounded-full bg-white text-hs shadow-soft"><Icon size={20} /></span>
          <span className="num text-sm text-muted">{String(n).padStart(2, "0")} · {stage}</span>
        </div>
        <h3 className="mt-4 text-xl font-semibold">{title}</h3>
        <p className="mt-1.5 text-fg/70">{method}</p>
        {children && <div className="mt-auto">{children}</div>}
      </div>
    </Reveal>
  );
}

const SIGNALS = ["road time", "orders in the picking queue", "when a rider frees up", "riders offline", "rain in the next hour", "riders about to log off"];

export function Engine() {
  return (
    <section className="mx-auto max-w-7xl px-5 py-24 sm:px-8">
      <Heading eyebrow="what we actually built" title={<>Seven decisions.<br />Made <span className="hl">together.</span></>}>
        Not one clever model. A dispatch engine that decides every step of an order, then replans riders and shared trips every 15 seconds.
      </Heading>
      <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-4">
        <Decision n={5} icon={Bike} stage="Find a rider" title="Everyone matched at once" className="md:col-span-2"
          method="The Hungarian algorithm pairs all waiting orders with all free riders, across every store.">
          <Matching />
        </Decision>
        <Decision n={3} icon={Footprints} stage="Picking" title="The shortest walk" className="md:col-span-2"
          method="An exact shortest path over the store's aisle graph. Long lists use nearest-neighbour plus 2-opt.">
          <Walk />
        </Decision>
        <Decision n={1} icon={TrendingUp} stage="Order placed" title="Restock early" method="Demand forecasting moves stock between stores before a shelf runs empty." />
        <Decision n={2} icon={Store} stage="Pick a store" title="Not just the nearest" method="Scores stock, picking queue, riders and road time across all stores." />
        <Decision n={4} icon={Layers} stage="Packing" title="Shared trips" method="Up to 3 nearby orders per rider, if nobody is delayed much." />
        <Decision n={6} icon={Route} stage="On the way" title="Best stop order" method="Road times from OSRM, with stops ordered for the least total waiting." />
        <Decision n={7} icon={Clock} stage="Delivered" title="A promise that learns" className="md:col-span-2 lg:col-span-4"
          method="A LightGBM model reads 17 live signals and updates the arrival time as the order moves.">
          <div className="mt-4 flex flex-wrap gap-2">
            {SIGNALS.map((s) => <span key={s} className="rounded-full border border-line bg-white px-3 py-1 text-sm">{s}</span>)}
            <span className="px-1 py-1 text-sm text-muted">and 11 more</span>
          </div>
        </Decision>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ break the city */

type Row = [min: number, onTime: number, etaError: number];
const CASES: { key: string; label: string; icon: LucideIcon; what: string; trad: Row; hs: Row }[] = [
  { key: "rain", label: "Rain", icon: CloudRain, what: "Roads slow down and 50% more orders arrive.", trad: [33.6, 25, 15.3], hs: [27.2, 31, 3.6] },
  { key: "riders", label: "Rider shortage", icon: Users, what: "Half the riders at one store go offline.", trad: [24.8, 48, 11.7], hs: [19.2, 59, 2.4] },
  { key: "stock", label: "Stock-out", icon: PackageX, what: "The most popular items run out and the supplier is late.", trad: [23.4, 49, 8.4], hs: [17.1, 72, 1.5] },
  { key: "all", label: "All three", icon: Boxes, what: "Rain, missing riders and empty shelves in one evening.", trad: [41.0, 20, 21.5], hs: [31.7, 23, 4.1] },
];

function Bar({ name, value, max, unit, hs }: { name: string; value: number; max: number; unit: string; hs?: boolean }) {
  return (
    <div className="flex items-center gap-3 text-sm">
      <span className={`w-24 shrink-0 ${hs ? "text-hs" : "text-tr-soft"}`}>{name}</span>
      <span className="h-3 flex-1 overflow-hidden rounded-full bg-panel2">
        <span className={`block h-full rounded-full transition-[width] duration-700 ${hs ? "bg-hs" : "bg-tr"}`} style={{ width: `${(value / max) * 100}%` }} />
      </span>
      <span className="num w-20 shrink-0 text-right font-semibold">{value}{unit}</span>
    </div>
  );
}

export function BreakTheCity() {
  const [i, setI] = useState(0);
  const c = CASES[i];
  const metrics = [
    { t: "Average delivery", k: 0, max: 45, unit: " min" },
    { t: "Delivered within 20 min", k: 1, max: 100, unit: "%" },
    { t: "Arrival-time error", k: 2, max: 23, unit: " min" },
  ];
  return (
    <section className="mx-auto max-w-7xl px-5 pb-24 sm:px-8">
      <Heading eyebrow="go on, break it" title={<>Bad evening?<br />We <span className="hl">tested that.</span></>}>
        Pick a disaster. Both systems face exactly the same one, and you can switch it on yourself at checkout.
      </Heading>
      <Reveal>
        <div className="card p-5 sm:p-8">
          <div className="flex flex-wrap gap-2">
            {CASES.map((x, n) => (
              <button key={x.key} aria-pressed={n === i} onClick={() => setI(n)} className={`btn-soft ${n === i ? "!border-hs !bg-hs !text-white" : ""}`}>
                <x.icon size={18} /> {x.label}
              </button>
            ))}
          </div>
          <p className="mt-4 text-fg/70">{c.what}</p>
          <div className="mt-6 grid gap-8 lg:grid-cols-3">
            {metrics.map((m) => (
              <div key={m.t} className="space-y-3">
                <p className="font-semibold">{m.t}</p>
                <Bar name="Traditional" value={c.trad[m.k]} max={m.max} unit={m.unit} />
                <Bar name="SyncDispatch" value={c.hs[m.k]} max={m.max} unit={m.unit} hs />
              </div>
            ))}
          </div>
          <p className="mt-6 text-xs text-muted">Simulated, 5 runs each. In rain, on-time stays low for both: better dispatch cannot make roads faster.</p>
        </div>
      </Reveal>
    </section>
  );
}

/* ------------------------------------------------------------------ beyond tonight */

const PRODUCTS = [
  { to: "/plan", icon: ChartLine, name: "Plan tomorrow", text: "Forecasts orders per store and hour, then suggests riders and pickers.", metric: "Forecast error, orders an hour",
    bars: [["Simple rule A", 17.6], ["Simple rule B", 13.0], ["Our forecast", 11.9]] as [string, number][], unit: "" },
  { to: "/plan/stock", icon: Boxes, name: "Stock for tomorrow", text: "Learns what each neighbourhood buys more of and fills the same shelf space better.", metric: "Missing items, one simulated evening",
    bars: [["One list", 116], ["Local plan", 55]] as [string, number][], unit: "" },
  { to: "/learn", icon: TrendingUp, name: "ETA learning", text: "When the city changes, a drift alarm fires and the model retrains from deliveries.", metric: "Orders 5+ minutes later than promised",
    bars: [["Never retrained", 18.4], ["Learning", 8.5]] as [string, number][], unit: "%" },
];

export function Beyond() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <section className="mx-auto max-w-7xl px-5 pb-24 sm:px-8">
      <Heading eyebrow="it doesn't stop at tonight" title={<>It plans tomorrow.<br />And it <span className="hl">learns.</span></>}>
        Three more working tools sit on the same engine. Open any of them.
      </Heading>
      <div ref={ref} className="grid gap-3 lg:grid-cols-3">
        {PRODUCTS.map((p) => {
          const max = Math.max(...p.bars.map((b) => b[1]));
          return (
            <Link key={p.to} to={p.to} className="card lift group flex flex-col p-6">
              <span className="grid h-11 w-11 place-items-center rounded-full bg-white text-hs shadow-soft"><p.icon size={20} /></span>
              <h3 className="mt-4 text-xl font-semibold">{p.name}</h3>
              <p className="mt-1.5 text-fg/70">{p.text}</p>
              <div className="mt-auto pt-6">
                <p className="mb-2 text-xs text-muted">{p.metric} (lower is better)</p>
                <div className="flex h-36 items-end gap-3">
                  {p.bars.map(([label, v], n) => (
                    <div key={label} className="flex h-full flex-1 flex-col justify-end text-center">
                      <span className="num text-sm font-semibold">{v}{p.unit}</span>
                      <span className={`mt-1 block rounded-t-lg transition-[height] duration-1000 ${n === p.bars.length - 1 ? "bg-hs" : "bg-neutral-300"}`} style={{ height: inView ? `${(v / max) * 62}%` : 0 }} />
                      <span className="mt-1.5 text-xs text-muted">{label}</span>
                    </div>
                  ))}
                </div>
                <p className="mt-5 flex items-center gap-1.5 font-semibold text-hs">Open it <ArrowRight size={17} className="transition-transform group-hover:translate-x-1" /></p>
              </div>
            </Link>
          );
        })}
      </div>
      <p className="px-2 pt-2 text-xs text-muted">Measured on synthetic history and neighbourhood tastes.</p>
    </section>
  );
}

/* ------------------------------------------------------------------ honesty */

const TRUTH = [
  { t: "Real", items: ["Bengaluru road network from OpenStreetMap, used for the measured results", "Every decision is computed live, nothing is scripted", "Runs where Traditional wins are shown too"] },
  { t: "Simulated", items: ["Customers, orders, baskets and stock", "Riders and disruptions", "Traditional is a simple baseline, not any company's system"] },
  { t: "Not built yet", items: ["The connection to a company's own system", "A trial with real orders", "A customer test of the proposed price"] },
];

export function Truth() {
  return (
    <section className="mx-auto max-w-7xl px-5 pb-24 sm:px-8">
      <Heading eyebrow="no smoke, no mirrors" title={<>What's <span className="hl">real</span> here.</>}>
        We would rather tell you before you ask.
      </Heading>
      <div className="grid gap-3 md:grid-cols-3">
        {TRUTH.map((c, n) => (
          <Reveal key={c.t} delay={n * 100}>
            <div className="card h-full p-6">
              <h3 className="text-xl font-semibold">{c.t}</h3>
              <ul className="mt-3 space-y-2.5">
                {c.items.map((x) => <li key={x} className="flex gap-2.5 text-fg/75"><span className={`mt-2 h-1.5 w-1.5 shrink-0 rounded-full ${n === 0 ? "bg-hs" : n === 1 ? "bg-tr" : "bg-neutral-400"}`} />{x}</li>)}
              </ul>
            </div>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
