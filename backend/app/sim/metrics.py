"""KPIs from run records (exact definitions; undefined values are None, never 0).

Inputs are plain records (dicts) so the same code serves the benchmark and hand-calculated tests.
"""
from __future__ import annotations

import statistics
from typing import Iterable


def _q(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def _mean(xs: list[float]) -> float | None:
    return statistics.fmean(xs) if xs else None


def _cv(xs: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    m = statistics.fmean(xs)
    return statistics.pstdev(xs) / m if m else None


def kpis(orders: list[dict], riders: list[dict], legs: list[dict], latency: list[dict], cfg: dict,
         picker_hours: float, safety_violations: int | None) -> dict:
    """orders: id, t, outcome, delivered_t, first_eta_t, stock_available, complete
    riders: id, absent, shift_start, shift_end, on_t, off_t, km, trips, time{to_store,wait,delivery,handover,return,break}
    legs: kind, planned_s, actual_s;  latency: compute_s, queue_s"""
    m = cfg["metrics"]
    n = len(orders)
    delivered = [o for o in orders if o["outcome"] == "DELIVERED"]
    dtimes = [o["delivered_t"] - o["t"] for o in delivered]

    def on_time(window):
        return (sum(1 for o in delivered if o.get("complete", True) and o["delivered_t"] - o["t"] <= window) / n) if n else None

    paid_h = 0.0
    onduty_s = busy_s = return_s = 0.0
    trips_per_h, work_per_h = [], []
    for r in riders:
        if r["absent"] or r.get("on_t") is None:
            continue
        sched = r["shift_end"] - r["shift_start"]
        off = r["off_t"] if r.get("off_t") is not None else r["shift_end"]
        paid = sched + max(0.0, off - r["shift_end"])  # paid shift time includes idle time and breaks; overtime paid
        paid_h += paid / 3600
        t = r["time"]
        duty = max(0.0, off - r["on_t"] - t["break"])
        onduty_s += duty
        busy = t["to_store"] + t["wait"] + t["delivery"] + t["handover"]
        busy_s += busy
        return_s += t["return"]
        trips_per_h.append(r["trips"] / (sched / 3600))
        work_per_h.append((busy + t["return"]) / sched)
    km = sum(r.get("km", 0.0) for r in riders)
    cost = (m["rider_pay_per_hour_inr"] * paid_h + m["travel_cost_per_km_inr"] * km
            + m["picker_pay_per_hour_inr"] * picker_hours + m["extra_rider_cost_per_hour_inr"] * 0.0)
    lat = [x["compute_s"] + x["queue_s"] for x in latency]
    waits = [o["offer_t"] - o["confirm_t"] for o in orders if o.get("offer_t") is not None and o.get("confirm_t") is not None]
    eta_err = [abs(o["delivered_t"] - o["first_eta_t"]) for o in delivered if o.get("first_eta_t") is not None]
    eta_bias = [o["delivered_t"] - o["first_eta_t"] for o in delivered if o.get("first_eta_t") is not None]
    by_kind = {}
    for k in ("to_store", "to_customer", "return"):
        L = [x for x in legs if x["kind"] == k]
        by_kind[k] = {"n": len(L), "planned_mean_s": _mean([x["planned_s"] for x in L]),
                      "actual_mean_s": _mean([x["actual_s"] for x in L])}
    count = lambda oc: sum(1 for o in orders if o["outcome"] == oc)  # noqa: E731
    return {
        "attempts": n,
        "service_window_s": m["service_window_s"],
        "on_time_success": on_time(m["service_window_s"]),
        "on_time_sensitivity": {str(w): on_time(w) for w in m["sensitivity_windows_s"]},
        "delivery_time_s": {"mean": _mean(dtimes), "median": _q(dtimes, 0.5), "p95": _q(dtimes, 0.95)},
        "eta_error_mean_abs_s": _mean(eta_err), "eta_bias_mean_s": _mean(eta_bias),
        "wait_for_rider_s": {"mean": _mean(waits), "p95": _q(waits, 0.95)},
        "accepted": sum(1 for o in orders if o["outcome"] not in ("REFUSED_STOCK", "REFUSED_CAPACITY")),
        "delivered": len(delivered), "refused_capacity": count("REFUSED_CAPACITY"), "refused_stock": count("REFUSED_STOCK"),
        "cancelled": count("CANCELLED"), "unfinished": count("UNFINISHED"),
        "orders_per_rider_hour": (len(delivered) / paid_h) if paid_h else None,
        "paid_rider_hours": paid_h,
        "utilisation": (busy_s / onduty_s) if onduty_s else None,
        "return_travel_share": (return_s / onduty_s) if onduty_s else None,
        "stock_availability": (sum(1 for o in orders if o["stock_available"]) / n) if n else None,
        "cost_per_delivered_inr": (cost / len(delivered)) if delivered else None,
        "cost_breakdown_inr": {"riders": m["rider_pay_per_hour_inr"] * paid_h, "travel": m["travel_cost_per_km_inr"] * km,
                               "pickers": m["picker_pay_per_hour_inr"] * picker_hours, "extra_riders": 0.0},
        "km_ridden": km,
        "workload_fairness": {"trips_per_sched_hour_cv": _cv(trips_per_h),
                              "trips_per_sched_hour_min": min(trips_per_h) if trips_per_h else None,
                              "trips_per_sched_hour_max": max(trips_per_h) if trips_per_h else None,
                              "work_share_cv": _cv(work_per_h)},
        "safety_violations": safety_violations,
        "dispatch_latency_s": {"decisions": len(lat), "p95": _q(lat, 0.95), "p99": _q(lat, 0.99),
                               "max": max(lat) if lat else None,
                               "share_under_2s": (sum(1 for x in lat if x < 2.0) / len(lat)) if lat else None},
        # Step 4 measures (also defined for the baseline)
        "packed_bag_wait_s": {"mean": _mean(bagw := [o["collected_t"] - o["packed_t"] for o in orders
                                                     if o.get("collected_t") is not None and o.get("packed_t") is not None]),
                              "p95": _q(bagw, 0.95)},
        "rider_wait_at_store_s": sum(r["time"]["wait"] for r in riders if not r["absent"]),
        "batched_orders": sum(1 for o in delivered if o.get("trip_size", 1) == 2),
        "batched_share": (sum(1 for o in delivered if o.get("trip_size", 1) == 2) / len(delivered)) if delivered else None,
        "planned_vs_actual": {**by_kind,
                              "handover": {"planned_mean_s": None, "actual_mean_s": None}},
    }


def relative_and_pp(base: float | None, new: float | None) -> dict:
    """For the 20 % on-time target: show BOTH relative percent change and percentage-point difference."""
    if base is None or new is None:
        return {"relative_pct": None, "pp": None}
    return {"relative_pct": ((new - base) / base * 100) if base else None, "pp": (new - base) * 100}


def summarize(values: Iterable[float | None]) -> dict:
    xs = [v for v in values if v is not None]
    if not xs:
        return {"n": 0, "mean": None, "sd": None, "min": None, "max": None}
    return {"n": len(xs), "mean": statistics.fmean(xs), "sd": statistics.pstdev(xs) if len(xs) > 1 else 0.0,
            "min": min(xs), "max": max(xs)}
