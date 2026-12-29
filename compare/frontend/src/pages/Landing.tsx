import { Component, lazy, Suspense, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router";
import { ArrowRight, Bike, PlayCircle, ShoppingBasket } from "lucide-react";
import { api } from "../api";
import Calculator from "../components/Calculator";
import DarkNav from "../components/DarkNav";
import LabTeaser from "../components/LabTeaser";
import LiveSky from "../components/LiveSky";
import WordSwap from "../components/WordSwap";
import { CityTeaser, Beyond, BreakTheCity, Engine, Numbers, Truth } from "../components/Showcase";
import { Reveal, reducedMotion, useInView, CountUp } from "../lib/motion";
import { useDemoOrder } from "../lib/demo";

const PlayScene = lazy(() => import("../components/PlayScene"));
const delay = (ms: number) => ({ "--d": `${ms}ms` }) as CSSProperties;

/** Everyday items people order most, for the headline. Each must read well in "Your … is stuck in traffic". */
const ITEMS = ["dahi", "milk", "bread", "paneer", "butter", "coffee", "cola", "lassi"];

/** The 7 stages; each line is a plain-language version of README "How it works". */
const RACE = [
  { t: "Order placed", a: "Shelf's empty? Huh. Reorder it. See you in 40 minutes.", b: "Saw the rush coming. Milk restocked before it ran out." },
  { t: "Pick a store", a: "Nearest store, obviously. Never mind the 7 bags already waiting.", b: "The store a bit further has no queue. Going there." },
  { t: "Picking", a: "Picks in list order. Aisle 7, aisle 1, back to aisle 7. Cardio.", b: "Shortest walk through the aisles. In and out." },
  { t: "Packing", a: "One bag. One rider. One trip. Every single time.", b: "Up to 3 nearby orders share a trip, only if nobody is delayed much." },
  { t: "Find a rider", a: "Waits for this store's next free rider. Taps foot.", b: "A store with spare riders lends one to the busy store." },
  { t: "On the way", a: "Straight to the customer and hope for the best.", b: "Best stop order on real Bengaluru roads." },
  { t: "Delivered", a: "Promised 15 min + 2 per km. Off by 6.8 min on average.", b: "Promise learned from 17 live signals. Off by 1.4 min." },
];

/** Measured: README "Measured results", clustered evening peak, 40 riders, 5 seeds. */
const RECEIPT: [string, string, string][] = [
  ["Avg delivery time", "20.0 min", "16.5 min"],
  ["Orders on time", "57%", "76%"],
  ["ETA error", "6.8 min", "1.4 min"],
  ["Cost per order", "₹102", "₹86"],
  ["Orders with every item", "98.4%", "99.8%"],
];

const TICKER = ["Promises that hold up", "Out of milk? Offers a real substitute", "Orders about to be late get rescued first", "Pickers stop doing cardio",
  "Riders get their breaks too", "Rain, rider shortage, stock-out: planned for", "Restock before the shelf is empty", "Replans every 15 seconds"];

/* ------------------------------------------------------------------ bits */

function Health() {
  const [h, setH] = useState<{ routing: string; rainRouting: string; sync: string } | null | "down">(null);
  useEffect(() => { api.health().then(setH).catch(() => setH("down")); }, []);
  if (h === null) return null;
  const ok = h !== "down" && h.routing === "osrm";
  const text = h === "down" ? "API offline: run ./dev.sh" : ok ? `Live roads${h.rainRouting === "osrm-rain" ? " + rain" : ""} · ${h.sync}` : "Straight-line travel";
  return (
    <span title="Backend status (GET /api/health)" className={`hidden items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-xs font-medium text-muted md:flex`}>
      <span className={`h-1.5 w-1.5 rounded-full ${ok ? "bg-green-600" : "bg-amber-500"}`} />{text}
    </span>
  );
}

const hasWebGL = () => { try { const c = document.createElement("canvas"); return !!(c.getContext("webgl2") || c.getContext("webgl")); } catch { return false; } };

class SceneBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? null : this.props.children; }
}

/** What the hero story shows at each stage, with the measured result behind it (README, evening peak). */
const USP = [
  { tag: "Packing", big: "Shortest walk", small: "picked on the fastest aisle route" },
  { tag: "Rider matched", big: "Rescues late orders", small: "orders that can still make it go first" },
  { tag: "On the way", big: "−18% time", small: "16.5 min avg, was 20.0" },
  { tag: "Delivered", big: "1.4 min", small: "ETA error, was 6.8" },
];

/** Full-screen hero: the 3D story fills the whole section and the text sits on top of it. */
function Hero({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(true);
  const [stage, setStage] = useState(0);
  const [webgl] = useState(hasWebGL);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setVisible(e.isIntersecting));
    io.observe(el);
    return () => io.disconnect();
  }, []);
  const u = USP[stage];
  return (
    <section ref={ref} className="live-hero relative h-[calc(100svh-96px)] min-h-[1060px] lg:min-h-[660px]">
      <LiveSky hero={ref} visible={visible} />
      {webgl && <SceneBoundary><Suspense fallback={null}><div className="scene-pop absolute inset-0"><PlayScene paused={!visible || reducedMotion()} onStage={setStage} /></div></Suspense></SceneBoundary>}

      <div className="hero-read pointer-events-none absolute inset-0" />
      <div className="pointer-events-none relative z-10 mx-auto h-full max-w-7xl px-5 sm:px-8">
        <div className="pointer-events-auto max-w-xl pt-8 lg:pt-14">{children}</div>
      </div>

      {/* the USP for the stage now playing */}
      <div key={stage} className="usp-slap pointer-events-none absolute bottom-[36%] w-max left-1/2 z-10 -translate-x-1/2 text-center lg:top-[14%] lg:bottom-auto lg:left-[70%]">
        <p className="mb-1 text-sm font-medium text-muted">{u.tag}</p>
        <div className="sticker">
          <span>{u.big}</span><small>{u.small}</small>
        </div>
      </div>

      {/* stage progress */}
      <div className="absolute bottom-3 left-1/2 z-10 flex w-max max-w-[95vw] -translate-x-1/2 flex-wrap justify-center gap-2 lg:left-[70%]">
        {USP.map((x, i) => (
          <span key={x.tag} className={`rounded-full border px-2.5 py-1 text-xs font-medium transition-all duration-300 ${i === stage ? "border-hs bg-hs text-white" : i < stage ? "border-hs/30 bg-white text-hs" : "border-line bg-white text-muted"}`}>
            {i + 1}. {x.tag}
          </span>
        ))}
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ the race (scroll-driven) */
function Race() {
  const wrap = useRef<HTMLDivElement>(null);
  const [p, setP] = useState(0);
  useEffect(() => {
    let raf = 0;
    const on = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const el = wrap.current;
        if (!el) return;
        const r = el.getBoundingClientRect();
        const total = r.height - window.innerHeight;
        setP(Math.min(1, Math.max(0, -r.top / Math.max(1, total))));
      });
    };
    on();
    window.addEventListener("scroll", on, { passive: true });
    window.addEventListener("resize", on);
    return () => { window.removeEventListener("scroll", on); window.removeEventListener("resize", on); cancelAnimationFrame(raf); };
  }, []);
  // SyncDispatch finishes the track; Traditional (20.0 vs 16.5 min) is ~82% of the way when it does
  const hs = Math.min(1, p * 1.15), tr = hs * (16.5 / 20.0);
  const stage = Math.min(RACE.length - 1, Math.floor(hs * RACE.length * 0.999));
  const done = hs >= 1;

  return (
    <section ref={wrap} className="relative h-[320vh]">
      <div className="sticky top-0 flex h-screen flex-col justify-center overflow-hidden px-5 pt-16 sm:px-8">
        <div className="mx-auto w-full max-w-6xl">
          <p className="text-sm font-medium text-hs">keep scrolling, it's a race →</p>
          <h2 className="text-4xl leading-[1.08] font-semibold tracking-tight sm:text-5xl">Same order.<br />Two brains. <span className="hl">One race.</span></h2>

          <div className="track-3d mt-10">
            <div className="track">
              {RACE.map((_, i) => <span key={i} className={`flag ${i <= stage ? "on" : ""}`} style={{ left: `${((i + 1) / RACE.length) * 100}%` }}>{i + 1}</span>)}
              <div className="lane"><div className="racer racer-tr" style={{ left: `max(150px, ${tr * 100}%)` }}><b>Traditional</b><span><Bike size={22} /></span></div></div>
              <div className="lane"><div className="racer racer-hs" style={{ left: `max(150px, ${hs * 100}%)` }}><b>SyncDispatch</b><span><Bike size={22} /></span></div></div>
            </div>
          </div>

          <div className="mt-8 grid gap-4 md:grid-cols-[180px_1fr_1fr]">
            <div className="flex items-center gap-3 md:block">
              <p className="num text-6xl leading-none font-semibold text-hs sm:text-8xl">{String(stage + 1).padStart(2, "0")}</p>
              <p className="text-lg font-semibold">{RACE[stage].t}</p>
            </div>
            <div key={`a${stage}`} className="bubble bubble-tr pop-in"><p className="text-sm font-semibold text-tr-soft">Traditional</p><p className="mt-1 text-lg">{RACE[stage].a}</p></div>
            <div key={`b${stage}`} className="bubble bubble-hs pop-in" style={{ animationDelay: "80ms" }}><p className="text-sm font-semibold text-hs">SyncDispatch</p><p className="mt-1 text-lg">{RACE[stage].b}</p></div>
          </div>
          <p className={`mt-6 text-lg transition-opacity duration-500 ${done ? "opacity-100" : "opacity-0"}`}>
            SyncDispatch wins by <b className="hl">3.5 minutes</b> on average. Traditional is still looking for parking.
          </p>
        </div>
      </div>
    </section>
  );
}

function Receipt() {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`receipt mx-auto w-full max-w-md ${inView ? "print-in" : "opacity-0"}`}>
      <p className="text-center text-lg font-semibold tracking-[.3em]">SYNCDISPATCH</p>
      <p className="text-center text-xs">EVENING PEAK · 100 ORDERS · 40 RIDERS<br />AVERAGE OF 5 RUNS</p>
      <div className="my-4 border-t border-dashed border-neutral-300" />
      <div className="grid grid-cols-[1fr_auto_auto] gap-x-4 gap-y-2 text-sm">
        <span className="text-xs font-bold">ITEM</span><span className="text-right text-xs font-bold">OLD</span><span className="text-right text-xs font-bold">NEW</span>
        {RECEIPT.map(([k, a, b]) => (
          <div key={k} className="contents"><span>{k}</span><span className="text-right line-through decoration-tr decoration-1">{a}</span><span className="text-right font-bold">{b}</span></div>
        ))}
      </div>
      <div className="my-4 border-t border-dashed border-neutral-300" />
      <div className="flex items-baseline justify-between"><span className="font-bold">YOU SAVE / ORDER</span><span className="text-3xl font-bold">₹{inView ? <CountUp value={16} duration={1400} /> : 0}</span></div>
      <div className="flex items-baseline justify-between text-sm"><span>MINUTES SAVED / ORDER</span><span className="font-bold">3.5</span></div>
      <div className="my-4 border-t border-dashed border-neutral-300" />
      <p className="text-center text-xs">*MEASURED IN OUR SIMULATOR ON REAL BENGALURU<br />ROADS. SINGLE ORDERS VARY. THANK YOU, VISIT AGAIN!</p>
      <div className="barcode mt-3 h-10" />
    </div>
  );
}

/* ------------------------------------------------------------------ page */

export default function Landing() {
  const demo = useDemoOrder();
  const toCalc = () => document.getElementById("calculator")?.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth" });

  return (
    <div className="landing relative min-h-full overflow-x-clip text-fg">
      <DarkNav right={<>
        <Health />
        <button onClick={toCalc} className="pill border border-line hover:border-fg/40">Calculator</button>
      </>} />

      {/* ------------------------------------------------ hero */}
      <Hero>
        <div>
          <p className="rise inline-flex items-center gap-2 text-sm font-medium text-muted" style={delay(0)}>
            <span className="h-2 w-2 animate-pulse rounded-full bg-hs" /> Bengaluru · 7:42 PM · peak rush
          </p>
          <h1 className="mt-6 font-display text-[clamp(2.6rem,4.9vw,4.6rem)] leading-[1.02] font-semibold tracking-[-0.035em]">
            <span className="rise block" style={delay(80)}>Your <WordSwap words={ITEMS} /> is</span>
            <span className="rise block" style={delay(160)}>stuck in <span className="squiggle">traffic.</span></span>
            <span className="rise mt-3 block text-[.6em] leading-tight" style={delay(260)}>We fixed the <span className="hl">maths.</span></span>
          </h1>
          <p className="rise mt-5 max-w-md text-lg text-fg/70" style={delay(360)}>
            Same order, same city, two brains. One follows simple rules. The other plans the store, the aisle walk, the bag and the rider
            <i> all at once</i>, and gets there <b className="text-fg">3.5 minutes sooner</b> on an average evening.
          </p>
          <div className="rise mt-8 flex flex-wrap items-center gap-3" style={delay(460)}>
            <button onClick={demo} title="Fills a 4-item basket and a pin inside the evening rush, then opens checkout"
              className="btn-soft group !border-hs !bg-hs !text-white hover:!bg-hs-dim">
              <PlayCircle size={20} /> Watch the race <ArrowRight size={18} className="transition-transform group-hover:translate-x-1" />
            </button>
            <Link to="/shop" className="btn-soft">
              <ShoppingBasket size={20} /> Go shopping
            </Link>
          </div>
          <Link to="/shop?bulk=1" className="rise mt-5 inline-block text-[15px] text-hs underline-offset-4 hover:underline" style={delay(540)}>
            or throw 100 orders at it at once
          </Link>
          <Link to="/city" className="rise mt-2 block w-fit text-[15px] text-hs underline-offset-4 hover:underline" style={delay(600)}>
            or make it rain on the 3D city
          </Link>
        </div>

      </Hero>

      {/* ------------------------------------------------ ticker */}
      <div className="card relative z-10 mx-3 mt-3 overflow-hidden py-4 text-fg/75" aria-hidden>
        <div className="marquee-track flex w-max gap-8 whitespace-nowrap text-[17px] font-medium">
          {[...TICKER, ...TICKER].map((t, i) => <span key={i} className="flex items-center gap-8">{t}<span className="h-1.5 w-1.5 rounded-full bg-hs" /></span>)}
        </div>
      </div>

      <Numbers />

      <CityTeaser />

      <Race />

      <LabTeaser />
      <Engine />
      <BreakTheCity />
      <Beyond />

      {/* ------------------------------------------------ receipts */}
      <section className="relative mx-auto grid max-w-6xl items-center gap-12 px-5 py-24 sm:px-8 lg:grid-cols-2">
        <Reveal>
          <p className="text-sm font-medium text-hs">trust issues? fair.</p>
          <h2 className="text-4xl leading-[1.08] font-semibold tracking-tight sm:text-5xl">Don't trust vibes.<br />Here are the <span className="hl">receipts.</span></h2>
          <p className="mt-5 max-w-md text-lg text-fg/70">
            We ran the same 100 orders through both systems on real Bengaluru roads, five times over. No cherry-picking: when Traditional wins an order,
            the simulator shows it.
          </p>
          <p className="mt-3 max-w-md text-sm text-fg/50">Over 30 random pins in an evening rush, SyncDispatch was faster for 27, median 13.6 min sooner.</p>
        </Reveal>
        <Receipt />
      </section>

      {/* ------------------------------------------------ calculator */}
      <section id="calculator" className="relative mx-auto max-w-7xl scroll-mt-24 px-5 pb-24 sm:px-8">
        <Reveal>
          <p className="text-sm font-medium text-hs">bring your own numbers</p>
          <h2 className="mb-8 text-4xl leading-[1.08] font-semibold tracking-tight sm:text-5xl">Do the maths. <span className="text-fg/60">(We already did.)</span></h2>
          <Calculator />
        </Reveal>
      </section>

      <Truth />

      {/* ------------------------------------------------ CTA */}
      <section className="relative mx-3 overflow-hidden rounded-[18px] bg-hs bg-linear-to-b from-[#4488f7] to-[#2468e8] px-5 py-20 text-center text-white sm:px-8">
        <div className="cta-dots pointer-events-none absolute inset-0" />
        <Reveal>
          <h2 className="relative text-4xl leading-[1.08] font-semibold tracking-tight sm:text-5xl">Go on.<br />Order something.</h2>
          <p className="relative mx-auto mt-5 max-w-lg text-lg text-white">One click fills a basket in the evening rush. Then watch both systems deliver it, stage by stage.</p>
          <div className="relative mt-8 flex flex-wrap justify-center gap-3">
            <button onClick={demo} className="btn-soft">
              <PlayCircle size={20} /> Run the demo order
            </button>
            <Link to="/bill" className="btn-soft !border-white/50 !bg-transparent !text-white hover:!bg-white/10">Pricing for companies <ArrowRight size={18} /></Link>
          </div>
        </Reveal>
      </section>

      <footer className="flex flex-wrap items-center justify-between card m-3 gap-3 px-5 py-6 pr-20 text-xs text-muted sm:pl-8">
        <p>Simulated results with synthetic orders on real roads. They don't by themselves prove real-world performance.</p>
        <p>Presenting? <kbd className="rounded border border-line px-1">P</kbd> bigger text · <kbd className="rounded border border-line px-1">F</kbd> full screen · <kbd className="rounded border border-line px-1">?</kbd> all keys</p>
      </footer>
    </div>
  );
}
