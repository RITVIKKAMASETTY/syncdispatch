import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { Minus, Plus, Search, ShoppingCart, Trash2, X, Zap, Loader2, MapPin } from "lucide-react";
import { api, type Catalog } from "../api";
import { useCart } from "../lib/cart";
import BulkDialog from "../components/BulkDialog";
import { Tilt, usePresence } from "../lib/motion";
import { useDemoOrder } from "../lib/demo";

export default function Shop() {
  const [cat, setCat] = useState<Catalog | null>(null);
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("All");
  const [open, setOpen] = useState(false);
  const [params, setParams] = useSearchParams();
  const bulk = params.get("bulk") === "1";
  const { items, add, dec, remove, location } = useCart();
  const nav = useNavigate();
  const drawer = usePresence(open, 450);
  const demo = useDemoOrder();

  useEffect(() => { api.catalog().then(setCat).catch(() => setCat(null)); }, []);

  const products = useMemo(() => (cat?.products ?? []).filter((p) =>
    (category === "All" || p.category === category) && p.name.toLowerCase().includes(q.toLowerCase())), [cat, q, category]);
  const bySku = useMemo(() => new Map((cat?.products ?? []).map((p) => [p.sku, p])), [cat]);
  const lines = Object.entries(items).filter(([s]) => bySku.has(s));
  const count = lines.reduce((a, [, n]) => a + n, 0);
  const subtotal = lines.reduce((a, [s, n]) => a + bySku.get(s)!.price * n, 0);

  return (
    <div className="min-h-full bg-cream">
      <header className="sticky top-0 z-[1000] border-b border-neutral-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-6">
          <Link to="/" className="flex items-center gap-2">
            <span className="grid h-9 w-9 place-items-center rounded-full bg-black text-hs"><Zap size={18} fill="#3be0ff" /></span>
            <span className="text-lg font-semibold">HyperSpeed</span>
          </Link>
          <div className="hidden items-center gap-1.5 rounded-full bg-neutral-100 px-3 py-1.5 text-sm md:flex">
            <MapPin size={15} className="text-pink-500" />
            <span className="font-medium">{location ? `${location.lat.toFixed(4)}, ${location.lng.toFixed(4)}` : "Set location at checkout"}</span>
          </div>
          <span className="rounded-full bg-hs/40 px-3 py-1 text-xs font-semibold text-neutral-800">Delivery in ~{cat?.slaMin ?? 20} min</span>
          <div className="relative order-last w-full md:order-none md:ml-auto md:w-auto md:max-w-md md:flex-1">
            <Search size={16} className="absolute top-1/2 left-3 -translate-y-1/2 text-neutral-400" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search milk, bread, chips…"
              className="w-full rounded-full border border-neutral-200 bg-neutral-50 py-2 pr-4 pl-9 text-sm outline-none focus:border-neutral-400" />
          </div>
          <button onClick={() => setParams({ bulk: "1" })} className="rounded-full border border-neutral-300 px-4 py-2 text-sm font-semibold hover:bg-neutral-50">
            Simulate 100 orders
          </button>
          <button onClick={() => setOpen(true)} className="relative flex items-center gap-2 rounded-full bg-black px-4 py-2 text-sm font-semibold text-white">
            <ShoppingCart size={16} /> Cart
            {count > 0 && <span key={count} className="bump grid h-5 min-w-5 place-items-center rounded-full bg-hs px-1 text-xs text-black">{count}</span>}
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 py-6">
        <div className="relative mb-6 overflow-hidden rounded-[26px] bg-black p-8 text-white">
          {/* speed lines */}
          <div className="speed-lines pointer-events-none absolute inset-y-0 right-0 w-1/2" />
          <div className="pointer-events-none absolute -top-24 right-24 h-64 w-64 rounded-full bg-hs/20 blur-3xl" />
          <p className="relative text-sm text-white/60">Evening essentials</p>
          <h1 className="relative mt-1 text-3xl font-semibold">Groceries at your door. <span className="text-hs">Then see how it got there.</span></h1>
          <p className="relative mt-2 max-w-2xl text-white/60">After checkout you can follow your order through all 7 stages in both systems, side by side.</p>
          <button onClick={demo} className="btn-depth shine relative mt-4 inline-flex items-center gap-2 rounded-full bg-hs px-5 py-2 text-sm font-semibold text-black">
            Demo order: 4 items, pin in the evening rush
          </button>
        </div>
        <div className="mb-5 flex flex-wrap gap-2">
          {["All", ...(cat?.categories ?? [])].map((c) => (
            <button key={c} onClick={() => setCategory(c)}
              className={`pill border ${category === c ? "border-black bg-black text-white shadow-[0_6px_16px_-8px_rgba(0,0,0,.6)]" : "border-neutral-200 bg-white hover:-translate-y-0.5 hover:border-neutral-400"}`}>{c}</button>
          ))}
        </div>
        {!cat ? (
          <div className="grid h-60 place-items-center text-neutral-500"><Loader2 className="animate-spin" /></div>
        ) : (
          <div key={`${category}|${q}`} className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-6">
            {products.map((p, i) => {
              const n = items[p.sku] ?? 0;
              return (
                <div key={p.sku} className="rise" style={{ "--d": `${Math.min(i, 18) * 28}ms` } as React.CSSProperties}>
                <Tilt className={`card-light flex h-full flex-col p-3 ${n ? "ring-2 ring-hs" : ""}`} max={9} scale={1.03}>
                  <div className="pop mb-3 grid aspect-square place-items-center rounded-2xl bg-gradient-to-b from-neutral-50 to-neutral-100 text-5xl">
                    <span className="drop-shadow-[0_10px_8px_rgba(0,0,0,.18)]">{p.emoji}</span>
                  </div>
                  <p className="text-[11px] tracking-wide text-neutral-400 uppercase">{p.category}</p>
                  <p className="line-clamp-2 min-h-10 text-sm font-medium">{p.name}</p>
                  <p className={`mt-1 text-[11px] ${(p.inStock ?? 0) > 20 ? "text-emerald-600" : "text-amber-600"}`}>
                    {(p.inStock ?? 0) > 20 ? "In stock" : "Few left"}
                  </p>
                  <div className="mt-auto flex items-center justify-between pt-2">
                    <span className="font-semibold">₹{p.price}</span>
                    {n === 0 ? (
                      <button onClick={() => add(p.sku)} className="pop-sm rounded-full border border-black px-4 py-1 text-sm font-semibold hover:bg-black hover:text-white">Add</button>
                    ) : (
                      <div className="pop-sm flex items-center gap-2 rounded-full bg-black px-2 py-1 text-white">
                        <button onClick={() => dec(p.sku)}><Minus size={14} /></button>
                        <span className="num w-4 overflow-hidden text-center text-sm font-semibold"><span key={n} className="tick">{n}</span></span>
                        <button onClick={() => add(p.sku)}><Plus size={14} /></button>
                      </div>
                    )}
                  </div>
                </Tilt>
                </div>
              );
            })}
            {products.length === 0 && <p className="col-span-full py-10 text-center text-neutral-500">No products match “{q}”.</p>}
          </div>
        )}
      </main>

      {drawer.mounted && (
        <div data-state={drawer.state} className="backdrop fixed inset-0 z-[2000] flex justify-end bg-black/30" onClick={() => setOpen(false)}>
          <aside data-state={drawer.state} className="drawer flex h-full w-full max-w-md flex-col bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between border-b p-5">
              <h2 className="text-lg font-semibold">Your cart</h2>
              <button onClick={() => setOpen(false)}><X /></button>
            </div>
            <div className="flex-1 space-y-3 overflow-auto p-5">
              {lines.length === 0 && <p className="text-neutral-500">Your cart is empty.</p>}
              {lines.map(([s, n], i) => {
                const p = bySku.get(s)!;
                return (
                  <div key={s} className="rise flex items-center gap-3" style={{ "--d": `${120 + i * 40}ms` } as React.CSSProperties}>
                    <div className="grid h-12 w-12 place-items-center rounded-xl bg-neutral-100 text-2xl">{p.emoji}</div>
                    <div className="flex-1">
                      <p className="text-sm font-medium">{p.name}</p>
                      <p className="text-xs text-neutral-500">₹{p.price} × {n}</p>
                    </div>
                    <div className="flex items-center gap-2 rounded-full border px-2 py-1">
                      <button onClick={() => dec(s)}><Minus size={13} /></button>
                      <span className="num w-4 text-center text-sm">{n}</span>
                      <button onClick={() => add(s)}><Plus size={13} /></button>
                    </div>
                    <button onClick={() => remove(s)} className="text-neutral-400 hover:text-red-500"><Trash2 size={16} /></button>
                  </div>
                );
              })}
            </div>
            <div className="border-t p-5">
              <div className="mb-3 flex justify-between font-semibold"><span>Subtotal</span><span>₹{subtotal}</span></div>
              <button disabled={!lines.length} onClick={() => nav("/shop/checkout")}
                className="w-full rounded-full bg-black py-3 font-semibold text-white transition hover:shadow-[0_10px_24px_-10px_rgba(0,0,0,.7)] disabled:opacity-40">Checkout</button>
            </div>
          </aside>
        </div>
      )}
      {bulk && <BulkDialog onClose={() => setParams({})} />}
    </div>
  );
}
