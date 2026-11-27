"""Build tiny hand-made OSM maps with the REAL two-wheeler profiles and serve them with the
pinned OSRM image. Used to prove access, one-way, restriction, exclusion and speed rules."""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TOOLS = json.loads((ROOT / "map" / "tools.json").read_text())
IMAGE = f"{TOOLS['osrm']['image']}@{TOOLS['osrm']['digest']}"
U = 0.002  # one grid unit in degrees (~220 m)
BASE_LAT, BASE_LNG = 12.90, 77.50


@dataclass
class OsmBuilder:
    nodes: list[tuple[int, float, float]] = field(default_factory=list)
    ways: list[tuple[int, list[int], dict]] = field(default_factory=list)
    relations: list[tuple[int, list[tuple[str, int, str]], dict]] = field(default_factory=list)
    _next: int = 1

    def nid(self) -> int:
        self._next += 1
        return self._next

    def node(self, lat: float, lng: float) -> int:
        i = self.nid()
        self.nodes.append((i, lat, lng))
        return i

    def way(self, refs: list[int], **tags) -> int:
        i = self.nid()
        self.ways.append((i, refs, {k.replace("__", ":"): v for k, v in tags.items()}))
        return i

    def restriction(self, frm: int, via: int, to: int, **tags) -> None:
        i = self.nid()
        self.relations.append((i, [("way", frm, "from"), ("node", via, "via"), ("way", to, "to")],
                               {"type": "restriction", **{k.replace("__", ":"): v for k, v in tags.items()}}))

    def xml(self) -> str:
        out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="hyperspeed-tests">']
        for i, lat, lng in self.nodes:
            out.append(f'<node id="{i}" version="1" lat="{lat:.7f}" lon="{lng:.7f}"/>')
        for i, refs, tags in self.ways:
            out.append(f'<way id="{i}" version="1">' + "".join(f'<nd ref="{r}"/>' for r in refs)
                       + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()) + "</way>")
        for i, members, tags in self.relations:
            out.append(f'<relation id="{i}" version="1">'
                       + "".join(f'<member type="{t}" ref="{r}" role="{role}"/>' for t, r, role in members)
                       + "".join(f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()) + "</relation>")
        out.append("</osm>")
        return "\n".join(out)


def pt(row: float, col: float, block: int) -> tuple[float, float]:
    """Grid point; each scenario block sits 0.02 deg further north so blocks never connect."""
    return BASE_LAT + block * 0.02 + row * U, BASE_LNG + col * U


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FixtureServer:
    def __init__(self, folder: Path, profile: str):
        self.folder, self.profile = folder, profile
        self.port = _free_port()
        self.name = f"hs-osrm-fixture-{profile}-{self.port}"

    def build(self, osm_xml: str) -> None:
        if self.folder.exists():
            shutil.rmtree(self.folder)
        (self.folder / "profile").mkdir(parents=True)
        for p in (ROOT / "map" / "profiles" / "hyperspeed").glob("*.lua"):
            shutil.copy2(p, self.folder / "profile" / p.name)
        shutil.copytree(ROOT / "map" / "profiles" / "upstream-v26.11.0" / "lib", self.folder / "profile" / "lib")
        (self.folder / "fixture.osm").write_text(osm_xml)
        for step in (["osrm-extract", "--small-component-size", "1", "-p",
                      f"/data/profile/two_wheeler_{self.profile}.lua", "/data/fixture.osm"],
                     ["osrm-partition", "--small-component-size", "1", "/data/fixture.osrm"],
                     ["osrm-customize", "/data/fixture.osrm"]):
            r = subprocess.run(["docker", "run", "--rm", "-v", f"{self.folder}:/data", IMAGE, *step],
                               capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(f"{step[0]} failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")

    def start(self) -> "FixtureServer":
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.name, "-p", f"127.0.0.1:{self.port}:5000",
                        "-v", f"{self.folder}:/data:ro", IMAGE, "osrm-routed", "--algorithm", "mld",
                        "/data/fixture.osrm"], check=True, capture_output=True)
        for _ in range(100):
            try:
                self.get("/nearest/v1/driving/77.5,12.9")
                return self
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("fixture OSRM did not start")

    def stop(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)

    def get(self, path: str) -> dict:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return json.loads(r.read())

    # NOTE: OSRM takes longitude,latitude. Callers here pass (lat, lng) and we swap once, here.
    def route(self, a: tuple[float, float], b: tuple[float, float]) -> dict:
        j = self.get(f"/route/v1/driving/{a[1]:.7f},{a[0]:.7f};{b[1]:.7f},{b[0]:.7f}"
                     "?overview=false&annotations=distance,duration&continue_straight=false")
        return j

    def nearest_m(self, p: tuple[float, float]) -> float:
        return self.get(f"/nearest/v1/driving/{p[1]:.7f},{p[0]:.7f}")["waypoints"][0]["distance"]
