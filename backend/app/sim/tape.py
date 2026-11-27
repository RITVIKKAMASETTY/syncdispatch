"""Scenario tapes: EVERY outside event of a simulated day, generated before the run and saved with a SHA-256.

A policy reads tape events only when their simulated time arrives (the engine feeds them); hidden values
(actual picking and handover times, travel variation) are revealed only when the matching event happens.

Scenarios (built from the SAME seed's base tape; only the named conditions change):
  S1 normal day          S2 dinner surge (extra orders 19:00-20:30, base orders untouched)
  S3 S2 + heavy rain     S4 S2 + 30 % of dinner-shift riders absent
  S5 S2 + late restocks  S6 decision stress (burst so that >= 500 orders are active at once)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.sim.rng import clipped_lognormal, key_int, stream, weighted_choice

TAPE_VERSION = "tape-1"
SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S6")


def hhmm(s: str) -> int:
    """'19:30' -> seconds since local midnight; '26:00' allowed (next day)."""
    h, m = s.split(":")
    return int(h) * 3600 + int(m) * 60


@dataclass
class TapeOrder:
    id: str
    t: float
    point_id: str
    basket: list  # [[sku, qty], ...] sorted by sku
    mode: str
    backup: str | None
    substitutes: dict
    pick_s: float  # HIDDEN: actual picking time, revealed when picking ends
    handover_factor: float  # HIDDEN: actual handover = planned handover x factor
    origin: str  # base | surge | burst


@dataclass
class TapeRider:
    id: str
    shift_start: float
    shift_end: float
    start_store: str
    planned_break_after_s: float
    template: int
    absent: bool = False


@dataclass
class TapeRestock:
    id: str
    t: float
    store_id: str
    sku: str
    qty: int
    delayed: bool = False


@dataclass
class Tape:
    version: str
    scenario: str
    seed: int
    roster_size: int
    config_version: str
    config_sha256: str
    day: str
    timezone: str
    open_s: int
    close_s: int
    hard_stop_s: int
    travel_seed: int
    initial_stock: dict  # store -> {sku: qty}
    orders: list[TapeOrder]
    riders: list[TapeRider]
    restocks: list[TapeRestock]
    weather: list  # [[t, condition], ...]
    pickers: dict  # {"default": n, "windows": [[from_s, to_s, n], ...]}
    stress_bypass_capacity: bool
    disruptions: list = field(default_factory=list)
    notes: dict = field(default_factory=dict)

    def canonical(self) -> bytes:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.canonical()).hexdigest()

    def day_midnight_utc(self) -> datetime:
        d = date.fromisoformat(self.day)
        return datetime.combine(d, time(0), tzinfo=ZoneInfo(self.timezone)).astimezone(ZoneInfo("UTC"))

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / f"{self.scenario}-seed{self.seed}-r{self.roster_size}-{self.sha256[:12]}.json.gz"
        f.write_bytes(gzip.compress(self.canonical(), 6, mtime=0))
        return f

    @classmethod
    def load(cls, f: Path) -> "Tape":
        d = json.loads(gzip.decompress(f.read_bytes()))
        d["orders"] = [TapeOrder(**o) for o in d["orders"]]
        d["riders"] = [TapeRider(**r) for r in d["riders"]]
        d["restocks"] = [TapeRestock(**r) for r in d["restocks"]]
        return cls(**d)


# ---------------------------------------------------------------- demand model (pure, deterministic)

@dataclass
class World:
    """Static inputs the tape is generated from (map points, stores, products, travel matrix)."""
    stores: list[str]
    products: list[dict]  # sku, category
    points: list[dict]  # id, lat, lng (delivery points)
    store_of_point: dict  # delivery point -> nearest store (by dry base road time)
    bbox: dict


def area_weights(cfg: dict, seed: int, w: World) -> dict[str, float]:
    """P(order goes to point): area cell weight (seeded log-normal) shared equally by the cell's points."""
    cell_km = cfg["demand"]["area_cell_km"]
    lat0, lng0 = w.bbox["min_lat"], w.bbox["min_lng"]
    kx = 111.320 * math.cos(math.radians((w.bbox["min_lat"] + w.bbox["max_lat"]) / 2))
    cells: dict[tuple, list[str]] = {}
    for p in w.points:
        c = (int((p["lat"] - lat0) * 110.574 // cell_km), int((p["lng"] - lng0) * kx // cell_km))
        cells.setdefault(c, []).append(p["id"])
    sigma = cfg["demand"]["area_weight_sigma"]
    out: dict[str, float] = {}
    for c in sorted(cells):
        cw = math.exp(stream(seed, "area", f"{c[0]}:{c[1]}").gauss(0, sigma))
        for pid in sorted(cells[c]):
            out[pid] = cw / len(cells[c])
    s = sum(out.values())
    return {k: v / s for k, v in out.items()}


def sku_popularity(cfg: dict, seed: int, w: World) -> dict[str, float]:
    skus = sorted(p["sku"] for p in w.products)
    order = skus[:]
    stream(seed, "sku-rank").shuffle(order)
    a = cfg["demand"]["sku_zipf_exponent"]
    raw = {sku: 1.0 / (rank + 1) ** a for rank, sku in enumerate(order)}
    s = sum(raw.values())
    return {k: raw[k] / s for k in skus}


def _hourly_rate(cfg: dict) -> dict[int, float]:
    prof = {int(k): float(v) for k, v in cfg["demand"]["hourly_profile"].items()}
    total = sum(prof.values())
    return {h: cfg["demand"]["attempts_per_day"] * v / total / 3600.0 for h, v in prof.items()}  # per second


def _arrivals(seed: int, purpose: str, rate_fn, t0: float, t1: float) -> list[float]:
    """Time-varying Poisson process by thinning (deterministic for a seed/purpose)."""
    r = stream(seed, purpose)
    lam_max = max(rate_fn(t) for t in range(int(t0), int(t1), 60)) or 1e-9
    out, t = [], t0
    while True:
        t += r.expovariate(lam_max)
        if t >= t1:
            return out
        if r.random() * lam_max <= rate_fn(t):
            out.append(round(t, 3))


def _make_order(cfg: dict, seed: int, oid: str, t: float, origin: str, pts: list[str], pw: list[float],
                skus: list[str], sw: list[float], cat: dict, pop: dict) -> TapeOrder:
    dem, st = cfg["demand"], cfg["stores"]
    point = weighted_choice(stream(seed, "point", oid), pts, pw)
    rb = stream(seed, "basket", oid)
    n = int(weighted_choice(rb, list(dem["basket_distinct_weights"]), [float(x) for x in dem["basket_distinct_weights"].values()]))
    chosen: list[str] = []
    cand, wts = skus[:], sw[:]
    for _ in range(n):
        s = weighted_choice(rb, cand, wts)
        i = cand.index(s)
        cand.pop(i)
        wts.pop(i)
        chosen.append(s)
    qtys = {s: int(weighted_choice(rb, list(dem["qty_weights"]), [float(x) for x in dem["qty_weights"].values()])) for s in chosen}
    rc = stream(seed, "choice", oid)
    mode = weighted_choice(rc, list(dem["missing_item_weights"]), list(dem["missing_item_weights"].values()))
    backup = (["SEND_REST", "CANCEL"][rc.random() < 0.5]) if mode in ("SUBSTITUTE", "ASK_ME") else None
    subs = {}
    if mode == "SUBSTITUTE":
        for s in sorted(chosen):
            same = sorted((x for x in skus if cat[x] == cat[s] and x != s), key=lambda x: (-pop[x], x))
            subs[s] = same[0]
    units = sum(qtys.values())
    base = st["pick_base_s"] + st["pick_per_line_s"] * n + st["pick_per_extra_unit_s"] * (units - n)
    pick = base * clipped_lognormal(stream(seed, "pick", oid), st["pick_variation_sigma"], st["pick_variation_min"],
                                    st["pick_variation_max"])
    tr = cfg["travel"]
    hand = clipped_lognormal(stream(seed, "handover", oid), tr["handover_sigma"], tr["handover_min_factor"],
                             tr["handover_max_factor"])
    return TapeOrder(oid, t, point, [[s, qtys[s]] for s in sorted(chosen)], mode, backup, subs, round(pick, 3),
                     round(hand, 4), origin)


def planned_pick_s(cfg: dict, basket: list) -> float:
    """Planning ESTIMATE of picking time (no hidden variation): what planners and policies may use."""
    st = cfg["stores"]
    n = len(basket)
    units = sum(q for _, q in basket)
    return st["pick_base_s"] + st["pick_per_line_s"] * n + st["pick_per_extra_unit_s"] * (units - n)


def build_roster(cfg: dict, size: int, stores: list[str], store_share: dict[str, float]) -> list[TapeRider]:
    tpl = cfg["riders"]["shift_templates"]
    weights = [t[2] for t in tpl]
    exact = [size * w / sum(weights) for w in weights]
    counts = [int(x) for x in exact]
    for i in sorted(range(len(tpl)), key=lambda i: (-(exact[i] - counts[i]), i))[: size - sum(counts)]:
        counts[i] += 1
    # starting stores in proportion to each store's demand share (largest remainder, deterministic)
    out, n = [], 0
    for ti, c in enumerate(counts):
        alloc = {s: c * store_share[s] for s in stores}
        base = {s: int(v) for s, v in alloc.items()}
        for s in sorted(stores, key=lambda s: (-(alloc[s] - base[s]), s))[: c - sum(base.values())]:
            base[s] += 1
        seq = [s for s in stores for _ in range(base[s])]
        breaks = tpl[ti][3]  # staggered planned break times for this template (minutes of continuous work)
        for k in range(c):
            n += 1
            out.append(TapeRider(f"SR{n:03d}", hhmm(tpl[ti][0]), hhmm(tpl[ti][1]), seq[k],
                                 breaks[k % len(breaks)] * 60.0, ti))
    return out


def expected_daily_units(cfg: dict, pop: dict[str, float], store_share: dict[str, float]) -> dict:
    dem = cfg["demand"]
    bw = {int(k): float(v) for k, v in dem["basket_distinct_weights"].items()}
    e_lines = sum(k * v for k, v in bw.items()) / sum(bw.values())
    qw = {int(k): float(v) for k, v in dem["qty_weights"].items()}
    e_qty = sum(k * v for k, v in qw.items()) / sum(qw.values())
    n = dem["attempts_per_day"]
    return {s: {sku: n * share * min(1.0, e_lines * p) * e_qty for sku, p in pop.items()}
            for s, share in store_share.items()}


def build_tape(cfg: dict, cfg_sha: str, scenario: str, seed: int, roster_size: int, w: World) -> Tape:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario}")
    day = cfg["day"]
    open_s, close_s, hard = hhmm(day["open"]), hhmm(day["close"]), hhmm(day["hard_stop"])
    aw = area_weights(cfg, seed, w)
    pts = sorted(aw)
    pw = [aw[p] for p in pts]
    pop = sku_popularity(cfg, seed, w)
    skus = sorted(pop)
    sw = [pop[s] for s in skus]
    cat = {p["sku"]: p["category"] for p in w.products}
    share: dict[str, float] = {s: 0.0 for s in w.stores}
    for p, pr in aw.items():
        share[w.store_of_point[p]] += pr

    rate = _hourly_rate(cfg)

    def base_rate(t):
        return rate.get(int(t // 3600), 0.0)

    orders = [_make_order(cfg, seed, f"O{i + 1:05d}", t, "base", pts, pw, skus, sw, cat, pop)
              for i, t in enumerate(_arrivals(seed, "arrivals", base_rate, open_s, close_s))]
    with_surge = scenario in ("S2", "S3", "S4", "S5")
    if with_surge:
        sc = cfg["scenarios"]["S2"]
        a, b = hhmm(sc["surge_from"]), hhmm(sc["surge_to"])
        extra = sc["surge_factor"] - 1.0
        for i, t in enumerate(_arrivals(seed, "surge-arrivals", lambda t: base_rate(t) * extra if a <= t < b else 0.0, a, b)):
            orders.append(_make_order(cfg, seed, f"U{i + 1:05d}", t, "surge", pts, pw, skus, sw, cat, pop))
    stress = False
    if scenario == "S6":
        sc = cfg["scenarios"]["S6"]
        a, b = hhmm(sc["burst_from"]), hhmm(sc["burst_to"])
        rb = stream(seed, "burst")
        times = sorted(round(a + rb.random() * (b - a), 3) for _ in range(sc["burst_orders"]))
        for i, t in enumerate(times):
            orders.append(_make_order(cfg, seed, f"B{i + 1:05d}", t, "burst", pts, pw, skus, sw, cat, pop))
        stress = bool(sc["stress_bypass_capacity"])
    orders.sort(key=lambda o: (o.t, o.id))

    riders = build_roster(cfg, roster_size, w.stores, share)
    disruptions = []
    if scenario == "S4":
        dinner = [r for r in riders if r.template in cfg["riders"]["dinner_templates_for_s4"]]
        k = round(len(dinner) * cfg["riders"]["s4_absent_share"])
        for r in sorted(dinner, key=lambda r: (key_int(seed, "absence", r.id), r.id))[:k]:
            r.absent = True
        disruptions.append({"type": "rider_absence", "riders": sorted(r.id for r in riders if r.absent)})

    exp = expected_daily_units(cfg, pop, share)
    sk = cfg["stock"]
    initial = {s: {sku: int(round(exp[s][sku] * sk["initial_coverage"])) + sk["min_units"] for sku in skus}
               for s in w.stores}
    restocks: list[TapeRestock] = []
    top = sorted(skus, key=lambda x: (-pop[x], x))[: sk["s5_delayed_top_skus"]]
    for when, frac in sk["restocks"]:
        for s in w.stores:
            for sku in skus:
                q = int(round(exp[s][sku] * frac))
                if q <= 0:
                    continue
                t = hhmm(when)
                delayed = scenario == "S5" and when == sk["s5_delayed_restock"] and sku in top
                if delayed:
                    t += sk["s5_delay_min"] * 60
                restocks.append(TapeRestock(f"RS-{when}-{s}-{sku}", t, s, sku, q, delayed))
    if scenario == "S5":
        disruptions.append({"type": "restock_delay", "minutes": sk["s5_delay_min"], "skus": top})
    restocks.sort(key=lambda r: (r.t, r.id))

    weather = [[0, "DRY"]]
    if scenario == "S3":
        weather += [[hhmm(t), c] for t, c in cfg["scenarios"]["S3"]["weather"]]

    pk = cfg["stores"]["pickers"]
    return Tape(
        version=TAPE_VERSION, scenario=scenario, seed=seed, roster_size=roster_size,
        config_version=cfg["config_version"], config_sha256=cfg_sha, day=day["date"], timezone=day["timezone"],
        open_s=open_s, close_s=close_s, hard_stop_s=hard, travel_seed=key_int(seed, "travel"),
        initial_stock=initial, orders=orders, riders=riders, restocks=restocks, weather=weather,
        pickers={"default": pk["default"], "windows": [[hhmm(a), hhmm(b), n] for a, b, n in pk["windows"]]},
        stress_bypass_capacity=stress, disruptions=disruptions,
        notes={"attempts": len(orders), "by_origin": {o: sum(1 for x in orders if x.origin == o) for o in ("base", "surge", "burst")},
               "store_share": {k: round(v, 4) for k, v in share.items()}},
    )
