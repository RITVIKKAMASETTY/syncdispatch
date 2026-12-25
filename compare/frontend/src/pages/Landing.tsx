import { useEffect, useState, type CSSProperties } from "react";
import { Link } from "react-router";
import { ArrowRight, Check, ChevronRight, PlayCircle, Zap } from "lucide-react";
import Race from "../components/Race";
import { BatchArt, EtaArt, MatchArt, PickArt, StoreArt } from "../components/BentoArt";
import GlassNav from "../components/GlassNav";
import { api } from "../api";
import CityScene from "../components/CityScene";
import { CountUp, Reveal, Tilt, useInView } from "../lib/motion";
import { useDemoOrder } from "../lib/demo";

const delay = (ms: number) => ({ "--d": `${ms}ms` }) as CSSProperties;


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

const STATS = [
  { v: 16.5, dec: 1, unit: " min", from: "from 20.0 min", label: "Average delivery" },
  { v: 76, dec: 0, unit: "%", from: "from 57%", label: "Delivered on time" },
  { v: 1.4, dec: 1, unit: " min", from: "from 6.8 min", label: "ETA error at checkout" },
  { v: 86, dec: 0, unit: "", pre: "₹", from: "from ₹102", label: "Cost per order" },
];

function StatsBand() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <section ref={ref} className={`reveal mt-24 overflow-hidden band-blue rounded-[40px] px-6 py-14 text-white shadow-[0_30px_80px_-30px_rgba(0,60,160,.55)] sm:px-12 ${inView ? "in" : ""}`}>
      <p className="text-center text-sm font-medium text-white/50">Measured over a whole evening</p>
      <h2 className="mx-auto mt-2 max-w-3xl text-center text-[clamp(30px,4.4vw,52px)] leading-[1.05] font-semibold tracking-[-0.04em]">
        Faster, more on time, <span className="text-[#9cc7ff]">and cheaper per order.</span>
      </h2>
      <div className="mt-12 grid gap-x-6 gap-y-10 sm:grid-cols-2 lg:grid-cols-4">
        {STATS.map((m, i) => (
          <div key={m.label} className="rise border-t border-white/15 pt-5" style={delay(i * 120)}>
            <p className="num text-[clamp(40px,4.6vw,60px)] leading-none font-semibold tracking-[-0.04em] text-white">
              {m.pre}{inView ? <CountUp value={m.v} decimals={m.dec} duration={1400} /> : 0}<span className="text-2xl text-white/55">{m.unit}</span>
            </p>
            <p className="mt-3 text-[15px] font-medium">{m.label}</p>
            <p className="text-sm text-white/55">{m.from} with Traditional</p>
          </div>
        ))}
      </div>
      <p className="mt-10 text-center text-xs text-white/40">Same 100 orders through both systems · clustered evening peak · 40 riders · average of 5 seeds. Over 30 random pins in a rush, HyperSpeed was faster for 27.</p>
    </section>
  );
}

function Bento({ className = "", title, sub, children, d = 0, tint }: { className?: string; title: string; sub: string; children: React.ReactNode; d?: number; tint: string }) {
  return (
    <Reveal delay={d} className={`h-full ${className}`}>
      <Tilt className="card flex h-full flex-col justify-between gap-6 p-7" max={4} style={{ background: tint }}>
        <div>
          <p className="text-[clamp(20px,2vw,26px)] leading-tight font-semibold tracking-[-0.03em]">{title}</p>
          <p className="mt-2 max-w-md text-[15px] text-fg/55">{sub}</p>
        </div>
        <div className="pop">{children}</div>
      </Tilt>
    </Reveal>
  );
}

export default function Landing() {
  const demo = useDemoOrder();
  return (
    <div className="dark-app relative min-h-full overflow-x-clip">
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

      {/* hero */}
      <section className="relative isolate mx-auto max-w-6xl px-5 pt-10 text-center sm:pt-14">
        <div className="aurora" aria-hidden="true"><i /><i /><i /></div>
        <p className="hero-in glass mx-auto inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] text-fg/70">
          <span className="relative h-2 w-2 rounded-full bg-hs"><span className="pulse absolute inset-0 rounded-full text-hs/40" /></span>
          Quick-commerce simulation · real Bengaluru roads
        </p>
        <h1 className="hero-in mt-5 text-[clamp(44px,7.6vw,100px)] leading-[0.95] font-semibold tracking-[-0.055em]" style={delay(80)}>
          Same order.<br /><span className="text-fg/30">Two systems.</span>
        </h1>
        <p className="hero-in mx-auto mt-5 max-w-2xl text-[clamp(17px,1.5vw,20px)] leading-snug text-fg/60" style={delay(180)}>
          Place one order and watch two delivery systems race it through the same city, riders and evening rush. Then see every decision that made the difference.
        </p>
        <div className="hero-in mt-7 flex flex-wrap justify-center gap-3" style={delay(260)}>
          <Link to="/shop" className="btn-black">Place an order <ArrowRight size={16} /></Link>
          <button onClick={demo} title="Fills a 4-item basket and a pin inside the evening rush near Ulsoor, then opens checkout" className="btn-soft">
            <PlayCircle size={17} /> Demo order
          </button>
        </div>
        <div className="hero-in mt-12 text-left" style={delay(380)}><Race /></div>
      </section>

      <main className="relative mx-auto max-w-6xl px-5 pb-24 sm:px-8">
        <StatsBand />

        {/* bento */}
        <Reveal><h2 className="mt-28 text-center text-[clamp(30px,4.4vw,52px)] leading-[1.05] font-semibold tracking-[-0.045em]">Five decisions.<br /><span className="text-fg/30">Each one made better.</span></h2></Reveal>
        <section className="mt-12 grid grid-cols-1 gap-4 md:grid-cols-6">
          <Bento className="md:col-span-4" tint="linear-gradient(160deg,#e3efff 0%,#f4f8ff 70%)" title="Picks the store that can actually serve you." sub="Traditional always uses the nearest store, even when its queue is long. HyperSpeed weighs stock, picking queue, free riders and road time." >
            <StoreArt />
          </Bento>
          <Bento className="md:col-span-2" d={80} tint="linear-gradient(160deg,#e2f6ec 0%,#f5fbf8 70%)" title="The shortest walk." sub="Items picked in aisle order, not list order.">
            <PickArt />
          </Bento>
          <Bento className="md:col-span-2" d={0} tint="linear-gradient(160deg,#ece9ff 0%,#f7f6ff 70%)" title="Up to 3 orders a trip." sub="Nearby orders that fit the promise ride together.">
            <BatchArt />
          </Bento>
          <Bento className="md:col-span-2" d={80} tint="linear-gradient(160deg,#e0f3fb 0%,#f4fafd 70%)" title="Every rider, every order." sub="Matched together, across stores, not first come first served.">
            <MatchArt />
          </Bento>
          <Bento className="md:col-span-2" d={160} tint="linear-gradient(160deg,#ffeedd 0%,#fff8f1 70%)" title="An arrival time you can trust." sub="Average gap between the time shown at checkout and the real arrival.">
            <EtaArt />
          </Bento>
        </section>

        {/* city */}
        <section className="mt-28 grid grid-cols-1 items-center gap-10 lg:grid-cols-[1.1fr_1fr]">
          <Reveal className="order-2 lg:order-1">
            <div className="glass overflow-hidden rounded-[36px] p-2"><div className="overflow-hidden rounded-[30px] bg-white/70"><CityScene /></div></div>
          </Reveal>
          <Reveal className="order-1 lg:order-2" delay={100}>
            <h2 className="text-[clamp(30px,4vw,48px)] leading-[1.05] font-semibold tracking-[-0.045em]">One real city.<br /><span className="text-fg/30">Nothing staged.</span></h2>
            <ul className="mt-6 space-y-4 text-[15px] text-fg/65">
              {[
                ["Real roads", "Bengaluru's road network, with slower roads when it rains."],
                ["Three dark stores, 40 riders", "Stock, pickers and riders are shared by every order in the hour."],
                ["Same seed, both systems", "Every result comes from running both systems on the same orders, never made up."],
              ].map(([t, d]) => (
                <li key={t} className="flex gap-3"><Check size={18} className="mt-0.5 shrink-0 text-hs" /><span><b className="font-semibold text-fg">{t}.</b> {d}</span></li>
              ))}
            </ul>
            <Link to="/shop?bulk=1" className="group mt-7 inline-flex items-center gap-1 text-[15px] text-hs hover:underline">
              Simulate 100 orders at once <ChevronRight size={15} className="transition-transform duration-300 group-hover:translate-x-0.5" />
            </Link>
          </Reveal>
        </section>

        {/* inside the product */}
        <Reveal><h2 className="mt-28 text-center text-[clamp(30px,4.4vw,52px)] leading-[1.05] font-semibold tracking-[-0.045em]">See every decision.<br /><span className="text-fg/30">Live, side by side.</span></h2></Reveal>
        <section className="mt-12 grid grid-cols-1 gap-4 lg:grid-cols-2">
          {[
            { src: "/shots/dashboard.webp", t: "The live dashboard", d: "Both systems on 3D maps of the city: store queues, riders and routes as the evening plays." },
            { src: "/shots/result.webp", t: "Your order, stage by stage", d: "Which store, which rider, which route, and why, for each of the 7 stages." },
          ].map((s, i) => (
            <Reveal key={s.src} delay={i * 100}>
              <Tilt className="card h-full overflow-hidden p-2" max={4}>
                <img src={s.src} alt={s.t} loading="lazy" className="aspect-[16/10] w-full rounded-[18px] object-cover object-top shadow-[0_0_0_1px_rgba(0,0,0,.06)]" />
                <div className="px-4 pt-4 pb-3"><p className="text-lg font-semibold tracking-tight">{s.t}</p><p className="mt-1 text-sm text-fg/55">{s.d}</p></div>
              </Tilt>
            </Reveal>
          ))}
        </section>

        {/* final call */}
        <Reveal>
          <section className="cta-color glass mt-28 rounded-[40px] px-6 py-16 text-center sm:py-20">
            <h2 className="text-[clamp(36px,6vw,76px)] leading-[0.98] font-semibold tracking-[-0.055em]">Try it with<br />your own order.</h2>
            <p className="mx-auto mt-4 max-w-lg text-fg/55">Pick a few groceries, drop a pin anywhere in Bengaluru, and follow it through both systems. Takes about a minute.</p>
            <div className="mt-8 flex flex-wrap justify-center gap-3">
              <Link to="/shop" className="btn-black">Start shopping <ArrowRight size={16} /></Link>
              <button onClick={demo} className="btn-soft"><PlayCircle size={17} /> Demo order</button>
            </div>
            <p className="mt-6 text-xs text-fg/40">Presenting? Press <kbd className="rounded-md border border-line bg-white px-1.5">P</kbd> for larger text, <kbd className="rounded-md border border-line bg-white px-1.5">F</kbd> for full screen, <kbd className="rounded-md border border-line bg-white px-1.5">?</kbd> for all keys.</p>
          </section>
        </Reveal>
      </main>
    </div>
  );
}
