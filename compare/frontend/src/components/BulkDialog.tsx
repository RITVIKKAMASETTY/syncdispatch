import { useState } from "react";
import { useNavigate } from "react-router";
import { Loader2, X } from "lucide-react";
import { api } from "../api";
import { useCart } from "../lib/cart";
import { DisruptionPicker } from "./Disruptions";
import type { DisruptionType } from "../types";
import { usePresence } from "../lib/motion";

export const DEMANDS = [
  { v: "normal", l: "Normal", d: "Spread evenly over the hour" },
  { v: "peak", l: "Evening peak", d: "Builds to a peak mid-window" },
  { v: "surge", l: "Sudden surge", d: "45% land in a 5-minute burst" },
];
export const DISTS = [
  { v: "clustered", l: "Clustered", d: "Most homes near one store" },
  { v: "balanced", l: "Balanced", d: "Spread across the city" },
];

export default function BulkDialog({ onClose }: { onClose: () => void }) {
  const nav = useNavigate();
  const { items, location } = useCart();
  const [count, setCount] = useState(100);
  const [riders, setRiders] = useState(40);
  const [demand, setDemand] = useState("peak");
  const [dist, setDist] = useState("clustered");
  const [seed, setSeed] = useState(42);
  const [withMine, setWithMine] = useState(false);
  const [dis, setDis] = useState<DisruptionType[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const canMine = Object.keys(items).length > 0 && !!location;
  const pres = usePresence(true);

  const go = async () => {
    setBusy(true); setErr(null);
    try {
      const r = await api.createRun({
        seed, order_count: count, riders, demand, distribution: dist, disruptions: dis.map((type) => ({ type })),
        customer_order: withMine && canMine ? { items: Object.entries(items).map(([sku, qty]) => ({ sku, qty })), lat: location!.lat, lng: location!.lng } : null,
      });
      nav(`/ops/${r.runId}`);
    } catch (e) { setErr(String((e as Error).message)); setBusy(false); }
  };

  const Opt = ({ cur, set, v, l, d }: { cur: string; set: (v: string) => void; v: string; l: string; d: string }) => (
    <button onClick={() => set(v)} className={`rounded-2xl border p-3 text-left transition ${cur === v ? "-translate-y-0.5 border-black bg-black text-white shadow-[0_10px_20px_-12px_rgba(0,0,0,.8)]" : "border-neutral-200 hover:-translate-y-0.5 hover:border-neutral-400"}`}>
      <p className="text-sm font-semibold">{l}</p><p className={`text-xs ${cur === v ? "text-white/60" : "text-neutral-500"}`}>{d}</p>
    </button>
  );

  return (
    <div data-state={pres.state} className="backdrop fixed inset-0 z-[2000] grid place-items-center bg-black/40 p-4" onClick={onClose}>
      <div data-state={pres.state} className="dialog max-h-[92vh] w-full max-w-xl overflow-auto rounded-[26px] bg-white p-6 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-start justify-between">
          <div>
            <h2 className="text-xl font-semibold">Simulate many orders</h2>
            <p className="text-sm text-neutral-500">Synthetic customers, one seeded scenario, run through both systems.</p>
          </div>
          <button onClick={onClose}><X /></button>
        </div>
        <div className="grid grid-cols-2 gap-4">
          <label className="text-sm">Orders
            <select value={count} onChange={(e) => setCount(+e.target.value)} className="mt-1 w-full rounded-xl border px-3 py-2">
              {[50, 100, 200, 300, 500].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
          <label className="text-sm">Riders
            <select value={riders} onChange={(e) => setRiders(+e.target.value)} className="mt-1 w-full rounded-xl border px-3 py-2">
              {[20, 30, 40, 50, 60].map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
        </div>
        <p className="mt-4 mb-2 text-sm font-medium">Demand pattern (60-minute window)</p>
        <div className="grid grid-cols-3 gap-2">{DEMANDS.map((o) => <Opt key={o.v} cur={demand} set={setDemand} {...o} />)}</div>
        <p className="mt-4 mb-2 text-sm font-medium">Customer distribution</p>
        <div className="grid grid-cols-2 gap-2">{DISTS.map((o) => <Opt key={o.v} cur={dist} set={setDist} {...o} />)}</div>
        <p className="mt-4 mb-2 text-sm font-medium">Disruptions <span className="font-normal text-neutral-500">(optional)</span></p>
        <DisruptionPicker value={dis} onChange={setDis} />
        <div className="mt-4 flex items-center gap-4">
          <label className="text-sm">Seed <input type="number" value={seed} onChange={(e) => setSeed(+e.target.value)} className="ml-2 w-24 rounded-xl border px-3 py-1.5" /></label>
          <label className={`flex items-center gap-2 text-sm ${canMine ? "" : "opacity-40"}`}>
            <input type="checkbox" disabled={!canMine} checked={withMine && canMine} onChange={(e) => setWithMine(e.target.checked)} />
            Include my cart as an order {canMine ? "" : "(set a cart and location first)"}
          </label>
        </div>
        {err && <p className="mt-3 text-sm text-red-600">{err}</p>}
        <button onClick={go} disabled={busy} className="btn-depth shine mt-5 flex w-full items-center justify-center gap-2 rounded-full bg-lime py-3 font-semibold text-black disabled:opacity-60">
          {busy && <Loader2 size={16} className="animate-spin" />} Run Traditional vs HyperSpeed
        </button>
      </div>
    </div>
  );
}
