import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ArrowRight, Bike, CloudRain, CloudSun, Dices, Layers, LoaderCircle, MapPin, PackageX, Truck, UserX, Video, type LucideIcon } from "lucide-react";
import { api, loadRun } from "../api";
import City3D, { LENT, type View } from "../components/City3D";
import DarkNav from "../components/DarkNav";
import { activeAt, raining } from "../components/Disruptions";
import Loading from "../components/Loading";
import PlaybackBar from "../components/PlaybackBar";
import { clock } from "../lib/format";
import { usePlayback } from "../lib/playback";
import { liveKpis, runEnd } from "../lib/sim";
import { HS, TR, YOU } from "../theme";
import { POLICIES, type DisruptionType, type Policy, type Run, type SimEvent } from "../types";

interface Change { type: DisruptionType; start_min: number; end_min: number }
interface Setup { seed: number; count: number; changes: Change[] }

const NAME: Record<Policy, string> = { TRADITIONAL: "Traditional", HYPERSPEED: "SyncDispatch" };
const PRESETS: { name: string; changes: Change[] }[] = [
  { name: "Clear evening", changes: [] },
  { name: "Passing shower", changes: [{ type: "rain", start_min: 15, end_min: 30 }] },
  { name: "Storm at rush hour", changes: [{ type: "rain", start_min: 12, end_min: 60 }] },
  { name: "Everything at once", changes: [{ type: "stockout", start_min: 10, end_min: 60 }, { type: "rain", start_min: 15, end_min: 50 }, { type: "riders", start_min: 20, end_min: 55 }] },
];
const START = 18 * 60;   // open a few minutes in, when the streets are already busy

/** Asks the real engine for this evening. The same evening is only worked out once per browser tab. */
async function simulate(s: Setup): Promise<Run> {
  const key = `city:${JSON.stringify(s)}`, known = sessionStorage.getItem(key);
  if (known) try { return await loadRun(known); } catch { sessionStorage.removeItem(key); }
  const r = await api.createRun({ seed: s.seed, order_count: s.count, riders: Math.max(24, Math.round(s.count * 0.4)), demand: "peak", distribution: "clustered", disruptions: s.changes });
  sessionStorage.setItem(key, r.runId);
  return loadRun(r.runId);
}

const OPS: { key: string; name: string; icon: LucideIcon; color: string; test: (e: SimEvent, run: Run) => boolean }[] = [
  { key: "batch", name: "Shared trips", icon: Layers, color: HS, test: (e) => e.type === "BATCH_CREATED" },
  { key: "lent", name: "Riders lent between stores", icon: Bike, color: LENT, test: (e, run) => e.type === "RIDER_ASSIGNED" && !!e.orderId && !!run.policies[e.policy].orders[e.orderId]?.stages.RIDER_ASSIGNED?.crossStore },
  { key: "move", name: "Riders sent ahead", icon: MapPin, color: YOU, test: (e) => e.type === "REPOSITION" },
  { key: "van", name: "Stock vans", icon: Truck, color: "#b98300", test: (e) => e.type === "TRANSFER_PLANNED" || e.type === "RESTOCK_PLANNED" },
];

const Choice = ({ on, onClick, children, disabled }: { on: boolean; onClick: () => void; children: ReactNode; disabled?: boolean }) => (
  <button onClick={onClick} disabled={disabled} aria-pressed={on} className={`pill !px-3 !py-1.5 disabled:opacity-50 ${on ? "bg-hs text-white !bg-hs" : ""}`}>{children}</button>
);

export default function City() {
  const [setup, setSetup] = useState<Setup>({ seed: 42, count: 100, changes: [] });
  const [run, setRun] = useState<Run | null>(null);
  const [before, setBefore] = useState<Run | null>(null);
  const [busy, setBusy] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [policy, setPolicy] = useState<Policy>("HYPERSPEED");
  const [view, setView] = useState<View>({ mode: "city" });
  const [ride, setRide] = useState<string | null>(null);
  const pb = usePlayback(0, run ? runEnd(run) : 3600, 15);
  const latest = useRef(0);

  /** Works out `next`, then carries on from `at`. `compare` keeps the old hour to show what the change did. */
  const go = async (next: Setup, at: number, compare: boolean) => {
    const ticket = ++latest.current;
    setBusy(true); setErr(null); pb.setPlaying(false);
    try {
      const r = await simulate(next);
      if (ticket !== latest.current) return;
      setBefore(compare ? run : null); setRun(r); setSetup(next);
      pb.seek(at); pb.setPlaying(true);
      const change = next.changes[next.changes.length - 1];
      if (compare && next.changes.length > setup.changes.length && change.type !== "rain") {
        const s = r.world.stores.find((x) => x.id === r.disruptions?.find((d) => d.type === change.type)?.store);
        if (s) setView({ mode: "spot", lat: s.lat, lng: s.lng });
      }
    } catch (e) { if (ticket === latest.current) setErr((e as Error).message); }
    if (ticket === latest.current) setBusy(false);
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { go(setup, START, false); return () => { latest.current++; }; }, []);

  const minute = Math.ceil(pb.t / 60);
  const toggle = (type: DisruptionType) => {
    const i = setup.changes.findIndex((c) => c.type === type && c.start_min * 60 <= pb.t && pb.t < c.end_min * 60);
    const changes = i >= 0
      ? setup.changes.map((c, k) => (k === i ? { ...c, end_min: Math.max(c.start_min + 1, minute) } : c))
      : [...setup.changes.filter((c) => !(c.type === type && c.start_min * 60 > pb.t)), { type, start_min: minute, end_min: 60 }];
    go({ ...setup, changes }, Math.max(pb.t, minute * 60), true);
  };

  const ops = useMemo(() => (run ? run.policies[policy].events.flatMap((e) => { const op = OPS.find((o) => o.test(e, run)); return op ? [{ e, op }] : []; }) : []), [run, policy]);
  if (!run) return <><DarkNav /><Loading error={err} /></>;

  const now = activeAt(run, pb.t), wet = raining(run, pb.t);
  const past = ops.filter((o) => o.e.t <= pb.t);
  const live = POLICIES.map((p) => liveKpis(run, run.policies[p], pb.t));
  const kpi = (r: Run, p: Policy, k: string) => Number(r.policies[p].kpis[k]);
  const named = (text: string) => run.world.stores.reduce((s, x) => s.replace(new RegExp(`\\b${x.id}\\b`, "g"), x.name), text);
  const place = (e: SimEvent) => {
    const at = run.world.stores.find((s) => s.id === e.meta?.store) ?? run.orders.find((o) => o.id === (e.orderId ?? e.meta?.orders?.[0]));
    if (at) setView({ mode: "spot", lat: at.lat, lng: at.lng });
  };
  const switches: { type: DisruptionType; icon: LucideIcon; start: string; stop: string }[] = [
    { type: "rain", icon: CloudRain, start: "Make it rain", stop: "Stop the rain" },
    { type: "riders", icon: UserX, start: "Send riders home", stop: "Bring riders back" },
    { type: "stockout", icon: PackageX, start: "Empty the shelves", stop: "End the stock-out" },
  ];
  const showing = "text-xs font-semibold text-muted";

  return (
    <div className="min-h-full pb-3">
      <DarkNav tight right={
        <div className="flex gap-1" role="group" aria-label="System shown in 3D">
          {POLICIES.map((p) => (
            <button key={p} onClick={() => setPolicy(p)} aria-pressed={policy === p} className="pill !px-3 !py-1.5"
              style={policy === p ? { background: p === "HYPERSPEED" ? HS : "#b85f06", color: "#fff" } : undefined}>{NAME[p]}</button>
          ))}
        </div>} />

      <div className="grid gap-3 px-3 pt-3 lg:grid-cols-[minmax(0,1fr)_330px]">
        <div className="min-w-0 space-y-3">
          <div className="card relative isolate h-[56dvh] min-h-[340px] overflow-hidden lg:h-[calc(100dvh-210px)] lg:min-h-[460px]">
            <City3D run={run} policy={policy} pb={pb} view={view} onRide={setRide} />
            <div className="pointer-events-none absolute inset-x-3 top-3 z-10 flex flex-wrap items-start justify-between gap-2">
              <span className="tile flex items-center gap-2 px-3 py-1.5 text-sm font-semibold" aria-live="polite">
                {wet ? <CloudRain size={17} className="text-hs" /> : <CloudSun size={17} className="text-tr" />}
                {wet ? "Heavy rain · roads at 20 km/h or less" : "Dry roads"}{now.filter((d) => d.type !== "rain").map((d) => ` · ${d.label}`).join("")}
              </span>
              {view.mode === "ride" && ride && <span className="tile px-3 py-1.5 text-sm font-semibold">{ride}</span>}
            </div>
            <div className="absolute inset-x-3 bottom-3 z-10 flex flex-wrap gap-1.5">
              <Choice on={view.mode === "city"} onClick={() => setView({ mode: "city" })}>Whole city</Choice>
              <Choice on={view.mode === "ride"} onClick={() => setView({ mode: "ride" })}><span className="flex items-center gap-1.5"><Video size={14} /> Ride along</span></Choice>
              {run.world.stores.map((s) => (
                <Choice key={s.id} on={view.mode === "spot" && view.lat === s.lat && view.lng === s.lng} onClick={() => setView({ mode: "spot", lat: s.lat, lng: s.lng })}>{s.name}</Choice>
              ))}
            </div>
            {busy && (
              <div className="absolute inset-0 z-20 grid place-items-center bg-fg/10">
                <span className="tile flex items-center gap-2 px-4 py-2.5 font-semibold" role="status"><LoaderCircle size={18} className="animate-spin text-hs" /> Both systems are re-planning the hour</span>
              </div>
            )}
          </div>
          <PlaybackBar pb={pb} speeds={[5, 15, 30, 60]} />
          <div className="flex flex-wrap gap-x-4 gap-y-1.5 px-2 text-xs text-muted">
            {[[YOU, "Customer waiting (taller = longer)"], ["#dc3d3d", "Late"], [policy === "HYPERSPEED" ? HS : TR, "Rider and route"], ...(policy === "HYPERSPEED" ? [[LENT, "Rider lent to another store"]] : []), ["#d9a066", "Packed bag"], ["#5d6b82", "Order still inside"], ["#f2c14e", "Van moving stock between stores"], ["#ffffff", "Van restocking a store"]].map(([c, l]) => (
              <span key={l} className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] ring-1 ring-black/10" style={{ background: c }} />{l}</span>
            ))}
            <span>Drag to turn, Ctrl + scroll or pinch to zoom.</span>
          </div>
        </div>

        <aside className="space-y-3">
          <section className="card p-4">
            <h1 className="text-xl">Break the evening</h1>
            <p className="mt-1 text-sm text-muted">Change something mid-rush. Both systems re-plan from that minute, facing the same trouble.</p>
            <div className="mt-3 grid gap-2">
              {switches.map(({ type, icon: Icon, start, stop }) => {
                const on = now.some((d) => d.type === type);
                return (
                  <button key={type} onClick={() => toggle(type)} disabled={busy || (!on && (minute > 58 || setup.changes.length >= 6))} aria-pressed={on}
                    className={`btn-soft w-full disabled:opacity-50 ${on ? "!border-hs !bg-hs !text-white" : ""}`}>
                    <Icon size={18} /> {on ? stop : start}
                  </button>
                );
              })}
            </div>
            {minute > 58 && <p className="mt-2 text-xs text-muted">The hour of orders is over. Rewind to change something.</p>}
            {err && <p role="alert" className="mt-2 text-sm text-red-600">Could not re-plan: {err}</p>}
            <p className={`mt-4 ${showing}`}>Start a different evening</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {PRESETS.map((p) => <Choice key={p.name} disabled={busy} on={JSON.stringify(p.changes) === JSON.stringify(setup.changes)} onClick={() => go({ ...setup, changes: p.changes }, START, false)}>{p.name}</Choice>)}
            </div>
            <p className={`mt-4 ${showing}`}>Orders in the hour</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {[50, 100, 200].map((n) => <Choice key={n} disabled={busy} on={setup.count === n} onClick={() => go({ ...setup, count: n }, START, false)}>{n}</Choice>)}
              <Choice disabled={busy} on={false} onClick={() => go({ ...setup, seed: 1 + Math.floor(Math.random() * 9999) }, START, false)}><span className="flex items-center gap-1.5"><Dices size={14} /> New customers</span></Choice>
            </div>
          </section>

          <section className="card p-4">
            <h2 className="text-base">Score at {clock(pb.t)}</h2>
            <table className="mt-2 w-full text-sm">
              <thead><tr className="text-left text-xs"><th /><th className="pb-1 font-semibold text-tr-soft">Traditional</th><th className="pb-1 font-semibold text-hs">SyncDispatch</th></tr></thead>
              <tbody>
                {([["Delivered", (k) => `${k.delivered}`], ["Still waiting", (k) => `${k.active}`], ["Average time", (k) => (k.delivered ? `${k.avgMin.toFixed(1)} min` : "–")], ["On time", (k) => (k.delivered ? `${k.onTime.toFixed(0)}%` : "–")]] as [string, (k: (typeof live)[number]) => string][]).map(([l, f]) => (
                  <tr key={l} className="border-t border-line"><td className="py-1.5 text-muted">{l}</td>{live.map((k, i) => <td key={i} className="num font-semibold">{f(k)}</td>)}</tr>
                ))}
              </tbody>
            </table>
            <p className="mt-1 text-xs text-muted">Averages count only orders delivered so far.</p>
            {before && (
              <div className="fade-up mt-3 rounded-xl bg-panel2 p-3 text-sm">
                <p className="font-semibold">What your last change does to the whole hour</p>
                {POLICIES.map((p) => <p key={p} className="num mt-1"><span className={p === "HYPERSPEED" ? "text-hs" : "text-tr-soft"}>{NAME[p]}</span> {kpi(before, p, "avgDeliveryMin").toFixed(1)} → <b>{kpi(run, p, "avgDeliveryMin").toFixed(1)} min</b> average</p>)}
              </div>
            )}
            <Link to={`/results/${run.runId}`} className="mt-3 inline-flex items-center gap-1 text-sm font-semibold text-hs">Full results for this evening <ArrowRight size={15} /></Link>
          </section>

          <section className="card p-4">
            <h2 className="text-base">What {NAME[policy]} is doing</h2>
            <div className="mt-2 grid grid-cols-2 gap-2">
              {OPS.map((o) => (
                <div key={o.key} className="tile p-2.5">
                  <p className="num flex items-center gap-2 text-xl font-semibold"><o.icon size={16} style={{ color: o.color }} />{past.filter((x) => x.op === o).length}</p>
                  <p className="text-xs text-muted">{o.name}</p>
                </div>
              ))}
            </div>
            <ul className="mt-3 space-y-1">
              {past.slice(-5).reverse().map(({ e, op }) => (
                <li key={`${e.type}${e.t}${e.orderId}${e.text}`} className="feed-in">
                  <button onClick={() => place(e)} title="Show this in the city" className="flex w-full items-start gap-2 rounded-xl px-2 py-1.5 text-left text-[13px] hover:bg-panel2">
                    <op.icon size={15} className="mt-0.5 shrink-0" style={{ color: op.color }} />
                    <span className="line-clamp-2 min-w-0"><b className="num">{clock(e.t)}</b> {named(e.text)}</span>
                  </button>
                </li>
              ))}
              {!past.length && <li className="px-2 text-sm text-muted">Nothing yet. Let the clock run.</li>}
            </ul>
          </section>
          <p className="px-2 text-xs text-muted">Orders, trips and times come from the simulation engine. The streets are a simplified model of Bengaluru, so turns are illustrative. Stopping something early recalculates it from its start, so some earlier orders can change.</p>
        </aside>
      </div>
    </div>
  );
}
