"""Step 5 shared ML helpers: versioned config, the ~500 m grid, the simulated rain forecast, seed splits, and model
files with manifests (refused when they do not match).

Repeatability: everything here is deterministic (keyed RNG streams, no wall clock). The rain forecast is DERIVED from
the tape's weather list plus its own keyed error stream ("rain-forecast"), so existing tapes, their checksums and every
frozen result stay exactly as they were (tape format extension "tape-1+rf1", nothing new is stored in the tape).
Surges are unannounced by default (no input reveals them).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
from pathlib import Path

from app.sim.rng import stream
from app.sim.world import ROOT

# Step 6: HS_ML_CONFIG / HS_ML_MODELS_DIR select the ruleset-v2 config and model folder (scripts/ml.py --v2).
ML_CONFIG = Path(os.environ.get("HS_ML_CONFIG") or ROOT / "sim" / "ml-config.json")
MODELS_DIR = Path(os.environ.get("HS_ML_MODELS_DIR") or ROOT / "data" / "ml" / "models")
MODELS_DIR_V1 = ROOT / "data" / "ml" / "models"
DATA_DIR = ROOT / "data" / "ml" / "data"
SEVER = {"DRY": 0, "LIGHT": 1, "HEAVY": 2}
SCEN_BY_MOD = ["S1", "S2", "S3", "S4", "S5"]


def load_ml_config() -> tuple[dict, str]:
    raw = ML_CONFIG.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def split_of(seed: int, cfg: dict) -> str:
    s = cfg["seeds"]
    for name in ("development", "train", "validation", "test", "reserved_step6"):
        a, b = s[name]
        if a <= seed <= b:
            return name
    return "other"


def scenario_for(seed: int) -> str:
    """Fixed, documented rule: whole simulated days, scenario by seed mod 5."""
    return SCEN_BY_MOD[seed % 5]


SCEN_V2 = ["S1", "S2", "S3", "S4", "S5", "S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14"]


def scenario_for_v2(seed: int) -> str:
    """Step 6 rule: every v2 development scenario type, by seed mod 13."""
    return SCEN_V2[seed % 13]


def weather_of(tape) -> list:
    """[[t, condition], ...]. v1 tapes: the tape's list (unchanged). v2 tapes: derived from the mm/h readings on the
    tape with the shared rain-level boundaries (SEVERE counts as HEAVY: same model inputs as Step 5)."""
    if (getattr(tape, "notes", None) or {}).get("ruleset") != "v2":  # live inputs carry no notes: v1 weather list
        return tape.weather
    cached = getattr(tape, "_weather_v2", None)
    if cached is not None:
        return cached
    from app.domain.rain import RainRules, level_for_mm
    r = RainRules()
    w = next((d for d in tape.disruptions if d.get("type") == "weather_mm"), None)
    out = [[t, "HEAVY" if level_for_mm(r, mm) == "SEVERE" else level_for_mm(r, mm)] for t, mm in (w or {}).get("readings", [[0, 0.0]])]
    object.__setattr__(tape, "_weather_v2", out)
    return out


def seeds(cfg: dict, split: str) -> list[int]:
    a, b = cfg["seeds"][split]
    return list(range(a, b + 1))


class Grid:
    """Square cells of about `cell_m` metres over the map zone (row-major ids)."""

    def __init__(self, bbox: dict, cell_m: float):
        self.lat0, self.lng0 = bbox["min_lat"], bbox["min_lng"]
        self.dlat = cell_m / 111_320.0
        self.dlng = cell_m / (111_320.0 * math.cos(math.radians((bbox["min_lat"] + bbox["max_lat"]) / 2)))
        self.ny = int(math.ceil((bbox["max_lat"] - self.lat0) / self.dlat))
        self.nx = int(math.ceil((bbox["max_lng"] - self.lng0) / self.dlng))

    @property
    def n(self) -> int:
        return self.nx * self.ny

    def cell(self, lat: float, lng: float) -> int:
        y = min(self.ny - 1, max(0, int((lat - self.lat0) / self.dlat)))
        x = min(self.nx - 1, max(0, int((lng - self.lng0) / self.dlng)))
        return y * self.nx + x

    def neighbours(self, c: int) -> list[int]:
        y, x = divmod(c, self.nx)
        return [yy * self.nx + xx for yy in range(y - 1, y + 2) for xx in range(x - 1, x + 2)
                if 0 <= yy < self.ny and 0 <= xx < self.nx and (yy, xx) != (y, x)]


def condition_at(weather: list, t: float) -> str:
    cur = "DRY"
    for wt, c in weather:
        if wt <= t:
            cur = c
    return cur


def rain_forecast(tape, t: float, horizon_s: float, error_rate: float) -> int:
    """Simulated forecast, issued at time t, of the worst condition in (t, t + horizon]: the true value, but with
    probability `error_rate` one level off (keyed by tape seed and 5-minute issue bucket; own RNG stream)."""
    w = weather_of(tape)
    true = max([SEVER[condition_at(w, t)]] + [SEVER[c] for wt, c in w if t < wt <= t + horizon_s])
    r = stream(tape.seed, "rain-forecast", f"{tape.scenario}|{int(t // 300)}")
    if r.random() < error_rate:
        true = max(0, min(2, true + (1 if r.random() < 0.5 else -1)))
    return true


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save_model(name: str, payload: bytes, manifest: dict) -> Path:
    d = MODELS_DIR / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "model.bin").write_bytes(payload)
    manifest = {**manifest, "model_sha256": hashlib.sha256(payload).hexdigest(), "python": platform.python_version()}
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    return d


def load_model(name: str, expect: dict, models_dir: Path | None = None) -> tuple[bytes, dict]:
    """Refuses a model whose manifest does not match what the caller builds (features, config, data version)."""
    d = (models_dir or MODELS_DIR) / name
    man = json.loads((d / "manifest.json").read_text())
    payload = (d / "model.bin").read_bytes()
    if hashlib.sha256(payload).hexdigest() != man["model_sha256"]:
        raise ValueError(f"model {name}: file checksum does not match its manifest")
    for k, v in expect.items():
        if man.get(k) != v:
            raise ValueError(f"model {name}: manifest {k}={man.get(k)!r} does not match {v!r}")
    return payload, man
