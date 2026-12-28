/** Company setup (/setup): types and calls for the setup API (backend/hs/workspace_api.py). */

export interface StoreIn { id?: string | null; name: string; lat: number; lng: number; pickers: number; riders: number; layout?: string | null }
export interface LayoutIn {
  id: string; name: string; aisles: number; bays: number; aisle_gap: number; bay_gap: number;
  pack: "left" | "centre" | "right"; category_aisles: Record<string, number[]>; place: Record<string, [number, number]>;
}
export interface ProductIn { sku: string; name: string; category: string; price: number; popularity: number; emoji?: string }
export interface WorkspaceIn { name: string; stores: StoreIn[]; layouts: LayoutIn[]; catalog: ProductIn[] | null }
export interface Check { id: string; ok: boolean; label: string; detail: string }
export interface WorkspaceView {
  id: string; name: string; updatedAt: number; workspace: WorkspaceIn; products: (ProductIn & { aisle?: number; slot?: number })[];
  placement: Record<string, Record<string, [number, number]>>; pack: Record<string, [number, number]>; checks: Check[];
}
export interface Walk { sequence: string[]; names: string[]; path: [number, number][]; walk_m: number; pick_s: number; pack_s: number }
export interface Preview { placement: Record<string, [number, number]>; pack: [number, number]; length: number; width: number; walks?: { hyperspeed: Walk; listOrder: Walk } }

/** Road data covers this box only (backend world.BBOX): lat_min, lat_max, lng_min, lng_max. */
export const AREA: [number, number, number, number] = [12.926381, 13.016819, 77.548508, 77.640692];
export const inArea = (lat: number, lng: number) => lat >= AREA[0] && lat <= AREA[1] && lng >= AREA[2] && lng <= AREA[3];

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let msg = r.statusText;
    try {
      const d = (await r.json()).detail ?? msg;
      msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => `${(x.loc ?? []).slice(1).join(".")}: ${x.msg}`).join("; ") : JSON.stringify(d);
    } catch { /* keep status text */ }
    throw Object.assign(new Error(msg), { status: r.status });
  }
  return r.json();
}
const auth = (key: string) => ({ Authorization: `Bearer ${key}`, "Content-Type": "application/json" });

export const setupApi = {
  create: (name: string, template: "blank" | "demo") =>
    fetch("/api/v1/workspaces", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, template }) })
      .then(j<WorkspaceView & { key: string }>),
  get: (id: string, key: string) => fetch(`/api/v1/workspaces/${id}`, { headers: auth(key) }).then(j<WorkspaceView>),
  /** keepalive: still delivered if the page is closing (small setups only: browsers cap such a body at 64 KB). */
  put: (id: string, key: string, ws: WorkspaceIn, keepalive = false) =>
    fetch(`/api/v1/workspaces/${id}`, { method: "PUT", headers: auth(key), body: JSON.stringify(ws), keepalive }).then(j<WorkspaceView>),
  rotate: (id: string, key: string) => fetch(`/api/v1/workspaces/${id}/key`, { method: "POST", headers: auth(key) }).then(j<{ key: string }>),
  preview: (layout: LayoutIn, catalog: ProductIn[] | null, items: { sku: string; qty: number }[], signal?: AbortSignal) =>
    fetch("/api/v1/layouts/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ layout, catalog, items }), signal })
      .then(j<Preview>),
  decide: (key: string, body: object) => fetch("/api/v1/decide", { method: "POST", headers: auth(key), body: JSON.stringify(body) }).then(j<any>), // eslint-disable-line @typescript-eslint/no-explicit-any
};

/* ---------------------------------------------------------------- saved login (this browser) */

const LS = "hs.setup";
export function savedLogin(): { id: string; key: string } | null {
  try { const v = JSON.parse(localStorage.getItem(LS) ?? "null"); return v?.id && v?.key ? v : null; } catch { return null; }
}
export const saveLogin = (id: string, key: string) => localStorage.setItem(LS, JSON.stringify({ id, key }));
export const forgetLogin = () => localStorage.removeItem(LS);

/* ---------------------------------------------------------------- CSV (paste from a spreadsheet) */

/** Rows keyed by lower-case header. Handles quotes, commas or tabs (pasted from a sheet), CRLF. */
export function parseCsv(text: string): Record<string, string>[] {
  const firstLine = text.split(/\r?\n/, 1)[0] ?? "";
  const sep = firstLine.includes("\t") && !firstLine.includes(",") ? "\t" : ",";
  const rows: string[][] = [];
  let row: string[] = [], cell = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; }
      else if (c === '"') quoted = false;
      else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === sep) { row.push(cell); cell = ""; }
    else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(cell); rows.push(row); row = []; cell = "";
    } else cell += c;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  const clean = rows.filter((r) => r.some((x) => x.trim() !== ""));
  if (clean.length < 2) return [];
  const head = clean[0].map((h) => h.trim().toLowerCase());
  return clean.slice(1).map((r) => Object.fromEntries(head.map((h, i) => [h, (r[i] ?? "").trim()])));
}

export const num = (v: string | undefined, d: number) => { const x = Number(v); return v !== undefined && v !== "" && Number.isFinite(x) ? x : d; };

export const CSV_TEMPLATES = {
  stores: "name,lat,lng,pickers,riders,format\nKoramangala 5th Block,12.9352,77.6245,3,8,standard\nIndiranagar,12.9719,77.6380,3,10,standard\n",
  catalog: "sku,name,category,price,popularity\nMLK-1L,Toned milk 1 L,Dairy,56,10\nBRD-400,Sandwich bread,Bakery,45,8\nCHP-52,Potato chips 52 g,Snacks,20,6\n",
  planogram: "sku,aisle,bay\nMLK-1L,1,1\nBRD-400,2,1\nCHP-52,3,5\n",
};

export function download(name: string, text: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export const newLayout = (n: number): LayoutIn => ({
  id: `format-${n}`, name: `Format ${n}`, aisles: 6, bays: 8, aisle_gap: 3, bay_gap: 1.8, pack: "left", category_aisles: {}, place: {},
});

/** Category colours for floor plans. They leave out the colours the whole app reserves (blue for SyncDispatch,
 * orange for Traditional, violet for the customer), so a shelf never looks like part of a walk. */
export const CAT_COLORS = ["#1f9d6b", "#d4405a", "#0e9bb0", "#7a8c12", "#5b6472", "#7c4a2d", "#c2417f", "#0f766e", "#a8823c", "#9f1d35", "#3f6212", "#64748b"];
