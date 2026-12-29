"""What-if tools: the SyncDispatch simulator (compare/backend, the judged app) over HTTP.

The simulator plays one synthetic hour of central Bengaluru twice, with the same orders, riders and stores: once with
the Traditional rules (nearest store, first free home rider, ETA = 15 + 2 min/km) and once with SyncDispatch. Every
number returned here comes from those two runs; nothing is invented or smoothed. These tools are read-only and need
neither PostgreSQL nor a service token, only the simulator API (compare/dev.sh, port 8100).

The shape_* functions turn the simulator's large payloads (up to ~2 MB) into short answers an assistant can quote:
Traditional vs SyncDispatch side by side, the change, and links to the page that shows it.
"""
from __future__ import annotations

from typing import Any

import httpx

from .backend import BackendError

CASES = ("normal", "rush", "rain", "riders", "stockout")
RAIN_OPTIONS = ("none", "evening", "all day")
STORE_IDS = ("S1", "S2", "S3")


class SimBackend:
    def __init__(self, base_url: str, timeout_s: float = 20.0, long_timeout_s: float = 60.0, *,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.base_url, self.timeout_s, self.long_timeout_s = base_url, timeout_s, long_timeout_s
        self._client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout_s, connect=3.0),
                                         transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                       timeout_s: float | None = None) -> dict:
        t = timeout_s or self.timeout_s
        try:
            r = await self._client.request(method, path, params=params, json=json,
                                           timeout=httpx.Timeout(t, connect=3.0))
        except httpx.TimeoutException:
            raise BackendError(f"The simulator did not answer within {t:.0f} s.", code="SIM_TIMEOUT")
        except httpx.HTTPError:
            raise BackendError(f"The simulator API is unreachable at {self.base_url}. Start it with compare/dev.sh.",
                               code="SIM_UNREACHABLE")
        if r.status_code < 400:
            return r.json()
        if r.status_code >= 500:
            raise BackendError("The simulator failed to handle the request.", code="SIM_ERROR", status=r.status_code)
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, list):  # FastAPI validation errors
            detail = "; ".join(f"{'.'.join(str(x) for x in d.get('loc', [])[1:])}: {d.get('msg')}" for d in detail[:3])
        raise BackendError(str(detail or f"Request rejected ({r.status_code})."), code="SIM_REJECTED",
                           status=r.status_code)

    async def condition(self, case: str, seed: int) -> dict:
        return await self._request("GET", f"/api/conditions/{case}", params={"seed": seed})

    async def run(self, body: dict) -> tuple[dict, dict]:
        """Start a run, then read back its full KPIs (the summary only carries four)."""
        summary = await self._request("POST", "/api/runs", json=body, timeout_s=self.long_timeout_s)
        full = await self._request("GET", f"/api/runs/{summary['runId']}")
        return summary, full

    async def plan(self, rain: str) -> dict:
        return await self._request("GET", "/api/plan", params={"rain": rain})

    async def plan_check(self, rain: str) -> dict:
        return await self._request("POST", "/api/plan/check", json={"rain": rain}, timeout_s=self.long_timeout_s)

    async def stock(self, rain: str) -> dict:
        return await self._request("GET", "/api/stock", params={"rain": rain})

    async def stock_check(self, rain: str) -> dict:
        return await self._request("POST", "/api/stock/check", json={"rain": rain}, timeout_s=self.long_timeout_s)

    async def health(self) -> dict | None:
        try:
            r = await self._client.get("/api/health", timeout=3.0)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None


# ---------------------------------------------------------------- shaping

NOTICE = ("SIMULATED: one synthetic hour of central Bengaluru (3 dark stores), played twice with identical orders, "
          "riders and stock: once with Traditional rules, once with SyncDispatch. Figures are simulation results, "
          "not field measurements.")

WINDOW_METRICS = (  # key in the window stats, label, unit, lower is better
    ("avgMin", "Average delivery", "min", True),
    ("p90Min", "Slowest 10% (p90)", "min", True),
    ("onTimePct", "On time", "%", False),
    ("late", "Late orders", "orders", True),
    ("cancelled", "Cancelled", "orders", True),
    ("etaErrMin", "ETA error (avg)", "min", True),
)
STAGES = (("queue", "Waiting to be picked"), ("pick", "Picking"), ("rider", "Waiting for a rider"), ("ride", "Ride"))
DECISIONS = (
    ("storeNotNearest", "Orders sent to a store that was not the nearest"),
    ("crossStoreRiders", "Orders carried by a rider from another store"),
    ("batchedOrders", "Orders carried in a batch with another order"),
    ("substitutions", "Items substituted"),
    ("missingItems", "Items missing at delivery"),
)
RUN_METRICS = (
    ("avgDeliveryMin", "Average delivery", "min", True),
    ("p90DeliveryMin", "Slowest 10% (p90)", "min", True),
    ("onTimeRate", "On time", "%", False),
    ("cancelled", "Cancelled", "orders", True),
    ("costPerOrder", "Delivery cost per order", "INR", True),
    ("totalKm", "Rider km", "km", True),
    ("etaMaeMin", "ETA error (avg)", "min", True),
    ("avgRiderWaitMin", "Waiting for a rider", "min", True),
    ("riderUtilisation", "Rider utilisation", "%", False),
    ("completeOrderRate", "Orders complete (no missing item)", "%", False),
)


def _r(x: float | None, n: int = 1) -> float | None:
    return None if x is None else round(float(x), n)


def metric_row(key: str, label: str, unit: str, lower_better: bool, trad: float | None, hs: float | None) -> dict:
    change = None if trad is None or hs is None else round(hs - trad, 2)
    if change is None or abs(change) < 1e-9:
        verdict = "same"
    else:
        verdict = "better" if (change < 0) == lower_better else "worse"
    pct = None
    if change is not None and trad:
        pct = round(100 * change / trad, 1)
    return {"metric": key, "label": label, "unit": unit, "traditional": _r(trad, 2), "syncdispatch": _r(hs, 2),
            "change": change, "change_pct": pct, "verdict": verdict}


def _minute(t: float) -> float:
    return round(t / 60, 1)


def _clock(seconds: float) -> str:
    return f"min {int(seconds // 60)}"


def links(web_url: str, case: str | None = None, seed: int | None = None) -> dict:
    q = f"?seed={seed}" if seed is not None and seed != 42 else ""
    out = {"simulator": f"{web_url}/setup"}
    if case:
        out["stress_page"] = f"{web_url}/conditions"
        if case != "normal":
            out["story"] = f"{web_url}/story/{case}{q}"
    return out


def shape_condition(d: dict, web_url: str) -> dict:
    trad, hs = d["policies"]["TRADITIONAL"], d["policies"]["HYPERSPEED"]
    tw, hw = trad["window"], hs["window"]
    w0, w1 = d["window"]
    ex = d.get("example") or {}
    example = None
    if ex.get("TRADITIONAL") and ex.get("HYPERSPEED"):
        def side(p: dict) -> dict:
            return {"store": p.get("store"), "nearest_store": p.get("nearest"), "store_km": p.get("storeKm"),
                    "rider": p.get("rider"), "rider_from_other_store": bool(p.get("crossStore")),
                    "promised_min": _r(p.get("etaMin")), "took_min": _r(p.get("totalMin")),
                    "minutes_by_stage": {k: _r(v) for k, v in (p.get("stages") or {}).items()},
                    "why_store": p.get("storeReason"), "why_rider": p.get("riderReason"),
                    "substitutions": p.get("substitutions") or [], "missing": p.get("missing") or []}
        example = {"order_id": ex.get("orderId"), "placed_at_min": ex.get("placedMin"), "items": ex.get("items", []),
                   "traditional": side(ex["TRADITIONAL"]), "syncdispatch": side(ex["HYPERSPEED"])}
    spread = d.get("diffs") or []
    faster = sum(1 for x in spread if x > 0.5)
    slower = sum(1 for x in spread if x < -0.5)
    return {
        "case": d["case"], "label": d["label"], "seed": d["seed"],
        "window": {"from_min": w0, "to_min": w1,
                   "note": "Figures cover orders placed inside the condition window, where the two systems differ."},
        "setup": {"orders_in_hour": d["setup"]["orders"], "riders": d["setup"]["riders"],
                  "demand": d["setup"]["demand"], "customers": d["setup"]["distribution"],
                  "stores": [{"id": s["id"], "name": s["name"], "riders": s["riders"], "pickers": s["pickers"]}
                             for s in d["setup"]["stores"]],
                  "routing": d.get("routing"), "rain_routing": d.get("rainRouting")},
        "disruptions": [{"type": x["type"], "label": x.get("label"), "from_min": _minute(x["t0"]),
                         "to_min": _minute(x["t1"]), "detail": x.get("detail")} for x in d.get("disruptions", [])],
        "scorecard": [metric_row(k, lbl, u, lb, tw.get(k), hw.get(k)) for k, lbl, u, lb in WINDOW_METRICS],
        "minutes_by_stage": [metric_row(k, lbl, "min", True, tw["stages"].get(k), hw["stages"].get(k))
                             for k, lbl in STAGES],
        "decisions": [{"label": lbl, "traditional": tw["decisions"].get(k, 0), "syncdispatch": hw["decisions"].get(k, 0)}
                      for k, lbl in DECISIONS],
        "system_moves": {"transfers": hs["events"].get("transfers", 0), "restocks": hs["events"].get("restocks", 0),
                         "repositions": hs["events"].get("repositions", 0), "batches": hs["events"].get("batches", 0),
                         "traditional_restocks": trad["events"].get("restocks", 0),
                         "log": [f"{_clock(e['t'])}: {e['text']}" for e in hs.get("log", [])[:6]]},
        "per_order": {"orders": len(spread), "faster_with_syncdispatch": faster, "slower_with_syncdispatch": slower,
                      "within_half_a_minute": len(spread) - faster - slower},
        "example_order": example,
        "links": links(web_url, d["case"], d["seed"]),
        "data_notice": NOTICE,
    }


def disruptions_for(*, rain: bool, rain_from_min: int | None, rain_to_min: int | None, riders_offline_share: float,
                    riders_offline_store: str | None, stockout_store: str | None) -> list[dict]:
    out: list[dict] = []
    if rain:
        out.append({"type": "rain", "start_min": rain_from_min, "end_min": rain_to_min})
    if riders_offline_share > 0:
        out.append({"type": "riders", "share": riders_offline_share, "store": riders_offline_store})
    if stockout_store:
        out.append({"type": "stockout", "store": stockout_store})
    return [{k: v for k, v in x.items() if v is not None} for x in out]


def shape_run(summary: dict, full: dict, web_url: str) -> dict:
    cfg = summary["config"]
    kt, kh = full["policies"]["TRADITIONAL"]["kpis"], full["policies"]["HYPERSPEED"]["kpis"]
    cmp = summary.get("comparison") or {}
    return {
        "run_id": summary["runId"],
        "scenario": {"orders": kt.get("orders"), "window_min": cfg["window_min"], "riders": cfg["riders"],
                     "demand": cfg["demand"], "customers": cfg["distribution"], "seed": cfg["seed"],
                     "disruptions": [{k: v for k, v in x.items() if v is not None} for x in cfg.get("disruptions", [])]},
        "scorecard": [metric_row(k, lbl, u, lb, kt.get(k), kh.get(k)) for k, lbl, u, lb in RUN_METRICS],
        "syncdispatch_moves": {"batched_orders": kh.get("batchedOrders", 0),
                               "cross_store_riders": kh.get("crossStoreAssignments", 0),
                               "substitutions": kh.get("substitutions", 0), "restocks": kh.get("restocks", 0),
                               "traditional_restocks": kt.get("restocks", 0)},
        "store_load": {"traditional": kt.get("storeLoad"), "syncdispatch": kh.get("storeLoad")},
        "headline": {"delivery_time_cut_pct": cmp.get("deliveryTimeImprovementPct"),
                     "on_time_points_gained": cmp.get("onTimePointsGain"),
                     "cost_per_order_cut_pct": cmp.get("costPerOrderChangePct"),
                     "rider_km_cut_pct": cmp.get("distanceReductionPct"),
                     "eta_error_cut_pct": cmp.get("etaMaeReductionPct"),
                     "targets_met": cmp.get("targets")},
        "links": {"results": f"{web_url}/results/{summary['runId']}", "replay": f"{web_url}/ops/{summary['runId']}",
                  **links(web_url)},
        "data_notice": NOTICE,
    }


def shape_plan(d: dict, check: dict | None, web_url: str) -> dict:
    names = {s["id"]: s["name"] for s in d["stores"]}
    peak = next(h for h in d["hours"] if h["hour"] == d["peakHour"])
    out = {
        "date": d["date"], "weekday": d["weekday"], "rain": d["rain"],
        "totals": {"orders": d["totals"]["orders"], "rider_hours": d["totals"]["riderHours"],
                   "picker_hours": d["totals"]["pickerHours"], "peak_riders": d["totals"]["peakRiders"]},
        "peak_hour": {"hour": peak["hour"], "orders": peak["orders"], "high": peak["high"], "riders": peak["riders"],
                      "rain": peak["rain"],
                      "by_store": [{"store": s["store"], "name": names.get(s["store"]), "orders": s["orders"],
                                    "low": s["low"], "high": s["high"], "riders": s["riders"], "pickers": s["pickers"]}
                                   for s in peak["stores"]]},
        "hours": [{"hour": h["hour"], "orders": h["orders"], "high": h["high"], "riders": h["riders"],
                   "pickers": h.get("pickers"), "rain": h["rain"], "note": h["note"]} for h in d["hours"]],
        "target_on_time_pct": d["staffing"]["targetOnTime"],
        "warnings": d.get("warnings"),
        "forecast_accuracy": {"test_days": d["accuracy"]["testDays"],
                              "store_hour_error_orders": d["accuracy"]["storeHourMae"],
                              "range_coverage_pct": d["accuracy"]["rangeCoverage"]},
        "links": {"plan_page": f"{web_url}/plan"},
        "data_notice": ("FORECAST from 84 days of synthetic order history; riders and pickers are sized in the "
                        "simulator to reach the on-time target. Not real demand."),
    }
    if check:
        out["check"] = {
            "what": ("Tomorrow's busiest hour at the high end of the range, run twice in the simulator: riders placed "
                     "per store as planned vs the same riders spread evenly."),
            "hour": check["hour"], "orders": check["orders"], "riders": check["riders"], "rain": check["rain"],
            "runs": [{"label": r["label"], "riders_by_store": r["ridersByStore"],
                      "traditional": r["kpis"]["TRADITIONAL"], "syncdispatch": r["kpis"]["HYPERSPEED"]}
                     for r in check["runs"]]}
    return out


def shape_stock(d: dict, check: dict | None, web_url: str, top: int = 5) -> dict:
    stores = []
    for s in d["stores"]:
        risky = sorted(s["items"], key=lambda i: -i["shortNow"])[:top]
        tastes = sorted(s.get("tastes", []), key=lambda t: -abs(t["vsCity"] - 1))[:3]
        stores.append({"id": s["id"], "name": s["name"], "orders": s["orders"],
                       "units_short_with_one_list": s["shortNow"], "units_short_with_plan": s["shortPlan"],
                       "local_tastes": [f"{t['category']}: {t['vsCity']:.2f}x the city average" for t in tastes],
                       "items_most_at_risk": [{"sku": i["sku"], "name": i["name"], "expected": i["demand"],
                                               "range": [i["low"], i["high"]], "on_shelf_now": i["current"],
                                               "plan": i["plan"], "short_now": i["shortNow"]}
                                              for i in risky if i["shortNow"] > 0]})
    out = {"date": d["date"], "weekday": d["weekday"], "rain": d["rain"],
           "window": f"{d['window'][0]}:00-{d['window'][-1] + 1}:00",
           "units_short": {"one_list_for_every_store": d["shortNow"], "local_plan": d["shortPlan"]},
           "stores": stores,
           "moves": [{"sku": m["sku"], "name": m["name"], "from_store": m["from"], "to_store": m["to"],
                      "units": m["units"]}
                     for m in d["moves"]],
           "forecast_accuracy": {"test_days": d["accuracy"]["testDays"], "unit_error": d["accuracy"]["unitMae"]},
           "links": {"stock_page": f"{web_url}/plan/stock"},
           "data_notice": "FORECAST from synthetic order history with local tastes per store. Not real demand."}
    if check:
        out["check"] = {"what": ("Tomorrow's 7-10 pm rush run in the simulator with today's one-list stock and with "
                                 "the local plan: same orders, riders and pickers."),
                        "orders": check["orders"], "riders": check["riders"], "rain": check["rain"],
                        "runs": [{"label": r["label"], "traditional": r["kpis"]["TRADITIONAL"],
                                  "syncdispatch": r["kpis"]["HYPERSPEED"]} for r in check["runs"]]}
    return out


# ---------------------------------------------------------------- pricing (mirror of compare/frontend/src/lib/pricing.ts)

SAVING_PER_ORDER = {"rush": (102, 86), "normal": (103, 90), "quiet": (0, 0)}  # INR, Traditional -> SyncDispatch
STORE_TIERS = ((10, 15000), (50, 12500), (float("inf"), 10000))
SAVINGS_SHARE, GST, DAYS = 0.25, 0.18, 30


def store_fee(stores: int) -> tuple[int, list[dict]]:
    lines, prev = [], 0
    for up_to, price in STORE_TIERS:
        count = max(0, min(stores, up_to) - prev)
        if count:
            lines.append({"stores": f"{prev + 1}-{prev + count}", "count": int(count), "price_per_store": price,
                          "amount": int(count * price)})
        prev = up_to
        if stores <= prev:
            break
    return sum(x["amount"] for x in lines), lines


def quote(stores: int, orders_per_day: int, rush_share: float, quiet_share: float, web_url: str = "") -> dict:
    saving = {k: a - b for k, (a, b) in SAVING_PER_ORDER.items()}
    per_order = rush_share * saving["rush"] + (1 - rush_share - quiet_share) * saving["normal"] + quiet_share * saving["quiet"]
    orders = stores * orders_per_day * DAYS
    saved = orders * per_order
    fee, lines = store_fee(stores)
    share = saved * SAVINGS_SHARE
    best = "per_store" if fee <= share else "savings_share"
    crossover = fee / stores / (per_order * SAVINGS_SHARE * DAYS) if per_order > 0 else None
    break_even = fee / stores / (per_order * DAYS) if per_order > 0 else None
    pick = min(fee, share)
    return {
        "inputs": {"stores": stores, "orders_per_store_per_day": orders_per_day, "rush_share": rush_share,
                   "quiet_share": quiet_share, "normal_share": round(1 - rush_share - quiet_share, 3)},
        "monthly": {"orders": orders, "saving_per_order_inr": round(per_order, 2), "delivery_cost_saved_inr": round(saved),
                    "per_store_plan_inr": fee, "per_store_plan_lines": lines,
                    "savings_share_plan_inr": round(share), "savings_share_pct": int(SAVINGS_SHARE * 100),
                    "cheaper_plan": best, "you_pay_inr_before_gst": round(pick),
                    "gst_inr": round(pick * GST), "you_pay_inr_with_gst": round(pick * (1 + GST)),
                    "you_keep_inr": round(saved - pick)},
        "orders_per_store_per_day": {"where_plans_cost_the_same": _r(crossover), "per_store_plan_pays_for_itself": _r(break_even)},
        "pilot": {"days": 30, "stores": 3, "price_inr": 0},
        "basis": ("Saving per order is the simulator's measured delivery cost, Traditional -> SyncDispatch (clustered "
                  "customers, 40 riders, average of 5 seeds): rush INR 102 -> 86, normal INR 103 -> 90; quiet hours "
                  "count as zero because no saving was measured there."),
        "links": {"bill_page": f"{web_url}/bill"},
        "data_notice": "PROPOSED prices, not yet tested with a customer. Savings come from simulation, not field data.",
    }
