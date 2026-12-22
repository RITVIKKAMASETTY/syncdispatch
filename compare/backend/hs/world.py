"""City, stores, riders, catalogue and dark-store floor layout.

Customers, baskets and stock are synthetic. Store and customer locations are real
road points in central Bengaluru (OpenStreetMap). Travel times come from OSRM
(see routing.py); the straight-line constants here are only the fallback.
"""
from __future__ import annotations

import math
import random

# ---- travel assumptions -------------------------------------------------
ROAD_FACTOR = 1.35          # road km per straight-line km (urban grid)
SPEED_KMH = 22.0            # average two-wheeler speed incl. signals
MAX_SPEED_KMH = 28.0        # hard safety cap: no leg is ever faster than this
PICKUP_S = 45               # rider collects bags at the store
HANDOFF_S = 90              # park, walk, hand over at the customer door

# ---- costs (INR, same values as the main repo's sim/config.json) --------
RIDER_PER_H = 110.0
PICKER_PER_H = 90.0
PER_KM = 3.5

# ---- service window ------------------------------------------------------
SLA_MIN = 20                # promised delivery: 20 minutes from order

# ---- city ----------------------------------------------------------------
BBOX = (12.926381, 13.016819, 77.548508, 77.640692)  # lat_min, lat_max, lng_min, lng_max: OSRM zone, central Bengaluru

# Road-snapped store locations from the main project's map step (data/map/points/points.json).
STORES = [
    {"id": "S1", "name": "Sadashivanagar", "lat": 12.991554, "lng": 77.588546, "pickers": 4},
    {"id": "S2", "name": "Ulsoor", "lat": 12.9671, "lng": 77.615973, "pickers": 4},
    {"id": "S3", "name": "Basavanagudi", "lat": 12.953452, "lng": 77.578008, "pickers": 4},
]
STORE_BY_ID = {s["id"]: s for s in STORES}

CATEGORIES = ["Fruits & Vegetables", "Dairy & Eggs", "Bakery", "Snacks", "Beverages", "Household"]

# sku, name, category index, price (INR), emoji, popularity weight
_PRODUCTS = [
    ("FV01", "Bananas (6 pc)", 0, 48, "🍌", 6), ("FV02", "Tomatoes 500 g", 0, 32, "🍅", 7),
    ("FV03", "Onions 1 kg", 0, 45, "🧅", 7), ("FV04", "Apples 4 pc", 0, 120, "🍎", 4),
    ("FV05", "Potatoes 1 kg", 0, 38, "🥔", 6), ("FV06", "Spinach bunch", 0, 25, "🥬", 3),
    ("FV07", "Carrots 500 g", 0, 30, "🥕", 3), ("FV08", "Lemons 4 pc", 0, 20, "🍋", 3),
    ("DY01", "Toned Milk 1 L", 1, 56, "🥛", 10), ("DY02", "Curd 400 g", 1, 40, "🥣", 6),
    ("DY03", "Eggs (6 pc)", 1, 48, "🥚", 7), ("DY04", "Butter 100 g", 1, 58, "🧈", 4),
    ("DY05", "Paneer 200 g", 1, 90, "🧀", 4), ("DY06", "Cheese Slices", 1, 140, "🧀", 2),
    ("DY07", "Greek Yogurt", 1, 75, "🥛", 2), ("DY08", "Fresh Cream", 1, 65, "🥛", 1),
    ("BK01", "Sandwich Bread", 2, 45, "🍞", 8), ("BK02", "Brown Bread", 2, 55, "🍞", 4),
    ("BK03", "Burger Buns", 2, 40, "🍔", 2), ("BK04", "Croissant 2 pc", 2, 90, "🥐", 2),
    ("BK05", "Pav (8 pc)", 2, 35, "🥖", 3), ("BK06", "Muffins 2 pc", 2, 80, "🧁", 2),
    ("BK07", "Rusk 200 g", 2, 50, "🥨", 2), ("BK08", "Cake Slice", 2, 70, "🍰", 1),
    ("SN01", "Potato Chips", 3, 20, "🥔", 6), ("SN02", "Salted Peanuts", 3, 45, "🥜", 3),
    ("SN03", "Chocolate Bar", 3, 50, "🍫", 5), ("SN04", "Biscuits", 3, 30, "🍪", 6),
    ("SN05", "Instant Noodles", 3, 14, "🍜", 7), ("SN06", "Popcorn", 3, 40, "🍿", 2),
    ("SN07", "Namkeen 200 g", 3, 55, "🥨", 3), ("SN08", "Granola Bar", 3, 35, "🥜", 2),
    ("BV01", "Cola 750 ml", 4, 40, "🥤", 5), ("BV02", "Orange Juice 1 L", 4, 110, "🧃", 3),
    ("BV03", "Mineral Water 1 L", 4, 20, "💧", 7), ("BV04", "Green Tea 25", 4, 150, "🍵", 2),
    ("BV05", "Coffee 100 g", 4, 190, "☕", 2), ("BV06", "Coconut Water", 4, 45, "🥥", 3),
    ("BV07", "Energy Drink", 4, 110, "⚡", 2), ("BV08", "Lassi 200 ml", 4, 25, "🥛", 3),
    ("HH01", "Dish Soap", 5, 99, "🧽", 3), ("HH02", "Detergent 1 kg", 5, 140, "🧺", 3),
    ("HH03", "Toilet Paper 4", 5, 160, "🧻", 3), ("HH04", "Hand Wash", 5, 85, "🧴", 2),
    ("HH05", "Garbage Bags", 5, 70, "🗑️", 2), ("HH06", "Floor Cleaner", 5, 120, "🧹", 2),
    ("HH07", "Batteries AA 4", 5, 110, "🔋", 1), ("HH08", "Matchbox Pack", 5, 20, "🔥", 1),
]

PRODUCTS = [
    {"sku": s, "name": n, "category": CATEGORIES[c], "aisle": c + 1, "slot": i % 8,
     "price": p, "emoji": e, "popularity": w}
    for i, (s, n, c, p, e, w) in enumerate(_PRODUCTS)
]
PRODUCT_BY_SKU = {p["sku"]: p for p in PRODUCTS}

# ---- dark-store floor layout (metres) ------------------------------------
# Six parallel aisles; the pick/pack station is at the front (y = 0) left.
AISLE_GAP = 3.0
SLOT_GAP = 1.8
AISLE_LEN = 2 * 1.5 + 7 * SLOT_GAP + 1.5   # front cross-aisle at y=0, back cross-aisle at y=AISLE_LEN
PACK_STATION = (0.0, 0.0)
WALK_MPS = 1.0          # walking with a trolley
PICK_BASE_S = 25        # print list, take trolley
PICK_PER_UNIT_S = 7     # reach, scan, place
PACK_BASE_S = 40
PACK_PER_ITEM_S = 4


def shelf_xy(sku: str) -> tuple[float, float]:
    p = PRODUCT_BY_SKU[sku]
    return (p["aisle"] * AISLE_GAP, 1.5 + p["slot"] * SLOT_GAP)


def walk_points(a: tuple[float, float], b: tuple[float, float]) -> list[tuple[float, float]]:
    """Points of the walk from a to b: along an aisle, or via the front/back cross-aisle."""
    if abs(a[0] - b[0]) < 1e-9:
        return [a, b]
    via_front = a[1] + b[1]
    via_back = (AISLE_LEN - a[1]) + (AISLE_LEN - b[1])
    y = 0.0 if via_front <= via_back else AISLE_LEN
    return [a, (a[0], y), (b[0], y), b]


def walk_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    pts = walk_points(a, b)
    return sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in zip(pts, pts[1:]))


# ---- geography -----------------------------------------------------------
def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6371.0
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def road_km(a, b) -> float:
    return haversine_km(a, b) * ROAD_FACTOR


def travel_s(a, b) -> float:
    return road_km(a, b) / SPEED_KMH * 3600.0


def zone_of(lat: float, lng: float) -> str:
    la0, la1, lo0, lo1 = BBOX
    r = min(2, max(0, int((lat - la0) / (la1 - la0) * 3)))
    c = min(2, max(0, int((lng - lo0) / (lo1 - lo0) * 3)))
    return f"Z{(2 - r) * 3 + c + 1}"


def store_pos(store_id: str) -> tuple[float, float]:
    s = STORE_BY_ID[store_id]
    return (s["lat"], s["lng"])


# ---- initial state -------------------------------------------------------
# Swaps a shopper would accept (both directions). Anything not listed has no substitute:
# milk is never replaced by butter, onions never by carrots.
_SUB_PAIRS = [("BK01", "BK02"), ("BK03", "BK05"), ("DY02", "DY07"), ("SN01", "SN07"), ("SN01", "SN06"),
              ("SN02", "SN07"), ("SN03", "SN08"), ("SN04", "BK07"), ("BV03", "BV06"), ("HH01", "HH04")]
SUBSTITUTES: dict[str, list[str]] = {}
for _a, _b in _SUB_PAIRS:
    SUBSTITUTES.setdefault(_a, []).append(_b)
    SUBSTITUTES.setdefault(_b, []).append(_a)


def initial_inventory(seed: int) -> dict[str, dict[str, int]]:
    """Units per store per SKU. A few SKUs start low at each store (seeded)."""
    rng = random.Random(seed * 7919 + 11)
    inv: dict[str, dict[str, int]] = {}
    for s in STORES:
        inv[s["id"]] = {p["sku"]: rng.randint(10, 24) + p["popularity"] for p in PRODUCTS}
        for sku in rng.sample([p["sku"] for p in PRODUCTS], 6):
            inv[s["id"]][sku] = rng.randint(0, 3)
    return inv


def initial_riders(count: int, seed: int, by_store: dict[str, int] | None = None) -> list[dict]:
    """Riders spread evenly over the stores, or `by_store` riders at each store (a staffing plan)."""
    rng = random.Random(seed * 104729 + 3)
    homes = ([sid for sid, n in sorted(by_store.items()) for _ in range(n)] if by_store
             else [STORES[i % len(STORES)]["id"] for i in range(count)])
    riders = []
    for i, home in enumerate(homes):
        lat, lng = store_pos(home)
        riders.append({
            "id": f"R{i + 1:02d}", "home": home,
            "lat": lat + rng.uniform(-0.0004, 0.0004), "lng": lng + rng.uniform(-0.0004, 0.0004),
        })
    return riders
