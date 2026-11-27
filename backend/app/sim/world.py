"""Static simulated city from Step 1/2 data: 3 stores, 200 SKUs, 2,000+ snapped delivery points, matrices."""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path

from app.adapters.db.seed import build_products, generate
from app.adapters.routing.matrix import MatrixRouting
from app.adapters.routing.points import PointRegistry
from app.config import get_settings
from app.sim.tape import World

ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = ROOT / "sim" / "config.json"


def load_config(path: Path | None = None) -> tuple[dict, str]:
    raw = (path or CONFIG_FILE).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


@lru_cache
def map_inputs():
    s = get_settings()
    reg = PointRegistry.load(Path(s.map_dir), Path(s.data_dir))
    matrix = MatrixRouting(Path(s.data_dir), Path(s.map_dir), reg)
    return reg, matrix


def build_world() -> World:
    reg, matrix = map_inputs()
    g = generate(get_settings())
    stores = sorted(x["id"] for x in g["stores"])
    zone = json.loads((ROOT / "map" / "zone.json").read_text())
    deliveries = [reg.get(i) for i in reg.ids if reg.kinds.get(i) == "delivery"]
    store_pts = [reg.get(s) for s in stores]
    nearest = {}
    cells = matrix.table("dry", store_pts, deliveries)
    for j, p in enumerate(deliveries):
        best = min((cells[i][j].duration_s, stores[i]) for i in range(len(stores)) if hasattr(cells[i][j], "duration_s"))
        nearest[p.point_id] = best[1]
    return World(stores=stores, products=[{"sku": p["sku"], "category": p["category"]} for p in build_products(200)],
                 points=[{"id": p.point_id, "lat": p.lat, "lng": p.lng} for p in deliveries],
                 store_of_point=nearest, bbox=zone["bbox"])
