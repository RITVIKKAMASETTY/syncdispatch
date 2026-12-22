"""Which items each store should hold for tomorrow's evening rush, in the same shelf space.

Item history: 12 weeks of units sold per store, item and day (synthetic, built on forecast.history's
order counts). Each neighbourhood has its own tastes (scenario.TASTES); the model is not told them.

Forecast: units of each item at each store from 7 to 10 pm tomorrow = the order forecast for those
hours x that store's units per order of the item over the last 4 weeks. Compared on 2 held-back weeks
with "one list for every store" (the city-wide mix) and "same as last week".

Baseline: what a chain does without local data - every store gets the same mix (the city-wide share
of each item) in its own shelf space.

Plan: each store keeps exactly the same number of units (shelf space). Units go one at a time to the
item most likely to sell one more (Poisson demand), which gives the most expected sales for the space.

Check: the simulator runs the 7-10 pm rush with local tastes, once with the one-list stock and once
with the plan, same orders and riders.
"""
from __future__ import annotations

import datetime as dt
import heapq
import math
import random
from functools import lru_cache

import numpy as np
from scipy.stats import poisson

from . import forecast as F
from .scenario import _basket, basket_weights
from .world import PRODUCTS, STORES, initial_inventory

WINDOW = [19, 20, 21]                 # 7 to 10 pm, the evening rush
WEEKS_FOR_MIX = 4
MIN_UNITS = 2                         # keep every item on the shelf
SKUS = [p["sku"] for p in PRODUCTS]


@lru_cache(maxsize=1)
def units_per_order() -> dict[str, np.ndarray]:
    """True units of each item per order at each store (and for the city's average customer), from
    the simulator's own basket rule with local tastes. Used only to generate the history."""
    out = {}
    for sid in [s["id"] for s in STORES] + [None]:
        rng, w, tot = random.Random(7), basket_weights(sid), np.zeros(len(SKUS))
        for _ in range(20000):
            for it in _basket(rng, w):
                tot[SKUS.index(it["sku"])] += it["qty"]
        out[sid or "city"] = tot / 20000
    return out


@lru_cache(maxsize=2)
def item_history(today: dt.date) -> np.ndarray:
    """units[day, store, item]: evening (7-10 pm) units sold. Deterministic for a given date."""
    h = F.history(today)
    hours = [F.HOURS.index(x) for x in WINDOW]
    orders = h["orders"][:, :, hours].sum(axis=2)             # [day, store]
    rate = units_per_order()
    rng = np.random.default_rng(F.SEED + 1)
    out = np.zeros((F.DAYS, len(STORES), len(SKUS)), dtype=int)
    for d in range(F.DAYS):
        for si, st in enumerate(STORES):
            mean = orders[d, si] * rate[st["id"]]
            out[d, si] = rng.poisson(rng.gamma(30, mean / 30))    # a little extra day-to-day spread
    return out


def _mix(units: np.ndarray, orders: np.ndarray, days: range, pooled: bool) -> np.ndarray:
    """Units per order of each item over `days` [store, item]; pooled = one city-wide mix for every store."""
    u, o = units[days.start:days.stop].sum(axis=0), orders[days.start:days.stop].sum(axis=0)
    if pooled:
        city = u.sum(axis=0) / max(1, o.sum())
        return np.tile(city, (len(STORES), 1))
    return u / np.maximum(1, o)[:, None]


def _evening_orders(today: dt.date) -> np.ndarray:
    h = F.history(today)
    return h["orders"][:, :, [F.HOURS.index(x) for x in WINDOW]].sum(axis=2)


@lru_cache(maxsize=2)
def evaluate(today: dt.date) -> dict:
    """Held-back 2 weeks: error in evening units per store and item, given that evening's orders."""
    units, orders = item_history(today), _evening_orders(today)
    errs = {"model": [], "oneList": [], "sameAsLastWeek": []}
    for d in range(F.DAYS - F.TEST_DAYS, F.DAYS):
        past = range(d - 7 * WEEKS_FOR_MIX, d)
        actual = units[d]
        errs["model"].append(np.abs(orders[d][:, None] * _mix(units, orders, past, False) - actual).mean())
        errs["oneList"].append(np.abs(orders[d][:, None] * _mix(units, orders, past, True) - actual).mean())
        errs["sameAsLastWeek"].append(np.abs(units[d - 7] - actual).mean())
    return {"testDays": F.TEST_DAYS, "unitMae": {k: round(float(np.mean(v)), 2) for k, v in errs.items()}}


def allocate(demand: np.ndarray, capacity: int) -> np.ndarray:
    """Units per item for one store: MIN_UNITS each, then each unit to the item with the highest
    chance of selling it (Poisson). That maximises expected units sold for the shelf space."""
    s = np.full(len(demand), MIN_UNITS)
    left = capacity - s.sum()
    heap = [(-poisson.sf(MIN_UNITS, lam), i) for i, lam in enumerate(demand)]   # P(demand > units held)
    heapq.heapify(heap)
    while left > 0 and heap:
        _, i = heapq.heappop(heap)
        s[i] += 1
        left -= 1
        heapq.heappush(heap, (-poisson.sf(s[i], demand[i]), i))
    return s


def expected_short(demand: np.ndarray, stock: np.ndarray) -> np.ndarray:
    """Expected units customers want but can't get: E[(D - s)+] for Poisson D."""
    return demand * poisson.sf(stock - 1, demand) - stock * poisson.sf(stock, demand)


def capacity(today: dt.date) -> dict[str, int]:
    """Shelf space: units each store holds today (the simulator's starting stock)."""
    return {sid: sum(v.values()) for sid, v in initial_inventory(check_seed(today)).items()}


def one_list(share: np.ndarray, cap: int) -> np.ndarray:
    """The same mix at every store: `cap` units split by city-wide share (largest remainder)."""
    raw = share / share.sum() * cap
    out = np.floor(raw).astype(int)
    for i in np.argsort(-(raw - out))[: cap - out.sum()]:
        out[i] += 1
    return out


def check_seed(today: dt.date) -> int:
    return int((today + dt.timedelta(days=1)).strftime("%Y%m%d")) % 100000


def plan(rain: str = "none", today: dt.date | None = None) -> dict:
    today = today or F._today()
    day = F.plan(rain, today)
    units, orders = item_history(today), _evening_orders(today)
    mix = _mix(units, orders, range(F.DAYS - 7 * WEEKS_FOR_MIX, F.DAYS), False)
    city_mix = _mix(units, orders, range(F.DAYS - 7 * WEEKS_FOR_MIX, F.DAYS), True)[0]
    evening = {h["hour"]: h for h in day["hours"] if h["hour"] in WINDOW}
    cap = capacity(today)
    stores, need, spare = [], {}, {}
    for si, st in enumerate(STORES):
        sid = st["id"]
        n_orders = sum(next(x for x in evening[hr]["stores"] if x["store"] == sid)["orders"] for hr in WINDOW)
        demand = n_orders * mix[si]
        now = one_list(city_mix, cap[sid])
        new = allocate(demand, cap[sid])
        short_now, short_new = expected_short(demand, now), expected_short(demand, new)
        items = []
        for i, p in enumerate(PRODUCTS):
            items.append({"sku": p["sku"], "name": p["name"], "emoji": p["emoji"], "category": p["category"],
                          "demand": round(float(demand[i]), 1), "low": int(poisson.ppf(0.1, demand[i])),
                          "high": int(poisson.ppf(0.9, demand[i])), "current": int(now[i]), "plan": int(new[i]),
                          "shortNow": round(float(short_now[i]), 1), "shortPlan": round(float(short_new[i]), 1)})
            # for moves today: units below the busy-evening level (90th percentile), or comfortably above it
            busy = int(poisson.ppf(0.9, demand[i]))
            if now[i] < busy:
                need.setdefault(p["sku"], []).append([sid, busy - int(now[i])])
            elif now[i] > busy + 3:
                spare.setdefault(p["sku"], []).append([sid, int(now[i]) - busy - 3])
        # category mix here against the city's, for "what sells more here"
        cat = {}
        for i, p in enumerate(PRODUCTS):
            c = cat.setdefault(p["category"], [0.0, 0.0])
            c[0] += mix[si][i]
            c[1] += city_mix[i]
        stores.append({
            "id": sid, "name": st["name"], "orders": round(n_orders), "units": int(now.sum()),
            "unitsWanted": round(float(demand.sum())),
            "shortNow": round(float(short_now.sum()), 1), "shortPlan": round(float(short_new.sum()), 1),
            "tastes": [{"category": k, "vsCity": round(v[0] / v[1], 2)} for k, v in sorted(cat.items())],
            "items": sorted(items, key=lambda x: -abs(x["plan"] - x["current"])),
        })
    # moves between stores today: an item that would run short in one store and is spare in another
    moves = []
    for sku, outs in spare.items():
        for dst in need.get(sku, []):
            for src in outs:
                n = min(src[1], dst[1])
                if n > 0:
                    moves.append({"sku": sku, "name": next(p["name"] for p in PRODUCTS if p["sku"] == sku),
                                  "from": src[0], "to": dst[0], "units": n})
                    src[1] -= n
                    dst[1] -= n
    moves.sort(key=lambda m: -m["units"])
    return {"date": day["date"], "weekday": day["weekday"], "rain": rain, "window": WINDOW,
            "stores": stores, "moves": moves[:12], "accuracy": evaluate(today),
            "shortNow": round(sum(s["shortNow"] for s in stores), 1), "shortPlan": round(sum(s["shortPlan"] for s in stores), 1)}


def inventory(p: dict, key: str) -> dict[str, dict[str, int]]:
    """key "current" (one list) or "plan" -> stock for ScenarioConfig.inventory."""
    return {s["id"]: {it["sku"]: it[key] for it in s["items"]} for s in p["stores"]}
