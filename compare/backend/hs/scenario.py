"""Seeded scenario generator: one immutable scenario shared by both policies."""
from __future__ import annotations

import json
import math
import random
from pathlib import Path
from dataclasses import dataclass, field

from .world import BBOX, SLA_MIN, W, haversine_km, initial_inventory, initial_riders, zone_of

DEMAND_PATTERNS = ("normal", "peak", "surge")
DISTRIBUTIONS = ("balanced", "clustered")
DISRUPTION_TYPES = ("rain", "riders", "stockout")
# Defaults (minutes into the hour). The judge's order lands at minute 36, inside every window.
DISRUPTION_DEFAULTS = {
    "rain": {"start_min": 15, "end_min": 50, "demand_boost": 0.5},     # +50 % orders while it rains
    "riders": {"start_min": 20, "end_min": 55, "share": 0.5},          # half of one store's riders log off
    "stockout": {"start_min": 10, "end_min": 60, "top_n": 4},          # supplier truck late at one store
}

# Customer homes are drawn from 2,050 road-snapped points. In the clustered layout
# most demand sits around Ulsoor/Shivajinagar, so its nearest store (S2) gets
# overloaded while the other stores have spare capacity.
# Local tastes (synthetic, off unless ScenarioConfig.local_tastes): how much more or less each store's
# neighbourhood buys from a category than the city as a whole.
#   Sadashivanagar: family homes - fresh food, dairy, household.  Ulsoor: offices and young renters -
#   snacks, drinks, bakery.  Basavanagudi: older neighbourhood - dairy, fresh food, less on drinks.
TASTES = {
    "S1": {"Fruits & Vegetables": 1.5, "Dairy & Eggs": 1.3, "Bakery": 1.0, "Snacks": 0.7, "Beverages": 0.8, "Household": 1.2},
    "S2": {"Fruits & Vegetables": 0.6, "Dairy & Eggs": 0.9, "Bakery": 1.2, "Snacks": 1.6, "Beverages": 1.6, "Household": 0.7},
    "S3": {"Fruits & Vegetables": 1.3, "Dairy & Eggs": 1.5, "Bakery": 0.8, "Snacks": 0.9, "Beverages": 0.6, "Household": 1.1},
}


def basket_weights(store_id: str | None) -> list[float]:
    """Item weights for a basket: popularity, times the local taste of the customer's nearest store."""
    if store_id is None:
        return [p["popularity"] for p in W.products]
    taste = TASTES.get(store_id, {})   # the demo neighbourhoods; other stores buy like the city
    return [p["popularity"] * taste.get(p["category"], 1.0) for p in W.products]


def nearest_store(lat: float, lng: float) -> str:
    return min(W.stores, key=lambda st: haversine_km((lat, lng), (st["lat"], st["lng"])))["id"]


HOTSPOTS = [((12.9750, 77.6080), 0.9), ((12.9640, 77.6250), 0.8), ((12.9450, 77.5950), 1.2)]
HOTSPOT_WEIGHTS = [0.45, 0.35, 0.20]
SERVICE_RADIUS_KM = 3.5
LOCAL_RUSH_KM = 0.5     # decay radius of the neighbourhood rush around the customer's pin
JUDGE_AT = 0.6          # judge order time as a fraction of the demand window (the rush)
_POINTS = json.loads((Path(__file__).with_name("points.json")).read_text())["points"]


@dataclass
class ScenarioConfig:
    seed: int = 42
    order_count: int = 100
    window_min: int = 60
    riders: int = 40
    demand: str = "peak"
    distribution: str = "clustered"
    customer_order: dict | None = None   # {"items":[{"sku","qty"}], "lat", "lng"}
    local_rush: float = 0.0              # share of other orders placed around the customer's pin
    disruptions: list = field(default_factory=list)   # [{"type": "rain" | "riders" | "stockout", ...overrides}]
    riders_by_store: dict | None = None  # {"S1": 5, ...}: riders based at each store; total must equal riders
    pickers_by_store: dict | None = None # {"S1": 3, ...}: pickers on shift at each store (default: each store's own)
    local_tastes: bool = False           # baskets follow TASTES of the customer's nearest store
    inventory: dict | None = None        # {"S1": {"FV01": 20, ...}, ...}: starting stock (default: initial_inventory)
    # the real world drifting away from what the system knows (used by the ETA learning demo):
    # {"road_slowdown": 1.2, "door_extra_s": {"Z5": 180}}. Only actual rider travel changes; road-time
    # estimates, dispatch and the ETA formula keep the old numbers, as they would in reality.
    world_change: dict | None = None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class Scenario:
    config: ScenarioConfig
    orders: list[dict]
    inventory: dict[str, dict[str, int]]
    riders: list[dict]
    judge_order_id: str | None = None
    disruptions: list[dict] = field(default_factory=list)   # resolved: seconds, rider ids, skus, text
    stores: list[dict] = field(default_factory=lambda: [dict(s) for s in W.stores])


def _arrival(rng: random.Random, pattern: str, window_s: float) -> float:
    if pattern == "normal":
        return rng.uniform(0, window_s)
    if pattern == "peak":
        return rng.triangular(0, window_s, window_s * 0.5)
    # surge: 45 % of orders land in a 5-minute burst in the middle
    if rng.random() < 0.45:
        mid = window_s * 0.5
        return rng.uniform(mid - 150, mid + 150)
    return rng.uniform(0, window_s)


def service_points() -> list[tuple[float, float]]:
    """Road points within 3.5 km of a store of the world in use (computed once per world)."""
    cache = W.world.cache
    if "points" not in cache:
        cache["points"] = [tuple(p) for p in _POINTS
                           if min(haversine_km(p, (st["lat"], st["lng"])) for st in W.stores) <= SERVICE_RADIUS_KM]
    return cache["points"]


def _cluster_w() -> list[list[float]]:
    cache = W.world.cache
    if "cluster_w" not in cache:
        cache["cluster_w"] = [[math.exp(-haversine_km(p, c) / r) for p in service_points()] for c, r in HOTSPOTS]
    return cache["cluster_w"]


def _location(rng: random.Random, distribution: str) -> tuple[float, float]:
    """A real road point inside the service area (within 3.5 km of a store)."""
    if distribution == "clustered" and rng.random() < 0.8:
        k = rng.choices(range(len(HOTSPOTS)), HOTSPOT_WEIGHTS)[0]
        return rng.choices(service_points(), _cluster_w()[k])[0]
    return rng.choice(service_points())


def _basket(rng: random.Random, weights: list[float] | None = None) -> list[dict]:
    n = rng.choices([1, 2, 3, 4, 5, 6], [8, 22, 28, 22, 13, 7])[0]
    skus: list[str] = []
    weights = weights or [p["popularity"] for p in W.products]
    while len(skus) < n:
        s = rng.choices(W.products, weights)[0]["sku"]
        if s not in skus:
            skus.append(s)
    return [{"sku": s, "qty": rng.choices([1, 2, 3], [70, 25, 5])[0]} for s in skus]


def _make_order(oid: str, t: float, lat: float, lng: float, items: list[dict], judge: bool) -> dict:
    full = [{"sku": i["sku"], "name": W.product_by_sku[i["sku"]]["name"], "emoji": W.product_by_sku[i["sku"]]["emoji"],
             "qty": int(i["qty"]), "price": W.product_by_sku[i["sku"]]["price"]} for i in items]
    return {"id": oid, "judge": judge, "created_t": round(t, 1), "promised_t": round(t + SLA_MIN * 60, 1),
            "lat": round(lat, 6), "lng": round(lng, 6), "zone": zone_of(lat, lng), "items": full}


def build_scenario(cfg: ScenarioConfig) -> Scenario:
    if cfg.demand not in DEMAND_PATTERNS or cfg.distribution not in DISTRIBUTIONS:
        raise ValueError("unknown demand pattern or distribution")
    rng = random.Random(cfg.seed)
    window_s = cfg.window_min * 60.0
    orders = []
    rush_w = None
    if cfg.customer_order and cfg.local_rush > 0:
        # A rush in the customer's own neighbourhood: the realistic case where their nearest
        # store and its riders are swamped (office hours ending, rain, a match on TV).
        pin = (float(cfg.customer_order["lat"]), float(cfg.customer_order["lng"]))
        rush_w = [math.exp(-haversine_km(p, pin) / LOCAL_RUSH_KM) for p in service_points()]
    def place():
        if rush_w and rng.random() < cfg.local_rush:
            return rng.choices(service_points(), rush_w)[0]
        return _location(rng, cfg.distribution)

    taste = {st["id"]: basket_weights(st["id"]) for st in W.stores} if cfg.local_tastes else None

    def basket(lat, lng):
        return _basket(rng, taste[nearest_store(lat, lng)] if taste else None)

    for _ in range(cfg.order_count):
        t = _arrival(rng, cfg.demand, window_s)
        lat, lng = place()
        orders.append((t, lat, lng, basket(lat, lng)))
    specs = _disruption_specs(cfg)
    for d in specs:
        if d["type"] == "rain" and d["demand_boost"] > 0:
            # people order more when it rains: extra orders spread over the rain window
            span = (d["end_min"] - d["start_min"]) / max(1, cfg.window_min)
            for _ in range(round(cfg.order_count * d["demand_boost"] * span)):
                t = rng.uniform(d["start_min"] * 60, d["end_min"] * 60)
                lat, lng = place()
                orders.append((t, lat, lng, basket(lat, lng)))
    orders.sort(key=lambda o: o[0])
    out = [_make_order(f"O{i + 1:04d}", *o, judge=False) for i, o in enumerate(orders)]

    judge_id = None
    if cfg.customer_order:
        co = cfg.customer_order
        items = [i for i in co["items"] if i["sku"] in W.product_by_sku and int(i["qty"]) > 0]
        if not items:
            raise ValueError("customer order has no valid items")
        # The judge's order arrives in the evening rush (60 % into the window), when
        # orders are already waiting at every stage and both systems are under load.
        judge_id = "YOU-001"
        out.append(_make_order(judge_id, window_s * JUDGE_AT, float(co["lat"]), float(co["lng"]), items, judge=True))
        out.sort(key=lambda o: o["created_t"])

    inv = initial_inventory(cfg.seed)
    if cfg.inventory is not None:
        if set(cfg.inventory) != set(inv) or any(set(cfg.inventory[s]) != set(inv[s]) for s in inv):
            raise ValueError("inventory must give every product at every store")
        inv = {s: {k: max(0, int(v)) for k, v in cfg.inventory[s].items()} for s in inv}
    if cfg.riders_by_store is not None:
        if set(cfg.riders_by_store) - {s["id"] for s in W.stores} or sum(cfg.riders_by_store.values()) != cfg.riders:
            raise ValueError("riders_by_store must use known stores and add up to riders")
    riders = initial_riders(cfg.riders, cfg.seed, cfg.riders_by_store)
    judge = next((o for o in out if o["judge"]), None)
    stores = [dict(s) for s in W.stores]
    for s in stores:
        if cfg.pickers_by_store and s["id"] in cfg.pickers_by_store:
            s["pickers"] = max(1, int(cfg.pickers_by_store[s["id"]]))
    return Scenario(config=cfg, orders=out, inventory=inv, riders=riders, judge_order_id=judge_id,
                    disruptions=_resolve(specs, judge, riders, inv), stores=stores)


def _disruption_specs(cfg: ScenarioConfig) -> list[dict]:
    out = []
    for d in cfg.disruptions or []:
        kind = d.get("type")
        if kind not in DISRUPTION_TYPES:
            raise ValueError(f"unknown disruption {kind!r}")
        spec = {"type": kind, **DISRUPTION_DEFAULTS[kind], **{k: v for k, v in d.items() if v is not None}}
        spec["start_min"] = max(0.0, min(float(spec["start_min"]), cfg.window_min))
        spec["end_min"] = max(spec["start_min"] + 1, float(spec["end_min"]))
        out.append(spec)
    return out


def _resolve(specs: list[dict], judge: dict | None, riders: list[dict], inv: dict) -> list[dict]:
    """Turn disruption requests into concrete, seeded facts shared by both systems."""
    name = {st["id"]: st["name"] for st in W.stores}
    # store-level shocks hit the customer's own nearest store (else the busiest one, Ulsoor)
    target = min(W.stores, key=lambda st: haversine_km((judge["lat"], judge["lng"]), (st["lat"], st["lng"])))["id"] if judge \
        else ("S2" if "S2" in W.store_by_id else W.stores[0]["id"])
    out = []
    for d in specs:
        t0, t1 = d["start_min"] * 60, d["end_min"] * 60
        base = {"type": d["type"], "t0": round(t0, 1), "t1": round(t1, 1)}
        if d["type"] == "rain":
            out.append({**base, "label": "Heavy rain", "demandBoost": d["demand_boost"],
                        "detail": f"Roads at most 20 km/h (rain road network), about {round(d['demand_boost'] * 100)}% more orders."})
        elif d["type"] == "riders":
            sid = d.get("store") or target
            home = sorted((r["id"] for r in riders if r["home"] == sid), key=lambda x: int(x[1:]))
            k = max(1, math.ceil(len(home) * float(d["share"])))
            out.append({**base, "label": "Rider shortage", "store": sid, "riders": home[:k],
                        "detail": f"{k} of {len(home)} riders based at {name[sid]} log off (bike trouble, rain gear)."})
        else:
            sid = d.get("store") or target
            top = [p["sku"] for p in sorted(W.products, key=lambda p: -p["popularity"])[:int(d["top_n"])]]
            mine = [i["sku"] for i in judge["items"]] if judge else []
            skus = d.get("skus") or list(dict.fromkeys(top + mine))
            out.append({**base, "label": "Stock-out", "store": sid, "skus": skus,
                        "detail": f"Supplier truck late at {name[sid]}: "
                                  + ", ".join(W.product_by_sku[k]["name"] for k in skus) + " run out until it arrives."})
    return out
