"""KPIs computed only from simulation output. Formulas follow the project brief."""
from __future__ import annotations

import statistics

from .world import PER_KM, PICKER_PER_H, RIDER_PER_H, STORES


def kpis(scen_orders: list[dict], res: dict, rider_count: int, pickers: int | None = None) -> dict:
    by_id = {o["id"]: o for o in scen_orders}
    recs = res["orders"]
    delivered = [r for r in recs.values() if r["status"] == "DELIVERED"]
    cancelled = [r for r in recs.values() if r["status"] == "CANCELLED"]
    n = len(recs)
    durs = [(r["delivered_t"] - by_id[r["id"]]["created_t"]) / 60 for r in delivered]
    ontime = [r for r in delivered if r["delivered_t"] <= by_id[r["id"]]["promised_t"]]
    errs = [abs(r["delivered_t"] - r["eta_pred_t"]) / 60 for r in delivered if r["eta_pred_t"]]
    picks = [r["stages"]["PICKING"]["pickS"] / 60 for r in recs.values() if "PICKING" in r["stages"]]
    walks = [r["stages"]["PICKING"]["walkM"] for r in recs.values() if "PICKING" in r["stages"]]
    qwait = [r["stages"]["PICKING"]["queueWaitMin"] for r in recs.values() if "PICKING" in r["stages"]]
    rwait = [(r["stage_t"]["OUT_FOR_DELIVERY"] - r["stage_t"]["PACKED"]) / 60 for r in delivered]
    batches = {r["batch_id"] for r in delivered if r["batch_id"]}
    batched_orders = sum(1 for r in delivered if r["batch_id"])
    cross = sum(1 for r in delivered if r["stages"]["RIDER_ASSIGNED"].get("crossStore"))
    t0 = min(o["created_t"] for o in scen_orders)
    t_end = max((r["delivered_t"] for r in delivered), default=t0)
    hours = max(1e-9, (t_end - t0) / 3600)
    rider_hours = rider_count * hours
    active_h = sum(x["activeMin"] for x in res["riders"]) / 60
    # Riders and pickers are paid for the whole run (start to last delivery), plus distance.
    if pickers is None:
        pickers = sum(s["pickers"] for s in STORES)
    total_cost = rider_hours * RIDER_PER_H + pickers * hours * PICKER_PER_H + res["totals"]["km"] * PER_KM
    per_rider = [x["deliveries"] for x in res["riders"]]
    store_load = {s["id"]: sum(1 for r in recs.values() if r["store_id"] == s["id"]) for s in STORES}

    def avg(xs):
        return round(sum(xs) / len(xs), 2) if xs else 0.0

    def pct(xs, q):
        if not xs:
            return 0.0
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(q * len(xs)))], 2)

    return {
        "orders": n, "delivered": len(delivered), "cancelled": len(cancelled),
        "avgDeliveryMin": avg(durs), "p90DeliveryMin": pct(durs, 0.9),
        "onTimeRate": round(100 * len(ontime) / n, 1) if n else 0.0,   # denominator: all orders (cancelled = not on time)
        "slaBreaches": len(delivered) - len(ontime),
        "costPerOrder": round(total_cost / len(delivered), 2) if delivered else 0.0,
        "totalCost": round(total_cost, 2),
        "riderUtilisation": round(100 * active_h / rider_hours, 1),
        "ordersPerRiderHour": round(len(delivered) / rider_hours, 2),
        "totalKm": round(res["totals"]["km"], 2),
        "avgPickMin": avg(picks), "avgWalkM": avg(walks), "avgPickQueueMin": avg(qwait),
        "avgRiderWaitMin": avg(rwait),
        "etaMaeMin": avg(errs),
        "batches": len(batches), "batchedOrders": batched_orders,
        "avgBatchSize": round(batched_orders / len(batches), 2) if batches else 1.0,
        "crossStoreAssignments": cross,
        "completeOrders": sum(1 for r in delivered if not r["missing"]),
        "completeOrderRate": round(100 * sum(1 for r in delivered if not r["missing"]) / n, 1) if n else 0.0,
        "stockoutItems": sum(len(r["missing"]) for r in recs.values()),
        "substitutions": sum(len(r["substitutions"]) for r in recs.values()),
        "restocks": res["totals"]["restocks"],
        "storeLoad": store_load,
        "deliveriesPerRider": {"min": min(per_rider), "max": max(per_rider),
                               "stdev": round(statistics.pstdev(per_rider), 2)},
        "durationMin": round((t_end - t0) / 60, 1),
    }


def timeline(scen_orders: list[dict], res: dict, step_s: int = 60) -> list[dict]:
    by_id = {o["id"]: o for o in scen_orders}
    recs = list(res["orders"].values())
    end = max((r["delivered_t"] or 0) for r in recs) + step_s
    out = []
    t = 0
    while t <= end:
        done = [r for r in recs if r["delivered_t"] and r["delivered_t"] <= t]
        out.append({
            "t": t, "delivered": len(done),
            "breaches": sum(1 for r in done if r["delivered_t"] > by_id[r["id"]]["promised_t"]),
            "active": sum(1 for r in recs if by_id[r["id"]]["created_t"] <= t and r["status"] == "DELIVERED"
                          and r["delivered_t"] > t),
            "placed": sum(1 for o in by_id.values() if o["created_t"] <= t),
        })
        t += step_s
    return out


def compare(trad: dict, hs: dict) -> dict:
    def rel(a, b, lower_better=True):
        if not a:
            return None
        v = (a - b) / a * 100 if lower_better else (b - a) / a * 100
        return round(v, 1)
    return {
        "deliveryTimeImprovementPct": rel(trad["avgDeliveryMin"], hs["avgDeliveryMin"]),
        "onTimeRelativeImprovementPct": rel(trad["onTimeRate"], hs["onTimeRate"], lower_better=False),
        "onTimePointsGain": round(hs["onTimeRate"] - trad["onTimeRate"], 1),
        "costPerOrderChangePct": rel(trad["costPerOrder"], hs["costPerOrder"]),
        "distanceReductionPct": rel(trad["totalKm"], hs["totalKm"]),
        "etaMaeReductionPct": rel(trad["etaMaeMin"], hs["etaMaeMin"]),
        "targets": {
            "deliveryTime15pct": (rel(trad["avgDeliveryMin"], hs["avgDeliveryMin"]) or 0) >= 15,
            "onTime20pctRelative": (rel(trad["onTimeRate"], hs["onTimeRate"], False) or 0) >= 20,
            "costNotHigher": hs["costPerOrder"] <= trad["costPerOrder"],
            "etaMaeBelow2": hs["etaMaeMin"] < 2.0,
        },
    }
