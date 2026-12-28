import { useCallback, useMemo, useState } from "react";
import { Marker, Tooltip } from "react-leaflet";
import { Check, Copy, Eye, EyeOff, KeyRound, Loader2, RefreshCw, Send } from "lucide-react";
import MapBase from "../MapBase";
import { homeIcon, storeIcon } from "../markers";
import FloorPlan from "./FloorPlan";
import { Banner, Segmented } from "./ui";
import { CAT_COLORS, inArea, setupApi, type WorkspaceIn, type WorkspaceView } from "../../lib/workspace";

/* eslint-disable @typescript-eslint/no-explicit-any */

const APPS: { system: string; uses: string; field: string; live: boolean }[] = [
  { system: "Checkout (customer app)", uses: "the delivery time to promise", field: "decisions.eta.promisedAt", live: true },
  { system: "Order system", uses: "which store packs the order", field: "decisions.store.id", live: true },
  { system: "Picker app or store tablet", uses: "pick list in walking order", field: "decisions.picking.sequence", live: true },
  { system: "Rider app", uses: "who rides, and the stop order", field: "decisions.rider.id, decisions.route.stops", live: true },
  { system: "Stock system", uses: "sends live stock per store", field: "PUT /api/v1/stock", live: false },
  { system: "Rider GPS", uses: "sends rider positions", field: "POST /api/v1/riders", live: false },
  { system: "Webhooks", uses: "decisions pushed to your apps, signed", field: "order.decided", live: false },
];

function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button onClick={async () => { try { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1400); } catch { /* clipboard blocked */ } }}
      className="btn-soft h-8 shrink-0 px-3 text-xs">{done ? <Check size={14} className="text-hs" /> : <Copy size={14} />}{done ? "Copied" : label}</button>
  );
}

export default function ConnectStep({ draft, view, login, onKey, onTested }: {
  draft: WorkspaceIn; view: WorkspaceView; login: { id: string; key: string }; onKey: (k: string) => void; onTested: () => void;
}) {
  const products = draft.catalog ?? view.products;
  const stores = view.workspace.stores;                    // saved, with ids
  const top = useMemo(() => [...products].sort((a, b) => b.popularity - a.popularity).slice(0, 3), [products]);
  const s0 = stores.find((s) => inArea(s.lat, s.lng)) ?? stores[0];
  const [pin, setPin] = useState<[number, number] | null>(s0 ? [+(s0.lat + 0.0042).toFixed(5), +(s0.lng + 0.0031).toFixed(5)] : null);
  const [city, setCity] = useState<"rush" | "quiet">("rush");
  const [show, setShow] = useState(false);
  const [tab, setTab] = useState<"curl" | "js" | "python">("curl");
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [rotating, setRotating] = useState(false);
  const ready = view.checks.filter((c) => ["stores", "area", "riders", "catalog"].includes(c.id)).every((c) => c.ok);

  const body = { order_id: "ORDER-1001", items: top.map((p) => ({ sku: p.sku, qty: 1 })), lat: pin?.[0] ?? 12.97, lng: pin?.[1] ?? 77.6, city };
  const url = `${location.origin}/api/v1/decide`;
  const keyText = show ? login.key : "$SYNCDISPATCH_KEY";
  const json = JSON.stringify(body, null, 2);
  const snippet = tab === "curl"
    ? `curl -X POST ${url} \\\n  -H "Authorization: Bearer ${keyText}" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify(body)}'`
    : tab === "js"
      ? `// at checkout, before you show the delivery time\nconst res = await fetch("${url}", {\n  method: "POST",\n  headers: { Authorization: \`Bearer ${show ? login.key : "${process.env.SYNCDISPATCH_KEY}"}\`, "Content-Type": "application/json" },\n  body: JSON.stringify(${json.replace(/\n/g, "\n  ")}),\n});\nconst { decisions } = await res.json();\nshowPromise(decisions.eta.promisedAt);     // e.g. "19:51"\nsendToStore(decisions.store.id, decisions.picking.sequence);`
      : `import os, requests\n\nres = requests.post(\n    "${url}",\n    headers={"Authorization": f"Bearer ${show ? login.key : "{os.environ['SYNCDISPATCH_KEY']}"}"},\n    json=${json.replace(/\n/g, "\n    ")},\n    timeout=5,\n)\ndecisions = res.json()["decisions"]\nprint(decisions["store"]["name"], decisions["eta"]["promisedAt"])`;

  const send = useCallback(async () => {
    setBusy(true); setErr(null);
    try { const r = await setupApi.decide(login.key, body); setRes(r); onTested(); }
    catch (e: any) { setErr(e.message); setRes(null); }
    finally { setBusy(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [login.key, JSON.stringify(body)]);

  const rotate = async () => {
    if (!confirm("Make a new key? The current key stops working at once, so update your servers right after.")) return;
    setRotating(true);
    try { const { key } = await setupApi.rotate(login.id, login.key); onKey(key); setShow(true); }
    catch (e: any) { setErr(e.message); } finally { setRotating(false); }
  };

  const cats = [...new Set(products.map((p) => p.category))];
  const colors = Object.fromEntries(cats.map((c, i) => [c, CAT_COLORS[i % CAT_COLORS.length]]));
  const d = res?.decisions;
  const chosen = d && stores.find((s) => s.id === d.store.id);
  const fmt = chosen && draft.layouts.find((l) => l.id === chosen.layout);
  const masked = `${login.key.slice(0, 18)}••••••••${login.key.slice(-4)}`;

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">Connect your apps</h2>
        <p className="mt-1 text-sm text-fg/60">One call per order. Your apps keep doing the work; they just use SyncDispatch's answer.</p>
      </div>

      <div className="card p-5 sm:p-6">
        <div className="flex flex-wrap items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-full bg-fg text-white"><KeyRound size={17} /></span>
          <div className="min-w-0 flex-1">
            <p className="font-semibold">Your API key</p>
            <p className="truncate font-mono text-[12.5px] text-fg/65">{show ? login.key : masked}</p>
          </div>
          <button onClick={() => setShow((v) => !v)} className="btn-soft h-8 px-3 text-xs">{show ? <EyeOff size={14} /> : <Eye size={14} />}{show ? "Hide" : "Show"}</button>
          <CopyButton text={login.key} />
          <button onClick={rotate} disabled={rotating} className="btn-soft h-8 px-3 text-xs"><RefreshCw size={14} className={rotating ? "animate-spin" : ""} /> New key</button>
        </div>
        <p className="mt-3 text-xs text-fg/50">Keep it on your servers (an environment variable), never in a customer app. We store only a fingerprint of it, so a lost key can't be shown again: make a new one.</p>
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-2">
        <div className="card min-w-0 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold">Send a test order</p>
            <Segmented label="City" value={city} onChange={setCity} options={[{ id: "rush", label: "Busy hour" }, { id: "quiet", label: "Only this order" }]} />
          </div>
          <p className="mt-1 text-xs text-fg/50">Click the map to move the customer. Basket: your {top.length} most popular products.</p>
          <div className="mt-3 h-64 overflow-hidden rounded-2xl">
            {stores.length > 0 ? (
              <MapBase theme="light" bounds={[...stores.map((s) => [s.lat, s.lng] as [number, number]), ...(pin ? [pin] : [])]} onClick={(lat, lng) => setPin([+lat.toFixed(5), +lng.toFixed(5)])}>
                {stores.map((s) => (
                  <Marker key={s.id} position={[s.lat, s.lng]} icon={storeIcon(d?.store.id === s.id ? "#2468e8" : "#17191e", d?.store.id === s.id)}>
                    <Tooltip direction="top" offset={[0, -18]}>{s.name}</Tooltip>
                  </Marker>
                ))}
                {pin && <Marker position={pin} icon={homeIcon("#d4405a", "Customer")} />}
              </MapBase>
            ) : <div className="grid h-full place-items-center bg-fg/[0.03] text-sm text-fg/50">Add a store first</div>}
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5">{top.map((p) => <span key={p.sku} className="rounded-full bg-fg/[0.05] px-2.5 py-1 text-xs">{p.name}</span>)}</div>
          <button onClick={send} disabled={busy || !ready || !pin} className="btn-black mt-4 w-full justify-center disabled:opacity-40">
            {busy ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />} {busy ? "Deciding…" : "Send test order"}
          </button>
          {!ready && <p className="mt-2 text-xs text-[#8a4b08]">Finish the earlier steps first: {view.checks.filter((c) => !c.ok && ["stores", "area", "riders", "catalog"].includes(c.id)).map((c) => c.label.toLowerCase()).join(", ")}.</p>}
          {err && <div className="mt-3"><Banner tone="error">{err}</Banner></div>}
        </div>

        <div className="card min-w-0 p-5 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold">The same call from your code</p>
            <div className="flex items-center gap-2">
              <Segmented label="Language" value={tab} onChange={setTab} options={[{ id: "curl", label: "curl" }, { id: "js", label: "Node" }, { id: "python", label: "Python" }]} />
              <CopyButton text={snippet} />
            </div>
          </div>
          <pre className="mt-3 max-h-80 overflow-auto rounded-2xl bg-[#17191e] p-4 text-[12px] leading-relaxed break-all whitespace-pre-wrap text-[#e7e9ee]">{snippet}</pre>
          <p className="mt-2 text-xs text-fg/50">{show ? "Shown with your real key: don't paste this anywhere public." : <>Uses <code>SYNCDISPATCH_KEY</code> from your environment. Press Show above to fill in your key.</>}</p>
        </div>
      </div>

      {d && (
        <div className="card rise p-5 sm:p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <p className="text-lg font-semibold">What SyncDispatch decided for {res.orderId}</p>
            <p className="num text-xs text-fg/50">{res.engineMs} ms · placed {res.placedAt} · {res.city === "rush" ? "busy hour" : "only this order"}</p>
          </div>
          <div className="mt-4 grid gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
            <dl className="num grid content-start gap-3 sm:grid-cols-2">
              <Decision k="Store" v={d.store.name} s={d.store.reason} />
              <Decision k="Promise at checkout" v={d.eta.promisedAt ? `${d.eta.promisedAt} (${d.eta.minutes} min)` : "–"} s="Shown to the customer before they pay" />
              <Decision k="Pick list" v={`${Math.round(d.picking.walkM)} m walk`} s={`${d.picking.sequence.join(" → ")}. In list order: ${Math.round(d.picking.listOrderWalkM)} m.`} />
              <Decision k="Rider" v={d.rider.id ?? "–"} s={d.rider.reason ?? ""} />
              <Decision k="Batch" v={d.batch.orders.length > 1 ? `${d.batch.orders.length} orders in one trip` : "Rides alone"} s={d.batch.orders.join(", ")} />
              <Decision k="Delivered (simulated)" v={`${res.outcome.hyperspeed.deliveredMin} min`} s={`Traditional rules: ${res.outcome.traditional.deliveredMin} min, from ${stores.find((x) => x.id === res.outcome.traditional.store)?.name ?? res.outcome.traditional.store}`} />
            </dl>
            {fmt && view.placement[fmt.id] && d.picking.path && (
              <div className="min-w-0">
                <p className="text-sm font-medium">Picker's walk at {d.store.name} <span className="text-fg/50">({fmt.name})</span></p>
                <FloorPlan g={{ aisles: fmt.aisles, bays: fmt.bays, aisleGap: fmt.aisle_gap, bayGap: fmt.bay_gap, pack: view.pack[fmt.id], length: 2 * 1.5 + (fmt.bays - 1) * fmt.bay_gap + 1.5 }}
                  placement={view.placement[fmt.id]} products={products} colors={colors} walks={{ hs: d.picking.path }} stops={d.picking.skus} className="mt-2 max-h-[420px]" />
              </div>
            )}
          </div>
          <p className="mt-4 text-xs text-fg/50">Stock levels are simulated until your stock feed is connected; riders and pickers are the numbers you entered per store.</p>
        </div>
      )}

      <div className="card overflow-hidden p-0">
        <p className="px-5 pt-5 font-semibold sm:px-6">Which of your apps uses what</p>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-xs text-fg/50"><tr className="border-b border-line"><th className="px-5 py-2 font-medium sm:px-6">Your system</th><th className="px-2 py-2 font-medium">Uses</th><th className="px-2 py-2 font-medium">Field or endpoint</th><th className="px-5 py-2 font-medium sm:px-6">Status</th></tr></thead>
            <tbody className="divide-y divide-line">
              {APPS.map((a) => (
                <tr key={a.system}>
                  <td className="px-5 py-2.5 font-medium sm:px-6">{a.system}</td>
                  <td className="px-2 py-2.5 text-fg/65">{a.uses}</td>
                  <td className="px-2 py-2.5"><code className="text-[12px] text-fg/75">{a.field}</code></td>
                  <td className="px-5 py-2.5 sm:px-6">{a.live
                    ? <span className="rounded-full bg-[#e7f6ee] px-2 py-0.5 text-xs font-medium text-[#13744a]">Live</span>
                    : <span className="rounded-full bg-fg/[0.06] px-2 py-0.5 text-xs font-medium text-fg/55">Planned</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="px-5 py-4 text-xs text-fg/50 sm:px-6">Full reference: <a href="/api/docs" target="_blank" rel="noreferrer" className="underline underline-offset-2 hover:text-fg">API docs</a>. If SyncDispatch doesn't answer within your timeout, keep your current rules for that order.</p>
      </div>
    </div>
  );
}

function Decision({ k, v, s }: { k: string; v: string; s: string }) {
  return (
    <div className="min-w-0 rounded-2xl bg-fg/[0.035] p-3.5">
      <dt className="text-xs text-fg/50">{k}</dt>
      <dd className="mt-0.5 font-semibold">{v}</dd>
      {s && <dd className="mt-1 line-clamp-3 text-xs text-fg/55">{s}</dd>}
    </div>
  );
}
