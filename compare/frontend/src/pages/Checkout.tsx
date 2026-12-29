import DarkNav from "../components/DarkNav";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { Circle, Marker } from "react-leaflet";
import { ArrowLeft, Loader2, MapPin } from "lucide-react";
import { api, type Catalog } from "../api";
import { useCart } from "../lib/cart";
import MapBase from "../components/MapBase";
import { homeIcon, StoreMarker } from "../components/markers";
import { DisruptionPicker } from "../components/Disruptions";
import type { DisruptionType } from "../types";
import { DEMO, isDemoPin } from "../lib/demo";

/** How busy the city is when the judge orders. Measured over 30 random pins (README, "Your single order"). */
const SCENARIOS = [
  { name: "Rush near you", orders: 100, rush: 0.5, text: "100 other orders this hour, half of them in your neighbourhood (within about 0.5 km). Your nearest store and its riders get swamped." },
  { name: "Busy city", orders: 100, rush: 0, text: "100 other orders spread over the city; the rush sits around Ulsoor / Shivajinagar." },
  { name: "Heavy rush near you", orders: 150, rush: 0.5, text: "150 other orders, half near you. Stress test: both systems run late." },
  { name: "Quiet evening", orders: 60, rush: 0, text: "60 orders spread out. Riders are mostly free, so both systems look alike." },
];
const RADIUS_KM = 3.5; // same service radius as the backend (catalog.serviceRadiusKm)
function km(a: [number, number], b: [number, number]) {
  const R = 6371, r = Math.PI / 180;
  const h = Math.sin(((b[0] - a[0]) * r) / 2) ** 2 + Math.cos(a[0] * r) * Math.cos(b[0] * r) * Math.sin(((b[1] - a[1]) * r) / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}

export default function Checkout() {
  const [cat, setCat] = useState<Catalog | null>(null);
  const { items, location, setLocation, clear } = useCart();
  const [scenario, setScenario] = useState(0);
  const [dis, setDis] = useState<DisruptionType[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const nav = useNavigate();
  useEffect(() => { api.catalog().then(setCat); }, []);

  const bySku = useMemo(() => new Map((cat?.products ?? []).map((p) => [p.sku, p])), [cat]);
  const lines = Object.entries(items).filter(([s]) => bySku.has(s));
  const subtotal = lines.reduce((a, [s, n]) => a + bySku.get(s)!.price * n, 0);
  const inArea = (lat: number, lng: number) => (cat?.stores ?? []).some((s) => km([lat, lng], [s.lat, s.lng]) <= RADIUS_KM);
  const okLoc = location && inArea(location.lat, location.lng);
  // A pin about equally far from two stores splits the local rush between them, so neither store is
  // swamped and the two systems end up close. Say so before the order is placed.
  const near = location && cat ? cat.stores.map((s) => ({ s, d: km([location.lat, location.lng], [s.lat, s.lng]) })).sort((a, b) => a.d - b.d) : [];
  const split = okLoc && near.length > 1 && near[1].d - near[0].d < 0.5;

  const place = async () => {
    if (!location) return;
    setBusy(true); setErr(null);
    try {
      const r = await api.createRun({
        // a fresh simulated city each order; the seed is saved with the run, so it replays exactly
        // ≥ 1000: never an ETA training/test seed (100–279)
        seed: 1000 + Math.floor(Math.random() * 1_000_000), order_count: SCENARIOS[scenario].orders, local_rush: SCENARIOS[scenario].rush, disruptions: dis.map((type) => ({ type })), riders: 40, demand: "peak", distribution: "clustered",
        customer_order: { items: lines.map(([sku, qty]) => ({ sku, qty })), lat: location.lat, lng: location.lng },
      });
      clear();
      nav(`/track/${r.runId}`);
    } catch (e) { setErr(String((e as Error).message)); setBusy(false); }
  };

  return (
    <div className="checkout-page min-h-full bg-cream">
      <DarkNav />
      <div className="mx-auto max-w-6xl px-6 pb-8">
        <Link to="/shop" className="mb-4 inline-flex items-center gap-1 text-sm text-neutral-600 hover:text-fg"><ArrowLeft size={16} /> Back to shop</Link>
        <h1 className="mb-5 text-2xl font-semibold">Checkout</h1>
        <div className="grid gap-6 lg:grid-cols-[1.4fr_1fr]">
          <section className="rise card-light flex flex-col overflow-hidden">
            <div className="flex items-center justify-between p-4">
              <p className="flex items-center gap-2 font-semibold"><MapPin size={18} className="text-[#7c4dff]" /> Tap the map to set your delivery point</p>
              <p className="text-xs text-neutral-500">Shaded: within {RADIUS_KM} km of a dark store · <span className="text-[#7c4dff]">violet rings: evening rush areas</span></p>
            </div>
            <div className="min-h-[460px] flex-1">
              <MapBase theme="light" bounds={cat ? cat.stores.map((s) => [s.lat, s.lng]) : undefined}
                onClick={(lat, lng) => setLocation({ lat, lng })}>
                {cat?.stores.map((s) => (
                  <span key={s.id}>
                    <Circle center={[s.lat, s.lng]} radius={RADIUS_KM * 1000} pathOptions={{ color: "#17191e", weight: 1, opacity: 0.25, fillColor: "#2468e8", fillOpacity: 0.12 }} />
                    <StoreMarker lat={s.lat} lng={s.lng} name={`${s.name} dark store`} color="#17191e" />
                  </span>
                ))}
                {cat?.hotspots?.map((h, i) => (
                  <Circle key={i} center={[h.lat, h.lng]} radius={h.radiusKm * 1000}
                    pathOptions={{ color: "#7c4dff", weight: 2, dashArray: "6 6", fillColor: "#7c4dff", fillOpacity: 0.1 }} />
                ))}
                {location && <Marker key={`${location.lat},${location.lng}`} position={[location.lat, location.lng]} icon={homeIcon("#7c4dff", "You", true)} />}
              </MapBase>
            </div>
          </section>
          <aside className="rise card-light flex flex-col p-5" style={{ "--d": "90ms" } as React.CSSProperties}>
            <h2 className="mb-3 font-semibold">Order summary</h2>
            <div className="max-h-56 space-y-2 overflow-auto">
              {lines.map(([s, n]) => {
                const p = bySku.get(s)!;
                return <div key={s} className="flex justify-between text-sm"><span>{p.emoji} {p.name} × {n}</span><span>₹{p.price * n}</span></div>;
              })}
              {!lines.length && <p className="text-sm text-neutral-500">Cart is empty. <Link className="underline" to="/shop">Add items</Link></p>}
            </div>
            <div className="mt-3 flex justify-between border-t pt-3 font-semibold"><span>Total</span><span>₹{subtotal}</span></div>

            <div className="mt-5 rounded-2xl bg-neutral-50 p-4 text-sm">
              <p className="font-medium">How busy is the city when you order?</p>
              <p className="mt-1 text-xs text-neutral-500">Other customers are simulated (seeded, synthetic). Your order lands 36 min into the hour, in the middle of the rush.</p>
              <div className="mt-3 grid grid-cols-2 gap-2">
                {SCENARIOS.map((sc, i) => (
                  <button key={sc.name} onClick={() => setScenario(i)}
                    className={`rounded-2xl border px-3 py-2 text-left text-xs transition ${scenario === i ? "-translate-y-0.5 border-fg bg-fg text-panel" : "border-neutral-300 bg-panel hover:-translate-y-0.5 hover:border-neutral-500"}`}>
                    <b className="text-sm">{sc.name}</b>{i === 0 && <span className="ml-1 rounded-full bg-[#2468e8] px-1.5 text-[10px] text-white">default</span>}
                  </button>
                ))}
              </div>
              <p key={scenario} className="fade-up mt-2 text-xs text-neutral-600">{SCENARIOS[scenario].text}</p>
              <p className="mt-4 font-medium">Disruptions <span className="text-xs font-normal text-neutral-500">(optional, any mix)</span></p>
              <p className="mt-1 mb-2 text-xs text-neutral-500">They hit both systems identically; your order lands inside every window.</p>
              <DisruptionPicker value={dis} onChange={setDis} />
            </div>
            {isDemoPin(location) && (
              <p className="fade-up mt-3 rounded-xl bg-hs/25 px-3 py-2 text-xs text-neutral-800">
                <b>Demo pin</b>, {DEMO.label}: the nearest store gets swamped during the rush. Each order is still a fresh simulation with a new random seed.
              </p>
            )}
            {okLoc && near.length > 0 && (
              <p key={near[0].s.id} className="fade-up mt-3 text-xs text-neutral-600">Nearest store: <b>{near[0].s.name}</b> ({near[0].d.toFixed(1)} km).</p>
            )}
            {split && (
              <p className="fade-up mt-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">
                This spot is about as far from {near[0].s.name} ({near[0].d.toFixed(1)} km) as from {near[1].s.name} ({near[1].d.toFixed(1)} km).
                The rush around you gets shared between the two stores, so the two systems will be closer. For the clearest difference,
                pick a spot nearer one store or inside a violet rush ring.
              </p>
            )}
            {location && !okLoc && <p className="mt-3 text-sm text-amber-700">That point is outside the delivery area. Pick a spot in a shaded circle.</p>}
            {err && <p className="mt-3 text-sm text-red-600">{err}</p>}
            <button disabled={!lines.length || !okLoc || busy} onClick={place}
              className="btn-depth shine mt-auto flex w-full items-center justify-center gap-2 rounded-full bg-hs py-3 font-semibold text-onhs disabled:opacity-40 disabled:shadow-none">
              {busy && <Loader2 size={16} className="animate-spin" />} Place order
            </button>
            <p className="mt-2 text-center text-xs text-neutral-500">You submit once; the same order is copied into both simulations. Your pin is moved to the nearest road.</p>
          </aside>
        </div>
      </div>
    </div>
  );
}
