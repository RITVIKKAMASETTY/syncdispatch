"""Step 6 scenario tapes for ruleset v2. Every outside event (weather readings, forecasts, stale data, closures and
rider road reports, stopped and paused riders, reserve riders, hidden stock record errors, customer behaviour) is on
the tape, keyed by stable ids, so policy choices can never change them.

v1 tapes (sim/tape.py, tape-1) are untouched; a v2 tape is the v1 tape of its base scenario with v2 events added in
`disruptions` (plus extra orders for surge / extra-demand variants), version "tape-2" and notes.ruleset = "v2".

    S1-S6  as v1 (rain readings derived from the v1 conditions)
    S7     light rain, normal demand                                  reserve riders: no
    S8     dinner surge, heavy rain and 30 % fewer riders              reserve riders: yes (10)
    S9     flooded road, a rider report and reopening (+ a false report) reserve riders: no
    S10    severe rain pause and recovery                              reserve riders: no
    S11    wrong rain forecast and a period of old weather data        reserve riders: no
    S12    riders stop mid-order, before and after collection          reserve riders: yes (6)
    S13    stock record errors, last-item competition, silent customers reserve riders: no
    S14    S13 with dinner surge and heavy rain                         reserve riders: yes (6)
    D1     short demo day: surge, rain, a stopped rider and a stock-out reserve riders: yes (3)
    S7X, S9X, S10X, S11X  the rain scenarios with extra demand (+50 % while it rains)
"""
from __future__ import annotations

import json
from dataclasses import replace

from app.sim.rng import key_int, stream
from app.sim.tape import (Tape, _arrivals, _hourly_rate, _make_order, area_weights, build_tape, hhmm,
                          sku_popularity)

TAPE_VERSION_V2 = "tape-2"
V1_SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S6")
NEW_SCENARIOS = ("S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14", "D1")
EXTRA = ("S7X", "S9X", "S10X", "S11X")
SCENARIOS_V2 = V1_SCENARIOS + NEW_SCENARIOS + EXTRA
BASE = {"S7": "S1", "S8": "S4", "S9": "S2", "S10": "S2", "S11": "S2", "S12": "S2", "S13": "S1", "S14": "S2",
        "D1": "S2"}
RESERVES = {"S8": 10, "S12": 6, "S14": 6, "D1": 3}

# rain profiles: [from "HH:MM", mm/h] step readings (the value holds until the next entry)
RAIN = {
    "S7": [["12:00", 1.5], ["12:30", 3.5], ["13:15", 6.0], ["13:45", 2.5], ["14:40", 0.0]],
    "S8": [["19:15", 9.0], ["19:30", 16.0], ["20:00", 11.0], ["20:30", 4.0], ["20:50", 0.0]],
    "S9": [["18:45", 8.0], ["19:00", 18.0], ["19:40", 12.0], ["20:15", 3.0], ["20:35", 0.0]],
    "S10": [["19:00", 10.0], ["19:20", 36.0], ["19:35", 44.0], ["19:50", 22.0], ["20:10", 5.0], ["20:40", 0.0]],
    "S11": [["20:00", 9.5], ["20:15", 14.0], ["20:40", 2.0], ["21:00", 0.0]],
    "S14": [["19:15", 8.5], ["19:35", 13.0], ["20:15", 0.0]],
    "D1": [["19:15", 12.0], ["19:30", 20.0], ["19:50", 0.0]],
}


def _rain_from_v1(weather: list, mm: dict) -> list:
    return [[t, mm[c]] for t, c in weather]


def _rain_readings(name: str, weather: list, rcfg: dict) -> list:
    base = name.rstrip("X") if name.endswith("X") else name
    if base in RAIN:
        return [[0, 0.0]] + [[hhmm(t), v] for t, v in RAIN[base]]
    return _rain_from_v1(weather, rcfg["mm_for_v1_condition"])


def _forecast(readings: list, seed: int, heavy: float, horizon: int, t0: int, t1: int, wrong: list | None) -> list:
    """Every 5 minutes: probability of heavy rain within 30 minutes. Mostly right (seeded 10 % error); S11 adds
    windows where the forecast is deliberately wrong."""
    def mm_at(t):
        v = 0.0
        for a, x in readings:
            if a <= t:
                v = x
        return v
    out = []
    for t in range(t0, t1, 300):
        coming = any(mm_at(u) >= heavy for u in range(t, t + horizon + 1, 60))
        r = stream(seed, "rain-forecast-v2", t).random()
        p = (0.85 if coming else 0.05) if r >= 0.10 else (0.35 if coming else 0.4)
        for a, b, pw in (wrong or []):
            if a <= t < b:
                p = pw
        out.append([t, round(p, 3)])
    return out


def _extra_orders(cfg, seed, w, origin, prefix, rate_factor, a, b):
    aw = area_weights(cfg, seed, w)
    pts = sorted(aw)
    pw = [aw[p] for p in pts]
    pop = sku_popularity(cfg, seed, w)
    skus = sorted(pop)
    sw = [pop[s] for s in skus]
    cat = {p["sku"]: p["category"] for p in w.products}
    rate = _hourly_rate(cfg)
    times = _arrivals(seed, f"{origin}-arrivals", lambda t: rate.get(int(t // 3600), 0.0) * rate_factor if a <= t < b else 0.0, a, b)
    return [_make_order(cfg, seed, f"{prefix}{i + 1:05d}", t, origin, pts, pw, skus, sw, cat, pop) for i, t in enumerate(times)]


def _pick_riders(tape: Tape, seed: int, purpose: str, n: int, templates: tuple) -> list[str]:
    cands = [r.id for r in tape.riders if r.template in templates and not r.absent]
    return sorted(cands, key=lambda i: (key_int(seed, purpose, i), i))[:n]


def build_tape_v2(cfg: dict, cfg_sha: str, rules: dict, scenario: str, seed: int, roster_size: int, w) -> Tape:
    if scenario not in SCENARIOS_V2:
        raise ValueError(f"unknown v2 scenario {scenario}")
    extra = scenario in EXTRA
    name = scenario[:-1] if extra else scenario
    base = BASE.get(name, name)
    tape = build_tape(cfg, cfg_sha, base, seed, roster_size, w)
    rc = rules["rain"]
    ev: list = list(tape.disruptions)
    orders = list(tape.orders)
    readings = _rain_readings(name, tape.weather, rc)
    ev.append({"type": "weather_mm", "readings": readings, "every_s": rc["read_every_s"]})
    wrong = None
    if name == "S11":
        wrong = [[hhmm("18:20"), hhmm("19:30"), 0.8], [hhmm("19:30"), hhmm("20:05"), 0.1]]  # false alarm, then a miss
        ev.append({"type": "weather_stale", "windows": [[hhmm("20:10"), hhmm("20:28")]]})
    ev.append({"type": "rain_forecast", "items": _forecast(readings, seed, rc["heavy_min_mm"],
                                                           int(rc["prepare_horizon_s"]), tape.open_s, tape.close_s, wrong)})
    rain_spans = [(a, b) for (a, v), (b, _) in zip(readings, readings[1:] + [[tape.hard_stop_s, 0]]) if v > 0]
    if extra and rain_spans:
        a, b = rain_spans[0][0], rain_spans[-1][1]
        orders += _extra_orders(cfg, seed, w, "extra", "X", 0.5, a, b)
    if name in ("S14", "D1"):
        pass  # surge already in the S2 base
    if name in RESERVES:
        ev.append({"type": "reserve_pool", "riders": [f"RV{k + 1:02d}" for k in range(RESERVES[name])],
                   "start_stores": sorted(tape.initial_stock)})
    # rider rain pauses (riders may pause or refuse in rain without penalty)
    if name in ("S8", "S10", "S14", "D1"):
        heavy = [(a, b) for (a, v), (b, _) in zip(readings, readings[1:] + [[tape.hard_stop_s, 0]]) if v >= rc["heavy_min_mm"]]
        items = []
        if heavy:
            ids = _pick_riders(tape, seed, "rain-pause", max(2, len(tape.riders) // 25), (2, 3))
            for k, rid in enumerate(ids):
                r = stream(seed, "rain-pause-t", rid)
                a, b = heavy[0][0], heavy[-1][1]
                items.append([round(a + r.random() * max(60.0, b - a - 600), 1), rid, round(600 + r.random() * 1200, 1)])
        ev.append({"type": "rider_pause", "items": sorted(items)})
    if name in ("S9",):
        ev.append({"type": "closure", "section": "C2", "flood_t": hhmm("19:05"),
                   "report": {"t": hhmm("19:12"), "by": "rider"}, "clear_t": hhmm("20:30")})
        ev.append({"type": "road_report", "section": "C1", "t": hhmm("19:30"), "blocked": False})
    if name in ("S12", "D1"):
        n = 1 if name == "D1" else 10
        ids = _pick_riders(tape, seed, "rider-stop", n, (2, 3))
        r = stream(seed, "rider-stop-t")
        a, b = (hhmm("19:25"), hhmm("19:26")) if name == "D1" else (hhmm("19:05"), hhmm("20:10"))
        ev.append({"type": "rider_stop", "items": sorted([round(a + r.random() * (b - a), 1), rid] for rid in ids)})
    stock = json.loads(json.dumps(tape.initial_stock))
    if name in ("S13", "S14", "D1"):
        pop = sku_popularity(cfg, seed, w)
        top = sorted(pop, key=lambda x: (-pop[x], x))
        r = stream(seed, "stock-error")
        errs = []
        for sku in top[: (4 if name == "D1" else 30)]:
            st = sorted(stock)[int(r.random() * len(stock))]
            phantom = max(1, int(stock[st][sku] * (0.3 + 0.5 * r.random())))
            errs.append([st, sku, phantom])
        ev.append({"type": "stock_error", "items": errs,
                   "_note": "the record shows these phantom units; the shelf does not have them (hidden until a shelf check or recount)"})
        last = top[30:40] if name != "D1" else top[4:6]
        for sku in last:  # last-item competition: very little stock of these items
            for st in stock:
                stock[st][sku] = 1 + int(r.random() * 2)
        ev.append({"type": "last_items", "skus": last})
    beh = {"type": "customer_behaviour", "seed": key_int(seed, "customer-v2"),
           "confirm_hold_abandon_share": 0.03 if name in ("S13", "S14") else 0.0,
           "no_reply_share": 0.4 if name in ("S13", "S14") else 0.15,
           "reply_delay_s": [15, 100], "split_consent_share": 0.6, "duplicate_consent_share": 0.7,
           "later_time_consent_share": 0.3, "later_slot_take_share": 0.5}
    ev.append(beh)
    orders.sort(key=lambda o: (o.t, o.id))
    notes = {**tape.notes, "ruleset": "v2", "rules_version": rules["ruleset_version"], "base_scenario": base,
             "reserve_riders": RESERVES.get(name, 0), "extra_demand": extra,
             "attempts": len(orders), "by_origin": {o: sum(1 for x in orders if x.origin == o)
                                                     for o in ("base", "surge", "burst", "extra")}}
    if name == "D1":  # short demo day: the evening only
        open_s, close_s = hhmm("18:00"), hhmm("21:00")
        orders = [o for o in orders if open_s <= o.t < close_s]
        notes["attempts"] = len(orders)
        return replace(tape, version=TAPE_VERSION_V2, scenario=scenario, orders=orders, disruptions=ev, notes=notes,
                       initial_stock=stock, open_s=open_s, close_s=close_s, hard_stop_s=hhmm("23:00"),
                       riders=[x for x in tape.riders if x.shift_end > open_s],
                       restocks=[x for x in tape.restocks if x.t >= open_s])
    return replace(tape, version=TAPE_VERSION_V2, scenario=scenario, orders=orders, disruptions=ev, notes=notes,
                   initial_stock=stock)


def disruption(tape: Tape, typ: str) -> dict | None:
    return next((d for d in tape.disruptions if d.get("type") == typ), None)


def ruleset_of(tape: Tape) -> str:
    return (tape.notes or {}).get("ruleset", "v1")
