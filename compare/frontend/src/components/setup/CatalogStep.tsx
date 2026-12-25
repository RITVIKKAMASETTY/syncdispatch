import { useMemo, useState } from "react";
import { Plus, Search, Trash2, Upload } from "lucide-react";
import { CAT_COLORS, CSV_TEMPLATES, num, type ProductIn, type WorkspaceIn, type WorkspaceView } from "../../lib/workspace";
import { Banner, CsvDialog, NumberInput } from "./ui";

const SHOW = 200;

export default function CatalogStep({ draft, edit, view }: { draft: WorkspaceIn; edit: (f: (w: WorkspaceIn) => WorkspaceIn) => void; view: WorkspaceView }) {
  const [csv, setCsv] = useState(false);
  const [q, setQ] = useState("");
  const custom = draft.catalog !== null;
  const products: ProductIn[] = draft.catalog ?? view.products;
  const cats = useMemo(() => [...new Set(products.map((p) => p.category))], [products]);
  const colors = Object.fromEntries(cats.map((c, i) => [c, CAT_COLORS[i % CAT_COLORS.length]]));
  const first = draft.layouts[0];
  const shelf = view.placement[first.id] ?? {};
  const dup = useMemo(() => { const seen = new Set<string>(), d = new Set<string>(); products.forEach((p) => (seen.has(p.sku) ? d.add(p.sku) : seen.add(p.sku))); return d; }, [products]);
  const shown = useMemo(() => {
    const t = q.trim().toLowerCase();
    return products.map((p, i) => ({ p, i })).filter(({ p }) => !t || `${p.sku} ${p.name} ${p.category}`.toLowerCase().includes(t));
  }, [products, q]);

  const setCat = (f: (c: ProductIn[]) => ProductIn[]) => edit((w) => ({ ...w, catalog: f(w.catalog ?? view.products.map(strip)) }));
  const update = (i: number, patch: Partial<ProductIn>) => setCat((c) => c.map((p, k) => (k === i ? { ...p, ...patch } : p)));

  const importRows = (rows: Record<string, string>[], mode: "replace" | "add") => {
    const bad: string[] = [];
    const items: ProductIn[] = rows.map((r, i) => {
      const price = num(r.price ?? r.mrp, NaN);
      if (!r.sku || !/^[A-Za-z0-9_.-]{1,32}$/.test(r.sku) || !r.name || !r.category || !(price > 0)) bad.push(`row ${i + 2}`);
      return { sku: r.sku, name: (r.name ?? "").slice(0, 80), category: (r.category ?? "").slice(0, 40), price,
        popularity: Math.max(0.1, Math.min(100, num(r.popularity ?? r.weight, 1))), emoji: "📦" };
    });
    if (bad.length) return `Each row needs a sku (letters, digits, - _ .), name, category and a price above 0. Check ${bad.slice(0, 4).join(", ")}${bad.length > 4 ? "…" : ""}.`;
    if (items.length > 2000) return "Up to 2,000 products in this version.";
    edit((w) => {
      const base = mode === "replace" ? [] : (w.catalog ?? view.products.map(strip));
      const bySku = new Map(base.map((p) => [p.sku, p]));
      items.forEach((p) => bySku.set(p.sku, p));       // adding: same sku updates the product
      return { ...w, catalog: [...bySku.values()] };
    });
    return null;
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">What do you sell?</h2>
          <p className="mt-1 text-sm text-fg/60">SKU, name, category and price. Popularity (how often it's ordered) decides which items sit nearest the packing station.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {custom && <button onClick={() => edit((w) => ({ ...w, catalog: null }))} className="btn-soft h-10 px-4 text-sm">Use the demo catalogue</button>}
          <button onClick={() => setCsv(true)} className="btn-black h-10 px-4 text-sm"><Upload size={15} /> Import CSV</button>
        </div>
      </div>

      {!custom && (
        <Banner>
          You're using the demo catalogue: {products.length} products in {cats.length} categories. Import your own CSV, or edit any row below to start your own list from it.
        </Banner>
      )}
      {dup.size > 0 && <Banner tone="error">The same SKU appears twice: {[...dup].slice(0, 6).join(", ")}. Each product needs its own SKU before the setup can be saved.</Banner>}

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="relative w-full max-w-xs">
          <Search size={15} className="absolute top-1/2 left-3 -translate-y-1/2 text-fg/40" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search SKU, name or category" aria-label="Search products" className="setup-input pl-9" />
        </label>
        <div className="flex flex-wrap gap-1.5">
          {cats.map((c) => (
            <span key={c} className="num rounded-full bg-white px-2.5 py-1 text-xs shadow-sm">
              <i className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle" style={{ background: colors[c] }} />{c} {products.filter((p) => p.category === c).length}
            </span>
          ))}
        </div>
      </div>

      <div className="card overflow-hidden p-0">
        <div className="overflow-x-auto">
          <table className="num w-full min-w-[760px] text-sm">
            <thead className="text-left text-xs text-fg/50">
              <tr className="border-b border-line">
                <th className="px-4 py-2.5 font-medium">SKU</th><th className="px-2 py-2.5 font-medium">Name</th><th className="px-2 py-2.5 font-medium">Category</th>
                <th className="w-28 px-2 py-2.5 font-medium">Price</th><th className="w-28 px-2 py-2.5 font-medium" title="Relative order frequency, 0.1 to 100">Popularity</th>
                <th className="w-24 px-2 py-2.5 font-medium">Shelf ({first.name})</th><th className="w-10" />
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {shown.slice(0, SHOW).map(({ p, i }) => {
                const ab = shelf[p.sku];
                return (
                  <tr key={i} className={dup.has(p.sku) ? "bg-[#fdecee]" : ""}>
                    <td className="px-4 py-1.5"><input value={p.sku} maxLength={32} aria-label="SKU" onChange={(e) => update(i, { sku: e.target.value.replace(/[^A-Za-z0-9_.-]/g, "") })} className="setup-input py-1.5 font-mono text-[12.5px]" /></td>
                    <td className="px-2 py-1.5"><input value={p.name} maxLength={80} aria-label="Name" onChange={(e) => update(i, { name: e.target.value })} className="setup-input py-1.5" /></td>
                    <td className="px-2 py-1.5">
                      <input value={p.category} maxLength={40} list="hs-cats" aria-label="Category" onChange={(e) => update(i, { category: e.target.value })} className="setup-input py-1.5" />
                    </td>
                    <td className="px-2 py-1.5"><NumberInput label="Price" value={p.price} min={1} max={1_000_000} unit="₹" onChange={(v) => update(i, { price: v })} /></td>
                    <td className="px-2 py-1.5"><NumberInput label="Popularity" value={p.popularity} min={0.1} max={100} step={0.1} onChange={(v) => update(i, { popularity: v })} /></td>
                    <td className="px-2 py-1.5 text-xs text-fg/60">{ab ? `A${ab[0]} · bay ${ab[1] + 1}` : "saving…"}</td>
                    <td className="pr-3"><button onClick={() => setCat((c) => c.filter((_, k) => k !== i))} aria-label={`Remove ${p.name}`} className="grid h-8 w-8 place-items-center rounded-full text-fg/40 hover:bg-[#fdecee] hover:text-[#b4233d]"><Trash2 size={15} /></button></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <datalist id="hs-cats">{cats.map((c) => <option key={c} value={c} />)}</datalist>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-3 text-sm text-fg/55">
          <span className="num">{shown.length > SHOW ? `Showing ${SHOW} of ${shown.length}; search to find the rest` : `${shown.length} of ${products.length} products`}</span>
          <button onClick={() => setCat((c) => [...c, { sku: `NEW-${c.length + 1}`, name: "New product", category: cats[0] ?? "General", price: 50, popularity: 1, emoji: "📦" }])}
            className="btn-soft h-9 px-3.5 text-sm"><Plus size={15} /> Add product</button>
        </div>
      </div>

      {csv && (
        <CsvDialog title="Import your catalogue" columns="sku, name, category, price, popularity" template={CSV_TEMPLATES.catalog} templateName="catalogue.csv"
          note={<>Popularity is optional (default 1): use units sold per day, or any relative number. Shelves are placed in the next step's formats automatically unless you upload a planogram there.</>}
          onImport={importRows} onClose={() => setCsv(false)} />
      )}
    </div>
  );
}

function strip(p: ProductIn & { aisle?: number; slot?: number }): ProductIn {
  return { sku: p.sku, name: p.name, category: p.category, price: p.price, popularity: p.popularity, emoji: p.emoji ?? "📦" };
}
