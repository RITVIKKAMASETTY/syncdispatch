"""Step 6 live Rain Mode: weather readings -> rain level (domain.rain, shared with the benchmark) -> the shared
travel condition. Run by the conditions worker every simulated minute.

* A stricter reading takes effect at once; relaxing goes one level at a time after 15 minutes below the limit.
* SEVERE uses HEAVY travel for trips already active and pauses NEW trips (dispatch, standby and transfers check
  `new_trips_allowed`); customers get no immediate delivery.
* Stale data (> 5 min): never relax, at least HEAVY rules, keep a SEVERE pause, alert operations.
* PREPARE (>= 60 % chance of heavy rain within 30 min): warnings only.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app.adapters.bus.outbox import emit
from app.adapters.db.models import RainState, WeatherReading
from app.domain import events as E
from app.domain import rain as RN
from app.domain.errors import ValidationFailed
from app.services.common import raise_alert
from app.services.step6_common import decision, rain_rules
from app.services.travel import current_condition, set_condition


def _secs(ctx, dt: datetime | None) -> float | None:
    return None if dt is None else (dt - _epoch(ctx)).total_seconds()


def _epoch(ctx):
    from datetime import timezone
    return datetime(2000, 1, 1, tzinfo=timezone.utc)


def _at(ctx, t: float | None):
    from datetime import timedelta
    return None if t is None else _epoch(ctx) + timedelta(seconds=t)


def load(session, *, lock: bool = False) -> RainState:
    row = session.get(RainState, 1, with_for_update=lock)
    if row is None:
        row = RainState(id=1, level="DRY", measured_level="DRY", version=1, reasons=[])
        session.add(row)
        session.flush()
    return row


def state_of(ctx, row: RainState) -> RN.RainState:
    return RN.RainState(level=row.level, measured_level=row.measured_level, since_t=_secs(ctx, row.since_at) or 0.0,
                        below_since_t=_secs(ctx, row.below_since_at),
                        # before the first reading ever, the age is counted from when Rain Mode started (the data has
                        # not been missing for 5 minutes yet); after 5 minutes without any reading the stale rule applies
                        last_reading_t=_secs(ctx, row.last_reading_at or row.since_at),
                        last_mm=row.last_mm, stale=row.stale, prepare=row.prepare, version=row.version,
                        reasons=tuple(row.reasons or ()))


def current(session) -> RainState:
    return session.get(RainState, 1) or RainState(id=1, level="DRY", measured_level="DRY", stale=False, prepare=False,
                                                   version=0, reasons=[])


def new_trips_allowed(session) -> bool:
    return current(session).level != "SEVERE"


def record_reading(session, ctx, mm: float | None, prob_heavy_30: float | None, source: str) -> WeatherReading:
    if mm is not None and (mm < 0 or mm > 500):
        raise ValidationFailed("Rain must be between 0 and 500 mm/h.")
    if prob_heavy_30 is not None and not 0 <= prob_heavy_30 <= 1:
        raise ValidationFailed("Forecast probability must be between 0 and 1.")
    w = WeatherReading(at=ctx.clock.now(), mm=mm, prob_heavy_30=prob_heavy_30, source=source[:40])
    session.add(w)
    session.flush()
    emit(session, ctx, E.WORLD, "WeatherReading", entity_type="weather", entity_id=w.id, version=1,
         payload={"mm": mm, "prob_heavy_30": prob_heavy_30, "source": source})
    return w


def run_round(ctx) -> dict:
    """One minute of Rain Mode. Idempotent per reading: a reading is applied once (newer than last_reading_at)."""
    rules = rain_rules()
    with ctx.session_factory() as s, s.begin():
        row = load(s, lock=True)
        now = ctx.clock.now()
        if row.since_at is None:
            row.since_at = now
        t = _secs(ctx, now)
        old = state_of(ctx, row)
        st = old
        reading = s.execute(select(WeatherReading).where(WeatherReading.mm.is_not(None)).order_by(
            WeatherReading.at.desc(), WeatherReading.id.desc()).limit(1)).scalars().first()
        if reading is not None and (row.last_reading_at is None or reading.at > row.last_reading_at):
            st = RN.on_reading(rules, st, _secs(ctx, reading.at), float(reading.mm))
        st = RN.on_tick(rules, st, t)
        fc = s.execute(select(WeatherReading).where(WeatherReading.prob_heavy_30.is_not(None)).order_by(
            WeatherReading.at.desc()).limit(1)).scalars().first()
        if fc is not None:
            st = RN.on_forecast(rules, st, float(fc.prob_heavy_30), rules.prepare_horizon_s)
        row.level, row.measured_level, row.stale, row.prepare = st.level, st.measured_level, st.stale, st.prepare
        row.below_since_at, row.last_reading_at, row.last_mm = _at(ctx, st.below_since_t), _at(ctx, st.last_reading_t), st.last_mm
        row.updated_at = now
        out = {"level": st.level, "stale": st.stale, "prepare": st.prepare}
        if st.prepare and not old.prepare:
            raise_alert(s, ctx, "rain_prepare", "Heavy rain is likely within 30 minutes: prepare (warnings only).",
                        severity="info", dedupe_key=f"rain_prepare:{now:%Y%m%d%H%M}")
            decision(s, ctx, "rain", "PREPARE: heavy rain likely within 30 minutes", {"reasons": list(st.reasons)})
        if st.stale and not old.stale:
            raise_alert(s, ctx, "weather_stale", "Weather data is older than 5 minutes: at least HEAVY rules, no relaxing.",
                        severity="critical", dedupe_key=f"weather_stale:{now:%Y%m%d%H%M}")
        if st.level != old.level:
            row.since_at, row.version, row.reasons = now, row.version + 1, list(st.reasons)
            cond = rules.travel_for(st.level)
            before = current_condition(s).condition
            set_condition(s, ctx, cond, actor="rain-mode")
            emit(s, ctx, E.WORLD, "RainLevelChanged", entity_type="rain_state", entity_id="1", version=row.version,
                 payload={"level": st.level, "from": old.level, "travel_condition": cond, "reasons": list(st.reasons)})
            raise_alert(s, ctx, "rain_level", f"Rain level {old.level} -> {st.level}"
                        + (": no new trips in the zone" if st.level == "SEVERE" else ""),
                        severity="critical" if st.level in ("HEAVY", "SEVERE") else "info",
                        dedupe_key=f"rain_level:{row.version}")
            decision(s, ctx, "rain", f"Rain level {old.level} -> {st.level}",
                     {"reasons": list(st.reasons), "last_mm": st.last_mm, "stale": st.stale,
                      "rule": "stricter at once; relax one level after 15 min below the limit"},
                     entity_type="rain_state", entity_id=1,
                     effect={"travel_condition": f"{before} -> {cond}", "new_trips": st.level != "SEVERE",
                             "batching": st.level in ("DRY", "LIGHT")},
                     detected_at=reading.at if reading is not None else now)
            out["changed"] = f"{old.level}->{st.level}"
        return out
