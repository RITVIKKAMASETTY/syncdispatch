"""Offline routing from precomputed all-to-all matrices (no network calls, ever).

Files come from `scripts/map.py matrix`: data/matrix/<profile>/{manifest.json, durations_s.f32.zlib,
distances_m.f32.zlib}. A matrix is used only when its identity (map checksum, profile hash, OSRM version
and image digest, data version, ordered points and closure version) equals the expected identity;
otherwise loading fails with MatrixMismatch. NaN = unreachable (NO_ROUTE), never zero.
"""
from __future__ import annotations

import array
import hashlib
import json
import sys
import zlib
from pathlib import Path
from typing import Sequence

from app.adapters.routing.points import PointRegistry
from app.ports import NO_ROUTE, GeoPoint, RoadLeg

IDENTITY_KEYS = ("profile", "map_sha256", "profile_hash", "osrm_version", "osrm_digest", "data_version",
                 "points_sha256", "closure_version")


class MatrixMismatch(Exception):
    pass


class MatrixMiss(Exception):
    """A requested point is not in the matrix (e.g. an arbitrary coordinate)."""


def expected_identity(profile: str, map_dir: Path, registry: PointRegistry, closure_version: int) -> dict:
    m = json.loads((map_dir / "manifest.json").read_text())
    tools = json.loads((map_dir / "tools.json").read_text())
    return {
        "profile": profile, "map_sha256": m["clipped"]["sha256"], "profile_hash": m["osrm"][profile]["profile_hash"],
        "osrm_version": tools["osrm"]["version"], "osrm_digest": tools["osrm"]["digest"],
        "data_version": m["osrm"][profile]["data_version"], "points_sha256": registry.identity_hash(),
        "closure_version": closure_version,
    }


class ProfileMatrix:
    def __init__(self, folder: Path, expected: dict):
        man_f = folder / "manifest.json"
        if not man_f.exists():
            raise MatrixMismatch(f"no matrix at {folder}")
        man = json.loads(man_f.read_text())
        got = man.get("identity", {})
        diffs = [k for k in IDENTITY_KEYS if got.get(k) != expected.get(k)]
        if diffs:
            raise MatrixMismatch(f"{folder.name} matrix does not match current data: {', '.join(diffs)}")
        n = int(man["n"])
        arrays = []
        for name in ("durations_s", "distances_m"):
            f = man["files"][name]
            comp = (folder / f["file"]).read_bytes()
            if hashlib.sha256(comp).hexdigest() != f["file_sha256"]:
                raise MatrixMismatch(f"{folder.name}/{f['file']} checksum mismatch")
            raw = zlib.decompress(comp)
            if hashlib.sha256(raw).hexdigest() != f["raw_sha256"] or len(raw) != n * n * 4:
                raise MatrixMismatch(f"{folder.name}/{f['file']} content mismatch")
            a = array.array("f")
            a.frombytes(raw)
            if sys.byteorder != "little":
                a.byteswap()
            arrays.append(a)
        self.n = n
        self.dur, self.dist = arrays
        self.index = {pid: i for i, pid in enumerate(man["point_ids"])}
        self.data_version = got["data_version"]
        self.identity = got


class MatrixRouting:
    name = "matrix"

    def __init__(self, data_dir: Path, map_dir: Path, registry: PointRegistry, closure_version: int = 0,
                 profiles: Sequence[str] = ("dry", "rain")):
        self.registry = registry
        self.closure_version = closure_version
        self.matrices: dict[str, ProfileMatrix] = {}
        for prof in profiles:
            self.matrices[prof] = ProfileMatrix(
                data_dir / "matrix" / prof, expected_identity(prof, map_dir, registry, closure_version))

    def _idx(self, prof: ProfileMatrix, p: GeoPoint) -> int:
        pid = p.point_id or self.registry.id_at(p.lat, p.lng)
        i = prof.index.get(pid) if pid else None
        if i is None:
            raise MatrixMiss(f"point {pid or (p.lat, p.lng)} not in matrix")
        return i

    def covers(self, points: Sequence[GeoPoint]) -> bool:
        m = next(iter(self.matrices.values()))
        try:
            for p in points:
                self._idx(m, p)
            return True
        except MatrixMiss:
            return False

    def table(self, profile: str, origins: Sequence[GeoPoint], dests: Sequence[GeoPoint]) -> list[list[object]]:
        m = self.matrices[profile]
        oi = [self._idx(m, p) for p in origins]
        di = [self._idx(m, p) for p in dests]
        out = []
        for i in oi:
            row = []
            base = i * m.n
            for j in di:
                d = m.dur[base + j]
                row.append(NO_ROUTE if d != d else RoadLeg(float(d), float(m.dist[base + j]), "matrix", m.data_version))
            out.append(row)
        return out

    def pair(self, profile: str, a_id: str, b_id: str) -> tuple[float, float] | None:
        """Fast lookup by point id: (duration_s, distance_m) or None when unreachable. Raises MatrixMiss."""
        m = self.matrices[profile]
        i, j = m.index.get(a_id), m.index.get(b_id)
        if i is None or j is None:
            raise MatrixMiss(f"{a_id} or {b_id} not in matrix")
        d = m.dur[i * m.n + j]
        return None if d != d else (float(d), float(m.dist[i * m.n + j]))

    def route(self, profile: str, a: GeoPoint, b: GeoPoint):
        raise MatrixMiss("matrices contain no road shapes")

    def snap(self, profile: str, p: GeoPoint):
        raise MatrixMiss("matrix routing cannot snap arbitrary points")

    def versions(self) -> dict:
        return {p: m.data_version for p, m in self.matrices.items()}
