"""HyperSpeed compare API.  Run: uvicorn hs.api:app --port 8100"""
from __future__ import annotations

import csv
import io

from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import db
from .live import hub
from .runner import run
from . import conditions, forecast, stock
from .routing import RAIN_OSRM_URL, osrm_available, snap
from .scenario import DEMAND_PATTERNS, DISRUPTION_DEFAULTS, DISRUPTION_TYPES, DISTRIBUTIONS, HOTSPOTS, SERVICE_RADIUS_KM, ScenarioConfig
from .world import BBOX, CATEGORIES, PRODUCTS, SLA_MIN, STORES, W, haversine_km, initial_inventory, using
from . import workspace_api

MIN_BACKGROUND = 60     # other customers ordering around the judge's order
DEFAULT_LOCAL_RUSH = 0.5  # half of them in the judge's neighbourhood (see README: "Your single order")

@asynccontextmanager
async def lifespan(_app):
    await hub.connect_redis()
    yield


app = FastAPI(title="HyperSpeed Compare", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(workspace_api.router)


class Item(BaseModel):
    sku: str
    qty: int = Field(ge=1, le=20)


class CustomerOrder(BaseModel):
    items: list[Item] = Field(min_length=1, max_length=30)
    lat: float
    lng: float


class Disruption(BaseModel):
    type: str
    start_min: float | None = Field(None, ge=0, le=240)
    end_min: float | None = Field(None, ge=1, le=300)
    store: str | None = None
    share: float | None = Field(None, gt=0, le=1)


class RunRequest(BaseModel):
    seed: int = Field(42, ge=0, le=10**9)
    order_count: int = Field(100, ge=0, le=1000)
    window_min: int = Field(60, ge=10, le=240)
    riders: int = Field(40, ge=3, le=200)
    demand: str = "peak"
    distribution: str = "clustered"
    customer_order: CustomerOrder | None = None
    # share of other customers ordering around the judge's pin; default 0.5 for a customer order
    local_rush: float | None = Field(None, ge=0, le=0.9)
    disruptions: list[Disruption] = Field(default_factory=list, max_length=6)


@app.get("/api/health")
def health():
    return {"ok": True, "routing": "osrm" if osrm_available() else "straight-line",
            "rainRouting": "osrm-rain" if osrm_available(RAIN_OSRM_URL) else "dry x 1.4", "sync": hub.backend,
            "db": db.backend()}


@app.websocket("/api/ws/runs/{run_id}")
async def run_session(ws: WebSocket, run_id: str):
    """Shared playback clock for every screen watching this run."""
    await hub.serve(ws, run_id)


@app.get("/api/catalog")
def catalog():
    inv = initial_inventory(42)
    prods = [{**p, "inStock": sum(inv[s["id"]][p["sku"]] for s in STORES)} for p in PRODUCTS]
    return {"categories": CATEGORIES, "products": prods, "stores": STORES, "bbox": BBOX, "slaMin": SLA_MIN,
            "serviceRadiusKm": SERVICE_RADIUS_KM,
            "disruptions": DISRUPTION_DEFAULTS,
            "hotspots": [{"lat": c[0], "lng": c[1], "radiusKm": r} for c, r in HOTSPOTS],
            "demandPatterns": DEMAND_PATTERNS, "distributions": DISTRIBUTIONS}


@app.post("/api/runs")
def create_run(req: RunRequest):
    if req.demand not in DEMAND_PATTERNS or req.distribution not in DISTRIBUTIONS:
        raise HTTPException(422, "unknown demand pattern or distribution")
    for d in req.disruptions:
        if d.type not in DISRUPTION_TYPES or (d.store and d.store not in {s["id"] for s in STORES}):
            raise HTTPException(422, f"unknown disruption {d.type!r} or store")
    if req.order_count == 0 and req.customer_order is None:
        raise HTTPException(422, "nothing to simulate")
    co = req.customer_order.model_dump() if req.customer_order else None
    if co:
        if min(haversine_km((co["lat"], co["lng"]), (s["lat"], s["lng"])) for s in STORES) > SERVICE_RADIUS_KM:
            raise HTTPException(422, "delivery location is outside the service area")
        snapped = snap(co["lat"], co["lng"])     # deliver to the nearest road point
        if snapped:
            co["lat"], co["lng"] = snapped
    count = req.order_count
    if co:
        # a lone order says nothing about dispatch: the judge always orders into a busy city
        count = max(count, MIN_BACKGROUND)
    cfg = ScenarioConfig(seed=req.seed, order_count=count, window_min=req.window_min, riders=req.riders,
                         demand=req.demand, distribution=req.distribution,
                         customer_order=co,
                         disruptions=[d.model_dump() for d in req.disruptions],
                         local_rush=(DEFAULT_LOCAL_RUSH if req.local_rush is None else req.local_rush) if co else 0.0)
    try:
        result = run(cfg)
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.save_run(result)
    return db.summary_of(result)


class PlanCheck(BaseModel):
    rain: str = "none"


@app.get("/api/plan")
def get_plan(rain: str = "none"):
    """Tomorrow's orders per store and hour, the likely range, and the riders and pickers to cover them."""
    try:
        return forecast.plan(rain)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/plan/history.csv")
def plan_history():
    return Response(forecast.history_csv(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="order-history.csv"'})


@app.post("/api/plan/check")
def plan_check(req: PlanCheck):
    """Run tomorrow's busiest hour in the simulator twice: with the plan, and with the same riders spread
    evenly over the stores. Orders at the high end of the forecast range, spread over the hour."""
    try:
        p = forecast.plan(req.rain)
    except ValueError as e:
        raise HTTPException(422, str(e))
    peak = next(h for h in p["hours"] if h["hour"] == p["peakHour"])
    riders = {s["store"]: s["riders"] for s in peak["stores"]}
    pickers = {s["store"]: s["pickers"] for s in peak["stores"]}
    total = sum(riders.values())
    even = {sid: total // len(riders) + (1 if i < total % len(riders) else 0) for i, sid in enumerate(sorted(riders))}
    seed = int(p["date"].replace("-", "")) % 100000
    rain = [{"type": "rain", "start_min": 0, "end_min": 60, "demand_boost": 0}] if peak["rain"] else []
    out = []
    for label, by_store in (("plan", riders), ("even", even)):
        cfg = ScenarioConfig(seed=seed, order_count=round(peak["high"]), window_min=60, riders=total, demand="normal",
                             distribution="clustered", disruptions=rain, riders_by_store=by_store, pickers_by_store=pickers)
        result = run(cfg)
        db.save_run(result)
        out.append({"label": label, "runId": result["runId"], "ridersByStore": by_store,
                    "kpis": {pol: {k: result["policies"][pol]["kpis"][k] for k in ("onTimeRate", "avgDeliveryMin", "costPerOrder")}
                             for pol in result["policies"]}})
    return {"hour": peak["hour"], "orders": round(peak["high"]), "riders": total, "pickersByStore": pickers,
            "rain": peak["rain"], "targetOnTime": p["staffing"]["targetOnTime"], "runs": out}


@app.get("/api/eta/learning")
def eta_learning():
    """Seven simulated weeks of the ETA model learning from deliveries (scripts/eta_learning.py)."""
    import json
    from .eta_model import MODEL_PATH
    path = MODEL_PATH.parent / "eta_learning.json"
    if not path.exists():
        raise HTTPException(404, "Run scripts/eta_learning.py first")
    return json.loads(path.read_text())


@app.get("/api/stock")
def get_stock(rain: str = "none"):
    """Tomorrow's 7-10 pm demand per store and item, one-list stock against the local plan, and moves."""
    try:
        return stock.plan(rain)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/stock/check")
def stock_check(req: PlanCheck):
    """Run tomorrow's 7-10 pm rush in the simulator (local tastes on) with the one-list stock and with
    the plan: same orders, riders and pickers. Expected orders, riders and pickers from the day plan."""
    try:
        p = stock.plan(req.rain)
        day = forecast.plan(req.rain)
    except ValueError as e:
        raise HTTPException(422, str(e))
    hours = [h for h in day["hours"] if h["hour"] in stock.WINDOW]
    avg = lambda key, sid: round(sum(next(x for x in h["stores"] if x["store"] == sid)[key] for h in hours) / len(hours))
    sids = [st["id"] for st in p["stores"]]
    riders = {sid: avg("riders", sid) for sid in sids}
    pickers = {sid: max(1, avg("pickers", sid)) for sid in sids}
    rain = [{"type": "rain", "start_min": 0, "end_min": 60 * len(stock.WINDOW), "demand_boost": 0}] if any(h["rain"] for h in hours) else []
    out = []
    for label in ("current", "plan"):
        cfg = ScenarioConfig(seed=stock.check_seed(forecast._today()), order_count=sum(s["orders"] for s in p["stores"]),
                             window_min=60 * len(stock.WINDOW), riders=sum(riders.values()), demand="normal",
                             distribution="clustered", disruptions=rain, riders_by_store=riders, pickers_by_store=pickers,
                             local_tastes=True, inventory=stock.inventory(p, label))
        result = run(cfg)
        db.save_run(result)
        keys = ("completeOrderRate", "stockoutItems", "substitutions", "onTimeRate", "avgDeliveryMin", "restocks")
        kp = {}
        for pol, res in result["policies"].items():
            recs = [r for r in res["orders"].values() if "STORE_ASSIGNED" in r["stages"]]
            farther = sum(1 for r in recs if r["stages"]["STORE_ASSIGNED"]["chosen"] != r["stages"]["STORE_ASSIGNED"]["nearest"])
            kp[pol] = {**{k: res["kpis"][k] for k in keys}, "fartherStorePct": round(100 * farther / max(1, len(recs)), 1),
                       "transfers": res["totals"].get("transfers", 0)}
        out.append({"label": label, "runId": result["runId"], "kpis": kp})
    return {"orders": sum(s["orders"] for s in p["stores"]), "riders": sum(riders.values()), "rain": bool(rain),
            "window": stock.WINDOW, "runs": out}


@app.get("/api/conditions/{case}")
def condition(case: str, seed: int = 42):
    """One hard situation (rush hour, rain, rider shortage, stock-out) run through both systems."""
    if case not in conditions.CASES:
        raise HTTPException(404, f"unknown condition {case!r}; one of {', '.join(conditions.CASES)}")
    if not 0 <= seed <= 10**6:
        raise HTTPException(422, "seed must be between 0 and 1,000,000")
    return conditions.run_case(case, seed)


@app.get("/api/runs")
def runs():
    return db.list_runs()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    raw = db.load_run(run_id)
    if raw is None:
        raise HTTPException(404, "run not found")
    return Response(raw, media_type="application/json")


@app.get("/api/runs/{run_id}/kpis.csv")
def kpis_csv(run_id: str):
    import json
    raw = db.load_run(run_id)
    if raw is None:
        raise HTTPException(404, "run not found")
    r = json.loads(raw)
    t, h = r["policies"]["TRADITIONAL"]["kpis"], r["policies"]["HYPERSPEED"]["kpis"]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["run_id", r["runId"], "seed", r["config"]["seed"], "policy_version", r["policyVersion"]])
    w.writerow(["metric", "traditional", "hyperspeed"])
    for k, v in t.items():
        if not isinstance(v, dict):
            w.writerow([k, v, h[k]])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{run_id}-kpis.csv"'})


# ---------------------------------------------------------------- phone tracking (QR)

SHARE_FILE = __import__("pathlib").Path(__file__).resolve().parents[2] / ".share-url"


def _lan_ip() -> str | None:
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))   # UDP connect sends nothing; it only picks the outgoing interface
            return s.getsockname()[0]
    except OSError:
        return None


@app.get("/api/share")
def share():
    """Base URL a phone can open. A public tunnel (./share.sh) wins, then HS_PUBLIC_URL, then the laptop's Wi-Fi address."""
    import os
    if SHARE_FILE.exists():
        url = SHARE_FILE.read_text().strip()
        if url:
            return {"url": url.rstrip("/"), "kind": "public"}
    if os.environ.get("HS_PUBLIC_URL"):
        return {"url": os.environ["HS_PUBLIC_URL"].rstrip("/"), "kind": "public"}
    ip = _lan_ip()
    return {"url": f"http://{ip}:5180" if ip else None, "kind": "lan"}


@app.get("/api/runs/{run_id}/mine")
def my_order(run_id: str, order: str | None = None):
    """Only what the phone page needs for one order (the full run is ~1.5 MB)."""
    import json
    raw = db.load_run(run_id)
    if raw is None:
        raise HTTPException(404, "run not found")
    r = json.loads(raw)
    oid = order or r.get("judgeOrderId")
    o = next((x for x in r["orders"] if x["id"] == oid), None)
    if o is None:
        raise HTTPException(404, "order not found in this run")
    recs, legs = {}, {}
    for pol, res in r["policies"].items():
        rec = res["orders"][oid]
        recs[pol] = rec
        rider = rec.get("rider_id")
        legs[pol] = [l for l in res["legs"] if l["rider"] == rider] if rider else []
    end = max((rec.get("delivered_t") or 0) for rec in recs.values()) + 60
    return {"runId": r["runId"], "order": o, "records": recs, "legs": legs, "stores": r["world"]["stores"],
            "disruptions": r.get("disruptions") or [], "slaMin": r["assumptions"]["slaMin"], "end": end,
            "routing": r["assumptions"]["routing"]}


# ---------------------------------------------------------------- integration API (v1)

class DecideRequest(BaseModel):
    order_id: str | None = Field(None, max_length=40, description="Your own order id, echoed back")
    items: list[Item] = Field(min_length=1, max_length=30)
    lat: float
    lng: float
    city: str = Field("rush", description="'quiet': only this order; 'rush': 60 other orders in the same hour")
    seed: int = Field(42, ge=0, le=10**9)


def _hhmm(t: float) -> str:
    m = int(19 * 60 + t // 60)
    return f"{m // 60 % 24:02d}:{m % 60:02d}"


@app.post("/api/v1/decide", tags=["integration"])
def decide(req: DecideRequest, authorization: str | None = Header(None), x_workspace_key: str | None = Header(None)):
    """Send one order; get back every HyperSpeed decision for it (store, picking, batch, rider, route, ETA),
    computed by the same engine as the rest of the app, plus Traditional's outcome for comparison.
    The order is simulated on the scenario's city state (stock, riders, and other orders if city='rush').

    With a workspace key (`Authorization: Bearer hsk_...`, from /setup) it runs on that company's own
    stores, store layouts, catalogue and riders; without one, on the demo city."""
    key = workspace_api.key_of(authorization, x_workspace_key)
    if key:
        world, _ = workspace_api.world_for_key(key)
        with using(world):
            return _decide(req, world)
    return _decide(req, None)


def _decide(req: DecideRequest, world):
    import time
    skus = {p["sku"] for p in W.products}
    bad = [i.sku for i in req.items if i.sku not in skus]
    if bad:
        raise HTTPException(422, f"unknown sku: {', '.join(bad)}")
    if req.city not in ("quiet", "rush"):
        raise HTTPException(422, "city must be 'quiet' or 'rush'")
    co = {"items": [i.model_dump() for i in req.items], "lat": req.lat, "lng": req.lng}
    if min(haversine_km((co["lat"], co["lng"]), (s["lat"], s["lng"])) for s in W.stores) > SERVICE_RADIUS_KM:
        raise HTTPException(422, f"delivery location is more than {SERVICE_RADIUS_KM} km from every store")
    snapped = snap(co["lat"], co["lng"])
    if snapped:
        co["lat"], co["lng"] = snapped
    rush = req.city == "rush"
    if world is None:
        fleet = {"riders": 40, "distribution": "clustered"}
    else:   # the company's own riders at each store; its customers spread over its service area
        by_store = {s["id"]: s["riders"] for s in W.stores if s["riders"] > 0}
        fleet = {"riders": sum(by_store.values()), "riders_by_store": by_store, "distribution": "balanced"}
    cfg = ScenarioConfig(seed=req.seed, order_count=MIN_BACKGROUND if rush else 0, window_min=60, **fleet,
                         demand="peak", customer_order=co, disruptions=[],
                         local_rush=DEFAULT_LOCAL_RUSH if rush else 0.0)
    t0 = time.perf_counter()
    r = run(cfg)
    ms = round((time.perf_counter() - t0) * 1000)
    oid = r["judgeOrderId"]
    o = next(x for x in r["orders"] if x["id"] == oid)
    names = {s["id"]: s["name"] for s in W.stores}
    h, tr = r["policies"]["HYPERSPEED"]["orders"][oid], r["policies"]["TRADITIONAL"]["orders"][oid]
    st = h["stages"]
    sa, pk, pa, ra, od = (st.get(k, {}) for k in ("STORE_ASSIGNED", "PICKING", "PACKED", "RIDER_ASSIGNED", "OUT_FOR_DELIVERY"))
    mine = req.order_id or oid
    rename = lambda x: mine if x == oid else x
    mins = lambda rec: round((rec["delivered_t"] - o["created_t"]) / 60, 1) if rec.get("delivered_t") else None
    return {
        "orderId": mine,
        "placedAt": _hhmm(o["created_t"]),
        "city": req.city,
        "decisions": {
            "store": {"id": sa.get("chosen"), "name": names.get(sa.get("chosen")), "nearest": sa.get("nearest"),
                      "reason": sa.get("reason"), "missing": sa.get("missing", []), "substitutions": sa.get("substitutions", []),
                      "candidates": sa.get("candidates", [])},
            "picking": {"sequence": pk.get("sequence"), "skus": pk.get("skus"), "walkM": pk.get("walkM"),
                        "listOrderWalkM": pk.get("otherMethodWalkM"), "picker": pk.get("picker"),
                        "queueWaitMin": pk.get("queueWaitMin"), "storeFormat": W.layout_for(sa.get("chosen")).name,
                        "path": pk.get("path")},
            "batch": {"id": pa.get("batchId"), "orders": [rename(b["orderId"]) for b in pa.get("batch", [])]},
            "rider": {"id": ra.get("chosen"), "reachMin": ra.get("reachMin"), "crossStore": ra.get("crossStore"), "reason": ra.get("reason")},
            "route": {"km": od.get("routeKm"), "stops": [rename(s["orderId"]) for s in od.get("stops", [])]},
            "eta": {"promisedAt": _hhmm(h["eta_pred_t"]) if h.get("eta_pred_t") else None,
                    "minutes": round((h["eta_pred_t"] - o["created_t"]) / 60, 1) if h.get("eta_pred_t") else None},
        },
        "outcome": {"hyperspeed": {"deliveredMin": mins(h), "store": h["store_id"], "rider": h["rider_id"]},
                    "traditional": {"deliveredMin": mins(tr), "store": tr["store_id"], "rider": tr["rider_id"]}},
        "events": [{"at": _hhmm(e["t"]), "type": e["type"], "text": e["text"].replace(oid, mine)}
                   for e in r["policies"]["HYPERSPEED"]["events"] if e.get("orderId") == oid],
        "engineMs": ms,
        "workspace": {"id": world.id, "name": world.name} if world else None,
    }
