"""HyperSpeed customer ETA.

Base estimate = queue wait + picking + packing + expected rider wait + road travel.
If a trained model exists (models/eta.txt, LightGBM, trained by `python -m hs.train_eta`),
it predicts the remaining minutes from the same features plus the base estimate.
"""
from __future__ import annotations

from pathlib import Path

MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "eta.txt"
FEATURES = ["base_s", "wait_s", "ready_s", "travel_s", "queue", "awaiting", "units", "idle_riders", "busy_riders",
            "busy_left_s", "awaiting_all", "load_ratio", "recent10", "dist_km", "fifo_wait_s",
            "rain_next_hour_s", "offline_riders"]
_model = None
_loaded = False
ENABLED = True


def _load():
    global _model, _loaded
    _loaded = True
    if MODEL_PATH.exists():
        import lightgbm as lgb
        _model = lgb.Booster(model_file=str(MODEL_PATH))


def predict(t: float, base_abs: float, feats: dict) -> float:
    if not _loaded:
        _load()
    if _model is None or not ENABLED:
        return base_abs
    # build the row from the model's own feature list, so an older model file keeps working
    vals = {"base_s": base_abs - t, **feats}
    row = [[float(vals.get(k, 0.0)) for k in _model.feature_name()]]
    return t + float(_model.predict(row)[0])


def model_info() -> dict:
    if not _loaded:
        _load()
    return {"trained": _model is not None, "path": str(MODEL_PATH.name)}
