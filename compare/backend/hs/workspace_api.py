"""Setup API (v1): a company adds its stores, store formats and catalogue; the decision API then
runs on them. Every call but `POST /workspaces` and `/layouts/preview` needs the workspace key:
`Authorization: Bearer hsk_...` or `X-Workspace-Key: hsk_...`."""
from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from . import db
from .picking import pick_plan
from .workspace import (MAX_SKUS, LayoutIn, ProductIn, SetupError, WorkspaceIn, _pack_xy, build_world, checks,
                        id_from_key, key_hash, key_matches, new_id, new_key, normalise, placement, products_of, template)
from .world import Layout

router = APIRouter(prefix="/api/v1", tags=["setup"])


# ---------------------------------------------------------------- small per-client rate limit

_hits: dict[tuple[str, str], deque] = {}
_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """Visitor address, good enough for a demo limiter.

    On the hosted site a request goes visitor -> Vercel proxy -> Cloudflare tunnel -> here. Vercel writes the
    visitor's address into X-Forwarded-For (replacing anything the visitor sent) and Cloudflare appends the
    proxy's, while CF-Connecting-IP holds only the proxy's. So the first X-Forwarded-For entry comes first;
    otherwise every hosted visitor would share one bucket."""
    h = request.headers
    return ((h.get("x-forwarded-for") or "").split(",")[0].strip() or h.get("cf-connecting-ip")
            or (request.client.host if request.client else "?"))


def limit(request: Request, bucket: str, n: int, per_s: float) -> None:
    now, key = time.time(), (bucket, client_ip(request))
    with _lock:
        q = _hits.setdefault(key, deque())
        while q and now - q[0] > per_s:
            q.popleft()
        if len(q) >= n:
            wait = int(per_s - (now - q[0])) + 1
            raise HTTPException(429, "Too many requests from your network. Try again in "
                                + (f"{wait} s." if wait < 90 else f"{round(wait / 60)} minutes."))
        q.append(now)


# ---------------------------------------------------------------- helpers

def key_of(authorization: str | None, x_workspace_key: str | None) -> str | None:
    if x_workspace_key:
        return x_workspace_key.strip()
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def load_authed(ws_id: str, key: str | None) -> dict:
    row = db.load_workspace(ws_id)
    if row is None:
        raise HTTPException(404, "workspace not found")
    if not key:
        raise HTTPException(401, "send the workspace key: Authorization: Bearer hsk_...")
    if not key_matches(key, row["keyHash"]):
        raise HTTPException(403, "wrong key for this workspace")
    return row


def by_key(key: str) -> tuple[str, WorkspaceIn, float]:
    """Workspace id, setup and version for an API key (the key names its workspace)."""
    ws_id = id_from_key(key)
    if not ws_id:
        raise HTTPException(401, "that is not a workspace key (they start with hsk_ws_)")
    row = load_authed(ws_id, key)
    return ws_id, WorkspaceIn.model_validate(row["config"]), row["updatedAt"]


def view(ws_id: str, ws: WorkspaceIn, updated: float) -> dict:
    prods = products_of(ws)
    return {
        "id": ws_id, "name": ws.name, "updatedAt": updated,
        "workspace": ws.model_dump(),
        "products": prods,                                    # the demo catalogue when catalog is null
        "placement": {l.id: placement(l, prods) for l in ws.layouts},
        "pack": {l.id: _pack_xy(l) for l in ws.layouts},
        "checks": checks(ws),
    }


# ---------------------------------------------------------------- endpoints

class CreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    template: str = Field("blank", pattern="^(blank|demo)$", description="'demo' starts with the demo city's 3 stores")


@router.post("/workspaces", status_code=201)
def create_workspace(body: CreateIn, request: Request):
    """Start a setup. The key is returned once: keep it; only its hash is stored."""
    limit(request, "create", 10, 600)
    ws = normalise(template(body.name, body.template))
    ws_id = new_id()
    key = new_key(ws_id)
    updated = db.save_workspace(ws_id, ws.name, key_hash(key), ws.model_dump())
    return {"key": key, **view(ws_id, ws, updated)}


@router.get("/workspaces/{ws_id}")
def get_workspace(ws_id: str, authorization: str | None = Header(None), x_workspace_key: str | None = Header(None)):
    row = load_authed(ws_id, key_of(authorization, x_workspace_key))
    return view(ws_id, WorkspaceIn.model_validate(row["config"]), row["updatedAt"])


@router.put("/workspaces/{ws_id}")
def put_workspace(ws_id: str, body: WorkspaceIn, request: Request, authorization: str | None = Header(None),
                  x_workspace_key: str | None = Header(None)):
    """Replace the whole setup (stores, formats, catalogue). Returns it normalised, with readiness checks."""
    limit(request, "save", 120, 60)
    row = load_authed(ws_id, key_of(authorization, x_workspace_key))
    try:
        ws = normalise(body)
    except SetupError as e:
        raise HTTPException(422, str(e))
    updated = db.save_workspace(ws_id, ws.name, row["keyHash"], ws.model_dump())
    return view(ws_id, ws, updated)


@router.post("/workspaces/{ws_id}/key")
def rotate_key(ws_id: str, authorization: str | None = Header(None), x_workspace_key: str | None = Header(None)):
    """New key; the old one stops working at once."""
    load_authed(ws_id, key_of(authorization, x_workspace_key))
    key = new_key(ws_id)
    db.set_workspace_key(ws_id, key_hash(key))
    return {"key": key}


class PreviewItem(BaseModel):
    sku: str
    qty: int = Field(1, ge=1, le=20)


class PreviewIn(BaseModel):
    layout: LayoutIn
    catalog: list[ProductIn] | None = Field(None, max_length=MAX_SKUS)
    items: list[PreviewItem] = Field(default_factory=list, max_length=30)


@router.post("/layouts/preview")
def preview_layout(body: PreviewIn, request: Request):
    """Where each product sits on this floor, and (with items) the picking walk both ways:
    HyperSpeed's shortest route and the list-order walk. Same code as the decision engine."""
    limit(request, "preview", 240, 60)
    l = body.layout
    prods = products_of(WorkspaceIn(name="preview", layouts=[l], catalog=body.catalog))
    place = placement(l, prods)
    geo = Layout(l.id, l.name, l.aisles, l.bays, l.aisle_gap, l.bay_gap, _pack_xy(l), place)
    out = {"placement": place, "pack": geo.pack, "length": geo.length, "width": (l.aisles + 1) * l.aisle_gap}
    items = [i.model_dump() for i in body.items if i.sku in place]
    if items:
        names = {p["sku"]: p["name"] for p in prods}
        walks = {}
        for name, optimise in (("hyperspeed", True), ("listOrder", False)):
            plan = pick_plan(items, optimise=optimise, layout=geo)
            walks[name] = {**plan, "names": [names[s] for s in plan["sequence"]]}
        out["walks"] = walks
    return out


def world_for_key(key: str):
    """(world, setup) for the decision API; 409 when the setup is not ready."""
    from .workspace import ready_error
    ws_id, ws, updated = by_key(key)
    err = ready_error(ws)
    if err:
        raise HTTPException(409, f"Setup not ready. {err}")
    return build_world(ws_id, ws, updated), ws
