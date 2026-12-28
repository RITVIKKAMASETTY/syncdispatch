"""Condition lab: one hard situation (rush hour, rain, rider shortage, stock-out), both systems, same orders.

Each case is a fixed scenario recipe. Both policies run on the identical scenario (same orders, stock,
riders, rain and log-offs); this module only summarises what they did differently, with the numbers
measured inside the condition's time window.
"""
from __future__ import annotations

import statistics
from functools import lru_cache

from .engine import HYPERSPEED, TRADITIONAL, rain_windows, scenario_points, simulate
from .metrics import kpis
from .routing import RAIN_MAX_KMH, RAIN_OSRM_URL, Router, osrm_available
from .scenario import ScenarioConfig, build_scenario
from .world import W

POLICIES = (TRADITIONAL, HYPERSPEED)

# window: the minutes the condition lasts; orders placed inside it are the ones compared.
CASES: dict[str, dict] = {
    "normal": {"label": "A normal hour", "window": (0, 60),
               "cfg": dict(order_count=90, demand="normal", distribution="balanced")},
    "rush": {"label": "Rush hour", "window": (22, 38),
             "cfg": dict(order_count=130, demand="surge", distribution="clustered")},
    "rain": {"label": "Heavy rain", "window": (15, 50),
             "cfg": dict(order_count=100, demand="peak", distribution="clustered", disruptions=[{"type": "rain"}])},
    "riders": {"label": "Rider shortage", "window": (20, 55),
               "cfg": dict(order_count=100, demand="peak", distribution="clustered", disruptions=[{"type": "riders"}])},
    "stockout": {"label": "Stock-out", "window": (10, 60),
                 "cfg": dict(order_count=100, demand="peak", distribution="clustered", disruptions=[{"type": "stockout"}])},
}
RIDERS = 40
BUCKET_MIN = 5


def _avg(xs):
    return round(sum(xs) / len(xs), 2) if xs else 0.0


def _p90(xs):
    if not xs:
        return 0.0
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(0.9 * len(xs)))], 2)


def _window_stats(orders: dict, recs: dict, t0: float, t1: float) -> dict:
    ids = [oid for oid, o in orders.items() if t0 <= o["created_t"] < t1]
    dur, late, eta, stages = [], 0, [], {"queue": [], "pick": [], "rider": [], "ride": []}
    missing = subs = not_nearest = cross = batched = cancelled = 0
    for oid in ids:
        r, o = recs[oid], orders[oid]
        missing += len(r["missing"])
        subs += len(r["substitutions"])
        sa = r["stages"].get("STORE_ASSIGNED", {})
        if sa and sa["chosen"] != sa["nearest"]:
            not_nearest += 1
        if r["status"] != "DELIVERED":
            cancelled += 1
            continue
        st = r["stage_t"]
        dur.append((r["delivered_t"] - o["created_t"]) / 60)
        late += r["delivered_t"] > o["promised_t"]
        if r["eta_pred_t"]:
            eta.append(abs(r["delivered_t"] - r["eta_pred_t"]) / 60)
        stages["queue"].append((st["PICKING"] - o["created_t"]) / 60)
        stages["pick"].append((st["PACKED"] - st["PICKING"]) / 60)
        stages["rider"].append((st["OUT_FOR_DELIVERY"] - st["PACKED"]) / 60)
        stages["ride"].append((r["delivered_t"] - st["OUT_FOR_DELIVERY"]) / 60)
        cross += bool(r["stages"]["RIDER_ASSIGNED"].get("crossStore"))
        batched += bool(r["batch_id"])
    n = len(ids)
    return {
        "orders": n, "delivered": len(dur), "cancelled": cancelled,
        "avgMin": _avg(dur), "p90Min": _p90(dur),
        "onTimePct": round(100 * (len(dur) - late) / n, 1) if n else 0.0,
        "late": late + cancelled,
        "etaErrMin": _avg(eta),
        "stages": {k: _avg(v) for k, v in stages.items()},
        "decisions": {"storeNotNearest": not_nearest, "crossStoreRiders": cross, "batchedOrders": batched,
                      "substitutions": subs, "missingItems": missing},
    }


def _series(orders: dict, recs: dict, end_s: float) -> list[dict]:
    """Per minute: bags packed and waiting for a rider, and orders not yet delivered."""
    out = []
    rows = [(orders[oid]["created_t"], r["stage_t"]) for oid, r in recs.items() if r["status"] == "DELIVERED"]
    for m in range(0, int(end_s // 60) + 2):
        t = m * 60
        out.append({"min": m,
                    "waiting": sum(1 for _, st in rows if st["PACKED"] <= t < st["OUT_FOR_DELIVERY"]),
                    "open": sum(1 for c, st in rows if c <= t < st["DELIVERED"])})
    return out


def _buckets(orders: dict, recs: dict, window_min: int) -> list[dict]:
    """Average delivery time of the orders placed in each 5-minute slot."""
    out = []
    for b in range(0, window_min, BUCKET_MIN):
        d = [(r["delivered_t"] - orders[oid]["created_t"]) / 60 for oid, r in recs.items()
             if r["status"] == "DELIVERED" and b * 60 <= orders[oid]["created_t"] < (b + BUCKET_MIN) * 60]
        out.append({"from": b, "orders": len(d), "avg": _avg(d)})
    return out


def _events(res: dict, t0: float, t1: float) -> dict:
    ev = [e for e in res["events"] if t0 <= e["t"] < t1]
    count = lambda k: sum(1 for e in ev if e["type"] == k)
    return {"transfers": count("TRANSFER_PLANNED"), "restocks": count("RESTOCK_PLANNED"),
            "repositions": count("REPOSITION"), "batches": count("BATCH_CREATED")}


def _log(res: dict, t0: float, t1: float, limit: int = 8) -> list[dict]:
    """The system-level moves during the window: the disruption itself first, then rider moves and stock
    transfers, then early restocks; shown in time order."""
    rank = {"DISRUPTION": 0, "TRANSFER_PLANNED": 1, "REPOSITION": 1, "RESTOCK_PLANNED": 2}
    ev = [e for e in res["events"] if e["type"] in rank and t0 - 1 <= e["t"] <= t1 + 1]
    pick = sorted(ev, key=lambda e: (rank[e["type"]], e["t"]))[:limit]
    return [{"t": e["t"], "type": e["type"], "text": e["text"]} for e in sorted(pick, key=lambda e: e["t"])]


def _relevant(case: str, d: dict | None, o: dict, a: dict, b: dict) -> bool:
    """Is this order touched by the condition itself (so the example shows the condition's rules)?"""
    if case == "riders" and d:
        return b["stages"]["STORE_ASSIGNED"]["nearest"] == d["store"] and bool(b["stages"]["RIDER_ASSIGNED"].get("crossStore"))
    if case == "stockout" and d:
        return a["stages"]["STORE_ASSIGNED"]["nearest"] == d["store"] and any(i["sku"] in d["skus"] for i in o["items"])
    return True


def _example(orders: dict, tr: dict, hs: dict, t0: float, t1: float, case: str = "", d: dict | None = None,
             homes: dict | None = None) -> dict | None:
    """Among the window's orders touched by the condition, the one whose delivery times differ most
    (labelled as such in the UI), with each system's own reasons. Falls back to any window order."""
    best = _pick(orders, tr, hs, t0, t1, lambda o, a, b: _relevant(case, d, o, a, b))
    if best is None:
        best = _pick(orders, tr, hs, t0, t1, lambda o, a, b: True)
    return _example_view(orders, tr, hs, best, homes or {})


def _pick(orders, tr, hs, t0, t1, ok):
    best, gap = None, None
    for oid, o in orders.items():
        if not (t0 <= o["created_t"] < t1) or not ok(o, tr[oid], hs[oid]):
            continue
        a, b = tr[oid], hs[oid]
        if a["status"] != "DELIVERED" or b["status"] != "DELIVERED":
            continue
        g = (a["delivered_t"] - b["delivered_t"]) / 60
        if gap is None or g > gap:
            best, gap = oid, g
    return best


def _example_view(orders, tr, hs, best, homes):
    if best is None:
        return None

    def view(r):
        o = orders[best]
        st = r["stage_t"]
        sa, ra = r["stages"]["STORE_ASSIGNED"], r["stages"]["RIDER_ASSIGNED"]
        pk = r["stages"]["PICKING"]
        return {
            "store": W.store_by_id[sa["chosen"]]["name"], "nearest": W.store_by_id[sa["nearest"]]["name"],
            "storeId": sa["chosen"], "nearestId": sa["nearest"],
            "storeKm": next((x["distKm"] for x in sa["candidates"] if x["store"] == sa["chosen"]), None),
            "riderFrom": [ra.get("fromLat"), ra.get("fromLng")], "riderHome": homes.get(ra["chosen"]),
            "storeReason": sa["reason"], "rider": ra["chosen"], "riderReason": ra["reason"],
            "crossStore": bool(ra.get("crossStore")), "batch": len(r["stages"]["PACKED"].get("sequence") or []) or 1,
            "walkM": round(pk["walkM"]), "missing": r["missing"], "substitutions": r["substitutions"],
            "etaMin": round((r["eta_pred_t"] - o["created_t"]) / 60, 1) if r["eta_pred_t"] else None,
            "totalMin": round((r["delivered_t"] - o["created_t"]) / 60, 1),
            "stages": {"queue": round((st["PICKING"] - o["created_t"]) / 60, 1),
                       "pick": round((st["PACKED"] - st["PICKING"]) / 60, 1),
                       "rider": round((st["OUT_FOR_DELIVERY"] - st["PACKED"]) / 60, 1),
                       "ride": round((r["delivered_t"] - st["OUT_FOR_DELIVERY"]) / 60, 1)},
        }
    o = orders[best]
    return {"orderId": best, "placedMin": round(o["created_t"] / 60, 1), "zone": o["zone"], "lat": o["lat"], "lng": o["lng"],
            "items": [f"{i['qty']} × {i['name']}" for i in o["items"]],
            TRADITIONAL: view(tr[best]), HYPERSPEED: view(hs[best])}


def _diffs(orders: dict, tr: dict, hs: dict, t0: float, t1: float) -> list[float]:
    """Per window order: Traditional minus SyncDispatch delivery minutes (positive = SyncDispatch faster)."""
    return [round((tr[oid]["delivered_t"] - hs[oid]["delivered_t"]) / 60, 1) for oid, o in orders.items()
            if t0 <= o["created_t"] < t1 and tr[oid]["status"] == "DELIVERED" and hs[oid]["status"] == "DELIVERED"]


def _spread(orders: dict, tr: dict, hs: dict, t0: float, t1: float) -> dict:
    """How many window orders each system delivered faster (by more than a minute)."""
    faster = slower = same = 0
    for oid, o in orders.items():
        if not (t0 <= o["created_t"] < t1) or tr[oid]["status"] != "DELIVERED" or hs[oid]["status"] != "DELIVERED":
            continue
        g = (tr[oid]["delivered_t"] - hs[oid]["delivered_t"]) / 60
        faster += g > 1
        slower += g < -1
        same += -1 <= g <= 1
    return {"hsFaster": faster, "hsSlower": slower, "same": same}


def _replay(scen, res: dict) -> dict:
    """What the animated replay needs for one policy: rider legs, each order's stage times,
    stock-out badges, van transfers and the captions worth showing."""
    legs = [{"r": l["rider"], "k": l["kind"], "t0": l["t0"], "t1": l["t1"],
             "a": [round(l["from"][0], 5), round(l["from"][1], 5)], "b": [round(l["to"][0], 5), round(l["to"][1], 5)]}
            for l in res["legs"]]
    orders = []
    for oid, r in res["orders"].items():
        st = r["stage_t"]
        orders.append({"id": oid, "s": r["store_id"], "p": st.get("PACKED"), "o": st.get("OUT_FOR_DELIVERY"),
                       "d": r["delivered_t"], "x": r["status"] == "CANCELLED", "b": r["batch_id"]})
    caps = []
    for e in res["events"]:
        m, ty = e.get("meta") or {}, e["type"]
        if ty == "DISRUPTION":
            caps.append({"t": e["t"], "k": "disruption", "text": e["text"]})
        elif ty == "TRANSFER_PLANNED":
            caps.append({"t": e["t"], "k": "transfer", "text": e["text"], "src": m.get("src"), "dst": m.get("store")})
        elif ty == "BATCH_CREATED" and e["orderId"] is None:
            caps.append({"t": e["t"], "k": "batch", "text": e["text"]})
        elif ty == "RIDER_ASSIGNED" and "Cross-store" in e["text"]:
            caps.append({"t": e["t"], "k": "cross", "text": f"{m.get('rider')} from another store takes {e['orderId']}."})
        elif ty == "STORE_ASSIGNED" and res["orders"][e["orderId"]]["stages"]["STORE_ASSIGNED"]["chosen"] != \
                res["orders"][e["orderId"]]["stages"]["STORE_ASSIGNED"]["nearest"]:
            caps.append({"t": e["t"], "k": "store", "text": e["text"]})
    # stock-out badges: items out at the hit store, until each one is refilled there
    out = []
    for d in scen.disruptions:
        if d["type"] != "stockout":
            continue
        names = {W.product_by_sku[k]["name"] for k in d["skus"]}
        gone = set(names)
        out.append({"t": d["t0"], "s": d["store"], "n": len(gone)})
        for e in res["events"]:
            if e["type"] == "RESTOCKED" and e["t"] >= d["t0"] and (e.get("meta") or {}).get("store") == d["store"]:
                hit = next((n for n in gone if f"× {n} arrived" in e["text"]), None)
                if hit:
                    gone.discard(hit)
                    out.append({"t": e["t"], "s": d["store"], "n": len(gone)})
    return {"legs": legs, "orders": orders, "captions": caps, "stockOut": out}


@lru_cache(maxsize=64)
def run_case(case: str, seed: int = 42) -> dict:
    spec = CASES[case]
    cfg = ScenarioConfig(seed=seed, riders=RIDERS, window_min=60, **spec["cfg"])
    scen = build_scenario(cfg)
    router = Router(scenario_points(scen))
    rain_router = None
    if rain_windows(scen) and router.mode == "osrm" and osrm_available(RAIN_OSRM_URL):
        rain_router = Router(scenario_points(scen), url=RAIN_OSRM_URL, max_kmh=RAIN_MAX_KMH)
    orders = {o["id"]: o for o in scen.orders}
    res = {p: simulate(scen, p, router, rain_router) for p in POLICIES}
    t0, t1 = spec["window"][0] * 60, spec["window"][1] * 60
    end = max(r["delivered_t"] or 0 for p in POLICIES for r in res[p]["orders"].values())
    pickers = sum(s["pickers"] for s in scen.stores)
    out = {
        "case": case, "label": spec["label"], "seed": seed, "window": list(spec["window"]),
        "routing": router.mode, "rainRouting": ("osrm-rain" if rain_router else "dry x 1.4") if rain_windows(scen) else None,
        "setup": {"orders": len(scen.orders), "riders": RIDERS, "demand": cfg.demand, "distribution": cfg.distribution,
                  "stores": [{"id": s["id"], "name": s["name"], "pickers": s["pickers"],
                              "riders": sum(1 for r in scen.riders if r["home"] == s["id"])} for s in scen.stores]},
        "disruptions": scen.disruptions,
        "policies": {},
        "example": _example(orders, res[TRADITIONAL]["orders"], res[HYPERSPEED]["orders"], t0, t1,
                            case, scen.disruptions[0] if scen.disruptions else None, {r["id"]: r["home"] for r in scen.riders}),
        "spread": _spread(orders, res[TRADITIONAL]["orders"], res[HYPERSPEED]["orders"], t0, t1),
        "diffs": _diffs(orders, res[TRADITIONAL]["orders"], res[HYPERSPEED]["orders"], t0, t1),
        "arrivals": [sum(1 for o in scen.orders if m * 60 <= o["created_t"] < (m + 1) * 60) for m in range(60)],
        "storePos": [{"id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"]} for s in scen.stores],
        "replay": {"orders": [{"id": o["id"], "lat": o["lat"], "lng": o["lng"], "c": o["created_t"], "due": o["promised_t"]} for o in scen.orders],
                   "riders": [{"id": r["id"], "home": r["home"], "lat": r["lat"], "lng": r["lng"]} for r in scen.riders],
                   "end": end,
                   TRADITIONAL: _replay(scen, res[TRADITIONAL]), HYPERSPEED: _replay(scen, res[HYPERSPEED])},
    }
    for p in POLICIES:
        k = kpis(scen.orders, res[p], RIDERS, pickers)
        per = [x["deliveries"] for x in res[p]["riders"]]
        out["policies"][p] = {
            "window": _window_stats(orders, res[p]["orders"], t0, t1),
            "events": _events(res[p], t0, t1),
            "log": _log(res[p], t0, t1),
            "timeline": _log(res[p], t0, t1, limit=80),
            "series": _series(orders, res[p]["orders"], end),
            "buckets": _buckets(orders, res[p]["orders"], 60),
            "hour": {"avgMin": k["avgDeliveryMin"], "onTimePct": k["onTimeRate"], "costPerOrder": k["costPerOrder"],
                     "etaErrMin": k["etaMaeMin"], "km": k["totalKm"], "completePct": k["completeOrderRate"],
                     "riderSpread": round(statistics.pstdev(per), 2), "busiestRider": max(per)},
        }
    return out
