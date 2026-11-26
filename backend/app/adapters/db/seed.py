"""Deterministic synthetic seed. Safe to run repeatedly: never duplicates rows or resets stock."""
from __future__ import annotations

import math
import random

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.adapters.db.models import Customer, Inventory, Product, Rider, Store
from app.config import Settings
from app.domain.geo import offset
from app.ports import GeoPoint

CATALOG: dict[str, list[tuple[str, list[str], int]]] = {
    # category: [(base name, pack sizes, base price in rupees)]
    "Fruits & Vegetables": [("Bananas Robusta", ["6 pcs", "12 pcs"], 45), ("Tomatoes Hybrid", ["500 g", "1 kg"], 32),
                            ("Onions", ["1 kg", "2 kg"], 40), ("Potatoes", ["1 kg", "2 kg"], 35),
                            ("Coriander Leaves", ["100 g"], 15), ("Apples Shimla", ["4 pcs", "1 kg"], 160),
                            ("Carrots Ooty", ["500 g"], 38), ("Green Chillies", ["100 g"], 12),
                            ("Cucumber", ["500 g"], 28), ("Lemons", ["4 pcs", "250 g"], 25),
                            ("Spinach Palak", ["250 g"], 22), ("Pomegranate", ["2 pcs", "1 kg"], 180),
                            ("Ginger", ["100 g", "250 g"], 30), ("Garlic", ["100 g", "250 g"], 40)],
    "Dairy & Eggs": [("Toned Milk", ["500 ml", "1 L"], 28), ("Curd", ["400 g", "1 kg"], 45),
                     ("Paneer", ["200 g", "500 g"], 90), ("Butter Salted", ["100 g", "500 g"], 58),
                     ("Eggs Farm Fresh", ["6 pcs", "12 pcs", "30 pcs"], 48), ("Cheese Slices", ["10 slices", "20 slices"], 140),
                     ("Ghee", ["200 ml", "500 ml", "1 L"], 160), ("Buttermilk", ["200 ml", "1 L"], 15),
                     ("Fresh Cream", ["200 ml"], 70)],
    "Bakery": [("Whole Wheat Bread", ["400 g"], 50), ("Multigrain Bread", ["400 g"], 60), ("Pav Buns", ["6 pcs", "12 pcs"], 35),
               ("Croissant Butter", ["2 pcs", "4 pcs"], 90), ("Rusk Elaichi", ["200 g", "500 g"], 45),
               ("Brown Bread", ["400 g"], 48), ("Burger Buns", ["4 pcs"], 40), ("Plum Cake", ["300 g"], 120)],
    "Snacks": [("Potato Chips Classic Salted", ["52 g", "130 g"], 20), ("Masala Peanuts", ["150 g", "400 g"], 40),
               ("Banana Chips Kerala", ["150 g", "400 g"], 60), ("Murukku", ["200 g"], 55),
               ("Nachos Cheese", ["60 g", "150 g"], 30), ("Digestive Biscuits", ["250 g", "1 kg"], 60),
               ("Cream Biscuits Chocolate", ["120 g", "300 g"], 30), ("Roasted Makhana", ["90 g", "200 g"], 99),
               ("Instant Noodles Masala", ["4 pack", "8 pack"], 56), ("Dark Chocolate 70%", ["50 g", "100 g"], 110)],
    "Beverages": [("Filter Coffee Powder", ["200 g", "500 g"], 160), ("Assam Tea", ["250 g", "500 g", "1 kg"], 140),
                  ("Orange Juice", ["200 ml", "1 L"], 30), ("Tender Coconut Water", ["200 ml", "1 L"], 45),
                  ("Cola", ["300 ml", "750 ml", "2 L"], 40), ("Mineral Water", ["500 ml", "1 L", "5 L"], 15),
                  ("Green Tea Bags", ["25 pcs", "100 pcs"], 150), ("Lassi Mango", ["200 ml"], 30),
                  ("Energy Drink", ["250 ml"], 125)],
    "Staples": [("Sona Masoori Rice", ["1 kg", "5 kg", "10 kg"], 75), ("Basmati Rice", ["1 kg", "5 kg"], 140),
                ("Whole Wheat Atta", ["1 kg", "5 kg", "10 kg"], 55), ("Toor Dal", ["500 g", "1 kg"], 90),
                ("Moong Dal", ["500 g", "1 kg"], 85), ("Sunflower Oil", ["1 L", "5 L"], 150),
                ("Groundnut Oil", ["1 L"], 190), ("Sugar", ["1 kg", "5 kg"], 48), ("Iodised Salt", ["1 kg"], 25),
                ("Rava Bombay", ["500 g", "1 kg"], 40), ("Poha Thick", ["500 g", "1 kg"], 45),
                ("Sambar Powder", ["100 g", "200 g"], 55), ("Turmeric Powder", ["100 g", "200 g"], 35)],
    "Household": [("Dishwash Liquid Lemon", ["500 ml", "1 L"], 110), ("Detergent Powder", ["1 kg", "4 kg"], 120),
                  ("Floor Cleaner", ["500 ml", "1 L"], 99), ("Garbage Bags Medium", ["30 pcs"], 90),
                  ("Toilet Cleaner", ["500 ml", "1 L"], 95), ("Paper Towels", ["2 rolls", "4 rolls"], 120),
                  ("Aluminium Foil", ["9 m", "25 m"], 99), ("Scrub Pads", ["3 pcs"], 45),
                  ("Mosquito Repellent Refill", ["45 ml"], 85), ("AA Batteries", ["4 pcs"], 120)],
    "Personal Care": [("Bath Soap Sandal", ["75 g", "4 x 75 g"], 45), ("Shampoo Anti-dandruff", ["180 ml", "340 ml"], 190),
                      ("Toothpaste Herbal", ["100 g", "200 g"], 95), ("Toothbrush Soft", ["1 pc", "4 pcs"], 40),
                      ("Hand Wash Refill", ["750 ml"], 99), ("Coconut Hair Oil", ["200 ml", "500 ml"], 110),
                      ("Face Wash Neem", ["100 ml"], 150), ("Sunscreen SPF 50", ["50 g"], 350),
                      ("Sanitary Pads XL", ["15 pcs", "30 pcs"], 180), ("Shaving Foam", ["200 g"], 230)],
}

FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Vihaan", "Meera", "Arjun", "Ishita", "Rohan", "Kavya", "Nikhil",
         "Sneha", "Farhan", "Lakshmi", "Pranav", "Zoya", "Suresh", "Tanvi", "Imran", "Nandini", "Ravi", "Pooja",
         "Kiran", "Harsha", "Deepa", "Manoj", "Asha", "Vikram", "Shreya", "Gautam"]
AREAS = ["Shivajinagar", "Richmond Town", "Ulsoor", "Cubbon Park", "MG Road", "Vasanth Nagar", "Frazer Town",
         "Shanthala Nagar", "Langford Town", "Domlur", "Sadashivanagar", "Malleshwaram", "Gandhinagar",
         "Chickpet", "Basavanagudi", "Wilson Garden", "Koramangala", "Indiranagar", "Cox Town", "Seshadripuram"]


VARIANT = {"Fruits & Vegetables": "Organic", "Dairy & Eggs": "A2", "Bakery": "Eggless", "Snacks": "Baked",
           "Beverages": "Sugar-free", "Staples": "Organic", "Household": "Eco", "Personal Care": "Herbal"}


def build_products(target: int = 200) -> list[dict]:
    rows: list[dict] = []
    cats = list(CATALOG.items())
    for variant in (False, True):
        combos = [[(cat, base, size, price, i) for base, sizes, price in items for i, size in enumerate(sizes)]
                  for cat, items in cats]
        idx = 0
        while len(rows) < target:
            progressed = False
            for c in combos:
                if idx < len(c) and len(rows) < target:
                    cat, base, size, price, i = c[idx]
                    mult = ([1.0, 1.85, 3.4][i] if i < 3 else 4.0) * (1.3 if variant else 1.0)
                    name = f"{VARIANT[cat]} {base} {size}" if variant else f"{base} {size}"
                    rows.append({"name": name, "category": cat, "unit": size,
                                 "price_paise": int(round(price * mult)) * 100})
                    progressed = True
            idx += 1
            if not progressed:
                break
    for n, r in enumerate(rows, start=1):
        r["sku"] = f"SKU-{n:04d}"
    return rows


def seed(session: Session, s: Settings) -> dict:
    rng = random.Random(s.seed)
    center = GeoPoint(s.city_center_lat, s.city_center_lng)
    rad = s.city_radius_km

    store_specs = [("S1", "North", 0.55 * rad, -0.15 * rad), ("S2", "East", -0.10 * rad, 0.60 * rad),
                   ("S3", "South-West", -0.50 * rad, -0.45 * rad)]
    stores = []
    for sid, label, n, e in store_specs:
        p = offset(center, n, e)
        stores.append({"id": sid, "name": f"HyperSpeed {s.city_name} {label}", "lat": p.lat, "lng": p.lng, "version": 1})

    products = build_products(200)
    assert len(products) == 200, len(products)

    inventory = []
    for st in stores:
        for p in products:
            roll = rng.random()
            if roll < 0.12:
                continue  # store does not carry this SKU
            on_hand = rng.choice([0, 1, 2, 3]) if roll < 0.22 else rng.randint(5, 60)
            inventory.append({"store_id": st["id"], "sku": p["sku"], "on_hand": on_hand, "reserved": 0, "version": 1})

    customers = []
    for i in range(20):
        ang, dist = rng.uniform(0, 6.283), rad * (rng.random() ** 0.5)
        p = offset(center, dist * math.cos(ang), dist * math.sin(ang))
        customers.append({"id": f"C{i + 1:02d}", "name": f"Demo Customer {i + 1:02d}", "area": AREAS[i % len(AREAS)],
                          "lat": p.lat, "lng": p.lng})

    riders = []
    for i in range(30):
        st = stores[i % 3]
        p = offset(GeoPoint(st["lat"], st["lng"]), rng.uniform(-0.9, 0.9), rng.uniform(-0.9, 0.9))
        riders.append({"id": f"R{i + 1:02d}", "name": f"{FIRST[i]} (demo rider)", "lat": p.lat, "lng": p.lng,
                       "status": "OFF_DUTY", "version": 1, "shift_seconds": 0.0, "work_seconds": 0.0,
                       "break_required": False})

    counts = {}
    for model, rows, key in ((Store, stores, "stores"), (Product, products, "products"),
                             (Customer, customers, "customers"), (Rider, riders, "riders"),
                             (Inventory, inventory, "inventory")):
        pk = list(model.__table__.primary_key.columns)[0]
        res = session.execute(insert(model).values(rows).on_conflict_do_nothing().returning(pk))
        counts[key] = {"wanted": len(rows), "inserted": len(res.all())}
    return counts
