"""Step 7 drill faults (project drills only; honoured only when DEV_CONTROLS=true). `scripts/drill.py` sets
dev_controls key drill.fault.<name> = 1 in the LIVE REPLAY database; processes read it (cached for 1 s).
  safety_guard  the Safety Guard is unavailable -> no new assignment (fail closed)
  eta_model     the customer ETA model fails -> the formula ETA, labelled
  forecast      the forecast round fails -> forecasts go stale -> standby advice pauses after 10 minutes
"""
from __future__ import annotations

import time

from sqlalchemy import select

from app.adapters.db.models import DevControl

NAMES = ("safety_guard", "eta_model", "forecast")
_CACHE: dict = {"t": 0.0, "on": set()}


class DrillFault(RuntimeError):
    pass


def active(ctx, name: str) -> bool:
    if not getattr(ctx.settings, "dev_controls", False):
        return False
    if time.monotonic() - _CACHE["t"] > 1.0:
        try:
            with ctx.session_factory() as s:
                rows = s.execute(select(DevControl.key, DevControl.value).where(DevControl.key.like("drill.fault.%"))).all()
            _CACHE["on"] = {k.split(".", 2)[2] for k, v in rows if v == "1"}
        except Exception:
            pass
        _CACHE["t"] = time.monotonic()
    return name in _CACHE["on"]


def fail_if(ctx, name: str) -> None:
    if active(ctx, name):
        raise DrillFault(f"drill fault: {name} unavailable")
