import type { Leg, Run } from "../types";

/** The model city: a street every PITCH units. Real coordinates are scaled onto it, and trips follow its streets. */
export const PITCH = 4;
export const HALF = 40;
export type P2 = [number, number];

export function projector(run: Run) {
  const [la0, la1, lo0, lo1] = run.world.bbox;
  const cos = Math.cos((((la0 + la1) / 2) * Math.PI) / 180);
  const k = (2 * HALF - 2 * PITCH) / Math.max(la1 - la0, (lo1 - lo0) * cos);
  return (lat: number, lng: number): P2 => [(lng - (lo0 + lo1) / 2) * cos * k, -(lat - (la0 + la1) / 2) * k];
}
export type Projector = ReturnType<typeof projector>;

const line = (v: number) => Math.round(v / PITCH) * PITCH;
export const blockCentre = (v: number) => (Math.floor(v / PITCH) + 0.5) * PITCH;

/** Nearest point on a street. */
export function toStreet([x, z]: P2): P2 {
  return Math.abs(x - line(x)) < Math.abs(z - line(z)) ? [line(x), z] : [x, line(z)];
}

/** The crossing next to `a` in the direction of `b`. */
function crossing(a: P2, b: P2): P2 {
  const toward = (v: number, w: number) => (w > v ? Math.ceil(v / PITCH - 1e-6) : Math.floor(v / PITCH + 1e-6)) * PITCH;
  return Math.abs(a[0] - line(a[0])) < 1e-6 ? [a[0], toward(a[1], b[1])] : [toward(a[0], b[0]), a[1]];
}

export interface Path { pts: P2[]; cum: number[]; len: number }

/** Street route between two street points; `turn` picks which way round the block it goes. */
export function streetPath(a: P2, b: P2, turn: boolean): Path {
  const same = (i: 0 | 1) => Math.abs(a[i] - b[i]) < 1e-6 && Math.abs(a[i] - line(a[i])) < 1e-6;
  let raw: P2[] = [a, b];
  if (!same(0) && !same(1)) {
    const p = crossing(a, b), q = crossing(b, a);
    raw = [a, p, turn ? [q[0], p[1]] : [p[0], q[1]], q, b];
  }
  const pts = raw.filter((p, i) => i === 0 || Math.hypot(p[0] - raw[i - 1][0], p[1] - raw[i - 1][1]) > 1e-6);
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  return { pts, cum, len: cum[cum.length - 1] };
}

/** Position and direction of travel at fraction f of a path, and the index of the piece it is on. */
export function onPath(path: Path, f: number): { x: number; z: number; angle: number; i: number } {
  const { pts, cum, len } = path;
  if (pts.length < 2) return { x: pts[0][0], z: pts[0][1], angle: 0, i: 0 };
  const d = Math.max(0, Math.min(1, f)) * len;
  let i = 0;
  while (i < pts.length - 2 && cum[i + 1] < d) i++;
  const [ax, az] = pts[i], [bx, bz] = pts[i + 1], g = (d - cum[i]) / (cum[i + 1] - cum[i]);
  return { x: ax + (bx - ax) * g, z: az + (bz - az) * g, angle: Math.atan2(-(bz - az), bx - ax), i };
}

/** Street paths for a run's trips, worked out once per trip. Stores are entered from the street in front of them. */
export function makePaths(run: Run, at: Projector) {
  const doors = run.world.stores.map((s) => {
    const [x, z] = at(s.lat, s.lng);
    const c: P2 = [blockCentre(x), blockCentre(z)];
    return { id: s.id, name: s.name, lat: s.lat, lng: s.lng, centre: c, door: [c[0], c[1] + PITCH / 2] as P2 };
  });
  const point = (lat: number, lng: number): P2 => {
    const s = doors.find((d) => Math.abs(d.lat - lat) < 0.0006 && Math.abs(d.lng - lng) < 0.0006);
    return s ? s.door : toStreet(at(lat, lng));
  };
  const cache = new WeakMap<Leg, Path>();
  const path = (l: Leg) => {
    let p = cache.get(l);
    if (!p) { p = streetPath(point(...l.from), point(...l.to), Number(l.rider.slice(1)) % 2 === 0); cache.set(l, p); }
    return p;
  };
  return { doors, point, path };
}
export type CityPaths = ReturnType<typeof makePaths>;
