/**
 * The maths behind the Lab, with the same rules as the backend:
 * store floor and walks: backend/hs/world.py (Layout, walk_points) and picking.py (shortest_sequence, exact up to 7 items);
 * matching: one joint assignment, as engine.py does with SciPy. Here the cost is riding distance only.
 */
export type P = [number, number];
export const FLOOR = { aisles: 6, bays: 8, gap: 3, bay: 1.8, length: 17.1, pack: [0, 0] as P };
export const AISLES = ["Fruits & vegetables", "Dairy & eggs", "Bakery", "Snacks", "Beverages", "Household"];
export const AISLE_COLOR = ["#3aa675", "#e0607a", "#d99a3d", "#8b78d8", "#2fa3bd", "#7d8798"];

const NAMES: Record<string, string> = Object.fromEntries((
  "FV|Bananas|Tomatoes|Onions|Apples|Potatoes|Spinach|Carrots|Lemons;DY|Milk|Curd|Eggs|Butter|Paneer|Cheese Slices|Greek Yogurt|Fresh Cream;" +
  "BK|Sandwich Bread|Brown Bread|Burger Buns|Croissant|Pav|Muffins|Rusk|Cake Slice;SN|Potato Chips|Peanuts|Chocolate Bar|Biscuits|Instant Noodles|Popcorn|Namkeen|Granola Bar;" +
  "BV|Cola|Orange Juice|Mineral Water|Green Tea|Coffee|Coconut Water|Energy Drink|Lassi;HH|Dish Soap|Detergent|Toilet Paper|Hand Wash|Garbage Bags|Floor Cleaner|Batteries|Matchbox"
).split(";").flatMap((g) => { const [k, ...n] = g.split("|"); return n.map((x, i) => [`${k}0${i + 1}`, x]); }));
export const SKUS = Object.keys(NAMES);
export const nameOf = (sku: string) => NAMES[sku] ?? sku;
export const placeOf = (sku: string): P => { const i = SKUS.indexOf(sku); return [Math.floor(i / 8) + 1, i % 8]; };
export const shelfOf = (sku: string): P => { const [a, b] = placeOf(sku); return [a * FLOOR.gap, 1.5 + b * FLOOR.bay]; };

/** Along the aisle, or round by whichever cross-aisle is nearer. */
export function walkPoints(a: P, b: P): P[] {
  if (Math.abs(a[0] - b[0]) < 1e-9) return [a, b];
  const y = a[1] + b[1] <= 2 * FLOOR.length - a[1] - b[1] ? 0 : FLOOR.length;
  return [a, [a[0], y], [b[0], y], b];
}
const len = (p: P[]) => p.slice(1).reduce((s, q, i) => s + Math.abs(q[0] - p[i][0]) + Math.abs(q[1] - p[i][1]), 0);

export interface Walk { pts: P[]; cum: number[]; total: number; stops: number[] }
/** The full walk: packing desk, every item in this order, back to the desk. `stops` = metres walked at each item. */
export function walkFor(skus: string[]): Walk {
  const at = [FLOOR.pack, ...skus.map(shelfOf), FLOOR.pack];
  const pts: P[] = [FLOOR.pack], stops: number[] = [];
  let done = 0;
  for (let i = 1; i < at.length; i++) {
    const seg = walkPoints(at[i - 1], at[i]);
    pts.push(...seg.slice(1)); done += len(seg);
    if (i < at.length - 1) stops.push(done);
  }
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + Math.abs(pts[i][0] - pts[i - 1][0]) + Math.abs(pts[i][1] - pts[i - 1][1]));
  return { pts, cum, total: done, stops };
}

function permutations<T>(xs: T[], visit: (p: T[]) => void, k = 0) {
  if (k === xs.length) return visit(xs);
  for (let i = k; i < xs.length; i++) { [xs[k], xs[i]] = [xs[i], xs[k]]; permutations(xs, visit, k + 1); [xs[k], xs[i]] = [xs[i], xs[k]]; }
}

/** The shortest order to pick up to 7 items, found by trying every order. */
export function shortestOrder(skus: string[]): string[] {
  const n = skus.length, at = [FLOOR.pack, ...skus.map(shelfOf)];
  const d = at.map((a) => at.map((b) => len(walkPoints(a, b))));
  let best = Infinity, order: number[] = [];
  permutations(Array.from({ length: n }, (_, i) => i + 1), (p) => {
    let s = d[0][p[0]] + d[p[n - 1]][0];
    for (let i = 1; i < n && s < best; i++) s += d[p[i - 1]][p[i]];
    if (s < best - 1e-9) { best = s; order = [...p]; }
  });
  return order.map((i) => skus[i - 1]);
}

export function randomBasket(n = 6): string[] {
  const pool = [...SKUS], out: string[] = [];
  while (out.length < n) out.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
  return out;
}

/* ------------------------------------------------------------------ riders and orders */
export interface Board { riders: P[]; orders: P[] }
const dist = (a: P, b: P) => Math.hypot(a[0] - b[0], a[1] - b[1]);

/** Each order in turn takes the nearest rider still free. */
export function oneByOne({ riders, orders }: Board): number[] {
  const free = new Set(riders.map((_, i) => i));
  return orders.map((o) => { const r = [...free].reduce((a, b) => (dist(riders[b], o) < dist(riders[a], o) ? b : a)); free.delete(r); return r; });
}
/** All orders and riders matched together for the least total distance. */
export function allTogether({ riders, orders }: Board): number[] {
  let best = Infinity, out: number[] = [];
  permutations(riders.map((_, i) => i), (p) => { const s = orders.reduce((a, o, i) => a + dist(riders[p[i]], o), 0); if (s < best - 1e-9) { best = s; out = p.slice(0, orders.length); } });
  return out;
}
/** Board units to minutes: 1 unit = 250 m, roads 1.35 x the straight line, 22 km/h (world.py). */
export const minutes = (b: Board, m: number[]) => m.map((r, i) => (dist(b.riders[r], b.orders[i]) * 0.25 * 1.35 * 60) / 22);
export const BOARD = { w: 22, d: 14 };
export function randomBoard(n = 6): Board {
  const pts: P[] = [];
  while (pts.length < 2 * n) {
    const p: P = [(Math.random() - 0.5) * (BOARD.w - 3), (Math.random() - 0.5) * (BOARD.d - 3)];
    if (pts.every((q) => dist(p, q) > 1.9)) pts.push(p);
  }
  return { riders: pts.slice(0, n), orders: pts.slice(n) };
}
export const FIRST_BOARD: Board = {
  riders: [[-8, -3], [-3.5, 1.5], [1, -2.5], [5, 2], [8.5, -4], [-7, 4.5]],
  orders: [[-1.5, -1], [2.8, 0.5], [6.8, -1.2], [9, 3.5], [-5.6, -0.5], [-2, 5]],
};
