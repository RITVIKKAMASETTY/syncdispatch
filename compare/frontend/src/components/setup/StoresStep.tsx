import { useCallback, useMemo, useState } from "react";
import { Marker, Rectangle, Tooltip } from "react-leaflet";
import { MapPin, Trash2, Upload } from "lucide-react";
import MapBase from "../MapBase";
import { storeIcon } from "../markers";
import { AREA, CSV_TEMPLATES, inArea, num, type StoreIn, type WorkspaceIn } from "../../lib/workspace";
import { Banner, CsvDialog, NumberInput } from "./ui";

const r6 = (v: number) => Math.round(v * 1e6) / 1e6;

export default function StoresStep({ draft, edit }: { draft: WorkspaceIn; edit: (f: (w: WorkspaceIn) => WorkspaceIn) => void }) {
  const [active, setActive] = useState<number | null>(null);
  const [csv, setCsv] = useState(false);
  const area = useMemo<[number, number][]>(() => [[AREA[0], AREA[2]], [AREA[1], AREA[3]]], []);
  const bounds = useMemo<[number, number][]>(() => draft.stores.length > 1 ? draft.stores.map((s) => [s.lat, s.lng]) : area,
    // refit only when stores are added or removed, not while dragging one
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [draft.stores.length, area]);

  const update = (i: number, patch: Partial<StoreIn>) => edit((w) => ({ ...w, stores: w.stores.map((s, k) => (k === i ? { ...s, ...patch } : s)) }));
  const remove = (i: number) => { edit((w) => ({ ...w, stores: w.stores.filter((_, k) => k !== i) })); setActive(null); };
  const add = useCallback((lat: number, lng: number) => {
    edit((w) => ({ ...w, stores: [...w.stores, { name: `Store ${w.stores.length + 1}`, lat: r6(lat), lng: r6(lng), pickers: 3, riders: 8, layout: w.layouts[0]?.id }] }));
    setActive(draft.stores.length);
  }, [edit, draft.stores.length]);

  const importRows = (rows: Record<string, string>[], mode: "replace" | "add") => {
    const fmt = (v?: string) => draft.layouts.find((l) => l.id === v || l.name.toLowerCase() === (v ?? "").toLowerCase())?.id ?? draft.layouts[0].id;
    const bad: string[] = [];
    const stores: StoreIn[] = rows.map((r, i) => {
      const lat = num(r.lat ?? r.latitude, NaN), lng = num(r.lng ?? r.lon ?? r.longitude, NaN);
      if (!r.name || !Number.isFinite(lat) || !Number.isFinite(lng)) bad.push(`row ${i + 2}`);
      return { name: (r.name || `Store ${i + 1}`).slice(0, 40), lat: r6(lat), lng: r6(lng), pickers: Math.max(1, Math.min(30, Math.round(num(r.pickers, 3)))),
        riders: Math.max(0, Math.min(100, Math.round(num(r.riders, 8)))), layout: fmt(r.format ?? r.layout) };
    });
    if (bad.length) return `Each row needs a name, lat and lng. Check ${bad.slice(0, 4).join(", ")}${bad.length > 4 ? "…" : ""}.`;
    edit((w) => ({ ...w, stores: mode === "replace" ? stores : [...w.stores, ...stores] }));
    return null;
  };

  const outside = draft.stores.filter((s) => !inArea(s.lat, s.lng));
  const pickers = draft.stores.reduce((a, s) => a + s.pickers, 0), riders = draft.stores.reduce((a, s) => a + s.riders, 0);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Where are your dark stores?</h2>
          <p className="mt-1 text-sm text-fg/60">Click the map to add a store, drag a pin to move it. Or paste your store list from a spreadsheet.</p>
        </div>
        <button onClick={() => setCsv(true)} className="btn-soft h-10 px-4 text-sm"><Upload size={15} /> Import CSV</button>
      </div>

      <div className="card relative h-[min(460px,60vh)] overflow-hidden p-0">
        <MapBase theme="light" bounds={bounds} onClick={add}>
          <Rectangle bounds={area} pathOptions={{ color: "#2468e8", weight: 1.5, dashArray: "6 6", fillOpacity: 0.035, interactive: false }} />
          {draft.stores.map((s, i) => (
            <Marker key={`${i}-${s.id ?? ""}`} position={[s.lat, s.lng]} draggable
              icon={storeIcon(active === i ? "#2468e8" : inArea(s.lat, s.lng) ? "#17191e" : "#d4405a", active === i, String(i + 1))}
              eventHandlers={{
                click: () => setActive(i),
                dragend: (e) => { const ll = e.target.getLatLng(); update(i, { lat: r6(ll.lat), lng: r6(ll.lng) }); setActive(i); },
              }}>
              <Tooltip direction="top" offset={[0, -18]}>{s.name}</Tooltip>
            </Marker>
          ))}
        </MapBase>
        <div className="pointer-events-none absolute bottom-3 left-3 z-[500] rounded-full bg-white/90 px-3 py-1.5 text-xs text-fg/70 shadow-sm">
          <span className="mr-1.5 inline-block h-2.5 w-4 rounded-sm border border-dashed border-hs bg-hs/10 align-middle" />
          Road data area: real road times inside
        </div>
      </div>

      {outside.length > 0 && (
        <Banner tone="warn">
          {outside.map((s) => s.name).join(", ")} {outside.length === 1 ? "is" : "are"} outside the road-data area. This demo has road data
          for central Bengaluru only, so the decision API refuses those stores until that city's road map is built (a one-time step).
        </Banner>
      )}

      {draft.stores.length === 0 ? (
        <div className="card grid place-items-center gap-2 p-10 text-center">
          <MapPin className="text-hs" />
          <p className="font-medium">No stores yet</p>
          <p className="max-w-sm text-sm text-fg/60">Click inside the blue box on the map to drop your first store. You can rename it and set its staff below.</p>
        </div>
      ) : (
        <div className="card overflow-hidden p-0">
          <div className="num flex flex-wrap gap-x-5 gap-y-1 border-b border-line px-5 py-3 text-sm text-fg/60">
            <span><b className="text-fg">{draft.stores.length}</b> stores</span>
            <span><b className="text-fg">{pickers}</b> pickers</span>
            <span><b className="text-fg">{riders}</b> riders on shift</span>
          </div>
          <ul className="divide-y divide-line">
            {draft.stores.map((s, i) => {
              const ok = inArea(s.lat, s.lng);
              return (
                <li key={i} onFocusCapture={() => setActive(i)}
                  className={`grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 px-4 py-3 sm:grid-cols-[auto_minmax(0,1.4fr)_88px_88px_minmax(0,1fr)_auto] sm:px-5 ${active === i ? "bg-hs/[0.04]" : ""}`}>
                  <span className={`num grid h-7 w-7 place-items-center rounded-full text-xs font-semibold text-white ${ok ? (active === i ? "bg-hs" : "bg-fg") : "bg-[#d4405a]"}`}>{i + 1}</span>
                  <div className="min-w-0">
                    <input value={s.name} maxLength={40} aria-label={`Store ${i + 1} name`} onChange={(e) => update(i, { name: e.target.value })} className="setup-input font-medium" />
                    <p className="num mt-1 truncate text-xs text-fg/45">{s.id ? `${s.id} · ` : ""}{s.lat.toFixed(4)}, {s.lng.toFixed(4)}{ok ? "" : " · outside road data"}</p>
                  </div>
                  <button onClick={() => remove(i)} aria-label={`Remove ${s.name}`} className="grid h-9 w-9 place-items-center rounded-full text-fg/45 hover:bg-[#fdecee] hover:text-[#b4233d] sm:order-last"><Trash2 size={16} /></button>
                  <label className="col-span-3 flex items-center gap-2 text-xs text-fg/55 sm:col-span-1 sm:block">
                    <span className="w-16 sm:mb-1 sm:block sm:w-auto">Pickers</span>
                    <NumberInput label={`${s.name} pickers`} value={s.pickers} min={1} max={30} onChange={(v) => update(i, { pickers: v })} className="w-full" />
                  </label>
                  <label className="col-span-3 flex items-center gap-2 text-xs text-fg/55 sm:col-span-1 sm:block">
                    <span className="w-16 sm:mb-1 sm:block sm:w-auto">Riders</span>
                    <NumberInput label={`${s.name} riders`} value={s.riders} min={0} max={100} onChange={(v) => update(i, { riders: v })} className="w-full" />
                  </label>
                  <label className="col-span-3 flex items-center gap-2 text-xs text-fg/55 sm:col-span-1 sm:block">
                    <span className="w-16 sm:mb-1 sm:block sm:w-auto">Format</span>
                    <select value={s.layout ?? draft.layouts[0].id} onChange={(e) => update(i, { layout: e.target.value })} className="setup-input">
                      {draft.layouts.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
                    </select>
                  </label>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {csv && (
        <CsvDialog title="Import stores" columns="name, lat, lng, pickers, riders, format" template={CSV_TEMPLATES.stores} templateName="stores.csv"
          note={<>Format is a store format's id or name from the next step; leave it empty for <b>{draft.layouts[0].name}</b>.</>}
          onImport={importRows} onClose={() => setCsv(false)} />
      )}
    </div>
  );
}
