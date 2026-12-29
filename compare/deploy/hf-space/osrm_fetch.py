"""Download the official OSRM image (amd64) from the GitHub registry and unpack it, without Docker.

Hugging Face's free Spaces do not run Docker, and Debian stable has no OSRM package. The image's
own root filesystem is unpacked into a folder and osrm-routed is started through that folder's
dynamic loader, so it runs on the image's own libraries, whatever the host has installed.
"""
from __future__ import annotations

import json
import os
import tarfile
import urllib.request
from pathlib import Path

REPO = "project-osrm/osrm-backend"
TAG = os.environ.get("HS_OSRM_TAG", "v26.11.0-amd64-debian")   # same version that built the road data
ACCEPT = ",".join([
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
])


def _get(url: str, token: str, accept: str = ACCEPT):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": accept})
    return urllib.request.urlopen(req, timeout=120)


def _manifest(token: str) -> dict:
    m = json.load(_get(f"https://ghcr.io/v2/{REPO}/manifests/{TAG}", token))
    if "manifests" in m:   # an index: pick linux/amd64
        d = next(x["digest"] for x in m["manifests"]
                 if x.get("platform", {}).get("architecture") == "amd64" and x["platform"].get("os") == "linux")
        m = json.load(_get(f"https://ghcr.io/v2/{REPO}/manifests/{d}", token))
    return m


def _safe_members(tf: tarfile.TarFile, root: Path):
    for m in tf.getmembers():
        name = m.name.lstrip("./")
        if not name or name.startswith("..") or "/../" in name:
            continue
        base = os.path.basename(name)
        if base.startswith(".wh."):   # whiteout: a lower layer's file deleted here
            target = root / os.path.dirname(name) / base[4:]
            if target.is_file() or target.is_symlink():
                target.unlink()
            continue
        if m.isdev():
            continue
        yield m


def fetch(dest: Path) -> Path:
    """Unpack the image into dest/rootfs (once) and return the rootfs path."""
    root = dest / "rootfs"
    done = dest / f".done-{TAG}"
    if done.exists():
        return root
    root.mkdir(parents=True, exist_ok=True)
    token = json.load(urllib.request.urlopen(
        f"https://ghcr.io/token?scope=repository:{REPO}:pull", timeout=30))["token"]
    for layer in _manifest(token)["layers"]:
        tmp = dest / "layer.tar.gz"
        with _get(f"https://ghcr.io/v2/{REPO}/blobs/{layer['digest']}", token, "*/*") as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        with tarfile.open(tmp) as tf:
            tf.extractall(root, members=list(_safe_members(tf, root)), filter="fully_trusted")
        tmp.unlink()
    done.touch()
    return root


def command(root: Path, data: Path, port: int) -> list[str]:
    """argv that runs this rootfs's osrm-routed on its own loader and libraries."""
    loader = next(p for p in [root / "lib64/ld-linux-x86-64.so.2",
                              root / "usr/lib64/ld-linux-x86-64.so.2",
                              root / "usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2"] if p.exists())
    binary = next(p for p in [root / "usr/local/bin/osrm-routed", root / "usr/bin/osrm-routed"] if p.exists())
    libs = ":".join(str(root / p) for p in ["usr/local/lib", "usr/lib/x86_64-linux-gnu", "lib/x86_64-linux-gnu", "usr/lib", "lib"])
    return [str(loader), "--library-path", libs, str(binary),
            "--algorithm", "mld", "--max-table-size", "2000", "--verbosity", "WARNING",
            "--ip", "127.0.0.1", "--port", str(port), str(data / "zone.osrm")]


if __name__ == "__main__":
    import sys
    print(fetch(Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/osrm")))
