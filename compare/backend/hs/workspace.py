"""A company's own setup: its stores, store formats (floor layouts) and catalogue.

`build_world()` turns a setup into a world.World, so the same engine that runs the demo city
decides for the company's stores (`with world.using(w): ...`). Setups are stored in the database
(db.py); the API key is kept only as a SHA-256 hash.

Road data covers central Bengaluru only (world.BBOX): stores outside it are saved but flagged,
and the decision API refuses them until that city's road map is built.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import secrets
from collections import OrderedDict

from pydantic import BaseModel, Field

from .world import (AISLE_GAP, BBOX, CATEGORIES as DEMO_CATEGORIES, PACK_STATION, PRODUCTS as DEMO_PRODUCTS, SLOT_GAP,
                    STORES as DEMO_STORES, SUBSTITUTES as DEMO_SUBSTITUTES, Layout, World, walk_m)

MAX_STORES, MAX_LAYOUTS, MAX_SKUS = 50, 8, 2000
ID = r"^[A-Za-z0-9_-]{1,24}$"


class StoreIn(BaseModel):
    id: str | None = Field(None, pattern=ID)
    name: str = Field(min_length=1, max_length=40)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    pickers: int = Field(3, ge=1, le=30)
    riders: int = Field(8, ge=0, le=100)
    layout: str | None = Field(None, description="store format id; the first format when missing")


class LayoutIn(BaseModel):
    id: str = Field(pattern=ID)
    name: str = Field(min_length=1, max_length=40)
    aisles: int = Field(6, ge=1, le=30)
    bays: int = Field(8, ge=2, le=40, description="bays (shelf sections) along each aisle")
    aisle_gap: float = Field(3.0, ge=1.5, le=8, description="metres between aisle centres")
    bay_gap: float = Field(1.8, ge=0.6, le=5, description="metres between bay centres")
    pack: str = Field("left", pattern="^(left|centre|right)$", description="pick/pack station on the front cross-aisle")
    category_aisles: dict[str, list[int]] = Field(default_factory=dict, description="category -> aisles; others are placed automatically")
    place: dict[str, tuple[int, int]] = Field(default_factory=dict, description="planogram: sku -> [aisle, bay], overrides automatic placement")


class ProductIn(BaseModel):
    sku: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    name: str = Field(min_length=1, max_length=80)
    category: str = Field(min_length=1, max_length=40)
    price: float = Field(gt=0, le=1_000_000)
    popularity: float = Field(1, ge=0.1, le=100, description="relative order frequency; popular items go nearest the packing station")
    emoji: str = Field("📦", max_length=8)


class WorkspaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    stores: list[StoreIn] = Field(default_factory=list, max_length=MAX_STORES)
    layouts: list[LayoutIn] = Field(min_length=1, max_length=MAX_LAYOUTS)
    catalog: list[ProductIn] | None = Field(None, max_length=MAX_SKUS, description="None: the demo catalogue")


# ---------------------------------------------------------------- templates

def demo_layout() -> LayoutIn:
    """The demo store format, with the demo store's exact shelf positions."""
    return LayoutIn(id="standard", name="Standard", aisles=6, bays=8, aisle_gap=AISLE_GAP, bay_gap=SLOT_GAP, pack="left",
                    place={p["sku"]: (p["aisle"], p["slot"]) for p in DEMO_PRODUCTS})


def template(name: str, kind: str) -> WorkspaceIn:
    stores = [StoreIn(id=s["id"], name=s["name"], lat=s["lat"], lng=s["lng"], pickers=s["pickers"], riders=13 + (i == 0),
                      layout="standard") for i, s in enumerate(DEMO_STORES)] if kind == "demo" else []
    return WorkspaceIn(name=name, stores=stores, layouts=[demo_layout()], catalog=None)


# ---------------------------------------------------------------- normalising

class SetupError(ValueError):
    pass


def products_of(ws: WorkspaceIn) -> list[dict]:
    if ws.catalog is None:
        return [dict(p) for p in DEMO_PRODUCTS]
    return [p.model_dump() for p in ws.catalog]


def normalise(ws: WorkspaceIn) -> WorkspaceIn:
    """Unique ids, every store on a known format; raises SetupError for what cannot be fixed."""
    lids = [l.id for l in ws.layouts]
    if len(set(lids)) != len(lids):
        raise SetupError("two store formats have the same id")
    if ws.catalog is not None:
        skus = [p.sku for p in ws.catalog]
        dup = sorted({s for s in skus if skus.count(s) > 1})
        if dup:
            raise SetupError(f"duplicate sku: {', '.join(dup[:5])}")
    taken, stores = set(), []
    for s in ws.stores:
        if s.id and s.id in taken:
            raise SetupError(f"two stores have the id {s.id}")
        if s.id:
            taken.add(s.id)
    n = 0
    for s in ws.stores:
        sid = s.id
        if not sid:
            n += 1
            while f"S{n}" in taken:
                n += 1
            sid = f"S{n}"
            taken.add(sid)
        stores.append(s.model_copy(update={"id": sid, "layout": s.layout if s.layout in lids else lids[0]}))
    return ws.model_copy(update={"stores": stores})


def _pack_xy(l: LayoutIn) -> tuple[float, float]:
    if l.pack == "left":
        return PACK_STATION
    x = (l.aisles + 1) / 2 * l.aisle_gap if l.pack == "centre" else (l.aisles + 1) * l.aisle_gap
    return (round(x, 3), 0.0)


def _auto_aisles(cats: list[tuple[str, int]], aisles: list[int]) -> dict[str, list[int]]:
    """Categories in catalogue order on neighbouring aisles; spare aisles go to the biggest categories."""
    k, n = len(cats), len(aisles)
    if not k or not n:
        return {}
    if k >= n:
        return {c: [aisles[i * n // k]] for i, (c, _) in enumerate(cats)}
    share = {c: 1 for c, _ in cats}
    for _ in range(n - k):
        c = max(cats, key=lambda cn: cn[1] / share[cn[0]])[0]
        share[c] += 1
    out, a = {}, 0
    for c, _ in cats:
        out[c] = aisles[a:a + share[c]]
        a += share[c]
    return out


def _split(bays: int, weights: list[float]) -> list[range]:
    """Neighbouring blocks of bays, one per category, sized by weight (at least one bay each)."""
    k = len(weights)
    if k >= bays:                                   # more categories than bays: neighbours share bays
        return [range(i * bays // k, i * bays // k + 1) for i in range(k)]
    total, cum, edges = sum(weights), 0.0, [0]
    for i, w in enumerate(weights[:-1]):
        cum += w
        edges.append(max(edges[-1] + 1, min(round(bays * cum / total), bays - (k - 1 - i))))
    edges.append(bays)
    return [range(edges[i], edges[i + 1]) for i in range(k)]


def placement(l: LayoutIn, products: list[dict]) -> dict[str, tuple[int, int]]:
    """Where every sku sits in this format: planogram entries first, then automatic placement by
    category (popular items on the bays nearest the packing station; bays hold several skus when needed)."""
    skus = {p["sku"] for p in products}
    place = {s: (int(a), int(b)) for s, (a, b) in l.place.items()
             if s in skus and 1 <= int(a) <= l.aisles and 0 <= int(b) < l.bays}
    todo = [p for p in products if p["sku"] not in place]
    if not todo:
        return place
    geo = Layout(l.id, l.name, l.aisles, l.bays, l.aisle_gap, l.bay_gap, _pack_xy(l), {})
    cats: OrderedDict[str, list[dict]] = OrderedDict()
    for p in todo:
        cats.setdefault(p["category"], []).append(p)
    fixed = {c: sorted({a for a in l.category_aisles.get(c, []) if 1 <= a <= l.aisles}) for c in cats}
    fixed = {c: a for c, a in fixed.items() if a}
    free = [a for a in range(1, l.aisles + 1) if a not in {x for v in fixed.values() for x in v}] or list(range(1, l.aisles + 1))
    on = {**_auto_aisles([(c, len(v)) for c, v in cats.items() if c not in fixed], free), **fixed}
    # split each aisle's bays between the categories on it, in proportion to their sku counts
    by_aisle: dict[int, list[str]] = {}
    for c, aisles in on.items():
        for a in aisles:
            by_aisle.setdefault(a, []).append(c)
    spots: dict[str, list[tuple[int, int]]] = {c: [] for c in cats}
    for a, cs in by_aisle.items():
        for c, block in zip(cs, _split(l.bays, [len(cats[c]) / len(on[c]) for c in cs])):
            spots[c] += [(a, b) for b in block]
    for c, items in cats.items():
        pos = sorted(set(spots[c]), key=lambda ab: (walk_m(geo.pack, (ab[0] * l.aisle_gap, 1.5 + ab[1] * l.bay_gap), geo), ab))
        if not pos:
            pos = [(1, 0)]
        items = sorted(items, key=lambda p: -p["popularity"])         # stable: catalogue order breaks ties
        cap = math.ceil(len(items) / len(pos))
        for i, p in enumerate(items):
            place[p["sku"]] = pos[min(len(pos) - 1, i // cap)]
    return place


def inside_area(lat: float, lng: float) -> bool:
    la0, la1, lo0, lo1 = BBOX
    return la0 <= lat <= la1 and lo0 <= lng <= lo1


def checks(ws: WorkspaceIn) -> list[dict]:
    """What the setup still needs before the decision API can use it."""
    prods = products_of(ws)
    out_of_area = [s.name for s in ws.stores if not inside_area(s.lat, s.lng)]
    riders = sum(s.riders for s in ws.stores)
    per_bay = []
    used = {s.layout for s in ws.stores} or {ws.layouts[0].id}
    for l in ws.layouts:
        if l.id in used:
            counts: dict = {}
            for ab in placement(l, prods).values():
                counts[ab] = counts.get(ab, 0) + 1
            per_bay.append((l.name, max(counts.values()) if counts else 0, l.aisles * l.bays))
    crowded = [f"{n} ({m} per bay)" for n, m, _ in per_bay if m > 12]
    return [
        {"id": "stores", "ok": len(ws.stores) > 0, "label": "Stores added",
         "detail": f"{len(ws.stores)} store{'s' * (len(ws.stores) != 1)}" if ws.stores else "Add at least one store on the map"},
        {"id": "area", "ok": bool(ws.stores) and not out_of_area, "label": "Stores inside the road-data area",
         "detail": ("Outside: " + ", ".join(out_of_area[:4])) if out_of_area else "Road times come from the real road network"},
        {"id": "riders", "ok": riders > 0, "label": "Riders on shift", "detail": f"{riders} riders across all stores"},
        {"id": "catalog", "ok": len(prods) >= 6, "label": "Catalogue",
         "detail": f"{len(prods)} products in {len({p['category'] for p in prods})} categories"},
        {"id": "layout", "ok": not crowded, "label": "Every product has a shelf",
         "detail": ("Crowded bays: " + ", ".join(crowded)) if crowded else
                   "; ".join(f"{n}: most {m} per bay, {b} bays" for n, m, b in per_bay)},
    ]


def ready_error(ws: WorkspaceIn) -> str | None:
    bad = [c for c in checks(ws) if not c["ok"] and c["id"] in ("stores", "area", "riders", "catalog")]
    return f"{bad[0]['label']}: {bad[0]['detail']}" if bad else None


# ---------------------------------------------------------------- engine world

_worlds: OrderedDict[tuple[str, float], World] = OrderedDict()


def build_world(ws_id: str, ws: WorkspaceIn, version: float = 0.0) -> World:
    """The engine's view of a setup. Cached per saved version (keeps per-world caches warm)."""
    key = (ws_id, version)
    if key in _worlds:
        _worlds.move_to_end(key)
        return _worlds[key]
    prods = products_of(ws)
    layouts = {}
    for l in ws.layouts:
        layouts[l.id] = Layout(l.id, l.name, l.aisles, l.bays, l.aisle_gap, l.bay_gap, _pack_xy(l), placement(l, prods))
    first = next(iter(layouts.values()))
    for p in prods:                                     # shelf of the default format, for display
        p["aisle"], p["slot"] = first.place[p["sku"]]
    cats = list(dict.fromkeys(p["category"] for p in prods))
    stores = [{"id": s.id, "name": s.name, "lat": s.lat, "lng": s.lng, "pickers": s.pickers, "riders": s.riders,
               "layout": s.layout} for s in ws.stores]
    w = World(id=ws_id, name=ws.name, stores=stores, products=prods, categories=cats, layouts=layouts,
              store_layout={s.id: s.layout for s in ws.stores},
              substitutes=DEMO_SUBSTITUTES if ws.catalog is None else {})
    _worlds[key] = w
    while len(_worlds) > 32:
        _worlds.popitem(last=False)
    return w


# ---------------------------------------------------------------- keys

def new_id() -> str:
    return "ws_" + secrets.token_hex(5)


def new_key(ws_id: str) -> str:
    return f"hsk_{ws_id}_{secrets.token_urlsafe(24)}"


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def key_matches(key: str, stored_hash: str) -> bool:
    return hmac.compare_digest(key_hash(key), stored_hash)


def id_from_key(key: str) -> str | None:
    parts = key.split("_")
    return f"ws_{parts[2]}" if len(parts) >= 4 and parts[0] == "hsk" and parts[1] == "ws" else None


DEMO_CATEGORY_LIST = DEMO_CATEGORIES
