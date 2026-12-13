import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type RunSummary } from "../api";
import DarkNav from "../components/DarkNav";
import BulkDialog from "../components/BulkDialog";

export default function Runs() {
  const [runs, setRuns] = useState<RunSummary[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [bulk, setBulk] = useState(false);
  useEffect(() => { api.runs().then(setRuns).catch((e) => setErr(String(e.message))); }, []);
  return (
    <div className="dark-app min-h-full">
      <DarkNav right={<button onClick={() => setBulk(true)} className="pill bg-lime text-black">New simulation</button>} />
      <main className="mx-auto max-w-5xl px-6 py-4">
        <h1 className="mb-4 text-3xl">Simulation runs</h1>
        {err && <p className="text-red-400">{err}</p>}
        <div className="card divide-y divide-line">
          {runs?.map((r) => {
            const t = r.kpis.TRADITIONAL, h = r.kpis.HYPERSPEED;
            return (
              <Link key={r.runId} to={r.judgeOrderId ? `/track/${r.runId}` : `/ops/${r.runId}`} className="flex items-center gap-4 px-5 py-4 hover:bg-white/5">
                <div className="flex-1">
                  <p className="font-medium">{r.runId} {r.judgeOrderId && <span className="ml-2 rounded-full bg-pink-400/20 px-2 py-0.5 text-xs text-pink-300">your order</span>}</p>
                  <p className="text-xs text-white/50">{new Date(r.createdAt * 1000).toLocaleString()} · seed {r.config.seed} · {r.config.order_count} orders · {r.config.riders} riders · {r.config.demand} · {r.config.distribution}</p>
                </div>
                <div className="text-right text-sm">
                  <p><span className="text-[#7b5cff]">{t.avgDeliveryMin} min</span> → <span className="text-lime">{h.avgDeliveryMin} min</span></p>
                  <p className="text-xs text-white/50">on-time {t.onTimeRate}% → {h.onTimeRate}%</p>
                </div>
              </Link>
            );
          })}
          {runs && !runs.length && <p className="p-6 text-white/50">No runs yet. <Link to="/shop" className="underline">Place an order</Link> or start a new simulation.</p>}
        </div>
      </main>
      {bulk && <div className="text-black"><BulkDialog onClose={() => setBulk(false)} /></div>}
    </div>
  );
}
