#!/usr/bin/env python3
"""HyperSpeed map pipeline (Step 2). Standard library only; heavy work runs in pinned Docker images.

  python3 scripts/map.py fetch   [--yes]   download the Geofabrik source (asks first), record checksums
  python3 scripts/map.py clip              clip to map/zone.json with complete ways, record checksums
  python3 scripts/map.py build             build dry + rain OSRM datasets (MLD) and the road layer
  python3 scripts/map.py points            start OSRM if needed, create and snap delivery points
  python3 scripts/map.py matrix            build all-to-all duration/distance matrices
  python3 scripts/map.py verify            check versions, checksums, speed caps, points and matrices
  python3 scripts/map.py closures --estimate            Step 6: disk, memory and time for each closure set
  python3 scripts/map.py closures --build C2 [C1+C2 ...]  Step 6: blocked-road datasets + matrices per closure set

Large files live in data/ (git-ignored). map/manifest.json (committed) records sources and checksums.
Windows: use `py scripts\\map.py ...`.
"""
from __future__ import annotations

import array
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "map"
DATA = ROOT / "data"
SRC_DIR = DATA / "map" / "source"
CLIP_DIR = DATA / "map" / "clipped"
OSRM_DIR = DATA / "osrm"
ZONE = json.loads((MAP / "zone.json").read_text())
TOOLS = json.loads((MAP / "tools.json").read_text()) if (MAP / "tools.json").exists() else {}
MANIFEST = MAP / "manifest.json"
PROFILES = ("dry", "rain")


# ---------------------------------------------------------------- helpers

def say(msg: str) -> None:
    print(f"\033[1;36m==>\033[0m {msg}", flush=True)


def die(msg: str) -> None:
    print(f"\033[1;31mERROR:\033[0m {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest() -> dict:
    return json.loads(MANIFEST.read_text()) if MANIFEST.exists() else {}


def save_manifest(m: dict) -> None:
    MANIFEST.write_text(json.dumps(m, indent=2, sort_keys=True) + "\n")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def human(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


def require_docker():
    if not shutil.which("docker"):
        die("Docker is not installed. Install Docker Desktop (see README).")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        die("Docker is not running. Start Docker Desktop and retry.")


def docker_run(image: str, args: list[str], mounts: dict[Path, str], workdir: str | None = None,
               capture: bool = False) -> subprocess.CompletedProcess:
    cmd = ["docker", "run", "--rm"]
    for host, cont in mounts.items():
        cmd += ["-v", f"{host}:{cont}"]
    if workdir:
        cmd += ["-w", workdir]
    cmd += [image, *args]
    return subprocess.run(cmd, text=True, capture_output=capture)


# ---------------------------------------------------------------- fetch

def cmd_fetch(args: list[str]) -> None:
    src = ZONE["source"]
    req = urllib.request.Request(src["url"], method="HEAD")
    with urllib.request.urlopen(req, timeout=30) as r:
        size = int(r.headers["Content-Length"])
        last_mod = r.headers.get("Last-Modified", "")
    stamp = dt.datetime.strptime(last_mod, "%a, %d %b %Y %H:%M:%S %Z").date().isoformat() if last_mod else "unknown"
    target = SRC_DIR / f"southern-zone-{stamp}.osm.pbf"
    say(f"source: {src['url']}")
    say(f"size: {size:,} bytes ({human(size)}), last modified {last_mod}")
    free = shutil.disk_usage(ROOT).free
    say(f"free disk: {human(free)}; this download needs {human(size)}")
    if free < size * 3:
        die("not enough free disk space (need about 3x the download)")
    if target.exists() and target.stat().st_size == size:
        say(f"already downloaded: {target.relative_to(ROOT)}")
    else:
        if "--yes" not in args and input(f"Download {human(size)} now? [y/N] ").strip().lower() != "y":
            say("cancelled")
            return
        SRC_DIR.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(src["url"], headers={"Range": f"bytes={have}-"} if have else {})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=60) as r, part.open("ab" if have else "wb") as f:
            done, last = have, 0.0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                if time.time() - last > 5:
                    last = time.time()
                    rate = (done - have) / max(1e-6, last - t0)
                    print(f"    {done / size:6.1%}  {human(done)}  {human(rate)}/s", flush=True)
        if part.stat().st_size != size:
            die(f"incomplete download ({part.stat().st_size} of {size} bytes); rerun to resume")
        part.rename(target)
        say(f"downloaded in {time.time() - t0:.0f} s")
    with urllib.request.urlopen(src["md5_url"], timeout=30) as r:
        expected_md5 = r.read().decode().split()[0]
    got_md5 = md5(target)
    if got_md5 != expected_md5:
        die(f"MD5 mismatch: Geofabrik says {expected_md5}, file has {got_md5}. Delete {target} and retry.")
    digest = sha256(target)
    say(f"MD5 matches Geofabrik's published checksum ({got_md5})")
    say(f"SHA-256 {digest}")
    m = load_manifest()
    m["source"] = {
        "url": src["url"], "page": src["page"], "licence": src["licence"],
        "downloaded_at": now_iso(), "last_modified": last_mod, "bytes": size,
        "file": str(target.relative_to(ROOT)), "md5_geofabrik": expected_md5, "sha256": digest,
    }
    save_manifest(m)
    say(f"recorded in {MANIFEST.relative_to(ROOT)}")


# ---------------------------------------------------------------- clip

def osmium(args: list[str], mounts: dict[Path, str], capture=False):
    image = TOOLS["osmium"]["image"]
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode != 0:
        say(f"building tool image {image} from {TOOLS['osmium']['dockerfile']}")
        r = subprocess.run(["docker", "build", "-q", "-t", image, str(ROOT / "tools" / "osmium")])
        if r.returncode:
            die("could not build the osmium tool image")
    return docker_run(image, args, mounts, capture=capture)


def source_file() -> Path:
    m = load_manifest()
    if "source" not in m:
        die("no source recorded. Run: python3 scripts/map.py fetch")
    p = ROOT / m["source"]["file"]
    if not p.exists():
        die(f"source file missing: {p}. Run fetch again.")
    return p


def cmd_clip(args: list[str]) -> None:
    require_docker()
    m = load_manifest()
    src = source_file()
    say("verifying source checksum")
    if sha256(src) != m["source"]["sha256"]:
        die("source SHA-256 does not match map/manifest.json; refusing to clip a different file")
    b = ZONE["bbox"]
    bbox = f"{b['min_lng']},{b['min_lat']},{b['max_lng']},{b['max_lat']}"
    CLIP_DIR.mkdir(parents=True, exist_ok=True)
    out = CLIP_DIR / "zone.osm.pbf"
    say(f"clipping to bbox {bbox} (strategy complete_ways)")
    t0 = time.time()
    r = osmium(["extract", "--bbox", bbox, "--strategy", "complete_ways", "--set-bounds", "--overwrite",
                "-o", f"/clip/{out.name}", f"/src/{src.name}"],
               {src.parent: "/src", CLIP_DIR: "/clip"})
    if r.returncode:
        die("osmium extract failed")
    secs = time.time() - t0
    info = json.loads(osmium(["fileinfo", "-e", "-j", f"/clip/{out.name}"], {CLIP_DIR: "/clip"}, capture=True).stdout)
    head = json.loads(osmium(["fileinfo", "-j", f"/src/{src.name}"], {src.parent: "/src"}, capture=True).stdout)
    digest = sha256(out)
    data = info.get("data", {})
    m["clipped"] = {
        "file": str(out.relative_to(ROOT)), "bytes": out.stat().st_size, "sha256": digest,
        "bbox": b, "zone": ZONE["name"], "strategy": "complete_ways", "tool": TOOLS["osmium"]["package"],
        "clipped_at": now_iso(), "seconds": round(secs, 1),
        "source_sha256": m["source"]["sha256"],
        "source_osm_timestamp": head.get("header", {}).get("option", {}).get("osmosis_replication_timestamp"),
        "counts": data.get("count", {}),
    }
    save_manifest(m)
    say(f"clipped in {secs:.0f} s: {human(out.stat().st_size)}, SHA-256 {digest}")
    say(f"counts: {data.get('count')}")


# ---------------------------------------------------------------- build

def profile_files() -> list[Path]:
    hs = sorted((MAP / "profiles" / "hyperspeed").glob("*.lua"))
    lib = sorted((MAP / "profiles" / "upstream-v26.11.0" / "lib").glob("*.lua"))
    return hs + lib


def profile_hash() -> str:
    h = hashlib.sha256()
    for p in profile_files():
        h.update(str(p.relative_to(MAP)).encode() + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


def clipped_file(check: bool = True) -> tuple[Path, dict]:
    m = load_manifest()
    if "clipped" not in m:
        die("no clipped file recorded. Run: python3 scripts/map.py clip")
    p = ROOT / m["clipped"]["file"]
    if not p.exists():
        die(f"clipped file missing: {p}. Run clip again (or get the exact file, see README).")
    if check and sha256(p) != m["clipped"]["sha256"]:
        die("clipped file SHA-256 does not match map/manifest.json; refusing to build from a different map")
    return p, m


def osrm(args: list[str], mounts: dict[Path, str], capture=True):
    return docker_run(TOOLS["osrm"]["image"], args, mounts, capture=capture)


def peak_ram(log: str) -> int | None:
    import re
    vals = [int(x) for x in re.findall(r"RAM: peak bytes used: (\d+)", log)]
    return max(vals) if vals else None


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def smoke_test(folder: Path, profile: str) -> dict:
    """Start a temporary osrm-routed on a NEW dataset and check one route through the zone."""
    port = free_port()
    name = f"hs-osrm-verify-{profile}-{os.getpid()}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:5000",
                    "-v", f"{folder}:/data", TOOLS["osrm"]["image"], "osrm-routed", "--algorithm", "mld",
                    "/data/zone.osrm"], capture_output=True, check=True)
    try:
        c = ZONE["center"]
        url = (f"http://127.0.0.1:{port}/route/v1/driving/{c['lng'] - 0.02},{c['lat'] - 0.02};"
               f"{c['lng'] + 0.02},{c['lat'] + 0.02}?overview=false&annotations=distance,duration")
        for _ in range(60):
            try:
                with urllib.request.urlopen(url, timeout=3) as r:
                    j = json.loads(r.read())
                break
            except Exception:
                time.sleep(0.5)
        else:
            die(f"temporary OSRM for {profile} did not answer")
        if j.get("code") != "Ok":
            die(f"smoke route failed for {profile}: {j.get('code')}")
        leg = j["routes"][0]
        cap = {"dry": 30, "rain": 20}[profile]
        ann = leg["legs"][0]["annotation"]
        total_kmh = leg["distance"] / leg["duration"] * 3.6
        return {"distance_m": leg["distance"], "duration_s": leg["duration"], "avg_kmh": round(total_kmh, 2),
                "cap_kmh": cap, "segments": len(ann["distance"]), "data_version": j.get("data_version")}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def build_roads(clip: Path, m: dict) -> dict:
    """Export routable road ways (two-wheeler classes) to a compact local GeoJSON base layer."""
    tmp = DATA / "map" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    classes = ["trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link", "tertiary",
               "tertiary_link", "unclassified", "residential", "living_street", "service"]
    r = osmium(["tags-filter", "--overwrite", "-o", "/tmp/roads.osm.pbf", f"/clip/{clip.name}",
                "w/highway=" + ",".join(classes)], {clip.parent: "/clip", tmp: "/tmp"})
    if r.returncode:
        die("osmium tags-filter failed")
    r = osmium(["export", "--overwrite", "-f", "geojson", "--geometry-types=linestring", "-o", "/tmp/roads.geojson",
                "/tmp/roads.osm.pbf"], {tmp: "/tmp"})
    if r.returncode:
        die("osmium export failed")
    raw = json.loads((tmp / "roads.geojson").read_text())
    rank = {"trunk": 1, "trunk_link": 1, "primary": 1, "primary_link": 1, "secondary": 2, "secondary_link": 2,
            "tertiary": 2, "tertiary_link": 2, "unclassified": 3, "residential": 3, "living_street": 3, "service": 4}
    feats = []
    for f in raw["features"]:
        hw = f["properties"].get("highway")
        if hw not in rank or f["geometry"]["type"] != "LineString":
            continue
        if hw == "service" and f["properties"].get("service") in ("parking_aisle", "driveway", "drive-through"):
            continue
        coords = [[round(x, 5), round(y, 5)] for x, y in f["geometry"]["coordinates"]]
        dedup = [coords[0]] + [c for i, c in enumerate(coords[1:], 1) if c != coords[i - 1]]
        if len(dedup) < 2:
            continue
        props = {"r": rank[hw]}
        if rank[hw] <= 2 and f["properties"].get("name"):
            props["n"] = f["properties"]["name"]
        feats.append({"type": "Feature", "properties": props, "geometry": {"type": "LineString", "coordinates": dedup}})
    out = DATA / "map" / "roads.geojson"
    out.write_text(json.dumps({"type": "FeatureCollection",
                               "attribution": "© OpenStreetMap contributors (ODbL)",
                               "features": feats}, separators=(",", ":")))
    import gzip
    gz = len(gzip.compress(out.read_bytes(), 6))
    shutil.rmtree(tmp, ignore_errors=True)
    return {"file": str(out.relative_to(ROOT)), "features": len(feats), "bytes": out.stat().st_size,
            "gzip_bytes": gz, "sha256": sha256(out), "clipped_sha256": m["clipped"]["sha256"]}


def cmd_build(args: list[str]) -> None:
    require_docker()
    clip, m = clipped_file()
    phash = profile_hash()
    say(f"profile hash {phash[:16]}  (map/profiles/hyperspeed + upstream lib)")
    OSRM_DIR.mkdir(parents=True, exist_ok=True)
    results = {}
    for profile in PROFILES:
        new = OSRM_DIR / f"{profile}.new"
        shutil.rmtree(new, ignore_errors=True)
        (new / "profile").mkdir(parents=True)
        shutil.copy2(clip, new / "zone.osm.pbf")
        for p in (MAP / "profiles" / "hyperspeed").glob("*.lua"):
            shutil.copy2(p, new / "profile" / p.name)
        shutil.copytree(MAP / "profiles" / "upstream-v26.11.0" / "lib", new / "profile" / "lib")
        data_version = f"{m['clipped']['sha256'][:12]}-{profile}-{phash[:12]}"
        say(f"[{profile}] osrm-extract → partition → customize (MLD), data_version {data_version}")
        t0 = time.time()
        logs, steps = "", {}
        for step in (["osrm-extract", "-p", f"/data/profile/two_wheeler_{profile}.lua", "-d", data_version,
                      "/data/zone.osm.pbf"],
                     ["osrm-partition", "/data/zone.osrm"],
                     ["osrm-customize", "/data/zone.osrm"]):
            s0 = time.time()
            r = osrm(step, {new: "/data"})
            logs += r.stdout + r.stderr
            steps[step[0]] = {"seconds": round(time.time() - s0, 1), "peak_ram_bytes": peak_ram(r.stdout + r.stderr)}
            if r.returncode:
                print(r.stdout[-3000:], r.stderr[-3000:])
                die(f"{step[0]} failed for {profile}")
        (new / "build.log").write_text(logs)
        (new / "zone.osm.pbf").unlink()
        size = sum(f.stat().st_size for f in new.rglob("*") if f.is_file())
        smoke = smoke_test(new, profile)
        if smoke["data_version"] != data_version:
            die(f"new {profile} dataset reports data_version {smoke['data_version']}, expected {data_version}")
        if smoke["avg_kmh"] > smoke["cap_kmh"] + 0.5:
            die(f"new {profile} dataset smoke route averages {smoke['avg_kmh']} km/h > cap {smoke['cap_kmh']}")
        info = {
            "profile": profile, "max_speed_kmh": smoke["cap_kmh"], "data_version": data_version,
            "profile_hash": phash, "clipped_sha256": m["clipped"]["sha256"], "osrm_image": TOOLS["osrm"]["image"],
            "osrm_digest": TOOLS["osrm"]["digest"], "osrm_version": TOOLS["osrm"]["version"], "algorithm": "mld",
            "built_at": now_iso(), "seconds": round(time.time() - t0, 1), "steps": steps, "bytes": size,
            "smoke_route": smoke,
        }
        (new / "build-info.json").write_text(json.dumps(info, indent=2))
        # promote only after the new dataset passed its checks
        cur, old = OSRM_DIR / profile, OSRM_DIR / f"{profile}.old"
        shutil.rmtree(old, ignore_errors=True)
        if cur.exists():
            cur.rename(old)
        new.rename(cur)
        shutil.rmtree(old, ignore_errors=True)
        results[profile] = info
        say(f"[{profile}] built in {info['seconds']} s, {human(size)}; smoke route {smoke['distance_m']:.0f} m "
            f"in {smoke['duration_s']:.0f} s = {smoke['avg_kmh']} km/h (cap {smoke['cap_kmh']})")
    say("exporting road base layer (GeoJSON)")
    roads = build_roads(clip, m)
    say(f"roads: {roads['features']} ways, {human(roads['bytes'])} ({human(roads['gzip_bytes'])} gzipped)")
    m = load_manifest()
    m["osrm"] = {p: {k: v for k, v in results[p].items() if k != "smoke_route"} | {"smoke_route": results[p]["smoke_route"]}
                 for p in results}
    m["roads"] = roads
    m["profile_hash"] = phash
    save_manifest(m)
    say("build complete; recorded in map/manifest.json")


# ---------------------------------------------------------------- live OSRM access

POINTS_DIR = DATA / "map" / "points"
MATRIX_DIR = DATA / "matrix"
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def env_value(key: str, default: str) -> str:
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip()
    return default


def osrm_url(profile: str) -> str:
    port = env_value({"dry": "OSRM_DRY_PORT", "rain": "OSRM_RAIN_PORT"}[profile], {"dry": "5101", "rain": "5102"}[profile])
    return f"http://127.0.0.1:{port}"


def osrm_get(profile: str, path: str, timeout: float = 30) -> dict:
    """GET from the project's OSRM. OSRM answers 400 with a JSON body for valid 'no route' style replies."""
    try:
        with urllib.request.urlopen(osrm_url(profile) + path, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def lnglat(p: dict) -> str:
    """The ONLY place this script formats coordinates for OSRM: longitude first, then latitude."""
    return f"{p['lng']:.6f},{p['lat']:.6f}"


def ensure_osrm_running() -> None:
    require_docker()
    if not all((OSRM_DIR / p / "zone.osrm.mldgr").exists() for p in PROFILES):
        die("OSRM datasets are missing. Run: python3 scripts/map.py build")
    say("starting project OSRM services (osrm-dry, osrm-rain) if needed")
    r = subprocess.run(["docker", "compose", "--project-directory", str(ROOT), "-f", str(ROOT / "docker-compose.yml"),
                        "--profile", "osrm", "up", "-d", "--wait", "osrm-dry", "osrm-rain"], capture_output=True, text=True)
    if r.returncode:
        die(f"could not start OSRM:\n{r.stderr[-1500:]}")
    m = load_manifest()
    for p in PROFILES:
        dv = osrm_get(p, f"/nearest/v1/driving/{lnglat(ZONE['center'])}").get("data_version")
        if dv != m["osrm"][p]["data_version"]:
            die(f"running osrm-{p} serves data_version {dv}, expected {m['osrm'][p]['data_version']}. "
                "Restart it after a build: docker compose --profile osrm restart osrm-dry osrm-rain")


# ---------------------------------------------------------------- points

def km_offset(lat0: float, lng0: float, lat: float, lng: float) -> tuple[float, float]:
    import math
    return (lat - lat0) * 110.574, (lng - lng0) * 111.320 * math.cos(math.radians(lat0))


def demo_points() -> dict:
    if not VPY.exists():
        die("project venv missing. Run: python3 scripts/dev.py setup")
    r = subprocess.run([str(VPY), "-c", "import json; from app.adapters.db.seed import demo_points; "
                        "from app.config import get_settings; print(json.dumps(demo_points(get_settings())))"],
                       cwd=ROOT / "backend", capture_output=True, text=True)
    if r.returncode:
        die(f"could not read demo points:\n{r.stderr[-1500:]}")
    return json.loads(r.stdout)


def snap(points: list[dict]) -> None:
    """Snap each point in BOTH profiles. Final coordinate = dry snap; it must be on the rain graph too."""
    for p in points:
        for prof in PROFILES:
            j = osrm_get(prof, f"/nearest/v1/driving/{lnglat(p)}?number=1")
            if j.get("code") != "Ok":
                p.setdefault("reject", []).append(f"{prof}: nearest {j.get('code')}")
                continue
            w = j["waypoints"][0]
            p[f"snap_m_{prof}"] = round(w["distance"], 2)
            if prof == "dry":
                p["snap_lng"], p["snap_lat"] = round(w["location"][0], 6), round(w["location"][1], 6)
        if "snap_lat" in p:
            j = osrm_get("rain", f"/nearest/v1/driving/{p['snap_lng']:.6f},{p['snap_lat']:.6f}?number=1")
            p["rain_check_m"] = round(j["waypoints"][0]["distance"], 2) if j.get("code") == "Ok" else None
            if p["rain_check_m"] is None or p["rain_check_m"] > 1.0:
                p.setdefault("reject", []).append(f"snapped point not on rain graph ({p['rain_check_m']} m)")
        for prof in PROFILES:
            if p.get(f"snap_m_{prof}", 1e9) > ZONE["points"]["max_snap_m"]:
                p.setdefault("reject", []).append(f"{prof}: {p.get(f'snap_m_{prof}')} m from road > "
                                                  f"{ZONE['points']['max_snap_m']} m")


def snapped(p: dict) -> dict:
    return {"lat": p["snap_lat"], "lng": p["snap_lng"]}


def check_store_reachability(points: list[dict], stores: list[dict]) -> None:
    """Every point needs a route to AND from every store, in both profiles (one table call per chunk)."""
    ok_points = [p for p in points if not p.get("reject")]
    for prof in PROFILES:
        for i in range(0, len(ok_points), 100):
            chunk = ok_points[i:i + 100]
            coords = ";".join([lnglat(s) for s in stores] + [lnglat(snapped(x)) for x in chunk])
            ns = len(stores)
            src_s = ";".join(str(k) for k in range(ns))
            dst_c = ";".join(str(k) for k in range(ns, ns + len(chunk)))
            to = osrm_get(prof, f"/table/v1/driving/{coords}?sources={src_s}&destinations={dst_c}&annotations=duration")
            back = osrm_get(prof, f"/table/v1/driving/{coords}?sources={dst_c}&destinations={src_s}&annotations=duration")
            if to.get("code") != "Ok" or back.get("code") != "Ok":
                die(f"table call failed: {to.get('code')} / {back.get('code')}")
            for k, p in enumerate(chunk):
                missing = [stores[s]["id"] for s in range(ns) if to["durations"][s][k] is None]
                missing += [stores[s]["id"] + "(back)" for s in range(ns) if back["durations"][k][s] is None]
                if missing:
                    p.setdefault("reject", []).append(f"{prof}: no route to/from {', '.join(missing)}")


def cmd_points(args: list[str]) -> None:
    import random
    ensure_osrm_running()
    cfg = ZONE["points"]
    b, c = ZONE["bbox"], ZONE["center"]
    half = ZONE["half_size_km"]
    demo = demo_points()
    t0 = time.time()
    # store margin rule
    for s in demo["stores"]:
        n, e = km_offset(c["lat"], c["lng"], s["lat"], s["lng"])
        inside = half - max(abs(n), abs(e))
        if inside < ZONE["store_min_inside_km"]:
            die(f"store {s['id']} is only {inside:.2f} km inside the zone (needs {ZONE['store_min_inside_km']} km)")
    fixed = ([{"id": s["id"], "kind": "store", "lat": s["lat"], "lng": s["lng"]} for s in demo["stores"]]
             + [{"id": x["id"], "kind": "customer", "lat": x["lat"], "lng": x["lng"]} for x in demo["customers"]]
             + [{"id": f"RS-{x['id']}", "kind": "rider_start", "lat": x["lat"], "lng": x["lng"]} for x in demo["riders"]])
    say(f"snapping {len(fixed)} demo points (stores, customers, rider starts) in dry and rain")
    snap(fixed)
    stores = [p for p in fixed if p["kind"] == "store"]
    if any(s.get("reject") for s in stores):
        die(f"a store failed snapping: {[(s['id'], s['reject']) for s in stores if s.get('reject')]}")
    check_store_reachability([p for p in fixed if p["kind"] != "store"], [snapped(s) | {"id": s["id"]} for s in stores])
    demo_rejected = [p for p in fixed if p.get("reject")]

    # generated delivery points: fixed seed, replacement candidates come from the same stream
    rng = random.Random(cfg["seed"])
    m_lat = cfg["edge_margin_km"] / 110.574
    m_lng = (b["max_lng"] - b["min_lng"]) / (2 * half) * cfg["edge_margin_km"]
    accepted: list[dict] = []
    rejected_generated = 0
    serial = 0
    taken = {(p.get("snap_lat"), p.get("snap_lng")): p["id"] for p in fixed}  # one point per road position
    while len(accepted) < cfg["generated"]:
        batch = []
        while len(batch) < min(200, (cfg["generated"] - len(accepted)) + 20):
            serial += 1
            batch.append({"id": f"D{serial:05d}", "kind": "delivery",
                          "lat": round(rng.uniform(b["min_lat"] + m_lat, b["max_lat"] - m_lat), 6),
                          "lng": round(rng.uniform(b["min_lng"] + m_lng, b["max_lng"] - m_lng), 6)})
        snap(batch)
        check_store_reachability(batch, [snapped(s) | {"id": s["id"]} for s in stores])
        for p in batch:
            key = (p.get("snap_lat"), p.get("snap_lng"))
            if not p.get("reject") and key in taken:
                p.setdefault("reject", []).append(f"snaps onto the same road point as {taken[key]}")
            if p.get("reject"):
                rejected_generated += 1
            elif len(accepted) < cfg["generated"]:
                accepted.append(p)
                taken[key] = p["id"]
        print(f"    {len(accepted)}/{cfg['generated']} accepted, {rejected_generated} generated points rejected", flush=True)
    # stable IDs for accepted points: D0001..D2000 in acceptance order
    for i, p in enumerate(accepted, 1):
        p["candidate_id"], p["id"] = p["id"], f"D{i:04d}"
    # duplicates after snapping would make identical matrix rows; keep them but report
    ordered = fixed + accepted
    seen: dict = {}
    dup = 0
    for p in ordered:
        key = (p.get("snap_lat"), p.get("snap_lng"))
        if key in seen:
            dup += 1
        seen[key] = p["id"]
    out = {
        "format": 1, "zone": ZONE["name"], "bbox": b, "seed": cfg["seed"], "max_snap_m": cfg["max_snap_m"],
        "clipped_sha256": load_manifest()["clipped"]["sha256"],
        "data_versions": {p: load_manifest()["osrm"][p]["data_version"] for p in PROFILES},
        "created_at": now_iso(),
        "points": [{"id": p["id"], "kind": p["kind"], "lat": p["snap_lat"], "lng": p["snap_lng"],
                    "orig_lat": p["lat"], "orig_lng": p["lng"], "snap_m_dry": p.get("snap_m_dry"),
                    "snap_m_rain": p.get("snap_m_rain"), "valid": not p.get("reject"),
                    "reject": p.get("reject", [])} | ({"candidate_id": p["candidate_id"]} if "candidate_id" in p else {})
                   for p in ordered if "snap_lat" in p],
    }
    new = POINTS_DIR.with_name("points.new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    (new / "points.json").write_text(json.dumps(out, indent=1))
    shutil.rmtree(POINTS_DIR, ignore_errors=True)
    new.rename(POINTS_DIR)
    f = POINTS_DIR / "points.json"
    snaps = sorted(p["snap_m_dry"] for p in out["points"])
    m = load_manifest()
    m["points"] = {"file": str(f.relative_to(ROOT)), "sha256": sha256(f), "count": len(out["points"]),
                   "generated": len(accepted), "generated_rejected_and_replaced": rejected_generated,
                   "demo_rejected": [{"id": p["id"], "reasons": p["reject"]} for p in demo_rejected],
                   "duplicate_snapped_coordinates": dup, "seed": cfg["seed"], "max_snap_m": cfg["max_snap_m"],
                   "snap_m_median": snaps[len(snaps) // 2], "snap_m_max": snaps[-1],
                   "seconds": round(time.time() - t0, 1), "created_at": out["created_at"]}
    save_manifest(m)
    say(f"{len(out['points'])} points saved ({len(accepted)} generated; {rejected_generated} generated rejected and replaced)")
    say(f"snap distance: median {m['points']['snap_m_median']} m, max {m['points']['snap_m_max']} m; "
        f"duplicate snapped coordinates: {dup}")
    print("\n  Demo points (snap distance, dry / rain):")
    for p in fixed:
        flag = "  REJECTED: " + "; ".join(p["reject"]) if p.get("reject") else ""
        print(f"    {p['id']:<7} {p['kind']:<12} {p.get('snap_m_dry', '-'):>7} m / {p.get('snap_m_rain', '-'):>7} m{flag}")
    if demo_rejected:
        say(f"{len(demo_rejected)} DEMO point(s) rejected. They were NOT moved; decide how to handle them.")


# ---------------------------------------------------------------- matrix

def load_points() -> dict:
    f = POINTS_DIR / "points.json"
    if not f.exists():
        die("points missing. Run: python3 scripts/map.py points")
    m = load_manifest()
    if sha256(f) != m.get("points", {}).get("sha256"):
        die("points.json checksum does not match map/manifest.json")
    return json.loads(f.read_text())


def matrix_identity(pts: dict, profile: str) -> dict:
    """Everything a matrix must match before anyone may use it."""
    m = load_manifest()
    ids = [p["id"] for p in pts["points"] if p["valid"]]
    coords = [[p["lat"], p["lng"]] for p in pts["points"] if p["valid"]]
    points_hash = hashlib.sha256(json.dumps({"ids": ids, "coords": coords}, separators=(",", ":")).encode()).hexdigest()
    return {
        "profile": profile, "map_sha256": m["clipped"]["sha256"], "profile_hash": m["osrm"][profile]["profile_hash"],
        "osrm_version": TOOLS["osrm"]["version"], "osrm_digest": TOOLS["osrm"]["digest"],
        "data_version": m["osrm"][profile]["data_version"], "points_sha256": points_hash,
        "closure_version": ZONE["matrix"]["closure_version"],
    }


def cmd_matrix(args: list[str]) -> None:
    import array
    import zlib
    ensure_osrm_running()
    pts = load_points()
    valid = [p for p in pts["points"] if p["valid"]]
    n = len(valid)
    chunk = ZONE["matrix"]["chunk"]
    say(f"building {n} x {n} matrices ({n * n:,} pairs) per profile in {chunk} x {chunk} chunks")
    new_root = MATRIX_DIR.with_name("matrix.new")
    shutil.rmtree(new_root, ignore_errors=True)
    summary = {}
    for prof in PROFILES:
        t0 = time.time()
        dur = array.array("f", [float("nan")]) * (n * n)
        dist = array.array("f", [float("nan")]) * (n * n)
        calls = 0
        slow = 0.0
        for i in range(0, n, chunk):
            src = valid[i:i + chunk]
            for j in range(0, n, chunk):
                dst = valid[j:j + chunk]
                coords = ";".join(lnglat(p) for p in src + dst)
                s_idx = ";".join(str(k) for k in range(len(src)))
                d_idx = ";".join(str(k) for k in range(len(src), len(src) + len(dst)))
                c0 = time.time()
                r = osrm_get(prof, f"/table/v1/driving/{coords}?sources={s_idx}&destinations={d_idx}"
                                   "&annotations=duration,distance", timeout=120)
                slow = max(slow, time.time() - c0)
                calls += 1
                if r.get("code") != "Ok":
                    die(f"table call failed ({prof}, chunk {i},{j}): {r.get('code')} {r.get('message')}")
                for a, (drow, mrow) in enumerate(zip(r["durations"], r["distances"])):
                    base = (i + a) * n + j
                    for b_, (dv, mv) in enumerate(zip(drow, mrow)):
                        if dv is not None:
                            dur[base + b_] = dv
                            dist[base + b_] = mv
            print(f"    [{prof}] rows {min(i + chunk, n)}/{n}", flush=True)
        secs = time.time() - t0
        unreachable = sum(1 for k in range(n * n) if dur[k] != dur[k])
        folder = new_root / prof
        folder.mkdir(parents=True)
        files = {}
        for name, arr in (("durations_s", dur), ("distances_m", dist)):
            raw = arr.tobytes() if sys.byteorder == "little" else _swap(arr)
            comp = zlib.compress(raw, 6)
            (folder / f"{name}.f32.zlib").write_bytes(comp)
            files[name] = {"file": f"{name}.f32.zlib", "raw_sha256": hashlib.sha256(raw).hexdigest(),
                           "file_sha256": hashlib.sha256(comp).hexdigest(), "bytes": len(comp), "raw_bytes": len(raw)}
        manifest = {
            "format": 1, "dtype": "float32-le", "layout": "row-major origin x destination", "unreachable": "NaN",
            "n": n, "identity": matrix_identity(pts, prof), "files": files,
            "point_ids": [p["id"] for p in valid], "point_coords": [[p["lat"], p["lng"]] for p in valid],
            "built_at": now_iso(), "build_seconds": round(secs, 1), "table_calls": calls,
            "slowest_call_s": round(slow, 3), "unreachable_pairs": unreachable,
        }
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=1))
        summary[prof] = {k: manifest[k] for k in ("n", "build_seconds", "table_calls", "slowest_call_s",
                                                   "unreachable_pairs")} | {
            "compressed_bytes": sum(f["bytes"] for f in files.values()),
            "raw_bytes": sum(f["raw_bytes"] for f in files.values()), "identity": manifest["identity"]}
        say(f"[{prof}] {calls} table calls in {secs:.0f} s (slowest {slow:.2f} s); {unreachable} unreachable pairs; "
            f"{human(summary[prof]['compressed_bytes'])} compressed ({human(summary[prof]['raw_bytes'])} raw)")
    # verify the NEW matrices against live OSRM before they replace the working set
    for prof in PROFILES:
        res = compare_with_live(new_root / prof, prof, pairs=100, seed=7)
        summary[prof]["live_check"] = res
        if res["failures"]:
            die(f"[{prof}] new matrix disagrees with live OSRM: {res['failures'][:3]} (kept old matrices)")
        say(f"[{prof}] live /table check: {res['checked']} pairs, max |dt| {res['max_dur_diff_s']} s, "
            f"max |dd| {res['max_dist_diff_m']} m; /route picked another near-tie path in "
            f"{len(res['info_route_service_differs_over_1s'])} pair(s): {res['info_route_service_differs_over_1s']}")
    old = MATRIX_DIR.with_name("matrix.old")
    shutil.rmtree(old, ignore_errors=True)
    if MATRIX_DIR.exists():
        MATRIX_DIR.rename(old)
    new_root.rename(MATRIX_DIR)
    shutil.rmtree(old, ignore_errors=True)
    m = load_manifest()
    m["matrix"] = summary
    save_manifest(m)
    say("matrices saved to data/matrix/ and recorded in map/manifest.json")


def _swap(arr) -> bytes:
    a = arr.__copy__()
    a.byteswap()
    return a.tobytes()


def read_matrix(folder: Path) -> tuple[dict, "array.array", "array.array"]:
    import array
    import zlib
    man = json.loads((folder / "manifest.json").read_text())
    out = []
    for name in ("durations_s", "distances_m"):
        f = man["files"][name]
        comp = (folder / f["file"]).read_bytes()
        if hashlib.sha256(comp).hexdigest() != f["file_sha256"]:
            die(f"{folder / f['file']} checksum mismatch")
        raw = zlib.decompress(comp)
        if hashlib.sha256(raw).hexdigest() != f["raw_sha256"]:
            die(f"{folder / f['file']} content checksum mismatch")
        a = array.array("f")
        a.frombytes(raw)
        if sys.byteorder != "little":
            a.byteswap()
        out.append(a)
    return man, out[0], out[1]


# Distance tolerance (documented): table distances and route distances are both sums of per-segment
# distances in metres, reported with 0.1 m precision; we allow max(1 m, 0.1 %) for float32 storage and rounding.
DIST_TOL_M = 1.0
DIST_TOL_REL = 0.001


def compare_with_live(folder: Path, prof: str, pairs: int, seed: int) -> dict:
    """Pass/fail: matrix vs LIVE /table for the same pair (the service the matrix and the live app use for
    travel time) - within 1 s and the distance tolerance. Information only: matrix vs live /route, which can
    pick a different near-equal-weight path in rare cases (measured: 1 in 1,000 dry pairs, worst 7.3 s)."""
    import random
    man, dur, dist = read_matrix(folder)
    n = man["n"]
    coords = man["point_coords"]
    rng = random.Random(seed)
    worst_d = worst_m = 0.0
    failures = []
    checked = unreachable = 0
    route_over_1s = []
    for _ in range(pairs):
        a, b = rng.randrange(n), rng.randrange(n)
        pa, pb = {"lat": coords[a][0], "lng": coords[a][1]}, {"lat": coords[b][0], "lng": coords[b][1]}
        md, mm = dur[a * n + b], dist[a * n + b]
        t = osrm_get(prof, f"/table/v1/driving/{lnglat(pa)};{lnglat(pb)}?sources=0&destinations=1"
                           "&annotations=duration,distance")
        if t.get("code") != "Ok":
            failures.append((a, b, f"live table {t.get('code')}"))
            continue
        ld, lm = t["durations"][0][0], t["distances"][0][0]
        if ld is None or md != md:
            if (ld is None) != (md != md):
                failures.append((man["point_ids"][a], man["point_ids"][b], "reachability differs"))
            unreachable += 1
            continue
        dd, dm = abs(ld - md), abs(lm - mm)
        worst_d, worst_m = max(worst_d, dd), max(worst_m, dm)
        checked += 1
        if dd > 1.0 or dm > max(DIST_TOL_M, DIST_TOL_REL * lm):
            failures.append((man["point_ids"][a], man["point_ids"][b], f"dt={dd:.2f}s dd={dm:.2f}m"))
        r = osrm_get(prof, f"/route/v1/driving/{lnglat(pa)};{lnglat(pb)}?overview=false")
        if r.get("code") == "Ok" and abs(r["routes"][0]["duration"] - md) > 1.0:
            route_over_1s.append([man["point_ids"][a], man["point_ids"][b], round(abs(r["routes"][0]["duration"] - md), 2)])
    return {"pairs": pairs, "checked": checked, "unreachable": unreachable, "max_dur_diff_s": round(worst_d, 3),
            "max_dist_diff_m": round(worst_m, 2), "failures": failures,
            "compared_with": "live /table (same pair)",
            "tolerance": {"duration_s": 1.0, "distance": f"max({DIST_TOL_M} m, {DIST_TOL_REL * 100}%)"},
            "info_route_service_differs_over_1s": route_over_1s}


# ---------------------------------------------------------------- verify

def cmd_verify(args: list[str]) -> None:
    import random
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}{'  - ' + detail if detail else ''}", flush=True)

    m = load_manifest()
    say("files and checksums")
    for key in ("source", "clipped", "points", "roads"):
        e = m.get(key)
        if not e:
            check(f"{key} recorded", False, "missing from manifest")
            continue
        p = ROOT / e["file"]
        check(f"{key} checksum", p.exists() and sha256(p) == e["sha256"], e["file"])
    phash = profile_hash()
    check("profile files unchanged since build", phash == m.get("profile_hash"), phash[:16])

    say("OSRM datasets and running servers")
    ensure_osrm_running()
    for prof in PROFILES:
        info = json.loads((OSRM_DIR / prof / "build-info.json").read_text())
        check(f"{prof} build matches manifest", info["data_version"] == m["osrm"][prof]["data_version"]
              and info["osrm_digest"] == TOOLS["osrm"]["digest"], info["data_version"])
        live = osrm_get(prof, f"/nearest/v1/driving/{lnglat(ZONE['center'])}").get("data_version")
        check(f"{prof} server serves that build", live == info["data_version"], str(live))
        cid = subprocess.run(["docker", "compose", "--project-directory", str(ROOT), "-f", str(ROOT / "docker-compose.yml"),
                              "--profile", "osrm", "ps", "-q", f"osrm-{prof}"], capture_output=True, text=True).stdout.strip()
        digest = subprocess.run(["docker", "inspect", "--format", "{{.Image}}", cid], capture_output=True, text=True).stdout.strip()
        repo = subprocess.run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", digest],
                              capture_output=True, text=True).stdout
        check(f"{prof} server runs pinned OSRM image", TOOLS["osrm"]["digest"] in repo, TOOLS["osrm"]["version"])

    say("speed caps on 50 random routes per profile (inner segments -0.05 s, end segments -0.15 s)")
    for prof in PROFILES:
        cap_ms = {"dry": 30, "rain": 20}[prof] / 3.6
        rng = random.Random(4242)
        b = ZONE["bbox"]
        worst, bad = 0.0, 0
        for _ in range(50):
            a = {"lat": rng.uniform(b["min_lat"] + .01, b["max_lat"] - .01), "lng": rng.uniform(b["min_lng"] + .01, b["max_lng"] - .01)}
            c = {"lat": rng.uniform(b["min_lat"] + .01, b["max_lat"] - .01), "lng": rng.uniform(b["min_lng"] + .01, b["max_lng"] - .01)}
            r = osrm_get(prof, f"/route/v1/driving/{lnglat(a)};{lnglat(c)}?overview=false&annotations=distance,duration")
            if r.get("code") != "Ok":
                continue
            rt = r["routes"][0]
            if rt["distance"] / rt["duration"] > cap_ms:
                bad += 1
            ann = rt["legs"][0]["annotation"]
            last = len(ann["distance"]) - 1
            for i, (d, t) in enumerate(zip(ann["distance"], ann["duration"])):
                ex = d / cap_ms - t
                if i not in (0, last):
                    worst = max(worst, ex)
                if ex > (0.15 if i in (0, last) else 0.05) + 1e-9:
                    bad += 1
        check(f"{prof} speed cap", bad == 0, f"worst inner excess {worst:.3f} s, violations {bad}")

    say("points")
    pts = load_points()
    valid = [p for p in pts["points"] if p["valid"]]
    coords = {(p["lat"], p["lng"]) for p in valid}
    check("point count", len(valid) == m["points"]["count"] and len(valid) == 2000 + 53, f"{len(valid)} valid points")
    check("point coordinates unique", len(coords) == len(valid))
    check("points within snap limit", all(max(p["snap_m_dry"], p["snap_m_rain"]) <= pts["max_snap_m"] for p in valid))
    rng = random.Random(7)
    sample = rng.sample(valid, 50)
    on_road = all(osrm_get(pr, f"/nearest/v1/driving/{lnglat(p)}")["waypoints"][0]["distance"] < 1.0
                  for p in sample for pr in PROFILES)
    check("50 sampled points sit on the road in both profiles", on_road)

    say("matrices")
    for prof in PROFILES:
        folder = MATRIX_DIR / prof
        if not (folder / "manifest.json").exists():
            check(f"{prof} matrix present", False, "run: python3 scripts/map.py matrix")
            continue
        man, dur, _ = read_matrix(folder)  # dies on checksum mismatch
        want = matrix_identity(pts, prof)
        diffs = [k for k in want if man["identity"].get(k) != want[k]]
        check(f"{prof} matrix identity (map, profile, OSRM, points, closure)", not diffs,
              "mismatch: " + ", ".join(diffs) if diffs else man["identity"]["data_version"])
        nan = sum(1 for x in dur if x != x)
        check(f"{prof} matrix has no zero off-diagonal travel times",
              all(dur[i * man["n"] + j] > 0 for i, j in ((rng.randrange(man["n"]), rng.randrange(man["n"])) for _ in range(5000)) if i != j),
              f"{nan} unreachable pairs stored as NaN")
        res = compare_with_live(folder, prof, pairs=100, seed=int(time.time()) % 100000)
        check(f"{prof} matrix vs live /table (100 random pairs)", not res["failures"],
              f"max dt {res['max_dur_diff_s']} s, max dd {res['max_dist_diff_m']} m")

    failed = [r for r in results if not r[1]]
    m = load_manifest()
    m["verified"] = {"at": now_iso(), "checks": len(results), "failed": [r[0] for r in failed]}
    save_manifest(m)
    print()
    if failed:
        die(f"{len(failed)} of {len(results)} checks failed")
    say(f"all {len(results)} checks passed")



# ---------------------------------------------------------------- Step 6: closure sets (blocked road sections)
RULES_V2 = ROOT / "sim" / "rules-v2.json"
CLOSURE_OSRM = DATA / "osrm-closure"
CLOSURE_MATRIX = DATA / "matrix-closure"


def _closure_version(closed: list[str]) -> int:
    """Same id as backend/app/domain/closures.closure_version (sorted set -> sha256 -> 4 bytes)."""
    if not closed:
        return 0
    return (int.from_bytes(hashlib.sha256(",".join(sorted(closed)).encode()).digest()[:4], "big") & 0x7FFFFFFF) or 1


def _sections() -> dict:
    return {x["id"]: x for x in json.loads(RULES_V2.read_text())["closures"]["sections"]}


def _densify(coords, step_m=10.0):
    import math
    out = []
    for a, b in zip(coords, coords[1:]):
        dy = (b[0] - a[0]) * 110574
        dx = (b[1] - a[1]) * 111320 * math.cos(math.radians(a[0]))
        n = max(1, int(math.ceil(math.hypot(dx, dy) / step_m)))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(n)]
    return out + [tuple(coords[-1])]


def _segment_rows(profile: str, ids: list[str]) -> list[tuple[int, int]]:
    """OSM node pairs of every road segment under the section (OSRM /nearest returns the segment's nodes)."""
    pairs = set()
    for sid in ids:
        for lat, lng in _densify(_sections()[sid]["coords"]):
            j = osrm_get(profile, f"/nearest/v1/driving/{lng:.6f},{lat:.6f}?number=3")
            for w in j.get("waypoints", []):
                nodes = w.get("nodes") or []
                if len(nodes) == 2 and all(nodes) and w.get("distance", 99) <= 15:
                    pairs.add((nodes[0], nodes[1]))
                    pairs.add((nodes[1], nodes[0]))
    return sorted(pairs)


def cmd_closures(args: list[str]) -> None:
    """Blocked-road data per closure set. OSRM MLD traffic updates: osrm-customize --segment-speed-file with speed 0
    for both directions of every segment of the section removes it from routing (see the OSRM wiki 'Traffic'). Each
    set gets its own dataset copy and its own dry + rain matrices whose identity names the closure version, so
    routing can never mix open-road data with a closure."""
    m = load_manifest()
    sets = [a.split("+") for a in args if not a.startswith("--")] or [["C2"]]
    if "--estimate" in args or "--build" not in args:
        osrm_bytes = sum(m["osrm"][p]["bytes"] for p in PROFILES)
        mat_bytes = sum(m["matrix"][p]["compressed_bytes"] for p in PROFILES)
        cust_s = sum(m["osrm"][p]["steps"].get("osrm-customize", {}).get("seconds", 0) for p in PROFILES)
        mat_s = sum(m["matrix"][p]["build_seconds"] for p in PROFILES)
        ram = max((m["osrm"][p]["steps"].get("osrm-customize", {}).get("peak_ram_bytes") or 0) for p in PROFILES)
        say(f"per closure set: about {human(osrm_bytes + mat_bytes)} disk ({human(osrm_bytes)} OSRM copies + "
            f"{human(mat_bytes)} matrices), peak memory about {human(ram) if ram else 'as osrm-customize'}, "
            f"about {(cust_s + mat_s) / 60:.0f} min ({cust_s:.0f} s customize + {mat_s:.0f} s matrices + verification)")
        say("sets requested: " + ", ".join("+".join(x) for x in sets) + ". Nothing was built. Re-run with --build.")
        return
    require_docker()
    ensure_osrm_running()
    pts = load_points()
    valid = [p for p in pts["points"] if p["valid"]]
    for ids in sets:
        bad = [x for x in ids if x not in _sections()]
        if bad:
            die(f"unknown sections {bad}; closable sections are {sorted(_sections())}")
        version = _closure_version(ids)
        say(f"closure set {'+'.join(ids)} -> closure_version {version}")
        for prof in PROFILES:
            rows = _segment_rows(prof, ids)
            if not rows:
                die(f"[{prof}] no road segment found under {ids}; refusing to build a closure that blocks nothing")
            folder = CLOSURE_OSRM / str(version) / prof
            shutil.rmtree(folder, ignore_errors=True)
            shutil.copytree(OSRM_DIR / prof, folder)
            (folder / "closure.csv").write_text("".join(f"{a},{b},0\n" for a, b in rows))
            r = osrm(["osrm-customize", "--segment-speed-file", "/data/closure.csv", "/data/zone.osrm"], {folder: "/data"})
            if r.returncode:
                die(f"[{prof}] osrm-customize with the closure failed: {r.stderr[-2000:]}")
            port = free_port()
            name = f"hs-osrm-closure-{prof}-{os.getpid()}"
            subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:5000", "-v",
                            f"{folder}:/data", TOOLS["osrm"]["image"], "osrm-routed", "--algorithm", "mld",
                            "/data/zone.osrm"], capture_output=True, check=True)
            try:
                url = f"http://127.0.0.1:{port}"
                for _ in range(60):
                    try:
                        urllib.request.urlopen(url + f"/nearest/v1/driving/{lnglat(ZONE['center'])}", timeout=3)
                        break
                    except Exception:
                        time.sleep(0.5)
                _closure_verify(url, prof, ids, valid)
                _closure_matrix(url, prof, valid, pts, version)
            finally:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True)
        m = load_manifest()
        m.setdefault("closures", {})[str(version)] = {"sections": ids, "built_at": now_iso()}
        save_manifest(m)
        say(f"closure set {'+'.join(ids)} built and verified (data/osrm-closure/{version}, data/matrix-closure/{version})")


def _closure_verify(url: str, prof: str, ids: list[str], valid: list[dict]) -> None:
    """Routes near the section must avoid it; no route may exceed the profile's speed cap."""
    import math
    import random
    sec_all = [q for sid in ids for q in _densify(_sections()[sid]["coords"])]

    def _m(p, q):
        return math.hypot((p[0] - q[0]) * 110574, (p[1] - q[1]) * 111320 * math.cos(math.radians(p[0])))
    ends = [tuple(_sections()[sid]["coords"][k]) for sid in ids for k in (0, -1)]
    sec = [q for q in sec_all if min(_m(q, e) for e in ends) > 15]  # interior: crossing at a junction is allowed
    cap = {"dry": 30, "rain": 20}[prof]
    clat = sum(q[0] for q in sec_all) / len(sec_all)
    clng = sum(q[1] for q in sec_all) / len(sec_all)
    near = sorted(valid, key=lambda p: (p["lat"] - clat) ** 2 + (p["lng"] - clng) ** 2)[:40]
    rnd = random.Random(11)
    checked = 0
    for _ in range(60):
        a, b = rnd.sample(near, 2)
        with urllib.request.urlopen(url + f"/route/v1/driving/{lnglat(a)};{lnglat(b)}?overview=full&geometries=geojson",
                                    timeout=30) as r:
            j = json.loads(r.read())
        if j.get("code") != "Ok":
            continue
        rt = j["routes"][0]
        on = sum(1 for lng, lat in rt["geometry"]["coordinates"] if any(_m((lat, lng), q) < 4 for q in sec))
        if on >= 2:  # two or more route points along the interior of the section = the route rides it
            die(f"[{prof}] a route from {a['id']} to {b['id']} still uses the closed section")
        if rt["duration"] > 0 and rt["distance"] / rt["duration"] * 3.6 > cap + 0.5:
            die(f"[{prof}] a route exceeds the {cap} km/h cap after the closure update")
        checked += 1
    say(f"[{prof}] {checked} routes around the section avoid it and stay within {cap} km/h")


def _closure_matrix(url: str, prof: str, valid: list[dict], pts: dict, version: int) -> None:
    import zlib
    n, chunk = len(valid), ZONE["matrix"]["chunk"]
    dur = array.array("f", [float("nan")]) * (n * n)
    dist = array.array("f", [float("nan")]) * (n * n)
    for i in range(0, n, chunk):
        src = valid[i:i + chunk]
        for j in range(0, n, chunk):
            dst = valid[j:j + chunk]
            coords = ";".join(lnglat(p) for p in src + dst)
            s_idx = ";".join(str(k) for k in range(len(src)))
            d_idx = ";".join(str(k) for k in range(len(src), len(src) + len(dst)))
            with urllib.request.urlopen(url + f"/table/v1/driving/{coords}?sources={s_idx}&destinations={d_idx}"
                                              "&annotations=duration,distance", timeout=120) as r:
                t = json.loads(r.read())
            if t.get("code") != "Ok":
                die(f"[{prof}] closure table call failed: {t.get('code')}")
            for a, (drow, mrow) in enumerate(zip(t["durations"], t["distances"])):
                base = (i + a) * n + j
                for b_, (dv, mv) in enumerate(zip(drow, mrow)):
                    if dv is not None:
                        dur[base + b_], dist[base + b_] = dv, mv
    folder = CLOSURE_MATRIX / str(version) / "matrix" / prof
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    files = {}
    for name, arr in (("durations_s", dur), ("distances_m", dist)):
        raw = arr.tobytes() if sys.byteorder == "little" else _swap(arr)
        comp = zlib.compress(raw, 6)
        (folder / f"{name}.f32.zlib").write_bytes(comp)
        files[name] = {"file": f"{name}.f32.zlib", "raw_sha256": hashlib.sha256(raw).hexdigest(),
                       "file_sha256": hashlib.sha256(comp).hexdigest(), "bytes": len(comp), "raw_bytes": len(raw)}
    ident = {**matrix_identity(pts, prof), "closure_version": version}
    (folder / "manifest.json").write_text(json.dumps({
        "format": 1, "dtype": "float32-le", "layout": "row-major origin x destination", "unreachable": "NaN", "n": n,
        "identity": ident, "files": files, "point_ids": [p["id"] for p in valid],
        "point_coords": [[p["lat"], p["lng"]] for p in valid], "built_at": now_iso()}, indent=1))
    say(f"[{prof}] closure matrix saved ({human(sum(f['bytes'] for f in files.values()))})")

# ---------------------------------------------------------------- main

def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, rest = sys.argv[1], sys.argv[2:]
    table = {"fetch": cmd_fetch}
    for name in ("clip", "build", "points", "matrix", "verify", "closures"):
        fn = globals().get(f"cmd_{name}")
        if fn:
            table[name] = fn
    if cmd not in table:
        die(f"unknown or not-yet-available command {cmd!r}. Try: {', '.join(table)}")
    table[cmd](rest)


if __name__ == "__main__":
    main()
