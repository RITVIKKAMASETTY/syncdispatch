import { useEffect, useMemo, useState } from "react";
import { Copy, Dices, Loader2, Plus, RotateCcw, Trash2, Upload } from "lucide-react";
import FloorPlan from "./FloorPlan";
import { Banner, CsvDialog, Field, NumberInput, Segmented } from "./ui";
import { CAT_COLORS, CSV_TEMPLATES, newLayout, setupApi, type LayoutIn, type Preview, type ProductIn, type WorkspaceIn, type WorkspaceView } from "../../lib/workspace";

type P = ProductIn & { aisle?: number; slot?: number };

/** A basket of `n` different products, weighted by popularity (what customers actually order together). */
function randomBasket(products: P[], n: number, seed: number): string[] {
  let s = seed * 9301 + 49297;
  const rnd = () => { s = (s * 9301 + 49297) % 233280; return s / 233280; };
  const pool = [...products], out: string[] = [];
  while (out.length < n && pool.length) {
    const total = pool.reduce((a, p) => a + p.popularity, 0);
    let r = rnd() * total, k = 0;
    while (k < pool.length - 1 && (r -= pool[k].popularity) > 0) k++;
    out.push(pool[k].sku);
    pool.splice(k, 1);
  }
  return out;
}

export default function LayoutStep({ draft, edit, view }: { draft: WorkspaceIn; edit: (f: (w: WorkspaceIn) => WorkspaceIn) => void; view: WorkspaceView }) {
  const [li, setLi] = useState(0);
  const idx = Math.min(li, draft.layouts.length - 1);
  const L = draft.layouts[idx];
  const products: P[] = draft.catalog ?? view.products;
  const cats = useMemo(() => [...new Set(products.map((p) => p.category))], [products]);
  const colors = useMemo(() => Object.fromEntries(cats.map((c, i) => [c, CAT_COLORS[i % CAT_COLORS.length]])), [cats]);
  const count = useMemo(() => { const m: Record<string, number> = {}; products.forEach((p) => { m[p.category] = (m[p.category] ?? 0) + 1; }); return m; }, [products]);
  const [seed, setSeed] = useState(3);
  const basket = useMemo(() => randomBasket(products, Math.min(5, products.length), seed), [products, seed]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [csv, setCsv] = useState(false);

  // floor plan + both walks for the current format and basket, from the same picking code as the engine
  const key = JSON.stringify([L, draft.catalog, basket]);
  useEffect(() => {
    const ctl = new AbortController();
    setBusy(true);
    const t = setTimeout(() => {
      setupApi.preview(L, draft.catalog, basket.map((sku) => ({ sku, qty: 1 })), ctl.signal)
        .then((p) => { setPreview(p); setErr(null); })
        .catch((e) => { if (e.name !== "AbortError") setErr(e.message); })
        .finally(() => setBusy(false));
    }, 220);
    return () => { clearTimeout(t); ctl.abort(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  const set = (patch: Partial<LayoutIn>) => edit((w) => ({ ...w, layouts: w.layouts.map((l, k) => (k === idx ? { ...l, ...patch } : l)) }));
  const addFormat = (copy: boolean) => {
    const ids = new Set(draft.layouts.map((l) => l.id));
    let n = draft.layouts.length + 1;
    while (ids.has(`format-${n}`)) n++;
    const base = copy ? { ...L, id: `format-${n}`, name: `${L.name} copy` } : newLayout(n);
    edit((w) => ({ ...w, layouts: [...w.layouts, base] }));
    setLi(draft.layouts.length);
  };
  const removeFormat = () => {
    edit((w) => ({ ...w, layouts: w.layouts.filter((_, k) => k !== idx), stores: w.stores.map((s) => (s.layout === L.id ? { ...s, layout: null } : s)) }));
    setLi(0);
  };
  const toggleAisle = (cat: string, a: number) => {
    const cur = L.category_aisles[cat] ?? [];
    const next = cur.includes(a) ? cur.filter((x) => x !== a) : [...cur, a].sort((x, y) => x - y);
    const ca = { ...L.category_aisles };
    if (next.length) ca[cat] = next; else delete ca[cat];
    set({ category_aisles: ca });
  };
  const importPlanogram = (rows: Record<string, string>[], mode: "replace" | "add") => {
    const skus = new Set(products.map((p) => p.sku));
    const place: Record<string, [number, number]> = mode === "replace" ? {} : { ...L.place };
    const bad: string[] = [];
    rows.forEach((r, i) => {
      const a = Number(r.aisle), b = Number(r.bay ?? r.slot);
      if (!skus.has(r.sku) || !(a >= 1 && a <= L.aisles) || !(b >= 1 && b <= L.bays)) bad.push(`row ${i + 2}`);
      else place[r.sku] = [Math.round(a), Math.round(b) - 1];          // people count bays from 1
    });
    if (bad.length) return `Unknown sku or a position outside ${L.aisles} aisles × ${L.bays} bays: ${bad.slice(0, 5).join(", ")}${bad.length > 5 ? "…" : ""}.`;
    set({ place });
    return null;
  };

  const users = draft.stores.filter((s) => (s.layout ?? draft.layouts[0].id) === L.id);
  const planned = Object.keys(L.place).filter((s) => products.some((p) => p.sku === s)).length;
  const hs = preview?.walks?.hyperspeed, lo = preview?.walks?.listOrder;
  const saved = hs && lo && lo.walk_m > 0 ? Math.round((1 - hs.walk_m / lo.walk_m) * 100) : 0;
  const onAisles = (c: string) => [...new Set(products.filter((p) => p.category === c).map((p) => preview?.placement[p.sku]?.[0]).filter(Boolean))].sort((a, b) => a! - b!);

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">How is each store laid out?</h2>
        <p className="mt-1 text-sm text-fg/60">
          Describe a store format once and use it for every store built the same way. SyncDispatch plans each picker's walk on this floor.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {draft.layouts.map((l, k) => (
          <button key={l.id + k} onClick={() => setLi(k)} className={`pill ${k === idx ? "bg-fg! text-white!" : "hover:bg-white/70"}`}>{l.name}</button>
        ))}
        <button onClick={() => addFormat(false)} className="pill flex items-center gap-1.5 text-fg/70 hover:text-fg" disabled={draft.layouts.length >= 8}><Plus size={14} /> New format</button>
        <button onClick={() => addFormat(true)} className="pill flex items-center gap-1.5 text-fg/70 hover:text-fg" disabled={draft.layouts.length >= 8}><Copy size={14} /> Duplicate</button>
        {draft.layouts.length > 1 && <button onClick={removeFormat} className="pill flex items-center gap-1.5 text-[#b4233d]"><Trash2 size={14} /> Remove</button>}
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,0.95fr)_minmax(0,1.05fr)]">
        <div className="card min-w-0 space-y-5 p-5 sm:p-6">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Format name"><input value={L.name} maxLength={40} onChange={(e) => set({ name: e.target.value })} className="setup-input" /></Field>
            <Field label="Used by">
              <p className="py-2 text-sm text-fg/65">{users.length ? users.map((s) => s.name).join(", ") : "No store yet (choose it in Stores)"}</p>
            </Field>
            <Field label="Aisles"><NumberInput label="Aisles" value={L.aisles} min={1} max={30} onChange={(v) => set({ aisles: v })} /></Field>
            <Field label="Bays per aisle" hint="shelf sections"><NumberInput label="Bays per aisle" value={L.bays} min={2} max={40} onChange={(v) => set({ bays: v })} /></Field>
            <Field label="Aisle spacing" hint="centre to centre"><NumberInput label="Aisle spacing" value={L.aisle_gap} min={1.5} max={8} step={0.1} unit="m" onChange={(v) => set({ aisle_gap: v })} /></Field>
            <Field label="Bay width"><NumberInput label="Bay width" value={L.bay_gap} min={0.6} max={5} step={0.1} unit="m" onChange={(v) => set({ bay_gap: v })} /></Field>
          </div>
          <Field label="Packing station" hint="on the front cross-aisle">
            <Segmented label="Packing station" value={L.pack} onChange={(v) => set({ pack: v })}
              options={[{ id: "left", label: "Left" }, { id: "centre", label: "Centre" }, { id: "right", label: "Right" }]} />
          </Field>

          <div>
            <p className="text-[13px] font-medium text-fg/70">Which aisles hold each category</p>
            <p className="text-xs text-fg/45">Leave a category on Auto and SyncDispatch places it, with popular items nearest the packing station.</p>
            <ul className="mt-3 space-y-2.5">
              {cats.map((c) => {
                const mine = L.category_aisles[c] ?? [];
                return (
                  <li key={c} className="min-w-0">
                    <div className="flex items-center gap-2 text-sm">
                      <i className="inline-block h-3 w-3 shrink-0 rounded-[4px]" style={{ background: colors[c] }} />
                      <span className="truncate font-medium">{c}</span>
                      <span className="num text-xs text-fg/45">{count[c]}</span>
                      <span className="num ml-auto shrink-0 text-xs text-fg/45">{mine.length ? "your choice" : `auto: ${onAisles(c).map((a) => `A${a}`).join(" ") || "…"}`}</span>
                    </div>
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {Array.from({ length: L.aisles }, (_, k) => k + 1).map((a) => (
                        <button key={a} onClick={() => toggleAisle(c, a)} aria-pressed={mine.includes(a)}
                          className={`num h-7 min-w-8 rounded-lg px-1.5 text-xs font-medium transition-colors ${mine.includes(a) ? "text-white" : "bg-fg/[0.05] text-fg/60 hover:bg-fg/10"}`}
                          style={mine.includes(a) ? { background: colors[c] } : undefined}>A{a}</button>
                      ))}
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>

          <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
            <p className="num mr-auto text-sm text-fg/65">{planned ? `${planned} of ${products.length} products placed by your planogram` : "No planogram: products placed automatically"}</p>
            <button onClick={() => setCsv(true)} className="btn-soft h-9 px-3.5 text-sm"><Upload size={14} /> Planogram CSV</button>
            {planned > 0 && <button onClick={() => set({ place: {} })} className="btn-soft h-9 px-3.5 text-sm"><RotateCcw size={14} /> Place automatically</button>}
          </div>
        </div>

        <div className="card min-w-0 p-5 sm:p-6 xl:sticky xl:top-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="font-semibold">Test a basket on this floor</p>
              <p className="text-xs text-fg/50">Hover a bay to see what's on it.</p>
            </div>
            <button onClick={() => setSeed((s) => s + 1)} className="btn-soft h-9 px-3.5 text-sm"><Dices size={15} /> New basket</button>
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5">
            {basket.map((sku) => {
              const p = products.find((x) => x.sku === sku)!;
              return <span key={sku} className="rounded-full bg-fg/[0.05] px-2.5 py-1 text-xs"><i className="mr-1.5 inline-block h-2 w-2 rounded-full align-middle" style={{ background: colors[p.category] }} />{p.name}</span>;
            })}
          </div>
          <div className="relative mt-3">
            {preview ? (
              <FloorPlan g={{ aisles: L.aisles, bays: L.bays, aisleGap: L.aisle_gap, bayGap: L.bay_gap, pack: preview.pack, length: preview.length }}
                placement={preview.placement} products={products} colors={colors}
                walks={{ hs: hs?.path, list: lo?.path }} stops={hs?.sequence} className="max-h-[560px]" />
            ) : <div className="grid h-72 place-items-center text-fg/40"><Loader2 className="animate-spin" /></div>}
            {busy && preview && <Loader2 size={16} className="absolute top-2 right-2 animate-spin text-fg/40" />}
          </div>
          {err && <Banner tone="error">{err}</Banner>}
          {hs && lo && (
            <div className="num mt-3 grid grid-cols-2 gap-3 text-sm">
              <div className="rounded-2xl bg-hs/[0.07] p-3">
                <p className="flex items-center gap-1.5 text-xs font-medium text-hs"><i className="inline-block h-[3px] w-4 rounded bg-hs" /> SyncDispatch walk</p>
                <p className="mt-1 text-xl font-semibold">{Math.round(hs.walk_m)} m</p>
                <p className="text-xs text-fg/55">pick {(hs.pick_s / 60).toFixed(1)} min{saved > 0 ? ` · ${saved}% shorter` : ""}</p>
              </div>
              <div className="rounded-2xl bg-tr/[0.08] p-3">
                <p className="flex items-center gap-1.5 text-xs font-medium text-tr-soft"><i className="inline-block h-[3px] w-4 rounded border-t-2 border-dashed border-tr" /> List order</p>
                <p className="mt-1 text-xl font-semibold">{Math.round(lo.walk_m)} m</p>
                <p className="text-xs text-fg/55">pick {(lo.pick_s / 60).toFixed(1)} min</p>
              </div>
            </div>
          )}
        </div>
      </div>

      {csv && (
        <CsvDialog title={`Planogram for ${L.name}`} columns="sku, aisle, bay" template={CSV_TEMPLATES.planogram} templateName="planogram.csv"
          note={<>Aisles and bays count from 1 at the front. Products you leave out are placed automatically.</>}
          onImport={importPlanogram} onClose={() => setCsv(false)} />
      )}
    </div>
  );
}
