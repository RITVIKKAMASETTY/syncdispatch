import DarkNav from "../components/DarkNav";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ArrowRight, Minus, Plus, Search, ShoppingBag, Trash2, X, Loader2, MapPin, Timer } from "lucide-react";
import { api, type Catalog } from "../api";
import type { Product } from "../types";
import { useCart } from "../lib/cart";
import BulkDialog from "../components/BulkDialog";
import ProductPhoto, { Scallop } from "../components/ProductPhoto";
import { usePresence } from "../lib/motion";
import { useDemoOrder } from "../lib/demo";

/** One colour per aisle: the tint behind photos and the aisle badge. */
/** Every aisle uses the site's blue family: light tint behind photos, a soft blue badge. */
const TINT: Record<string, { bg: string; badge: string; ink: string }> = {};
const tint = (c: string) => TINT[c] ?? { bg: "#eef3fd", badge: "#d3e2fd", ink: "#1a50b8" };
/** Photo shown on each aisle badge. */
const AISLE_PHOTO: Record<string, string> = {
  "All": "FV02", "Fruits & Vegetables": "FV04", "Dairy & Eggs": "DY03", "Bakery": "BK04",
  "Snacks": "SN01", "Beverages": "BV02", "Household": "HH03",
};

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
  const sla = cat?.slaMin ?? 20;
  const pic = (sku: string) => bySku.get(sku);

  const Stepper = ({ p, dark = false }: { p: Product; dark?: boolean }) => {
    const n = items[p.sku] ?? 0;
    return n === 0 ? (
      <button onClick={() => add(p.sku)} aria-label={`Add ${p.name}`}
        className={`shop-add rounded-full px-4 py-1.5 text-sm font-bold ${dark ? "bg-white text-[#1a50b8]" : "bg-[#2468e8] text-white"}`}>
        <span aria-hidden="true">Add</span>
      </button>
    ) : (
      <div className={`flex items-center gap-2 rounded-full px-2 py-1.5 ${dark ? "bg-white text-[#1a50b8]" : "bg-[#17191e] text-[#ffffff]"}`}>
        <button onClick={() => dec(p.sku)} aria-label={`One less ${p.name}`}><Minus size={14} /></button>
        <span className="num w-4 overflow-hidden text-center text-sm font-bold"><span key={n} className="tick">{n}</span></span>
        <button onClick={() => add(p.sku)} aria-label={`One more ${p.name}`}><Plus size={14} /></button>
      </div>
    );
  };

  return (
    <div className="shop min-h-full">
      <DarkNav tight right={<>
          <button onClick={() => setParams({ bulk: "1" })} className="rounded-full border-2 border-[#17191e] px-4 py-1.5 text-sm font-bold text-[#17191e] transition hover:bg-[#17191e] hover:text-[#ffffff]">
            <span><span className="hidden sm:inline">Simulate </span>100 orders</span>
          </button>
          <button onClick={() => setOpen(true)} className="relative flex items-center gap-2 rounded-full bg-[#2468e8] px-4 py-2 text-sm font-bold text-white shadow-[0_6px_16px_-8px_#2468e8] transition hover:bg-[#1a50b8]">
            <ShoppingBag size={16} /> Cart
            {count > 0 && <span key={count} className="bump grid h-5 min-w-5 place-items-center rounded-full bg-white px-1 text-xs text-[#1a50b8]">{count}</span>}
          </button>
      </>} />

      <main className="mx-auto max-w-7xl px-4 pb-16 sm:px-6">
        {/* HERO */}
        <section className="shop-hero relative mt-2 overflow-hidden rounded-[34px] px-6 pt-9 pb-16 text-[#ffffff] sm:px-10 lg:px-14">
          <div className="shop-rays pointer-events-none absolute inset-0" aria-hidden="true" />
          <div className="relative grid items-center gap-8 lg:grid-cols-[1.15fr_1fr]">
            <div>
              <p className="flex flex-wrap items-center gap-2 text-[11px] font-bold tracking-[0.18em] uppercase opacity-90">
                <span className="rounded-full bg-white/15 px-3 py-1">Bengaluru</span>
                <span className="rounded-full bg-white/15 px-3 py-1">Evening essentials</span>
              </p>
              <h1 className="shop-display mt-5 text-[clamp(3.2rem,8vw,6.4rem)] leading-[0.86]">
                Stay<br />stocked.
              </h1>
              <p className="shop-serif mt-4 text-[clamp(1.5rem,3vw,2.25rem)] leading-tight text-[#d6e4ff]">
                Groceries at your door. Then see how it got there.
              </p>
              <p className="mt-4 max-w-lg text-[15px] text-[#ffffff]/85">
                After checkout you can follow your order through all 7 stages in both systems, side by side.
              </p>
              <div className="mt-7 flex flex-wrap items-center gap-3">
                <button onClick={demo} className="group inline-flex items-center gap-2 rounded-full bg-white px-6 py-3 text-sm font-extrabold text-[#1a50b8] shadow-[0_10px_24px_-12px_rgba(0,0,0,.6)] transition hover:-translate-y-0.5">
                  Demo order: 4 items, pin in the evening rush
                  <ArrowRight size={16} className="transition group-hover:translate-x-1" />
                </button>
                <span className="inline-flex items-center gap-1.5 rounded-full border border-[#ffffff]/40 px-4 py-3 text-sm font-semibold">
                  <Timer size={15} /> Delivery in ~{sla} min
                </span>
              </div>
            </div>

            {/* photo collage */}
            <div className="relative mx-auto hidden aspect-square w-full max-w-[440px] sm:block" aria-hidden="true">
              {cat && <>
                <div className="shop-float absolute top-[6%] left-[2%] w-[46%]" style={{ "--r": "-8deg" } as React.CSSProperties}>
                  <PlateDisc p={pic("FV02")} />
                </div>
                <div className="shop-float absolute top-[0%] right-[0%] w-[42%]" style={{ "--r": "7deg", animationDelay: "-2s" } as React.CSSProperties}>
                  <PlateDisc p={pic("DY03")} />
                </div>
                <div className="shop-float absolute right-[10%] bottom-[2%] w-[54%]" style={{ "--r": "-3deg", animationDelay: "-4s" } as React.CSSProperties}>
                  <PlateDisc p={pic("BK04")} />
                </div>
                <div className="shop-float absolute bottom-[10%] left-[0%] w-[34%]" style={{ "--r": "10deg", animationDelay: "-1s" } as React.CSSProperties}>
                  <PlateDisc p={pic("FV08")} />
                </div>
              </>}
              <div className="shop-spin absolute top-[40%] left-[38%] grid w-[26%] place-items-center">
                <Scallop color="#ffffff" bumps={16} depth={0.08} className="w-full" />
                <span className="absolute text-center leading-none font-black text-[#1a50b8]">
                  <span className="shop-display block text-[clamp(1.4rem,3vw,2.1rem)]">{sla}</span>
                  <span className="text-[10px] tracking-[0.2em] uppercase">min</span>
                </span>
              </div>
            </div>
          </div>
        </section>

        {/* SEARCH BAND */}
        <div className="relative z-10 mx-auto -mt-8 flex max-w-4xl flex-wrap items-center gap-2 rounded-full bg-white p-2 shadow-[0_18px_40px_-22px_rgba(23,25,30,.55)] ring-1 ring-[#17191e]/5 max-sm:rounded-3xl">
          <div className="flex items-center gap-1.5 rounded-full bg-[#eef3fd] px-4 py-2.5 text-sm">
            <MapPin size={15} className="text-[#2468e8]" />
            <span className="font-semibold text-[#17191e]">{location ? `${location.lat.toFixed(4)}, ${location.lng.toFixed(4)}` : "Set location at checkout"}</span>
          </div>
          <div className="relative min-w-[200px] flex-1">
            <Search size={17} className="absolute top-1/2 left-4 -translate-y-1/2 text-[#17191e]/45" />
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search milk, bread, chips…"
              className="w-full rounded-full bg-transparent py-2.5 pr-4 pl-11 text-[15px] text-[#17191e] outline-none placeholder:text-[#17191e]/40" />
          </div>
        </div>

        {/* AISLES */}
        <section className="mt-14">
          <h2 className="shop-display text-center text-[clamp(1.9rem,4vw,2.8rem)] text-[#17191e]">Explore our aisles</h2>
          <div className="shop-noscroll mt-8 flex gap-5 overflow-x-auto px-1 pb-3 sm:justify-center">
            {["All", ...(cat?.categories ?? [])].map((c) => {
              const active = category === c;
              const p = pic(AISLE_PHOTO[c] ?? "");
              return (
                <button key={c} onClick={() => setCategory(c)} aria-pressed={active}
                  className="group flex w-[116px] shrink-0 flex-col items-center gap-3">
                  <span className={`relative grid aspect-square w-full place-items-center transition duration-300 ${active ? "scale-105" : "group-hover:-translate-y-1 group-hover:rotate-3"}`}>
                    <Scallop color={c === "All" || active ? "#2468e8" : tint(c).badge} bumps={12} depth={0.07} className="absolute inset-0 h-full w-full" />
                    <span className={`relative h-[66%] w-[66%] overflow-hidden rounded-full ring-4 ${active ? "ring-[#17191e]" : "ring-white"}`}>
                      {p && <ProductPhoto sku={p.sku} emoji={p.emoji} alt="" className="h-full w-full bg-white" emojiClass="text-3xl" />}
                    </span>
                  </span>
                  <span className={`text-center text-[12px] leading-tight tracking-wide uppercase ${active ? "font-black text-[#2468e8]" : "font-bold text-[#17191e]/80"}`}>
                    [ {c} ]
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        {/* ALL PRODUCTS */}
        <section className="mt-14">
          <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
            <div>
              <p className="shop-serif text-xl text-[#2468e8]">{q ? `Results for “${q}”` : "Fresh from the store"}</p>
              <h2 className="shop-display text-[clamp(1.9rem,4vw,2.8rem)] text-[#17191e]">{category === "All" ? "Everything" : category}</h2>
            </div>
            {cat && <span className="rounded-full bg-[#17191e] px-4 py-1.5 text-sm font-bold text-[#ffffff]">{products.length} items</span>}
          </div>
          {!cat ? (
            <div className="grid h-60 place-items-center text-[#17191e]/50"><Loader2 className="animate-spin" /></div>
          ) : (
            <div key={`${category}|${q}`} className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
              {products.map((p, i) => {
                const n = items[p.sku] ?? 0;
                const t = tint(p.category);
                const few = (p.inStock ?? 0) <= 20;
                return (
                  <div key={p.sku} className="rise" style={{ "--d": `${Math.min(i, 18) * 28}ms` } as React.CSSProperties}>
                    <div className={`card-light shop-card group flex h-full flex-col p-2.5 ${n ? "is-in" : ""}`}>
                      <div className="relative overflow-hidden rounded-[20px]" style={{ background: t.bg }}>
                        <ProductPhoto sku={p.sku} emoji={p.emoji} alt={p.name}
                          className="aspect-square w-full transition duration-500 group-hover:scale-[1.06]" />
                        <span className="absolute top-2.5 left-2.5 rounded-full px-2.5 py-1 text-[10px] font-extrabold tracking-wide uppercase backdrop-blur-sm"
                          style={{ background: `${t.bg}e6`, color: t.ink }}>{p.category}</span>
                        {n > 0 && <span key={n} className="bump absolute top-2.5 right-2.5 grid h-7 min-w-7 place-items-center rounded-full bg-[#2468e8] px-1.5 text-xs font-black text-white">{n}</span>}
                      </div>
                      <div className="flex flex-1 flex-col px-1.5 pt-3 pb-1">
                        <p className="line-clamp-2 min-h-10 text-[15px] leading-snug font-bold text-[#17191e]">{p.name}</p>
                        <p className={`mt-1 flex items-center gap-1.5 text-[11px] font-semibold ${few ? "text-amber-700" : "text-emerald-700"}`}>
                          <span className={`h-1.5 w-1.5 rounded-full ${few ? "bg-amber-500" : "bg-emerald-500"}`} />
                          {few ? "Few left" : "In stock"}
                        </p>
                        <div className="mt-auto flex items-center justify-between pt-3">
                          <span className="shop-display text-xl text-[#17191e]">₹{p.price}</span>
                          {n === 0
                            ? <button onClick={() => add(p.sku)} className="shop-add rounded-full bg-[#2468e8] px-4 py-1.5 text-sm font-bold text-white">Add</button>
                            : <Stepper p={p} />}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
              {products.length === 0 && <p className="col-span-full py-10 text-center text-[#17191e]/60">No products match “{q}”.</p>}
            </div>
          )}
        </section>
      </main>

      {drawer.mounted && (
        <div data-state={drawer.state} className="backdrop fixed inset-0 z-[2000] flex justify-end bg-[#17191e]/40" onClick={() => setOpen(false)}>
          <aside data-state={drawer.state} className="drawer flex h-full w-full max-w-md flex-col bg-[#f3f4f6] shadow-lg" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between bg-[#2468e8] px-6 py-5 text-[#ffffff]">
              <h2 className="shop-display text-3xl">Your cart</h2>
              <button onClick={() => setOpen(false)} aria-label="Close cart" className="grid h-9 w-9 place-items-center rounded-full bg-white/15 hover:bg-white/25"><X size={18} /></button>
            </div>
            <div className="flex-1 space-y-3 overflow-auto p-5">
              {lines.length === 0 && (
                <div className="grid place-items-center py-16 text-center">
                  <ShoppingBag size={40} className="text-[#2468e8]/40" />
                  <p className="shop-serif mt-3 text-xl text-[#17191e]/70">Your cart is empty.</p>
                </div>
              )}
              {lines.map(([s, n], i) => {
                const p = bySku.get(s)!;
                return (
                  <div key={s} className="rise flex items-center gap-3 rounded-2xl bg-white p-2.5 shadow-[0_6px_16px_-12px_rgba(23,25,30,.5)]" style={{ "--d": `${120 + i * 40}ms` } as React.CSSProperties}>
                    <ProductPhoto sku={p.sku} emoji={p.emoji} alt={p.name} className="h-14 w-14 shrink-0 rounded-xl" emojiClass="text-2xl"
                      />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-bold text-[#17191e]">{p.name}</p>
                      <p className="text-xs text-[#17191e]/55">₹{p.price} × {n}</p>
                    </div>
                    <div className="flex items-center gap-2 rounded-full bg-[#eef3fd] px-2 py-1 text-[#17191e]">
                      <button onClick={() => dec(s)} aria-label={`One less ${p.name}`}><Minus size={13} /></button>
                      <span className="num w-4 text-center text-sm font-bold">{n}</span>
                      <button onClick={() => add(s)} aria-label={`One more ${p.name}`}><Plus size={13} /></button>
                    </div>
                    <button onClick={() => remove(s)} aria-label={`Remove ${p.name}`} className="px-1 text-[#17191e]/35 hover:text-[#2468e8]"><Trash2 size={16} /></button>
                  </div>
                );
              })}
            </div>
            <div className="border-t border-[#17191e]/10 p-5">
              <div className="mb-3 flex items-baseline justify-between text-[#17191e]"><span className="font-bold">Subtotal</span><span className="shop-display text-2xl">₹{subtotal}</span></div>
              <button disabled={!lines.length} onClick={() => nav("/shop/checkout")}
                className="w-full rounded-full bg-[#2468e8] py-3.5 font-extrabold text-white transition hover:bg-[#1a50b8] disabled:opacity-40">Checkout</button>
            </div>
          </aside>
        </div>
      )}
      {bulk && <BulkDialog onClose={() => setParams({})} />}
    </div>
  );
}

/** A round "plate" photo with a cream rim and soft shadow, for the hero collage. */
function PlateDisc({ p }: { p?: Product }) {
  if (!p) return null;
  return (
    <div className="aspect-square overflow-hidden rounded-full bg-white p-[6%] shadow-[0_24px_40px_-18px_rgba(10,25,60,.7)]">
      <ProductPhoto sku={p.sku} emoji={p.emoji} alt="" className="h-full w-full rounded-full" emojiClass="text-6xl" />
    </div>
  );
}
