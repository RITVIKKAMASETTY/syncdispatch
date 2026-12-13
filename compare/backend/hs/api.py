"""HyperSpeed compare API.  Run: uvicorn hs.api:app --port 8100"""
from __future__ import annotations

import csv
import io

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import db
from .live import hub
from .runner import run
from .routing import RAIN_OSRM_URL, osrm_available, snap
from .scenario import DEMAND_PATTERNS, DISRUPTION_DEFAULTS, DISRUPTION_TYPES, DISTRIBUTIONS, HOTSPOTS, SERVICE_RADIUS_KM, ScenarioConfig
from .world import BBOX, CATEGORIES, PRODUCTS, SLA_MIN, STORES, haversine_km, initial_inventory

MIN_BACKGROUND = 60     # other customers ordering around the judge's order
DEFAULT_LOCAL_RUSH = 0.5  # half of them in the judge's neighbourhood (see README: "Your single order")

@asynccontextmanager
async def lifespan(_app):
    await hub.connect_redis()
    yield


app = FastAPI(title="HyperSpeed Compare", lifespan=lifespan)
from fastapi.middleware.gzip import GZipMiddleware
app.add_middleware(GZipMiddleware, minimum_size=2000)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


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
            "rainRouting": "osrm-rain" if osrm_available(RAIN_OSRM_URL) else "dry x 1.4", "sync": hub.backend}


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
