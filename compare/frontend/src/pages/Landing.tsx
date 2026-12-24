import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router";
import { ArrowRight, Boxes, ChevronRight, PlayCircle, Route, Timer, Zap } from "lucide-react";
import GlassNav from "../components/GlassNav";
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
    <span title="Backend status (GET /api/health)" className={`fade-up hidden items-center gap-1.5 rounded-full border px-3 py-1 text-xs md:flex ${ok ? "border-hs/30 text-hs" : "border-amber-400/40 text-amber-700"}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-hs" : "bg-amber-400"}`} />{text}
    </span>
  );
}

function Measured() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <section ref={ref} className={`reveal mt-20 ${inView ? "in" : ""}`}>
      <div className="mb-8 text-center">
        <h2 className="text-[clamp(28px,4vw,44px)] leading-tight font-semibold tracking-[-0.04em]">Measured over a whole evening.</h2>
        <p className="mt-2 text-sm text-fg/50">Same 100 orders through both systems · clustered evening peak · 40 riders · average of 5 seeds</p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {MEASURED.map((m) => (
          <Tilt key={m.label} className="card p-6" max={6}>
            <p className="text-sm text-fg/60">{m.label}</p>
            <p className="num pop mt-2 flex items-baseline gap-2 text-3xl font-semibold">
              <span className="text-xl font-medium whitespace-nowrap text-tr-soft">{m.unit === "" ? "₹" : ""}{inView ? <CountUp value={m.a} decimals={m.dec} duration={1200} /> : 0}<small className="text-sm">{m.unit}</small></span>
              <span className="text-base text-fg/40">→</span>
              <span className="whitespace-nowrap text-hs">{m.unit === "" ? "₹" : ""}{inView ? <CountUp value={m.b} decimals={m.dec} duration={1500} /> : 0}<small className="text-lg">{m.unit}</small></span>
            </p>
            <p className="mt-1 text-xs text-fg/45">Traditional → HyperSpeed · {m.note}</p>
          </Tilt>
        ))}
      </div>
      <p className="mt-4 text-center text-xs text-fg/45">Single orders vary with where you live and who else is ordering: over 30 random pins in an evening rush, HyperSpeed was faster for 27, median 13.6 min sooner.</p>
    </section>
  );
}

export default function Landing() {
  const demo = useDemoOrder();
  return (
    <div className="dark-app relative min-h-full">
      <header className="sticky-glass flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
        <div className="glass flex items-center gap-2 rounded-full py-1.5 pr-4 pl-1.5">
          <span className="grid h-8 w-8 place-items-center rounded-full bg-fg text-white"><Zap size={15} fill="currentColor" /></span>
          <span className="text-[15px] font-semibold tracking-tight">HyperSpeed</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Health />
          <GlassNav links={[{ to: "/plan", label: "Plan tomorrow" }, { to: "/bill", label: "For companies" }, { to: "/ops", label: "Past runs", end: true }]} />
        </div>
      </header>

      <section className="mx-auto max-w-5xl px-5 pt-14 text-center sm:pt-20">
        <p className="hero-in glass mx-auto inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] text-fg/70">
          <span className="relative h-2 w-2 rounded-full bg-hs"><span className="pulse absolute inset-0 rounded-full text-hs/40" /></span>
          Quick-commerce simulation · real Bengaluru roads
        </p>
        <h1 className="hero-in mt-6 text-[clamp(44px,8vw,96px)] leading-[0.98] font-semibold tracking-[-0.05em]" style={delay(80)}>
          Same order.<br /><span className="text-fg/35">Two systems.</span>
        </h1>
        <p className="hero-in mx-auto mt-6 max-w-2xl text-[clamp(17px,1.6vw,21px)] leading-snug text-fg/60" style={delay(180)}>
          Place one order. Watch a <b className="font-medium text-tr-soft">Traditional</b> setup and <b className="font-medium text-hs">HyperSpeed</b> deliver
          it through the same city, the same riders and the same rush, and see every decision that made the difference.
        </p>
        <div className="hero-in mt-9 flex flex-wrap justify-center gap-3" style={delay(280)}>
          <Link to="/shop" className="btn-black">Place an order <ArrowRight size={16} /></Link>
          <button onClick={demo} title="Fills a 4-item basket and a pin inside the evening rush near Ulsoor, then opens checkout" className="btn-soft">
            <PlayCircle size={17} /> Demo order
          </button>
        </div>
        <Link to="/shop?bulk=1" className="hero-in group mt-5 inline-flex items-center gap-1 text-[15px] text-hs hover:underline" style={delay(340)}>
          Or simulate 100 orders at once <ChevronRight size={15} className="transition-transform duration-300 group-hover:translate-x-0.5" />
        </Link>
      </section>

      <main className="relative mx-auto max-w-6xl px-5 pt-14 pb-20 sm:px-8">
        <div className="hero-in relative" style={delay(420)}>
          <div className="glass overflow-hidden rounded-[32px] p-2">
            <div className="overflow-hidden rounded-[26px] bg-white/60"><CityScene /></div>
          </div>
          <div className="float-y glass absolute top-6 left-4 hidden rounded-[20px] px-4 py-3 text-left sm:block">
            <p className="text-[11px] font-medium tracking-wide text-fg/50 uppercase">Average delivery</p>
            <p className="num mt-0.5 text-2xl font-semibold"><span className="text-tr-soft">20.0</span> <span className="text-fg/30">→</span> <span className="text-hs">16.5</span> <span className="text-sm font-normal text-fg/50">min</span></p>
          </div>
          <div className="float-y glass absolute right-4 bottom-6 hidden rounded-[20px] px-4 py-3 text-left sm:block" style={{ animationDelay: "-3s" }}>
            <p className="text-[11px] font-medium tracking-wide text-fg/50 uppercase">On time</p>
            <p className="num mt-0.5 text-2xl font-semibold"><span className="text-tr-soft">57%</span> <span className="text-fg/30">→</span> <span className="text-hs">76%</span></p>
          </div>
        </div>
        <p className="mt-4 text-center text-xs text-fg/40">Presenting? Press <kbd className="rounded-md border border-line bg-white px-1.5">P</kbd> for larger text, <kbd className="rounded-md border border-line bg-white px-1.5">F</kbd> for full screen, <kbd className="rounded-md border border-line bg-white px-1.5">?</kbd> for all keys.</p>

        <Measured />

        <Reveal><h2 className="mt-20 text-center text-[clamp(28px,4vw,44px)] leading-tight font-semibold tracking-[-0.04em]">What each system does differently.</h2></Reveal>
        <section className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {FEATURES.map((c, i) => (
            <Reveal key={c.t} delay={i * 90} className="h-full">
              <Tilt className="card h-full p-6" max={6}>
                <div className="pop mb-5 grid h-11 w-11 place-items-center rounded-full bg-fg text-white">{c.icon}</div>
                <p className="pop-sm text-[17px] font-semibold tracking-tight">{c.t}</p>
                <p className="mt-3 text-sm text-fg/55"><span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-tr" />{c.a}</p>
                <p className="mt-1.5 text-sm text-fg"><span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-hs" />{c.b}</p>
              </Tilt>
            </Reveal>
          ))}
        </section>
      </main>
    </div>
  );
}
