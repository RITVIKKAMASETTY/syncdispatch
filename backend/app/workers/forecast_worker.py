"""forecast-worker (Step 5): demand forecast, store warnings and rider standby suggestions every 5 SIMULATED
minutes. Run ONE copy (advisory lock). Separate process, so forecasting never blocks dispatch. If the model cannot be
loaded the historical average is used; if even that is missing, nothing is forecast (advice stays paused)."""
from __future__ import annotations

from app.adapters.clock import speed_of
from app.workers.base import Heartbeat, SingletonLock
from app.workers.runtime import boot, engine


def main():
    rt = boot("forecast-worker")
    stats: dict = {"rounds": 0, "errors": 0, "last": None}
    hb = Heartbeat(rt.ctx, "forecast-worker", lambda: stats).start()
    lock = SingletonLock(engine(), "forecast-worker")
    try:
        if not lock.acquire(rt.stop):
            return
        from app.ml.runtime import Forecaster
        from app.services import forecasting
        try:
            fc = Forecaster("selected")
            stats["source"] = fc.source
        except Exception as exc:  # no trained model files: forecasting and standby advice stay off
            stats["source"] = f"unavailable: {type(exc).__name__}"
            rt.log.warning("forecast_unavailable", error=str(exc))
            rt.stop.wait(1e9)
            return
        every = fc.cfg["standby"]["every_s"]
        while not rt.stop.stopped:
            try:
                stats["last"] = forecasting.run_round(rt.ctx, fc)
                stats["rounds"] += 1
            except Exception as exc:
                stats["errors"] += 1
                rt.log.warning("forecast_round_failed", error=f"{type(exc).__name__}: {exc}")
            rt.stop.wait(max(1.0, every / max(1.0, speed_of(rt.ctx.clock))))
    finally:
        hb.stop()
        rt.log.info("process_stopped")


if __name__ == "__main__":
    main()
