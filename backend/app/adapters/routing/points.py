"""Known road-snapped points (stores, customers, rider start points, 2,000 delivery points).

Loaded from data/map/points/points.json; the file's SHA-256 must match map/manifest.json.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.ports import GeoPoint


class PointsUnavailable(Exception):
    pass


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def points_hash(ids: list[str], coords: list[list[float]]) -> str:
    """Must stay identical to scripts/map.py matrix_identity()."""
    return hashlib.sha256(json.dumps({"ids": ids, "coords": coords}, separators=(",", ":")).encode()).hexdigest()


class PointRegistry:
    def __init__(self, points: list[dict]):
        self._points = [p for p in points if p.get("valid", True)]
        self._by_id = {p["id"]: GeoPoint(p["lat"], p["lng"], p["id"]) for p in self._points}
        self._by_coord = {(round(p["lat"], 6), round(p["lng"], 6)): p["id"] for p in self._points}
        self.kinds = {p["id"]: p.get("kind", "") for p in self._points}

    @classmethod
    def load(cls, map_dir: Path, data_dir: Path) -> "PointRegistry":
        f = data_dir / "map" / "points" / "points.json"
        man_f = map_dir / "manifest.json"
        if not f.exists() or not man_f.exists():
            raise PointsUnavailable("points not built (python3 scripts/map.py points)")
        want = json.loads(man_f.read_text()).get("points", {}).get("sha256")
        if file_sha256(f) != want:
            raise PointsUnavailable("points.json does not match map/manifest.json")
        return cls(json.loads(f.read_text())["points"])

    def get(self, point_id: str | None) -> GeoPoint | None:
        return self._by_id.get(point_id) if point_id else None

    def require(self, point_id: str) -> GeoPoint:
        p = self.get(point_id)
        if p is None:
            raise KeyError(f"unknown point {point_id}")
        return p

    def id_at(self, lat: float, lng: float) -> str | None:
        return self._by_coord.get((round(lat, 6), round(lng, 6)))

    def resolve(self, p: GeoPoint) -> GeoPoint:
        """Attach a point_id when the coordinate is a known point."""
        if p.point_id:
            return p
        pid = self.id_at(p.lat, p.lng)
        return GeoPoint(p.lat, p.lng, pid) if pid else p

    @property
    def ids(self) -> list[str]:
        return [p["id"] for p in self._points]

    @property
    def coords(self) -> list[list[float]]:
        return [[p["lat"], p["lng"]] for p in self._points]

    def identity_hash(self) -> str:
        return points_hash(self.ids, self.coords)

    def __len__(self) -> int:
        return len(self._points)
