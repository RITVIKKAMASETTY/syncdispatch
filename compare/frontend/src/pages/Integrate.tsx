import { useEffect, useState } from "react";
import { Link } from "react-router";
import { ArrowDown, ArrowRight, BookOpen, Bike, Boxes, Check, Copy, Eye, Loader2, MessageSquare, MonitorSmartphone, Play, ShieldCheck, ShoppingCart, Store, Wrench, Zap } from "lucide-react";
import { api, type Condition } from "../api";
import DarkNav from "../components/DarkNav";
import { Reveal } from "../lib/motion";

const BASKETS = [
  { label: "Breakfast", items: [{ sku: "DY01", qty: 1 }, { sku: "BK01", qty: 1 }, { sku: "DY03", qty: 1 }] },
  { label: "Snacks", items: [{ sku: "SN01", qty: 2 }, { sku: "BV01", qty: 1 }, { sku: "SN03", qty: 1 }] },
  { label: "Big shop", items: [{ sku: "FV02", qty: 1 }, { sku: "FV03", qty: 1 }, { sku: "DY05", qty: 1 }, { sku: "BK05", qty: 1 }, { sku: "BV03", qty: 2 }, { sku: "FV01", qty: 1 }] },
];
const PINS = [
  { label: "Indiranagar", lat: 12.9784, lng: 77.6408 },
  { label: "MG Road", lat: 12.9756, lng: 77.6066 },
  { label: "Jayanagar", lat: 12.9299, lng: 77.5824 },
  { label: "Malleswaram", lat: 13.0035, lng: 77.57 },
];

/* eslint-disable @typescript-eslint/no-explicit-any */
type Decide = any;

export default function Integrate() {
  return (
    <div className="dark-app min-h-full pb-24">
      <DarkNav />
      <main className="mx-auto max-w-6xl px-5 sm:px-8">
        <section className="pt-10 text-center sm:pt-14">
          <p className="hero-in glass mx-auto inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] text-fg/70"><Zap size={13} className="text-hs" /> For engineering teams</p>
          <h1 className="hero-in mt-5 text-[clamp(40px,6.4vw,80px)] leading-[0.98] font-semibold tracking-[-0.05em]" style={{ "--d": "80ms" } as React.CSSProperties}>
            Plugs into what<br /><span className="text-fg/30">you already run.</span>
          </h1>
          <p className="hero-in mx-auto mt-5 max-w-2xl text-[clamp(16px,1.5vw,19px)] text-fg/60" style={{ "--d": "160ms" } as React.CSSProperties}>
            No new app for customers, pickers or riders. SyncDispatch sits behind your order system as one API: an order goes in,
            five decisions come back, and your existing store and rider apps carry them out.
          </p>
          <div className="hero-in mt-8 flex flex-wrap justify-center gap-3" style={{ "--d": "240ms" } as React.CSSProperties}>
            <Link to="/setup" className="btn-black">Set up your stores <ArrowRight size={16} /></Link>
            <a href="#try-it" className="btn-soft">Try the API</a>
          </div>
        </section>

        <Architecture />
        <Rollout />
        <DataContract />
        <Console />
        <Assistant />
      </main>
    </div>
  );
}

/* ---------------------------------------------------------------- how it fits */

function Node({ icon, t, d, tone = "plain" }: { icon: React.ReactNode; t: string; d: string; tone?: "plain" | "hs" }) {
  return (
    <div className={`flex items-center gap-3 rounded-[20px] p-4 ${tone === "hs" ? "bg-hs text-white shadow-[0_20px_40px_-20px_rgba(0,113,227,.7)]" : "card"}`}>
      <span className={`grid h-10 w-10 shrink-0 place-items-center rounded-full ${tone === "hs" ? "bg-white/20" : "bg-fg text-white"}`}>{icon}</span>
      <span className="min-w-0"><b className="block text-[15px] font-semibold tracking-tight">{t}</b><span className={`text-xs ${tone === "hs" ? "text-white/75" : "text-fg/55"}`}>{d}</span></span>
    </div>
  );
}

function Flow({ label, dir = "right" }: { label: string; dir?: "right" | "down" }) {
  return (
    <div className={`flow flex items-center justify-center gap-2 text-[11px] font-medium text-fg/50 ${dir === "down" ? "flex-col py-1" : "lg:flex-col"}`}>
      <span className="flow-line relative block h-8 w-[2px] overflow-hidden rounded-full bg-fg/10 lg:h-[2px] lg:w-16"><i /></span>
      <span className="text-center whitespace-nowrap">{label}</span>
    </div>
  );
}

function Architecture() {
  return (
    <Reveal>
      <section className="mt-16">
        <h2 className="text-center text-[clamp(26px,3.6vw,40px)] font-semibold tracking-[-0.04em]">Where it sits</h2>
        <p className="mt-2 text-center text-sm text-fg/55">Your systems stay. SyncDispatch only decides; your apps still do the work.</p>
        <div className="glass mt-8 grid items-center gap-3 rounded-[36px] p-5 sm:p-7 lg:grid-cols-[1fr_auto_1.1fr_auto_1fr]">
          <div className="space-y-3">
            <p className="px-1 text-xs font-semibold tracking-wide text-fg/45 uppercase">Your systems, unchanged</p>
            <Node icon={<ShoppingCart size={18} />} t="Customer app" d="Takes the order and payment" />
            <Node icon={<Boxes size={18} />} t="Order system / ERP" d="Orders, stock per store" />
          </div>
          <Flow label="order + stock + rider GPS" />
          <div className="space-y-3">
            <Node tone="hs" icon={<Zap size={18} fill="currentColor" />} t="SyncDispatch decision API" d="POST /api/v1/decide · one call per order" />
            <div className="grid grid-cols-5 gap-1.5 text-center text-[10.5px] font-medium text-fg/60">
              {["Store", "Pick list", "Batch", "Rider", "ETA"].map((x) => <span key={x} className="rounded-full bg-white/80 px-1 py-1 shadow-[0_0_0_1px_rgba(0,0,0,.05)]">{x}</span>)}
            </div>
          </div>
          <Flow label="decisions + events" />
          <div className="space-y-3">
            <p className="px-1 text-xs font-semibold tracking-wide text-fg/45 uppercase">Your apps carry it out</p>
            <Node icon={<Store size={18} />} t="Store / picker app" d="Gets the pick list in aisle order" />
            <Node icon={<Bike size={18} />} t="Rider app" d="Gets the assignment and the stop order" />
            <Node icon={<MonitorSmartphone size={18} />} t="Customer app" d="Shows the ETA and a live link" />
          </div>
        </div>
      </section>
    </Reveal>
  );
}

/* ---------------------------------------------------------------- rollout */

function Rollout() {
  const steps = [
    { icon: <Eye size={18} />, n: "1", t: "Shadow", w: "Week 1", d: "We get a read-only copy of orders, stock and rider positions. SyncDispatch decides in parallel and nothing changes in your operation. You get a side-by-side report.", tint: "linear-gradient(160deg,#e3efff,#f6f9ff 70%)" },
    { icon: <ShieldCheck size={18} />, n: "2", t: "Advisory", w: "Week 2", d: "Decisions show up as suggestions in your dispatcher and store screens. People accept or override, and every override is logged for review.", tint: "linear-gradient(160deg,#ece9ff,#f8f7ff 70%)" },
    { icon: <Play size={18} />, n: "3", t: "Autopilot", w: "Weeks 3–4, then store by store", d: "Decisions go straight to the rider and picker apps: the picking walk and ETA first, then store choice and riders. Each store can switch back to its old rules with one setting.", tint: "linear-gradient(160deg,#e2f6ec,#f6fbf8 70%)" },
  ];
  return (
    <section className="mt-24">
      <Reveal><h2 className="text-center text-[clamp(26px,3.6vw,40px)] font-semibold tracking-[-0.04em]">Rolled out in three steps.<br /><span className="text-fg/30">Nothing changes until you choose.</span></h2></Reveal>
      <div className="mt-10 grid gap-4 md:grid-cols-3">
        {steps.map((s, i) => (
          <Reveal key={s.t} delay={i * 100} className="h-full">
            <div className="card tint-card h-full p-6" style={{ background: s.tint }}>
              <div className="flex items-center justify-between">
                <span className="grid h-10 w-10 place-items-center rounded-full bg-fg text-white">{s.icon}</span>
                <span className="text-xs font-medium text-fg/50">{s.w}</span>
              </div>
              <p className="mt-5 text-[22px] font-semibold tracking-[-0.03em]"><span className="text-fg/30">{s.n}.</span> {s.t}</p>
              <p className="mt-2 text-sm text-fg/60">{s.d}</p>
            </div>
          </Reveal>
        ))}
      </div>
      <p className="mt-6 text-center text-sm text-fg/60">
        The setup gives you this plan with dates, for the stores you pick. <Link to="/setup?step=plan" className="font-medium text-hs hover:underline">Make your plan</Link>
      </p>
    </section>
  );
}

/* ---------------------------------------------------------------- what goes in, what comes out */

function DataContract() {
  const inRows = [
    ["Order", "id, items and quantities, delivery pin, time", "Order system"],
    ["Stock", "units per item per store", "ERP / warehouse system"],
    ["Riders", "position, status, home store", "Rider app GPS"],
    ["Stores", "pickers on shift, opening hours", "Store roster"],
  ];
  const outRows = [
    ["Store", "which store packs it, and why", "Order system"],
    ["Pick list", "items in shortest aisle order", "Picker app"],
    ["Batch", "which orders ride together", "Dispatcher"],
    ["Rider + route", "who carries it, stop order", "Rider app"],
    ["ETA", "arrival time to show at checkout", "Customer app"],
  ];
  const Table = ({ title, rows, head }: { title: string; rows: string[][]; head: string }) => (
    <div className="card overflow-hidden p-0">
      <p className="border-b px-5 py-4 text-[15px] font-semibold tracking-tight">{title}</p>
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-fg/45"><th className="px-5 py-2 font-medium">Data</th><th className="py-2 font-medium">Fields</th><th className="px-5 py-2 font-medium">{head}</th></tr></thead>
        <tbody>{rows.map(([a, b, c]) => <tr key={a} className="border-t"><td className="px-5 py-2.5 font-medium">{a}</td><td className="py-2.5 text-fg/60">{b}</td><td className="px-5 py-2.5 text-fg/60">{c}</td></tr>)}</tbody>
      </table>
    </div>
  );
  return (
    <section className="mt-24">
      <Reveal><h2 className="text-center text-[clamp(26px,3.6vw,40px)] font-semibold tracking-[-0.04em]">What goes in, what comes out.</h2></Reveal>
      <Reveal delay={80}>
        <div className="mt-10 grid gap-4 lg:grid-cols-2">
          <Table title="You send" rows={inRows} head="Usually from" />
          <Table title="You get back" rows={outRows} head="Goes to" />
        </div>
      </Reveal>
    </section>
  );
}

/* ---------------------------------------------------------------- live console */

function Console() {
  const [basket, setBasket] = useState(0);
  const [pin, setPin] = useState(0);
  const [city, setCity] = useState<"rush" | "quiet">("rush");
  const [res, setRes] = useState<Decide | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const body = { order_id: "ACME-1042", items: BASKETS[basket].items, lat: PINS[pin].lat, lng: PINS[pin].lng, city };
  const curl = `curl -X POST ${location.origin}/api/v1/decide \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(body)}'`;

  const send = async () => {
    setBusy(true); setErr(null); setRes(null);
    try { setRes(await api.decide(body)); } catch (e) { setErr(String((e as Error).message ?? e)); } finally { setBusy(false); }
  };
  const d = res?.decisions;
  const out = res?.outcome;

  return (
    <section id="try-it" className="mt-24 scroll-mt-header">
      <Reveal>
        <h2 className="text-center text-[clamp(26px,3.6vw,40px)] font-semibold tracking-[-0.04em]">Try the API.<br /><span className="text-fg/30">Real engine, real decisions.</span></h2>
        <p className="mx-auto mt-3 max-w-2xl text-center text-sm text-fg/55">Each request runs the same simulator as the rest of the app on Bengaluru's roads: your order, plus 60 others in the same hour if the city is busy. Nothing here is canned.</p>
      </Reveal>
      <div className="mt-10 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
        <div className="card min-w-0 space-y-5 p-6">
          <Choice label="Basket" opts={BASKETS.map((b) => b.label)} v={basket} set={setBasket} />
          <Choice label="Deliver to" opts={PINS.map((p) => p.label)} v={pin} set={setPin} />
          <Choice label="City" opts={["Busy hour", "Quiet"]} v={city === "rush" ? 0 : 1} set={(i) => setCity(i === 0 ? "rush" : "quiet")} />
          <div className="relative">
            <pre className="rounded-[16px] bg-fg p-4 pr-12 text-[12px] leading-relaxed break-all whitespace-pre-wrap text-white/85"><code>{curl}</code></pre>
            <button onClick={() => { navigator.clipboard?.writeText(curl); setCopied(true); setTimeout(() => setCopied(false), 1400); }}
              className="absolute top-2.5 right-2.5 grid h-8 w-8 place-items-center rounded-full bg-white/10 text-white/80 hover:bg-white/20" aria-label="Copy">
              {copied ? <Check size={14} /> : <Copy size={14} />}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button onClick={send} disabled={busy} className="btn-black disabled:opacity-60">
              {busy ? <Loader2 size={16} className="animate-spin" /> : <ArrowRight size={16} />} {busy ? "Running the engine…" : "Send request"}
            </button>
            <a href="/api/docs" target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 text-sm text-hs hover:underline"><BookOpen size={15} /> Full API reference</a>
          </div>
          {err && <p className="rounded-2xl bg-red-50 px-3 py-2 text-sm text-red-700">{err}</p>}
        </div>

        <div className="card min-h-[420px] min-w-0 p-6">
          {!res && !busy && <div className="grid h-full place-items-center text-center text-sm text-fg/45"><div><ArrowDown className="mx-auto mb-2 lg:-rotate-90" size={18} />Send a request to see what comes back.</div></div>}
          {busy && <div className="space-y-3">{[0, 1, 2, 3].map((i) => <div key={i} className="h-16 animate-pulse rounded-[16px] bg-fg/5" style={{ animationDelay: `${i * 120}ms` }} />)}</div>}
          {res && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="text-[15px] font-semibold tracking-tight">Response for {res.orderId} · placed {res.placedAt}</p>
                <span className="text-xs text-fg/45">engine {res.engineMs} ms</span>
              </div>
              <Result i={0} k="Store" v={`${d.store.name} (${d.store.id})`} s={d.store.reason} />
              <Result i={1} k="Pick list" v={d.picking.sequence?.join(" → ")} s={d.picking.walkM != null ? `${Math.round(d.picking.walkM)} m walk, against ${Math.round(d.picking.listOrderWalkM)} m in list order` : ""} />
              <Result i={2} k="Batch" v={d.batch.orders.length > 1 ? `${d.batch.orders.length} orders together` : "Rides alone"} s={d.batch.orders.length > 1 ? d.batch.orders.join(", ") : "No nearby order fit the promise"} />
              <Result i={3} k="Rider" v={d.rider.id} s={d.rider.reason} />
              <Result i={4} k="ETA shown at checkout" v={`${d.eta.promisedAt} · ${d.eta.minutes} min`} s={`Delivered in ${out.hyperspeed.deliveredMin} min. Traditional, same order: ${out.traditional.deliveredMin} min.`} />
              <details className="rise rounded-[16px] bg-fg/[.03] p-3 text-sm" style={{ "--d": "520ms" } as React.CSSProperties}>
                <summary className="cursor-pointer font-medium">Events your apps would receive ({res.events.length})</summary>
                <ol className="mt-2 space-y-1.5">
                  {res.events.map((e: { at: string; type: string; text: string }, i: number) => (
                    <li key={i} className="flex gap-2 text-xs"><span className="num shrink-0 text-fg/45">{e.at}</span><code className="shrink-0 rounded bg-white px-1.5 text-[10.5px] text-hs">{e.type}</code><span className="text-fg/65">{e.text}</span></li>
                  ))}
                </ol>
              </details>
              <details className="rise rounded-[16px] bg-fg/[.03] p-3 text-sm" style={{ "--d": "600ms" } as React.CSSProperties}>
                <summary className="cursor-pointer font-medium">Raw JSON</summary>
                <pre className="mt-2 max-h-72 overflow-auto text-[11px] leading-relaxed text-fg/70">{JSON.stringify(res, null, 2)}</pre>
              </details>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

function Choice({ label, opts, v, set }: { label: string; opts: string[]; v: number; set: (i: number) => void }) {
  return (
    <div>
      <p className="mb-2 text-xs font-medium text-fg/50">{label}</p>
      <div className="flex flex-wrap gap-1.5">
        {opts.map((o, i) => (
          <button key={o} onClick={() => set(i)} aria-pressed={v === i}
            className={`rounded-full px-3.5 py-1.5 text-sm transition-all duration-300 ${v === i ? "bg-fg text-white" : "bg-white text-fg/70 shadow-[0_0_0_1px_rgba(0,0,0,.06)] hover:text-fg"}`}>{o}</button>
        ))}
      </div>
    </div>
  );
}

function Result({ i, k, v, s }: { i: number; k: string; v: string; s: string }) {
  return (
    <div className="rise rounded-[16px] bg-white p-3.5 shadow-[0_0_0_1px_rgba(0,0,0,.05)]" style={{ "--d": `${i * 90}ms` } as React.CSSProperties}>
      <p className="text-[11px] font-medium tracking-wide text-fg/45 uppercase">{k}</p>
      <p className="mt-0.5 text-[15px] font-semibold tracking-tight">{v}</p>
      {s && <p className="mt-0.5 text-xs text-fg/55">{s}</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- MCP: the same engine from an AI assistant */

const MCP_TOOLS = [
  { name: "run_stress_test", d: "Rush hour, rain, rider shortage or stock-out, both systems side by side, with one order told both ways.", q: "What do we do differently when riders log off?" },
  { name: "simulate_what_if", d: "Your own hour: orders, riders, rain, riders off at a store, a stock-out.", q: "120 orders and only 26 riders in the rain: how bad is it?" },
  { name: "plan_tomorrow", d: "Riders and pickers per store and hour from the forecast; can check the peak in the simulator.", q: "How many riders does Ulsoor need at 9 pm tomorrow?" },
  { name: "stock_plan_tomorrow", d: "Items most likely to run out per store tonight, and the van moves to make first.", q: "What will run out at Ulsoor tonight?" },
  { name: "quote_price", d: "Monthly price from the measured saving per order, both plans, with GST.", q: "What would 12 stores at 900 orders a day pay?" },
];
const MCP_JSON = `{
  "mcpServers": {
    "syncdispatch": {
      "command": "sh",
      "args": ["-c", "cd mcp_server && exec ../.venv/bin/python -m syncdispatch_mcp stdio"]
    }
  }
}`;

function Assistant() {
  const [c, setC] = useState<Condition | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => { api.condition("rain", 42).then(setC).catch(() => setC(null)); }, []);
  const t = c?.policies.TRADITIONAL.window, h = c?.policies.HYPERSPEED.window;
  const rows: [string, number | undefined, number | undefined, string][] = [
    ["Average delivery", t?.avgMin, h?.avgMin, "min"],
    ["On time", t?.onTimePct, h?.onTimePct, "%"],
    ["ETA error", t?.etaErrMin, h?.etaErrMin, "min"],
  ];
  return (
    <section className="mt-24">
      <Reveal>
        <h2 className="text-center text-[clamp(26px,3.6vw,40px)] font-semibold tracking-[-0.04em]">Ask it from your AI assistant.<br /><span className="text-fg/30">Same engine, in plain words.</span></h2>
        <p className="mx-auto mt-3 max-w-2xl text-center text-sm text-fg/55">An MCP server lets Claude, or any MCP client, call the simulator. The what-if tools are read-only and need nothing but this app running. Answers come from real runs and are labelled as simulation results.</p>
      </Reveal>
      <div className="mt-10 grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="card min-w-0 p-0">
          <p className="flex items-center gap-2 border-b px-5 py-4 text-[15px] font-semibold tracking-tight"><Wrench size={15} /> Five what-if tools</p>
          <ul>
            {MCP_TOOLS.map((x) => (
              <li key={x.name} className="border-t px-5 py-3 first:border-t-0">
                <code className="text-[12.5px] font-semibold text-hs">{x.name}</code>
                <p className="mt-0.5 text-sm text-fg/65">{x.d}</p>
                <p className="mt-1 text-xs text-fg/45">“{x.q}”</p>
              </li>
            ))}
          </ul>
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <div className="card min-w-0 space-y-3 p-5">
            <p className="flex items-center gap-2 text-xs font-medium text-fg/50"><MessageSquare size={13} /> Example</p>
            <p className="ml-auto w-fit max-w-[85%] rounded-[18px] rounded-br-md bg-fg px-4 py-2.5 text-sm text-white">What happens to tonight’s deliveries if it rains?</p>
            <div className="max-w-[92%] rounded-[18px] rounded-bl-md bg-fg/[.04] px-4 py-3 text-sm">
              <code className="rounded bg-white px-1.5 py-0.5 text-[11px] text-hs shadow-[0_0_0_1px_rgba(0,0,0,.05)]">run_stress_test(case="rain")</code>
              {c ? (
                <>
                  <table className="mt-3 w-full text-[13px]">
                    <thead><tr className="text-left text-[11px] text-fg/45"><th className="pb-1 font-medium" /><th className="pb-1 font-medium">Traditional</th><th className="pb-1 font-medium">SyncDispatch</th></tr></thead>
                    <tbody>{rows.map(([k, a, b, u]) => (
                      <tr key={k} className="border-t border-fg/5"><td className="py-1.5 text-fg/60">{k}</td><td className="num py-1.5">{a?.toFixed(1)} {u}</td><td className="num py-1.5 font-semibold">{b?.toFixed(1)} {u}</td></tr>
                    ))}</tbody>
                  </table>
                  <p className="mt-2 text-xs text-fg/50">Orders placed during the rain, min {c.window[0]}–{c.window[1]}, same orders and riders for both. Simulated hour, seed 42.</p>
                  <Link to="/story/rain" className="mt-2 inline-flex items-center gap-1 text-xs font-medium text-hs hover:underline">Watch it as a story <ArrowRight size={12} /></Link>
                </>
              ) : <div className="mt-3 h-24 animate-pulse rounded-[12px] bg-fg/5" />}
            </div>
          </div>
          <div className="card min-w-0 p-5">
            <p className="text-xs font-medium text-fg/50">Connect Claude Code: <code>.mcp.json</code> in the repository root</p>
            <div className="relative mt-2">
              <pre className="rounded-[16px] bg-fg p-4 pr-12 text-[12px] leading-relaxed whitespace-pre-wrap text-white/85"><code>{MCP_JSON}</code></pre>
              <button onClick={() => { navigator.clipboard?.writeText(MCP_JSON); setCopied(true); setTimeout(() => setCopied(false), 1400); }}
                className="absolute top-2.5 right-2.5 grid h-8 w-8 place-items-center rounded-full bg-white/10 text-white/80 hover:bg-white/20" aria-label="Copy">
                {copied ? <Check size={14} /> : <Copy size={14} />}
              </button>
            </div>
            <p className="mt-2 text-xs text-fg/50">stdio needs no token. For a networked client, run the HTTP server with a bearer token (see mcp_server/README.md).</p>
          </div>
        </div>
      </div>
    </section>
  );
}
