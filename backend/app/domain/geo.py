"""Straight-line geometry (temporary until road routing exists)."""
from __future__ import annotations

import math

from app.ports import GeoPoint

EARTH_RADIUS_KM = 6371.0088


def haversine_km(a: GeoPoint, b: GeoPoint) -> float:
    p1, p2 = math.radians(a.lat), math.radians(b.lat)
    dp, dl = p2 - p1, math.radians(b.lng - a.lng)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def offset(center: GeoPoint, km_north: float, km_east: float) -> GeoPoint:
    dlat = km_north / 110.574
    dlng = km_east / (111.320 * math.cos(math.radians(center.lat)))
    return GeoPoint(round(center.lat + dlat, 6), round(center.lng + dlng, 6))
