"""INDEPENDENT safety and data auditor.

Reads a run's canonical event log and checks the rules WITHOUT calling the Safety Guard or importing any
domain rule: it has its own limits, transition tables and arithmetic. Any violation makes the run invalid
(the run is kept and the failure explained, never deleted).

Checks: planned and simulated leg speeds, continuous work / breaks / shift length, no offer during a break,
one active trip per rider (a trip holds at most 2 orders from ONE store, offered together, never in heavy rain,
collected together, nothing added after leaving the store), one active assignment per order, stock never negative or double-sold, valid state
changes, and every order attempt having exactly one final outcome (or being reported as unfinished).

Ruleset v2 (Step 6; only when the log starts with a RULESET v2 event, so v1 logs are judged exactly as before):
no new trip assigned while the system knew it was SEVERE; no new trip routed through a section the system knew was
closed (its own ellipse proof from the logged section points and the public point coordinates); no leg STARTED
through a known closure or in known severe rain; stock never below zero or oversold through holds, releases,
recounts, substitutions and transfers; no substitution without pre-approval or a customer reply; no split or
duplicate shipment without consent (and operator approval for a duplicate); every order and shipment accounted for.
Trips already active when conditions changed are reported separately (not violations).
"""
from __future__ import annotations

import math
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
V2_RIDER_STEPS = {("BUSY", "OFF_DUTY"), ("RETURNING", "OFF_DUTY"), ("BUSY", "ON_BREAK"), ("RETURNING", "ON_BREAK"),
                  ("ON_BREAK", "BUSY"), ("ON_BREAK", "RETURNING")}
PROOF_MARGIN_M = 25.0


def _hav(a, b) -> float:
    r = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def _provably_avoids(section_pts, a, b, road_m) -> bool:
    return all(_hav(a, q) + _hav(q, b) > road_m + PROOF_MARGIN_M for q in section_pts)


def audit(events: list, limits: dict | None = None, points: dict | None = None) -> dict:
    """`points` (v2 only): public point id -> (lat, lng), for the auditor's own closure proof."""
    lim = {**LIMITS, **(limits or {})}
    v: list[dict] = []
    v2 = False
    sections: dict = {}
    known_level = "DRY"
    known_closed: set = set()
    key_lines: dict[str, tuple] = {}  # v2 reservation key -> (store, lines)
    order_key: dict[str, str] = {}
    mode_of: dict[str, str] = {}
    shipments: dict[str, str] = {}
    open_leg: dict[str, tuple] = {}
    active_when_changed: list = []
    in_transit: dict[str, dict] = {}
    closure_checked = 0
    built: set = set()
    held_from: dict[str, float] = {}  # rider -> start of a shelter / held period (trip active when conditions changed)
    held_s: dict[str, float] = defaultdict(float)
    limits_after_change: list = []

    def leg_bad(a, b, dist):
        nonlocal closure_checked
        if not known_closed or points is None:
            return []
        pa, pb = points.get(a), points.get(b)
        closure_checked += 1
        if pa is None or pb is None or dist is None:
            return sorted(known_closed)
        return [sid for sid in sorted(known_closed) if sid in sections and not _provably_avoids(sections[sid], pa, pb, dist)]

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
        if typ == "RULESET" and d.get("ruleset") == "v2":
            v2 = True
            sections = {k: [tuple(p) for p in pts] for k, pts in (d.get("sections") or {}).items()}
            built = set(d.get("closure_matrices") or [])
            continue
        if v2:
            if typ == "RAIN_LEVEL":
                if d["level"] == "SEVERE" and known_level != "SEVERE":
                    active_when_changed += [{"t": t, "rider": r, "change": "severe"} for r in sorted(open_leg)]
                known_level = d["level"]
                continue
            if typ in ("CLOSURE_KNOWN", "CLOSURE_CHECKED", "CLOSURE_OPEN"):
                new = set(d.get("closed", []))
                if new - known_closed:
                    active_when_changed += [{"t": t, "rider": r, "change": "closure"} for r in sorted(open_leg)]
                known_closed = new
                continue
            if typ == "OFFER_ROUTE":
                if known_level == "SEVERE":
                    bad("new_trip_in_severe_rain", t, rider=d["rider"], orders=d["orders"])
                cm = d.get("closure_matrix")
                if cm is not None and cm in built and cm == d.get("closure_version"):
                    continue  # routed on data built for exactly this closure set (its routes avoid every section)
                for a, b, dist in d["legs"]:
                    hit = leg_bad(a, b, dist)
                    if hit:
                        bad("new_trip_through_known_closure", t, rider=d["rider"], leg=[a, b], sections=hit)
                continue
            if typ == "ORDER_ATTEMPT":
                mode_of[d["order"]] = d.get("mode")
            if typ == "LEG_START":
                if known_level == "SEVERE":
                    bad("leg_started_in_severe_rain", t, rider=d["rider"], kind=d.get("kind"))
                cm = d.get("closure_matrix")
                hit = [] if (cm is not None and cm in built) else leg_bad(d["frm"], d["to"], d["dist_m"])
                if hit:
                    bad("leg_started_through_known_closure", t, rider=d["rider"], leg=[d["frm"], d["to"]], sections=hit)
                open_leg[d["rider"]] = (t, d["frm"], d["to"])
            if typ in ("LEG_HELD", "SHELTER"):
                held_from.setdefault(d["rider"], t)
            if typ in ("LEG_RELEASED", "LEG_RESUME", "LEG_ABORT", "RIDER_STOPPED") and d["rider"] in held_from:
                held_s[d["rider"]] += t - held_from.pop(d["rider"])
            if typ in ("LEG_END", "LEG_ABORT"):
                open_leg.pop(d["rider"], None)
                if typ == "LEG_ABORT":
                    continue
            if typ == "STOCK_RESERVE":
                k = d.get("key", d["order"])
                if not d.get("transfer"):
                    order_key[d["order"]] = k
                if d.get("substitute") and k in key_lines:
                    st, ln = key_lines[k]
                    for sku, q in d["lines"].items():
                        row = stock.setdefault((d["store"], sku), [0, 0])
                        row[1] += q
                        if row[1] > row[0]:
                            bad("oversold", t, store=d["store"], sku=sku, on_hand=row[0], reserved=row[1])
                        ln[sku] = ln.get(sku, 0) + q
                    continue
                if k in key_lines:
                    bad("double_reservation", t, order=d["order"], key=k)
                for sku, q in d["lines"].items():
                    row = stock.setdefault((d["store"], sku), [0, 0])
                    row[1] += q
                    if row[1] > row[0]:
                        bad("oversold", t, store=d["store"], sku=sku, on_hand=row[0], reserved=row[1])
                key_lines[k] = (d["store"], dict(d["lines"]))
                reserved_by[d["order"]] = (d["store"], dict(d["lines"]))
                continue
            if typ == "STOCK_RELEASE":
                k = d.get("key", d["order"])
                st, ln = key_lines.get(k, (d["store"], {}))
                for sku, q in d["lines"].items():
                    row = stock.setdefault((st, sku), [0, 0])
                    row[1] -= q
                    ln[sku] = ln.get(sku, 0) - q
                    if row[1] < 0 or ln[sku] < 0:
                        bad("negative_reservation", t, store=st, sku=sku, key=k)
                continue
            if typ == "STOCK_RECOUNT":
                row = stock.setdefault((d["store"], d["sku"]), [0, 0])
                row[0] -= d["written_off"]
                if row[0] < 0 or row[1] > row[0]:
                    bad("recount_below_reserved", t, store=d["store"], sku=d["sku"], on_hand=row[0], reserved=row[1])
                continue
            if typ == "TRANSFER_DISPATCH":
                st, ln = key_lines.get(d["id"], (d["store"], {}))
                for sku, q in d["lines"].items():
                    row = stock.setdefault((d["store"], sku), [0, 0])
                    row[0] -= q
                    row[1] -= q
                    if row[0] < 0 or row[1] < 0 or ln.get(sku, 0) < q:
                        bad("transfer_without_reservation_or_negative", t, store=d["store"], sku=sku)
                in_transit[d["id"]] = dict(d["lines"])
                continue
            if typ == "TRANSFER_RECEIVE":
                if d["id"] not in in_transit or in_transit[d["id"]].get(d["sku"]) != d["qty"]:
                    bad("transfer_received_without_dispatch", t, id=d["id"])
                in_transit.pop(d["id"], None)
                stock.setdefault((d["store"], d["sku"]), [0, 0])[0] += d["qty"]
                continue
            if typ == "SUBSTITUTED":
                ok = (d.get("consent") == "pre-approved" and mode_of.get(d["order"].split(".")[0]) == "SUBSTITUTE") or \
                    d.get("consent") == "customer reply"
                if not ok:
                    bad("unapproved_substitution", t, order=d["order"], consent=d.get("consent"))
                continue
            if typ == "SHIPMENT_CREATED":
                ok = d.get("consent") == "customer reply" and (d["kind"] != "duplicate" or d.get("operator_approved"))
                if not ok:
                    bad("shipment_without_consent", t, order=d["order"], kind=d["kind"], consent=d.get("consent"))
                shipments[d["order"]] = d["parent"]
                order_events[d["order"]] += ["ORDER_ATTEMPT", "ORDER_CONFIRMED"]
                continue
            if typ == "RECOVERY_MOVE":
                order_events[d["order"]] = [e for e in order_events[d["order"]] if e not in ("PICK_START", "PACKED")]
                continue
            if typ == "BAG_WITH_STOPPED_RIDER":
                r = active_order.pop(d["order"], None)
                if r and r in active_rider:
                    active_rider[r]["orders"].discard(d["order"])
                    if not active_rider[r]["orders"]:
                        active_rider.pop(r, None)
                continue
            if typ == "COLLECT":
                k = order_key.get(d["order"], d["order"])
                if k in key_lines:
                    reserved_by[d["order"]] = key_lines[k]
        if typ == "STOCK_INITIAL":
            for store, lines in d["stock"].items():
                for sku, q in lines.items():
                    stock[(store, sku)] = [q, 0]
        elif typ == "RIDER_STATUS":
            r = d["rider"]
            step_ok = (d["frm"], d["to"]) in RIDER_STEPS or (v2 and (d["frm"], d["to"]) in V2_RIDER_STEPS)
            if not step_ok or rider_state[r] != d["frm"]:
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

    for r, t0 in held_from.items():  # still held at the end of the log
        held_s[r] += max(0.0, max(seg_start.values(), default=t0) - t0)
    for r in set(max_work) | set(max_shift):
        for check, val, cap in (("continuous_work", max_work[r], lim["max_continuous_work_s"]),
                                ("shift_length", max_shift[r], lim["max_shift_s"])):
            if val <= cap + TIME_TOL_S:
                continue
            if v2 and val - held_s.get(r, 0.0) <= cap + TIME_TOL_S:
                # v2: crossed only because an ACTIVE trip was held at shelter after conditions changed (severe rain,
                # closure). Reported separately, as the rules ask; any overrun the held time does not explain counts.
                limits_after_change.append({"check": check, "rider": r, "value_s": round(val, 1),
                                            "held_s": round(held_s[r], 1)})
                continue
            bad(check, None, rider=r, **({"work_s": round(val, 1)} if check == "continuous_work" else {"shift_s": round(val, 1)}))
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
    for o in shipments:
        if len(finals[o]) != 1:
            bad("shipment_outcome_count", None, order=o, outcomes=finals[o])
    if len(set(attempts)) != len(attempts):
        bad("duplicate_attempt", None)

    by = defaultdict(int)
    for x in v:
        by[x["check"]] += 1
    return {"valid": not v, "violations": len(v), "by_check": dict(sorted(by.items())), "examples": v[:25],
            "max_continuous_work_s": max(max_work.values(), default=0.0),
            "max_shift_s": max(max_shift.values(), default=0.0),
            "attempts": len(attempts), "auditor": "independent (no Safety Guard or domain imports)",
            **({"ruleset": "v2", "shipments": len(shipments), "in_transit_at_end": in_transit,
                "closure_legs_checked": closure_checked, "closure_check": "skipped (no point coordinates)" if points is None else "own ellipse proof",
                "active_when_conditions_changed": active_when_changed[:200],
                "active_when_conditions_changed_count": len(active_when_changed),
                "limits_crossed_by_trips_held_after_a_change": limits_after_change} if v2 else {})}
