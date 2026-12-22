import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router";
import { ArrowRight, Boxes, PlayCircle, Route, ShoppingBasket, Timer, Zap } from "lucide-react";
import { api } from "../api";
import CityScene from "../components/CityScene";
import { CountUp, Reveal, Tilt, useInView } from "../lib/motion";
import { useDemoOrder } from "../lib/demo";

const FEATURES = [
  { icon: <Boxes />, t: "Store choice", a: "Nearest store with every item", b: "Stock + picking queue + travel" },
  { icon: <Route />, t: "Picking & batching", a: "List order, one bag per trip", b: "Shortest aisle walk, safe batches" },
  { icon: <Zap />, t: "Rider dispatch", a: "First free rider of that store", b: "Joint assignment, any store" },
  { icon: <Timer />, t: "Customer ETA", a: "15 min + 2 min/km", b: "LightGBM on live load" },
];
const delay = (ms: number) => ({ "--d": `${ms}ms` }) as CSSProperties;

/** Measured in this simulator; README "Measured results" and "Disruptions" (clustered evening peak, 40 riders, 5 seeds). */
const MEASURED: { label: string; a: number; b: number; dec: number; unit: string; note: string }[] = [
  { label: "Average delivery", a: 20.0, b: 16.5, dec: 1, unit: " min", note: "all 100 orders" },
  { label: "Delivered on time", a: 57, b: 76, dec: 0, unit: "%", note: "within the 20-min promise" },
  { label: "ETA error at checkout", a: 6.8, b: 1.4, dec: 1, unit: " min", note: "promise vs. actual" },
  { label: "Cost per order", a: 102, b: 86, dec: 0, unit: "", note: "riders, pickers, fuel (₹)" },
];

/** Is the road network up? Worth knowing before a live demo. */
function Health() {
  const [h, setH] = useState<{ routing: string; rainRouting: string; sync: string } | null | "down">(null);
  useEffect(() => { api.health().then(setH).catch(() => setH("down")); }, []);
  if (h === null) return null;
  const ok = h !== "down" && h.routing === "osrm";
  const text = h === "down" ? "API not reachable: run ./dev.sh"
    : ok ? `Live road network${h.rainRouting === "osrm-rain" ? " + rain roads" : ""} · sync: ${h.sync}`
      : "Straight-line travel: start Docker for real roads";
  return (
    <span title="Backend status (GET /api/health)" className={`fade-up hidden items-center gap-1.5 rounded-full border px-3 py-1 text-xs md:flex ${ok ? "border-lime/30 text-lime" : "border-amber-400/40 text-amber-300"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-lime" : "bg-amber-400"}`} />{text}
    </span>
  );
}

function Measured() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <section ref={ref} className={`reveal mt-12 ${inView ? "in" : ""}`}>
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <h2 className="text-xl font-semibold">Measured over a whole evening</h2>
        <p className="text-xs text-white/45">Same 100 orders through both systems · clustered evening peak · 40 riders · average of 5 seeds</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {MEASURED.map((m) => (
          <Tilt key={m.label} className="card p-5" max={8}>
            <p className="text-sm text-white/60">{m.label}</p>
            <p className="num pop mt-2 flex items-baseline gap-2 text-3xl font-semibold">
              <span className="text-xl font-medium whitespace-nowrap text-violet-soft">{m.unit === "" ? "₹" : ""}{inView ? <CountUp value={m.a} decimals={m.dec} duration={1200} /> : 0}<small className="text-sm">{m.unit}</small></span>
              <span className="text-base text-white/40">→</span>
              <span className="whitespace-nowrap text-lime">{m.unit === "" ? "₹" : ""}{inView ? <CountUp value={m.b} decimals={m.dec} duration={1500} /> : 0}<small className="text-lg">{m.unit}</small></span>
            </p>
            <p className="mt-1 text-xs text-white/45">Traditional → HyperSpeed · {m.note}</p>
          </Tilt>
        ))}
      </div>
      <p className="mt-3 text-xs text-white/45">Single orders vary with where you live and who else is ordering: over 30 random pins in an evening rush, HyperSpeed was faster for 27, median 13.6 min sooner.</p>
    </section>
  );
}

export default function Landing() {
  const demo = useDemoOrder();
  return (
    <div className="dark-app relative min-h-full overflow-hidden">
      {/* soft light behind the hero */}
      <div className="pointer-events-none absolute -top-40 right-[-10%] h-[620px] w-[620px] rounded-full bg-lime/10 blur-[120px]" />
      <div className="pointer-events-none absolute top-60 left-[-15%] h-[480px] w-[480px] rounded-full bg-violet/10 blur-[120px]" />

      <header className="relative flex items-center justify-between px-8 py-5">
        <div className="flex items-center gap-2.5">
          <span className="grid h-10 w-10 place-items-center rounded-full bg-white text-black"><Zap size={20} fill="black" /></span>
          <span className="text-xl font-semibold">HyperSpeed</span>
        </div>
        <div className="flex items-center gap-3">
          <Health />
          <Link to="/plan" className="pill border border-line text-white/80 hover:border-white/40 hover:text-white">Plan tomorrow</Link>
          <Link to="/bill" className="pill border border-line text-white/80 hover:border-white/40 hover:text-white">For companies</Link>
          <Link to="/ops" className="pill border border-line text-white/80 hover:border-white/40 hover:text-white">Past runs</Link>
        </div>
      </header>

      <main className="relative mx-auto max-w-6xl px-8 pt-6 pb-16">
        <div className="grid items-center gap-6 lg:grid-cols-[1fr_1.05fr]">
          <section>
            <p className="rise mb-4 inline-flex items-center gap-2 rounded-full border border-line bg-white/[.03] px-3 py-1 text-xs text-white/70">
              <span className="relative h-2 w-2 rounded-full bg-lime"><span className="pulse absolute inset-0 rounded-full text-lime/60" /></span>
              Quick-commerce simulation · Bengaluru road network · 3 dark stores · 40 riders
            </p>
            <h1 className="text-5xl leading-[1.05] font-semibold tracking-tight">
              <span className="rise block" style={delay(60)}>Place an order.</span>
              <span className="rise block" style={delay(140)}>Watch two systems deliver it.</span>
              <span className="rise block bg-gradient-to-r from-lime to-[#e9ffb0] bg-clip-text pb-1 text-transparent" style={delay(220)}>See what changes.</span>
            </h1>
            <p className="rise mt-6 max-w-xl text-lg text-white/65" style={delay(300)}>
              Your order runs through a <b className="text-violet-soft">Traditional</b> setup (nearest store, first free rider, one trip per order)
              and through <b className="text-lime">HyperSpeed</b> (stock- and queue-aware store choice, shortest picking walk, safe batching,
              joint rider assignment, learned ETA). Same city, same orders, same seed: every number is measured by the simulator.
            </p>
            <div className="rise mt-8 flex flex-wrap gap-3" style={delay(380)}>
              <Link to="/shop" className="btn-depth shine group inline-flex items-center gap-2 rounded-full bg-lime px-5 py-3 font-semibold text-black">
                <ShoppingBasket size={18} /> Start shopping <ArrowRight size={18} className="transition-transform group-hover:translate-x-1" />
              </Link>
              <button onClick={demo} title="Fills a 4-item basket and a pin inside the evening rush near Ulsoor, then opens checkout"
                className="inline-flex items-center gap-2 rounded-full border border-lime/40 px-5 py-3 font-semibold text-lime transition hover:border-lime hover:bg-lime/10">
                <PlayCircle size={18} /> Demo order
              </button>
            </div>
            <Link to="/shop?bulk=1" className="rise group mt-4 inline-flex items-center gap-1.5 text-sm font-medium text-white/70 transition hover:text-white" style={delay(420)}>
              Or simulate 100 orders at once <ArrowRight size={14} className="transition-transform group-hover:translate-x-1" />
            </Link>
            <p className="rise mt-3 text-xs text-white/40" style={delay(440)}>Presenting? Press <kbd className="rounded border border-line px-1">P</kbd> for larger text, <kbd className="rounded border border-line px-1">F</kbd> for full screen, <kbd className="rounded border border-line px-1">?</kbd> for all keys.</p>
          </section>
          <section className="rise" style={delay(200)}>
            <CityScene />
          </section>
        </div>

        <Measured />

        <h2 className="mt-12 mb-3 text-xl font-semibold">What each system does differently</h2>
        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map((c, i) => (
            <Reveal key={c.t} delay={i * 90} className="h-full">
              <Tilt className="card h-full p-5" max={10}>
                <div className="pop mb-4 grid h-11 w-11 place-items-center rounded-2xl bg-panel2 text-lime shadow-[0_0_24px_-6px_rgba(198,241,90,.5)]">{c.icon}</div>
                <p className="pop-sm font-semibold">{c.t}</p>
                <p className="mt-3 text-sm text-violet-soft"><span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-violet" />{c.a}</p>
                <p className="mt-1.5 text-sm text-lime"><span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-lime" />{c.b}</p>
              </Tilt>
            </Reveal>
          ))}
        </section>
      </main>
    </div>
  );
}
