"""INDEPENDENT safety and data auditor.

Reads a run's canonical event log and checks the rules WITHOUT calling the Safety Guard or importing any
domain rule: it has its own limits, transition tables and arithmetic. Any violation makes the run invalid
(the run is kept and the failure explained, never deleted).

Checks: planned and simulated leg speeds, continuous work / breaks / shift length, no offer during a break,
one active trip per rider (a trip holds at most 2 orders from ONE store, offered together, never in heavy rain,
collected together, nothing added after leaving the store), one active assignment per order, stock never negative or double-sold, valid state
changes, and every order attempt having exactly one final outcome (or being reported as unfinished).
"""
from __future__ import annotations

from collections import defaultdict

LIMITS = {"max_continuous_work_s": 4 * 3600, "full_break_s": 30 * 60, "max_shift_s": 9 * 3600}
CAP_BY_PROFILE = {"dry": 30.0, "rain": 20.0}
CAP_BY_CONDITION = {"DRY": 30.0, "LIGHT": 30.0, "HEAVY": 20.0}
SPEED_TOL_KMH = 0.05  # float32 matrix storage and rounding to 3 decimals
TIME_TOL_S = 1e-3
RIDER_STEPS = {("OFF_DUTY", "IDLE"), ("IDLE", "BUSY"), ("IDLE", "ON_BREAK"), ("IDLE", "OFF_DUTY"), ("ON_BREAK", "IDLE"),
               ("BUSY", "IDLE"), ("BUSY", "RETURNING"), ("RETURNING", "IDLE"), ("ON_BREAK", "OFF_DUTY")}
WORKING = {"IDLE", "BUSY", "RETURNING"}
ORDER_SEQ = ["ORDER_ATTEMPT", "ORDER_CONFIRMED", "PICK_START", "PACKED"]


def audit(events: list, limits: dict | None = None) -> dict:
    lim = {**LIMITS, **(limits or {})}
    v: list[dict] = []

    def bad(kind, t, **detail):
        v.append({"check": kind, "t": t, **detail})

    rider_state: dict[str, str] = defaultdict(lambda: "OFF_DUTY")
    seg_start: dict[str, float] = {}
    work: dict[str, float] = defaultdict(float)
    shift: dict[str, float] = defaultdict(float)
    max_work: dict[str, float] = defaultdict(float)
    max_shift: dict[str, float] = defaultdict(float)
    active_rider: dict[str, dict] = {}  # rider -> {"trip": id, "orders": set, "t": offer time}
    active_order: dict[str, str] = {}
    trip_collect: dict[str, set] = defaultdict(set)  # trip -> collect times
    trip_departed: set[str] = set()
    order_trip: dict[str, str] = {}
    order_events: dict[str, list[str]] = defaultdict(list)
    finals: dict[str, list[str]] = defaultdict(list)
    attempts: list[str] = []
    stock: dict[tuple, list[int]] = {}
    reserved_by: dict[str, tuple] = {}
    consumed: set[str] = set()

    def close_segment(r, t):
        st = rider_state[r]
        if r in seg_start:
            d = t - seg_start[r]
            if st in WORKING:
                work[r] += d
            if st != "OFF_DUTY":
                shift[r] += d
            if st == "ON_BREAK" and d + TIME_TOL_S >= lim["full_break_s"]:
                work[r] = 0.0
            max_work[r] = max(max_work[r], work[r])
            max_shift[r] = max(max_shift[r], shift[r])
        seg_start[r] = t

    for t, _seq, typ, d in events:
        if typ == "STOCK_INITIAL":
            for store, lines in d["stock"].items():
                for sku, q in lines.items():
                    stock[(store, sku)] = [q, 0]
        elif typ == "RIDER_STATUS":
            r = d["rider"]
            if (d["frm"], d["to"]) not in RIDER_STEPS or rider_state[r] != d["frm"]:
                bad("invalid_rider_transition", t, rider=r, frm=d["frm"], to=d["to"], known=rider_state[r])
            close_segment(r, t)
            rider_state[r] = d["to"]
        elif typ == "LEG_START":
            if d.get("kind") == "to_customer" and d.get("order") in order_trip:
                trip_departed.add(order_trip[d["order"]])  # nothing may join this trip any more
            for label, secs, cap in (("planned", d["planned_s"], CAP_BY_CONDITION[d["condition"]]),
                                     ("simulated", d["actual_s"], CAP_BY_PROFILE[d["profile"]])):
                if secs > 0 and d["dist_m"] / secs * 3.6 > cap + SPEED_TOL_KMH:
                    bad("speed", t, leg=label, rider=d["rider"], kmh=round(d["dist_m"] / secs * 3.6, 3), cap=cap)
        elif typ == "LEG_END":
            if d["took_s"] > 0 and d["dist_m"] / d["took_s"] * 3.6 > CAP_BY_PROFILE[d["profile"]] + SPEED_TOL_KMH:
                bad("speed", t, leg="completed", rider=d["rider"], kmh=round(d["dist_m"] / d["took_s"] * 3.6, 3))
        elif typ == "OFFER":
            r, o = d["rider"], d["order"]
            p = d["plan"]
            mv = p["to_store_s"] + p["to_customer_s"]
            if mv > 0 and p["distance_km"] / (mv / 3600) > d["cap_kmh"] + SPEED_TOL_KMH:
                bad("speed", t, leg="offer_plan", rider=r)
            if p["return_s"] > 0 and p["return_km"] / (p["return_s"] / 3600) > d["cap_kmh"] + SPEED_TOL_KMH:
                bad("speed", t, leg="offer_return_plan", rider=r)
            if rider_state[r] == "ON_BREAK":
                bad("offer_during_break", t, rider=r, order=o)
            trip = d.get("trip") or f"solo:{o}"  # baseline: every offer is its own one-order trip
            cur = active_rider.get(r)
            if cur is not None:
                if cur["trip"] != trip:
                    bad("rider_double_assignment", t, rider=r, orders=sorted(cur["orders"]) + [o])
                elif len(cur["orders"]) >= 2:
                    bad("batch_too_large", t, rider=r, trip=trip)
                elif trip in trip_departed or cur["t"] != t:
                    bad("batch_added_after_offer_or_departure", t, rider=r, trip=trip, order=o)
                else:
                    other = next(iter(cur["orders"]))
                    if reserved_by.get(other, ("?",))[0] != reserved_by.get(o, ("!",))[0]:
                        bad("batch_mixed_stores", t, trip=trip)
                    if d.get("condition") == "HEAVY":
                        bad("batch_in_heavy_rain", t, trip=trip)
            if o in active_order:
                bad("order_double_assignment", t, order=o, riders=[active_order[o], r])
            if cur is None or cur["trip"] != trip:
                active_rider[r] = {"trip": trip, "orders": set(), "t": t}
            active_rider[r]["orders"].add(o)
            active_order[o] = r
            order_trip[o] = trip
            order_events[o].append("OFFER")
        elif typ in ("ACCEPT_BLOCKED", "UNASSIGN"):
            o = d["assignment"][2:]
            r = active_order.pop(o, None)
            if r and r in active_rider:
                active_rider[r]["orders"].discard(o)
                if not active_rider[r]["orders"]:
                    active_rider.pop(r, None)
        elif typ == "DELIVER":
            r, o = d["rider"], d["order"]
            active_order.pop(o, None)
            if r in active_rider:
                active_rider[r]["orders"].discard(o)
                if not active_rider[r]["orders"]:
                    active_rider.pop(r, None)
            order_events[d["order"]].append("DELIVER")
            finals[d["order"]].append("DELIVERED")
        elif typ == "ORDER_ATTEMPT":
            attempts.append(d["order"])
            order_events[d["order"]].append(typ)
        elif typ in ("ORDER_CONFIRMED", "PICK_START", "PACKED", "AT_STORE"):
            order_events[d["order"]].append(typ)
        elif typ == "ORDER_FINAL":
            finals[d["order"]].append(d["outcome"])
        elif typ == "ORDER_UNFINISHED":
            finals[d["order"]].append("UNFINISHED")
        elif typ == "STOCK_RESERVE":
            if d["order"] in reserved_by:
                bad("double_reservation", t, order=d["order"])
            for sku, q in d["lines"].items():
                row = stock.setdefault((d["store"], sku), [0, 0])
                row[1] += q
                if row[1] > row[0]:
                    bad("oversold", t, store=d["store"], sku=sku, on_hand=row[0], reserved=row[1])
            reserved_by[d["order"]] = (d["store"], dict(d["lines"]))
        elif typ == "COLLECT":
            o = d["order"]
            order_events[o].append("COLLECT")
            tr = d.get("trip")
            if tr:
                trip_collect[tr].add(t)
                if len(trip_collect[tr]) > 1:
                    bad("batch_collected_apart", t, trip=tr)
            if o in consumed:
                bad("double_sold", t, order=o)
            consumed.add(o)
            if o not in reserved_by:
                bad("consumed_without_reservation", t, order=o)
            for sku, q in d["lines"].items():
                row = stock.setdefault((d["store"], sku), [0, 0])
                row[0] -= q
                row[1] -= q
                if row[0] < 0 or row[1] < 0:
                    bad("negative_stock", t, store=d["store"], sku=sku, on_hand=row[0], reserved=row[1])
        elif typ == "RESTOCK":
            stock.setdefault((d["store"], d["sku"]), [0, 0])[0] += d["qty"]
        elif typ == "RUN_END":
            for r in list(seg_start):
                close_segment(r, t)

    for r in set(max_work) | set(max_shift):
        if max_work[r] > lim["max_continuous_work_s"] + TIME_TOL_S:
            bad("continuous_work", None, rider=r, work_s=round(max_work[r], 1))
        if max_shift[r] > lim["max_shift_s"] + TIME_TOL_S:
            bad("shift_length", None, rider=r, shift_s=round(max_shift[r], 1))
    for o, evs in order_events.items():
        seq = [e for e in evs if e in ORDER_SEQ]
        if seq != ORDER_SEQ[: len(seq)]:
            bad("invalid_order_transition", None, order=o, sequence=evs)
        if "COLLECT" in evs and "PACKED" not in evs[: evs.index("COLLECT")]:
            bad("collected_before_packed", None, order=o)
        if "DELIVER" in evs and "COLLECT" not in evs[: evs.index("DELIVER")]:
            bad("delivered_before_collected", None, order=o)
    for o in attempts:
        if len(finals[o]) != 1:
            bad("order_outcome_count", None, order=o, outcomes=finals[o])
    if len(set(attempts)) != len(attempts):
        bad("duplicate_attempt", None)

    by = defaultdict(int)
    for x in v:
        by[x["check"]] += 1
    return {"valid": not v, "violations": len(v), "by_check": dict(sorted(by.items())), "examples": v[:25],
            "max_continuous_work_s": max(max_work.values(), default=0.0),
            "max_shift_s": max(max_shift.values(), default=0.0),
            "attempts": len(attempts), "auditor": "independent (no Safety Guard or domain imports)"}
