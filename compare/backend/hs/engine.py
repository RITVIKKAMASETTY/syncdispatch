"""Discrete-event simulation of one policy on one scenario.

Each call to simulate() gets its own deep copy of inventory, riders and store
queues, so the two policies never share mutable state. Inputs (orders, arrival
times, initial stock, rider start positions, travel noise) are identical.
"""
from __future__ import annotations

import copy
import hashlib
import heapq
import itertools
import math
import random

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import eta_model
from .picking import pick_plan
from .routing import Router, WeatherRouter
from .scenario import Scenario
from .world import MAX_SPEED_KMH, HANDOFF_S, PER_KM, PICKER_PER_H, PICKUP_S, RIDER_PER_H, W, store_pos, zone_of

TRADITIONAL = "TRADITIONAL"
HYPERSPEED = "HYPERSPEED"
STAGES = ["PLACED", "STORE_ASSIGNED", "PICKING", "PACKED", "RIDER_ASSIGNED", "OUT_FOR_DELIVERY", "DELIVERED"]

TICK_S = 15
REPOSITION_S_PER_NEED = 60.0    # empty-riding seconds worth one waiting order when choosing where a free rider goes
MAX_BATCH = 3
MAX_BATCH_UNITS = 16
BATCH_RADIUS_KM = 2.0
BATCH_MAX_EXTRA_S = 300
LATE_ALLOWANCE_S = 120
MAX_ADDED_DELAY_S = 150          # batching adds at most 2.5 min to any order vs a solo trip
MAX_ADDED_DELAY_SCARCE_S = 300   # ... or 5 min when riders are short (sharing then helps everyone)
MAX_REACH_S = 8 * 60
BREAK_AFTER_S = 90 * 60
BREAK_S = 10 * 60
RESTOCK_UNITS = 25                # fixed reorder size (Traditional; HyperSpeed's minimum)
RESTOCK_MAX_UNITS = 60            # HyperSpeed sizes a restock to 45 min of forecast demand, up to this
RESERVE_PULL = 3.0
RESERVE_MAX = 3                  # most riders a store keeps back
RESERVE_MIN_PER_ORDER_RATE = 3.0  # reserve = orders/min x 3, at least 1
AGE_WEIGHT = 1.0
SLA_TRIAGE = True
STARVE_S = 360                    # packed and waiting > 6 min for a rider -> top priority
STARVE_BONUS_S = 3000
SAVE_BONUS_S = 900                # priority for an order this rider can still deliver on time              # seconds of rider travel traded per second an order has waited
LOST_ITEM_S = 1500           # store choice: one undeliverable item counts as 25 min of delay
SWITCH_GAIN_S = 180          # HyperSpeed switches away from the nearest store only if >= 3 min faster
TRAD_RESTOCK_DELAY_S = 40 * 60      # reactive: ordered when a shelf hits zero
HS_RESTOCK_DELAY_S = 15 * 60        # proactive transfer, ordered on a forecast


def _noise(seed: int, order_id: str) -> float:
    """Per-customer travel variation, identical for both policies (same seed + order)."""
    h = int(hashlib.sha256(f"{seed}:{order_id}".encode()).hexdigest()[:12], 16)
    # never faster than the safety cap
    return math.exp(random.Random(h).gauss(0.0, 0.12))


def _pos(o: dict) -> tuple[float, float]:
    return (o["lat"], o["lng"])


class Env:
    def __init__(self, scen: Scenario, policy: str, router: Router):
        self.router = router
        self.policy = policy
        self.hs = policy == HYPERSPEED
        self.seed = scen.config.seed
        self.world_change = scen.config.world_change
        self.orders = {o["id"]: copy.deepcopy(o) for o in scen.orders}
        self.inv = copy.deepcopy(scen.inventory)
        self.riders = {}
        for r in scen.riders:
            self.riders[r["id"]] = {
                "id": r["id"], "home": r["home"], "pos": (r["lat"], r["lng"]), "at_store": r["home"],
                "state": "idle", "idle_since": 0.0, "busy_until": 0.0, "target": None,
                "deliveries": 0, "active_s": 0.0, "cont_s": 0.0, "dist_km": 0.0, "trip_orders": [],
            }
        self.pickers = {s["id"]: [0.0] * s["pickers"] for s in scen.stores}
        self.store_jobs: dict[str, list[tuple[float, str]]] = {s["id"]: [] for s in W.stores}  # (packed_t, oid)
        self.pending: dict[str, list[str]] = {s["id"]: [] for s in W.stores}
        self.awaiting_rider: dict[str, set[str]] = {s["id"]: set() for s in W.stores}
        self.restock_pending: set[tuple[str, str]] = set()
        self.reserved_log: list[tuple[float, str, str, int]] = []  # (t, store, sku, qty)
        self.recs: dict[str, dict] = {}
        self.events: list[dict] = []
        self.legs: list[dict] = []
        self.heap: list = []
        self.seq = itertools.count()
        self.terminal = 0
        self.batch_no = itertools.count(1)
        self.cost_rider = 0.0
        self.restock_units: dict[tuple[str, str], int] = {}
        self.trips_recent: list[tuple[float, int]] = []   # (time, orders in trip): HyperSpeed's live batch size
        self.cost_picker = 0.0
        self.km_total = 0.0
        self.restocks = 0
        self.transfers = 0
        self.arrived: list[dict] = []
        self.disruptions = scen.disruptions
        self.blocked: dict[tuple[str, str], float] = {}     # (store, sku) -> supplier delivery time

    # ------------------------------------------------------------ disruptions
    def on_disrupt(self, t: float, data):
        i, phase = data
        d = self.disruptions[i]
        start = phase == "start"
        if d["type"] == "rain":
            if start:
                txt = ("Heavy rain: switching to rain road times (20 km/h). ETAs, store choice and rider choice "
                       "now use wet roads." if self.hs else
                       "Heavy rain: riders are slower, but the ETA formula and dispatch rules stay the same.")
            else:
                txt = "Rain stops; roads back to normal."
            self.emit(t, "DISRUPTION", None, txt, kind="rain", phase=phase)
        elif d["type"] == "riders":
            if start:
                for rid in d["riders"]:
                    self._go_offline(t, self.riders[rid], d["t1"])
                txt = (f"{len(d['riders'])} riders based at {STORE_NAME[d['store']]} log off until "
                       f"minute {d['t1'] / 60:.0f}. " + ("Riders from other stores can cover." if self.hs
                                                         else "Its orders can only wait for the riders left."))
            else:
                txt = f"Riders back online at {STORE_NAME[d['store']]}."
            self.emit(t, "DISRUPTION", None, txt, kind="riders", phase=phase, store=d["store"])
        else:
            sid = d["store"]
            if start:
                names = []
                for sku in d["skus"]:
                    self.inv[sid][sku] = 0
                    self.blocked[(sid, sku)] = d["t1"]
                    names.append(W.product_by_sku[sku]["name"])
                    if self.hs:
                        self._transfer(t, sid, sku)
                    elif (sid, sku) not in self.restock_pending:
                        # staff see the empty shelf and reorder; the supplier truck is the late one
                        self.restock_pending.add((sid, sku))
                        self.push(d["t1"], "RESTOCK", (sid, sku))
                txt = (f"Supplier truck late at {STORE_NAME[sid]}: {', '.join(names)} out. "
                       + ("Moving stock from other stores; substitutes offered meanwhile." if self.hs
                          else f"Reordered from the supplier; arrives at minute {d['t1'] / 60:.0f}."))
            else:
                txt = f"Supplier truck arrives at {STORE_NAME[sid]}."
            self.emit(t, "DISRUPTION", None, txt, kind="stockout", phase=phase, store=sid)

    def _go_offline(self, t: float, r: dict, until: float):
        r["off_until"] = until
        if r["state"] == "moving":
            self._cut_move(t, r)
        if r["state"] == "idle":
            r.update(state="offline", busy_until=until)
            self.push(until, "RIDER_BACK", r["id"])
        # busy or on break: logs off after the current trip (see on_rider_free)

    def on_rider_back(self, t: float, rid: str):
        r = self.riders[rid]
        r["off_until"] = 0.0
        if r["state"] != "offline":
            return
        if r["at_store"]:
            r.update(state="idle", idle_since=t)
        else:
            self.on_rider_free(t, rid)

    def _transfer(self, t: float, sid: str, sku: str):
        """HyperSpeed: move stock from the store that has most of it (van, 15 min)."""
        if (sid, sku) in self.restock_pending:
            return
        donors = sorted((x["id"] for x in W.stores if x["id"] != sid), key=lambda x: -self.inv[x][sku])
        if not donors or self.inv[donors[0]][sku] < 8:
            return
        src = donors[0]
        units = min(RESTOCK_UNITS, self.inv[src][sku] - 5)
        self.inv[src][sku] -= units
        self.restock_pending.add((sid, sku))
        self.push(t + HS_RESTOCK_DELAY_S, "TRANSFER", (sid, sku, units, src))
        self.transfers += 1
        self.emit(t, "TRANSFER_PLANNED", None, f"{units} × {W.product_by_sku[sku]['name']} sent from "
                  f"{STORE_NAME[src]} to {STORE_NAME[sid]}; arrives in {HS_RESTOCK_DELAY_S // 60} min.", store=sid, src=src, sku=sku)

    def on_transfer(self, t: float, data):
        sid, sku, units, src = data
        self.inv[sid][sku] += units
        self.restock_pending.discard((sid, sku))
        self.emit(t, "RESTOCKED", None, f"{units} × {W.product_by_sku[sku]['name']} arrived at {sid} from {src}.", store=sid)

    # ------------------------------------------------------------------ utils
    def push(self, t: float, kind: str, data=None):
        heapq.heappush(self.heap, (t, next(self.seq), kind, data))

    def emit(self, t: float, stage: str, oid: str | None, text: str, **meta):
        self.events.append({"t": round(t, 1), "policy": self.policy, "orderId": oid, "type": stage,
                            "text": text, **({"meta": meta} if meta else {})})

    def stage(self, oid: str, stage: str, t: float, text: str, **meta):
        self.recs[oid]["stage_t"][stage] = round(t, 1)
        self.emit(t, stage, oid, text, **meta)

    def queue_at(self, store: str, t: float) -> int:
        return sum(1 for packed_t, _ in self.store_jobs[store] if packed_t > t)

    @staticmethod
    def _free_at(r: dict, t: float) -> float:
        """When a busy rider can take a new job: after the current trip, or after a rider-shortage
        log-off that starts when the trip ends."""
        return max(t, r["busy_until"], r.get("off_until", 0.0))

    def rider_ready_times(self, store: str, t: float) -> list[float]:
        """When each rider could be at `store` (HyperSpeed estimate, any rider)."""
        sp = store_pos(store)
        out = []
        for r in self.riders.values():
            if not self.hs and r["home"] != store:
                continue
            if r["state"] == "idle":
                out.append(t + (0 if r["at_store"] == store else self.router.time(r["pos"], sp)))
            elif r["state"] == "moving":
                out.append(r["busy_until"] + (0 if r["target"] == store else self.router.time(store_pos(r["target"]), sp)))
            else:
                out.append(self._free_at(r, t) + self.router.time(r["pos"], sp))
        return sorted(out)

    # --------------------------------------------------------------- forecast
    def zone_demand(self, zone: str, t: float) -> dict:
        last = sum(1 for o in self.arrived if o["zone"] == zone and t - 900 < o["created_t"] <= t)
        prev = sum(1 for o in self.arrived if o["zone"] == zone and t - 1800 < o["created_t"] <= t - 900)
        forecast = max(0.0, last + 0.6 * (last - prev))
        trend = "rising" if last > prev else ("falling" if last < prev else "steady")
        return {"zone": zone, "last15": last, "prev15": prev, "forecast15": round(forecast, 1), "trend": trend}

    def sku_rate(self, store: str, sku: str, t: float) -> float:
        """Units per minute of `sku` reserved at `store` in the last 15 minutes."""
        units = sum(q for (tt, s, k, q) in self.reserved_log if s == store and k == sku and t - 900 < tt <= t)
        return units / 15.0

    # ----------------------------------------------------------------- ARRIVE
    def on_arrive(self, t: float, oid: str):
        o = self.orders[oid]
        self.arrived.append(o)
        rec = self.recs[oid] = {
            "id": oid, "status": "PLACED", "stage_t": {}, "store_id": None, "missing": [], "substitutions": [],
            "rider_id": None, "batch_id": None, "eta_pred_t": None, "eta_updates": [], "delivered_t": None,
            "cost": 0.0, "dist_km": 0.0, "stages": {},
        }
        cpos = _pos(o)
        avail = {s["id"]: {i["sku"]: self.inv[s["id"]][i["sku"]] for i in o["items"]} for s in W.stores}
        nearest = min(W.stores, key=lambda s: self.router.km(store_pos(s["id"]), cpos))["id"]

        # ---- Stage 1: PLACED
        if self.hs:
            dz = self.zone_demand(o["zone"], t)
            risks = []
            for s in W.stores:
                for i in o["items"]:
                    stock = self.inv[s["id"]][i["sku"]]
                    need30 = self.sku_rate(s["id"], i["sku"], t) * 30
                    if stock < need30 + i["qty"] + 2:
                        risks.append({"store": s["id"], "sku": i["sku"], "name": W.product_by_sku[i["sku"]]["name"],
                                      "stock": stock, "forecast30": round(need30, 1)})
            rec["stages"]["PLACED"] = {
                "items": [{"sku": i["sku"], "name": i["name"], "emoji": i["emoji"], "qty": i["qty"],
                           "stock": {sid: avail[sid][i["sku"]] for sid in avail}} for i in o["items"]],
                "demand": dz, "risks": risks[:6],
            }
            txt = (f"Checked {len(o['items'])} items across {len(W.stores)} stores; zone {o['zone']} demand "
                   f"{dz['trend']} ({dz['last15']} orders in last 15 min, forecast {dz['forecast15']}).")
        else:
            rec["stages"]["PLACED"] = {
                "items": [{"sku": i["sku"], "name": i["name"], "emoji": i["emoji"], "qty": i["qty"],
                           "stock": {sid: avail[sid][i["sku"]] for sid in avail}} for i in o["items"]],
                "queuePosition": sum(len(v) for v in self.awaiting_rider.values()) + 1,
            }
            txt = "Order added to the incoming queue; stock checked store by store, nearest first."
        self.stage(oid, "PLACED", t, txt)

        # ---- Stage 2: STORE_ASSIGNED
        cands = []
        for s in W.stores:
            sid = s["id"]
            sp = store_pos(sid)
            have = sum(1 for i in o["items"] if avail[sid][i["sku"]] >= i["qty"])
            subs = sum(1 for i in o["items"] if avail[sid][i["sku"]] < i["qty"] and self._substitute(sid, i, o) is not None)
            plan = pick_plan(o["items"], optimise=self.hs, store=sid)
            qwait = max(0.0, min(self.pickers[sid]) - t)
            ready = t + qwait + plan["pick_s"] + plan["pack_s"]
            riders_t = self.rider_ready_times(sid, t)
            ahead = len(self.awaiting_rider[sid]) + self.queue_at(sid, t)
            if self.hs:
                # orders ahead share riders: HyperSpeed batches them, so count trips, not orders
                ahead = math.ceil(ahead / self._orders_per_trip(t))
            rider_t = riders_t[min(len(riders_t) - 1, ahead)] if riders_t else ready + 600
            depart = max(ready, rider_t) + PICKUP_S
            arrive = depart + self.router.time(sp, cpos) + 30
            cands.append({"store": sid, "name": s["name"], "distKm": round(self.router.km(sp, cpos), 2),
                          "itemsAvailable": have, "itemsTotal": len(o["items"]), "substitutable": subs, "queue": self.queue_at(sid, t),
                          "queueWaitMin": round(qwait / 60, 1), "pickMin": round(plan["pick_s"] / 60, 1),
                          "expectedMin": round((arrive - t) / 60, 1), "_arrive": arrive, "_plan": plan})
        if self.hs:
            # expected arrival + penalties. A missing item costs 25 min each: the
            # customer asked for it, so any store that can supply it wins unless it is absurdly slow.
            def score(c):
                lost = c["itemsTotal"] - c["itemsAvailable"] - c["substitutable"]
                return c["_arrive"] + 20 * c["distKm"] + LOST_ITEM_S * lost + 120 * c["substitutable"]
            near_c = next(c for c in cands if c["store"] == nearest)
            chosen = min(cands, key=score)
            # leave the nearest store only for a clear gain: rider-availability estimates are uncertain
            if chosen is not near_c and score(near_c) - score(chosen) < SWITCH_GAIN_S:
                chosen = near_c
            near = next(c for c in cands if c["store"] == nearest)
            if chosen["store"] == nearest:
                reason = (f"{chosen['name']} is nearest and also best: {chosen['itemsAvailable']}/"
                          f"{chosen['itemsTotal']} items, queue {chosen['queue']}, ~{chosen['expectedMin']} min.")
                if chosen["substitutable"]:
                    reason += f" {chosen['substitutable']} item(s) replaced by a close substitute instead of a longer trip."
            else:
                why = []
                if chosen["itemsAvailable"] > near["itemsAvailable"]:
                    why.append(f"has {chosen['itemsAvailable']}/{chosen['itemsTotal']} items vs "
                               f"{near['itemsAvailable']}/{near['itemsTotal']}")
                if chosen["queue"] < near["queue"]:
                    why.append(f"picking queue {chosen['queue']} vs {near['queue']}")
                why.append(f"expected {chosen['expectedMin']} min vs {near['expectedMin']} min")
                reason = (f"{chosen['name']} chosen though {chosen['distKm'] - near['distKm']:.1f} km farther than "
                          f"{near['name']}: " + ", ".join(why) + ".")
        else:
            # A basic real system: stock check, then distance. Nearest store that has every item;
            # it never looks at picking queues or riders (that is what HyperSpeed adds).
            by_dist = sorted(cands, key=lambda c: c["distKm"])
            near_c = by_dist[0]
            full = [c for c in by_dist if c["itemsAvailable"] == c["itemsTotal"]]
            if full and full[0] is near_c:
                chosen = near_c
                reason = (f"{chosen['name']} is the nearest store ({chosen['distKm']} km) and has every item; "
                          "picking queue and riders not considered.")
            elif full:
                chosen = full[0]
                gone = near_c["itemsTotal"] - near_c["itemsAvailable"]
                reason = (f"{near_c['name']} is out of {gone} item(s), so the order goes to the next nearest store with "
                          f"everything: {chosen['name']} ({chosen['distKm']} km). Picking queue and riders not considered.")
            else:
                chosen = max(by_dist, key=lambda c: c["itemsAvailable"])    # nearest among equals
                reason = (f"No store has every item; {chosen['name']} has the most ({chosen['itemsAvailable']}/"
                          f"{chosen['itemsTotal']}). The rest is removed at checkout, before you pay.")
        sid = chosen["store"]
        rec["store_id"] = sid

        # stock: reserve, substitute (HyperSpeed) or remove at checkout (customer told before paying)
        kept = []
        for i in o["items"]:
            if self.inv[sid][i["sku"]] >= i["qty"]:
                kept.append(i)
                continue
            sub = self._substitute(sid, i, o) if self.hs else None
            if sub:
                rec["substitutions"].append({"from": i["name"], "to": sub["name"]})
                kept.append(sub)
            else:
                rec["missing"].append(i["name"])
        for i in kept:
            self.inv[sid][i["sku"]] -= i["qty"]
            self.reserved_log.append((t, sid, i["sku"], i["qty"]))
        self._restock_policy(t, sid, kept)
        if self.hs:
            # demand that found an empty shelf also counts: refill what this order could not get at
            # its store and at its nearest store (else a shelf empty from the start stays empty,
            # because nobody can reserve from it)
            for st_id in {sid, nearest}:
                short = [i for i in o["items"] if self.inv[st_id][i["sku"]] < i["qty"]]
                if short:
                    self._restock_policy(t, st_id, short)

        rec["stages"]["STORE_ASSIGNED"] = {
            "candidates": [{k: v for k, v in c.items() if not k.startswith("_")} for c in cands],
            "chosen": sid, "nearest": nearest, "reason": reason,
            "missing": rec["missing"], "substitutions": rec["substitutions"],
        }
        self.stage(oid, "STORE_ASSIGNED", t, reason, store=sid)
        if not kept:
            rec["status"] = "CANCELLED"
            rec["stage_t"]["CANCELLED"] = round(t, 1)
            self.emit(t, "CANCELLED", oid, "No store has any of these items; order cancelled at checkout.")
            self.terminal += 1
            return
        o["picked_items"] = kept

        # ---- Stage 3: PICKING
        plan = pick_plan(kept, optimise=self.hs, store=sid)
        pk = min(range(len(self.pickers[sid])), key=lambda k: self.pickers[sid][k])
        start = max(t, self.pickers[sid][pk])
        end = start + plan["pick_s"]
        packed = end + plan["pack_s"]
        self.pickers[sid][pk] = packed
        self.cost_picker += (packed - start) / 3600 * PICKER_PER_H
        rec["cost"] += (packed - start) / 3600 * PICKER_PER_H
        self.store_jobs[sid].append((packed, oid))
        self.awaiting_rider[sid].add(oid)
        alt = pick_plan(kept, optimise=not self.hs, store=sid)
        rec["stages"]["PICKING"] = {
            "sequence": [W.product_by_sku[s]["name"] for s in plan["sequence"]], "skus": plan["sequence"],
            "path": plan["path"], "walkM": plan["walk_m"], "pickS": plan["pick_s"], "packS": plan["pack_s"],
            "start": round(start, 1), "end": round(end, 1), "queueWaitMin": round((start - t) / 60, 1),
            "picker": f"{sid}-P{pk + 1}", "otherMethodWalkM": alt["walk_m"],
        }
        how = "shortest aisle route" if self.hs else "items in list order"
        self.stage(oid, "PICKING", start, f"Picker {sid}-P{pk + 1} walks {plan['walk_m']:.0f} m ({how}); "
                   f"pick {plan['pick_s'] / 60:.1f} min after {(start - t) / 60:.1f} min in queue.")
        rec["_packed"] = packed
        rec["_plan"] = plan

        # ---- ETA shown to the customer at checkout
        if self.hs:
            eta = self._predict_eta(t, oid, sid, ready=packed)
            rec["eta_feats"] = {k: round(v, 2) for k, v in self._last_feats.items()}
        else:
            eta = t + (15 + 2 * self.router.km(store_pos(sid), _pos(o))) * 60
        rec["eta_pred_t"] = round(eta, 1)
        rec["eta_updates"].append([round(t, 1), round(eta, 1)])
        self.push(packed, "PACKED", oid)

    def _substitute(self, sid: str, item: dict, o: dict) -> dict | None:
        """An accepted swap (world.W.substitutes) the store can supply, closest in price; else None."""
        p0 = W.product_by_sku[item["sku"]]
        basket = {x["sku"] for x in o["items"]}
        opts = [W.product_by_sku[k] for k in W.substitutes.get(item["sku"], [])
                if k not in basket and self.inv[sid][k] >= item["qty"]]
        if not opts:
            return None
        p = min(opts, key=lambda p: abs(p["price"] - p0["price"]))
        return {"sku": p["sku"], "name": p["name"], "emoji": p["emoji"], "qty": item["qty"], "price": p["price"]}

    def _predict_eta(self, t: float, oid: str, sid: str, ready: float) -> float:
        o = self.orders[oid]
        riders_t = self.rider_ready_times(sid, t)
        ahead = max(0, len(self.awaiting_rider[sid]) - 1)
        rider_t = riders_t[min(len(riders_t) - 1, ahead)] if riders_t else ready + 600
        travel = self.router.time(store_pos(sid), _pos(o))
        rs = list(self.riders.values())
        idle = sum(1 for r in rs if r["state"] == "idle")
        busy_left = [max(0.0, r["busy_until"] - t) for r in rs if r["state"] in ("busy", "break", "offline")]
        awaiting_all = sum(len(v) for v in self.awaiting_rider.values())
        recent = sum(1 for x in self.arrived if t - 600 < x["created_t"] <= t)
        feats = {"wait_s": max(0.0, rider_t - ready), "ready_s": ready - t, "travel_s": travel,
                 "queue": self.queue_at(sid, t), "awaiting": len(self.awaiting_rider[sid]),
                 "units": sum(i["qty"] for i in o.get("picked_items", o["items"])),
                 "idle_riders": idle, "busy_riders": len(busy_left),
                 "busy_left_s": sum(busy_left) / len(busy_left) if busy_left else 0.0,
                 "awaiting_all": awaiting_all, "load_ratio": awaiting_all / max(1, len(rs)),
                 "recent10": recent, "dist_km": self.router.km(store_pos(sid), _pos(o)),
                 "fifo_wait_s": max(0.0, self._fifo_rider_t(t, sid, awaiting_all - 1) - ready),
                 # disruptions known at checkout: rain in the next hour (weather forecast), riders
                 # logged off or about to log off
                 "rain_next_hour_s": sum(max(0.0, min(d["t1"], t + 3600) - max(d["t0"], t))
                                         for d in self.disruptions if d["type"] == "rain"),
                 "offline_riders": sum(1 for r in rs if r.get("off_until", 0.0) > t)}
        base = max(ready, rider_t) + PICKUP_S + travel + 30 + 60
        self._last_feats = {"base_s": base - t, **feats}
        return eta_model.predict(t, base, feats)

    def _fifo_rider_t(self, t: float, sid: str, ahead: int) -> float:
        """When a rider is likely free for this order if riders serve waiting orders oldest-first,
        counting every order ahead at every store (cross-store dispatch makes it one fleet queue)."""
        sp = store_pos(sid)
        times = []
        for r in self.riders.values():
            if r["state"] == "idle":
                times.append(t + self._reach(r, sid, t))
            elif r["state"] == "moving":
                times.append(r["busy_until"] + (0 if r["target"] == sid else self.router.time(store_pos(r["target"]), sp)))
            else:
                times.append(self._free_at(r, t) + self.router.time(r["pos"], sp))
        times.sort()
        k = max(0, ahead)
        if k < len(times):
            return times[k]
        cycle = 1200.0   # typical trip: pickup + out + handover + back
        return times[-1] + (k - len(times) + 1) / len(times) * cycle

    def _restock_policy(self, t: float, sid: str, items: list[dict]):
        for i in items:
            key = (sid, i["sku"])
            if key in self.restock_pending:
                continue
            stock = self.inv[sid][i["sku"]]
            if self.hs and self.blocked.get(key, 0) > t:
                if stock < self.sku_rate(sid, i["sku"], t) * 30 + 3:
                    self._transfer(t, sid, i["sku"])
                continue
            if self.hs:
                rate = self.sku_rate(sid, i["sku"], t)
                need30 = rate * 30
                if stock < need30 + 3:
                    # enough for the 15 min until it arrives plus 30 min after, so a rush can't empty
                    # the shelf between two deliveries
                    units = int(min(RESTOCK_MAX_UNITS, max(RESTOCK_UNITS, math.ceil(rate * 45))))
                    self.restock_units[key] = units
                    self.restock_pending.add(key)
                    self.push(t + HS_RESTOCK_DELAY_S, "RESTOCK", key)
                    self.emit(t, "RESTOCK_PLANNED", None,
                              f"Forecast: {W.product_by_sku[i['sku']]['name']} at {sid} needs ~{need30:.0f} units in "
                              f"30 min, {stock} left. Transfer of {units} arrives in 15 min.", store=sid)
            elif stock <= 0:
                self.restock_pending.add(key)
                self.push(t + TRAD_RESTOCK_DELAY_S, "RESTOCK", key)
                self.emit(t, "RESTOCK_PLANNED", None, f"{W.product_by_sku[i['sku']]['name']} ran out at {sid}; "
                          f"replenishment ordered, arrives in 40 min.", store=sid)

    # ----------------------------------------------------------------- PACKED
    def on_packed(self, t: float, oid: str):
        rec = self.recs[oid]
        sid = rec["store_id"]
        self.pending[sid].append(oid)
        rec["stages"]["PACKED"] = {"packedAt": round(t, 1), "batchId": None, "batch": [], "sequence": []}
        self.stage(oid, "PACKED", t, "Packed in its own bag; waiting for a rider." if not self.hs
                   else "Packed; checking compatible orders for a shared trip.")
        if self.hs:
            eta = self._predict_eta(t, oid, sid, ready=t)
            rec["eta_updates"].append([round(t, 1), round(eta, 1)])

    # ---------------------------------------------------------------- routing
    def best_route(self, sid: str, oids: list[str]) -> dict:
        sp = store_pos(sid)
        best = None
        perms = itertools.permutations(oids) if self.hs else [tuple(oids)]
        for perm in perms:
            pos, off, offs, km = sp, 0.0, [], 0.0
            for oid in perm:
                c = _pos(self.orders[oid])
                off += self._leg_time(pos, c, oid)
                offs.append(off)
                km += self.router.km(pos, c)
                off += HANDOFF_S
                pos = c
            key = (sum(offs), km)
            if best is None or key < best["key"]:
                best = {"key": key, "seq": list(perm), "offs": offs, "km": km, "total": off}
        return best

    def _leg_time(self, a, b, oid: str) -> float:
        """Actual travel to a customer: expected time x that customer's variation, never above the speed cap.
        A config.world_change makes the real trip slower than the map says (and adds time to reach the door)."""
        t = max(self.router.time(a, b) * _noise(self.seed, oid), self.router.km(a, b) / self.router.max_kmh * 3600.0)
        wc = self.world_change
        if wc:
            o = self.orders[oid]
            t = t * wc.get("road_slowdown", 1.0) + wc.get("door_extra_s", {}).get(zone_of(o["lat"], o["lng"]), 0.0)
        return t

    def plan_route_est(self, sid: str, oids: list[str]) -> dict:
        """Same as best_route but with expected (noise-free) travel; used for planning decisions."""
        sp = store_pos(sid)
        best = None
        for perm in itertools.permutations(oids):
            pos, off, offs = sp, 0.0, []
            for oid in perm:
                c = _pos(self.orders[oid])
                off += self.router.time(pos, c)
                offs.append(off)
                off += HANDOFF_S
                pos = c
            if best is None or sum(offs) < best["sum"]:
                best = {"sum": sum(offs), "seq": list(perm), "offs": offs, "total": off}
        return best

    def build_batches(self, sid: str, t: float) -> list[list[str]]:
        pend = sorted(self.pending[sid], key=lambda x: self.orders[x]["promised_t"])
        free = sum(1 for r in self.riders.values() if r["state"] in ("idle", "moving") and self._reach(r, sid, t) <= MAX_REACH_S)
        scarce = len(pend) > free          # riders short: allow longer shared trips
        max_extra = BATCH_MAX_EXTRA_S * (1.6 if scarce else 1.0)
        used: set[str] = set()
        batches = []
        depart = t + 120
        sp = store_pos(sid)
        solo = {x: depart + self.router.time(sp, _pos(self.orders[x])) for x in pend}
        for seed in pend:
            if seed in used:
                continue
            batch = [seed]
            used.add(seed)
            cur = self.plan_route_est(sid, batch)
            cands = sorted((x for x in pend if x not in used),
                           key=lambda x: self.router.km(_pos(self.orders[seed]), _pos(self.orders[x])))[:8]
            for c in cands:
                if len(batch) >= MAX_BATCH:
                    break
                units = sum(i["qty"] for x in batch + [c] for i in self.orders[x]["picked_items"])
                if units > MAX_BATCH_UNITS:
                    continue
                if min(self.router.km(_pos(self.orders[c]), _pos(self.orders[x])) for x in batch) > BATCH_RADIUS_KM:
                    continue
                new = self.plan_route_est(sid, batch + [c])
                if new["total"] - cur["total"] > max_extra:
                    continue
                ok = True
                for x, off in zip(new["seq"], new["offs"]):
                    late_new = depart + off - self.orders[x]["promised_t"]
                    late_solo = solo[x] - self.orders[x]["promised_t"]
                    if late_new > max(0.0, late_solo) + (LATE_ALLOWANCE_S if late_solo > 0 else 0):
                        ok = False
                        break
                    # customer rule: sharing a trip may add at most a little to anyone's delivery
                    if (depart + off) - solo[x] > (MAX_ADDED_DELAY_SCARCE_S if scarce else MAX_ADDED_DELAY_S):
                        ok = False
                        break
                if ok:
                    batch.append(c)
                    used.add(c)
                    cur = new
            if len(batch) == 1 and scarce and self._worth_waiting(sid, seed, t, used):
                continue
            batches.append(batch)
        return batches

    def _worth_waiting(self, sid: str, oid: str, t: float, used: set) -> bool:
        o = self.orders[oid]
        if o["promised_t"] - t < 9 * 60 or t - self.recs[oid]["stage_t"]["PACKED"] > 150:
            return False
        for x in self.awaiting_rider[sid]:
            if x in used or x == oid or x in self.pending[sid]:
                continue
            packed = self.recs[x].get("_packed", 0)
            if t < packed <= t + 120 and self.router.km(_pos(o), _pos(self.orders[x])) <= BATCH_RADIUS_KM * 0.6:
                return True
        return False

    # --------------------------------------------------------------- dispatch
    def on_tick(self, t: float):
        if self.hs:
            self._dispatch_hs(t)
        else:
            self._dispatch_trad(t)

    def _rider_view(self, r: dict, sid: str, t: float) -> dict:
        reach = self._reach(r, sid, t)
        where = f"at {r['at_store']}" if r["at_store"] else "near last customer"
        if r["state"] != "idle":
            where = {"busy": "on delivery", "moving": f"returning to {r['target']}", "break": "on break", "offline": "offline"}[r["state"]]
        return {"rider": r["id"], "home": r["home"], "status": r["state"], "where": where,
                "reachMin": round(reach / 60, 1), "deliveries": r["deliveries"],
                "activeMin": round(r["active_s"] / 60, 1), "lat": self._cur_pos(r, t)[0], "lng": self._cur_pos(r, t)[1]}

    def _dispatch_trad(self, t: float):
        for s in W.stores:
            sid = s["id"]
            q = sorted(self.pending[sid], key=lambda x: self.recs[x]["stage_t"]["PACKED"])
            home = [r for r in self.riders.values() if r["home"] == sid]
            idle = sorted([r for r in home if r["state"] == "idle" and r["at_store"] == sid],
                          key=lambda r: r["idle_since"])
            for oid in q:
                if not idle:
                    break
                r = idle.pop(0)
                view = [self._rider_view(x, sid, t) for x in home]
                info = {"candidates": view[:10], "chosen": r["id"], "crossStore": False, "score": None,
                        "reason": f"{r['id']} is the first free rider based at {s['name']} "
                                  f"(idle {(t - r['idle_since']) / 60:.1f} min). Riders only serve their home store."}
                self.assign(t, r, sid, [oid], info)

    def _dispatch_hs(self, t: float):
        idle = [r for r in self.riders.values() if r["state"] in ("idle", "moving")]
        batches = []
        for s in W.stores:
            if self.pending[s["id"]]:
                batches += [(s["id"], b) for b in self.build_batches(s["id"], t)]
        # Store reserve: a store lends riders to other stores only above its reserve, so quiet
        # stores are never left with nobody to take their next order.
        lendable: set[str] = set()
        for s_ in W.stores:
            x = s_["id"]
            anchored = sorted((r for r in idle if self._anchor(r) == x), key=lambda r: r["idle_since"])
            # keep a rider for every bag already waiting on this store's counter, plus the reserve
            spare = len(anchored) - self._reserve(x, t) - len(self.pending[x])
            lendable |= {r["id"] for r in anchored[:max(0, spare)]}
        if batches and idle:
            mean_del = sum(r["deliveries"] for r in self.riders.values()) / len(self.riders)
            cost = np.full((len(batches), len(idle)), 1e9)
            parts: dict[tuple[int, int], dict] = {}
            for bi, (sid, b) in enumerate(batches):
                ready = max(self.recs[x]["stage_t"]["PACKED"] for x in b)
                age = t - min(self.orders[x]["created_t"] for x in b)
                for ri, r in enumerate(idle):
                    reach = self._reach(r, sid, t)
                    if reach > MAX_REACH_S:
                        continue
                    home_now = self._anchor(r)
                    if home_now is not None and home_now != sid and r["id"] not in lendable:
                        continue   # would leave its store below reserve
                    wait = max(0.0, t + reach - ready)
                    # fairness and fatigue are tie-breakers (seconds), never worth a long detour
                    fair = 20.0 * max(0.0, r["deliveries"] - mean_del - 1)
                    fatigue = 30.0 * max(0.0, r["cont_s"] - 3600) / 1800.0
                    # age priority: when riders are short, the batch whose oldest order has waited
                    # longest goes first (stops orders starving at stores with no rider nearby)
                    c = wait + fair + fatigue - AGE_WEIGHT * age
                    if SLA_TRIAGE:
                        # save first the orders that can still make their promise with this rider
                        first = b[0]
                        arrive = max(t + reach, ready) + PICKUP_S + self.router.time(store_pos(sid), _pos(self.orders[first])) + 30
                        if arrive <= min(self.orders[x]["promised_t"] for x in b):
                            c -= SAVE_BONUS_S
                    # no starvation: a packed order waiting too long for a rider goes to the front
                    if t - ready > STARVE_S:
                        c -= STARVE_BONUS_S + (t - ready)
                    cost[bi, ri] = c
                    parts[(bi, ri)] = {"reachS": reach, "fair": fair, "fatigue": fatigue, "score": c}
            rows, cols = linear_sum_assignment(cost)
            for bi, ri in zip(rows, cols):
                if cost[bi, ri] >= 1e9:
                    continue
                sid, b = batches[bi]
                r = idle[ri]
                if r["state"] == "moving":
                    # Commit now, even if the rider is already heading to this store: an unbinding
                    # "rider on the way" would be re-planned every tick, and an old bag could be
                    # skipped again and again by newer orders that are still savable.
                    self._cut_move(t, r)
                ranked = sorted((ri2 for ri2 in range(len(idle)) if cost[bi, ri2] < 1e9), key=lambda k: cost[bi, k])
                view = []
                for k in ranked[:8]:
                    v = self._rider_view(idle[k], sid, t)
                    v["score"] = round(parts[(bi, k)]["score"] / 60, 2)
                    v["fairPenaltyMin"] = round(parts[(bi, k)]["fair"] / 60, 2)
                    v["fatiguePenaltyMin"] = round(parts[(bi, k)]["fatigue"] / 60, 2)
                    view.append(v)
                cross = r["home"] != sid
                p = parts[(bi, ri)]
                reason = (f"{r['id']} chosen by joint assignment: reaches {STORE_NAME[sid]} in {p['reachS'] / 60:.1f} min, "
                          f"{r['deliveries']} deliveries so far (fleet mean {mean_del:.1f}), "
                          f"{r['cont_s'] / 60:.0f} min continuous work.")
                if cross:
                    reason += f" Cross-store dispatch: home store is {STORE_NAME[r['home']]}."
                info = {"candidates": view, "chosen": r["id"], "crossStore": cross,
                        "score": round(p["score"] / 60, 2), "reason": reason}
                self.assign(t, r, sid, b, info)
        # reposition riders left idle near a customer
        for r in self.riders.values():
            if r["state"] == "idle" and r["at_store"] is None and t - r["idle_since"] >= TICK_S:
                self._reposition(t, r)

    def _cur_pos(self, r: dict, t: float):
        if r["state"] != "moving":
            return r["pos"]
        leg = r["move_leg"]
        f = min(1.0, max(0.0, (t - leg["t0"]) / max(1e-9, leg["t1"] - leg["t0"])))
        return (leg["from"][0] + (leg["to"][0] - leg["from"][0]) * f, leg["from"][1] + (leg["to"][1] - leg["from"][1]) * f)

    def _reach(self, r: dict, sid: str, t: float) -> float:
        if r["state"] == "moving":
            return max(0.0, r["busy_until"] - t) if r["target"] == sid else self.router.time(self._cur_pos(r, t), store_pos(sid))
        return 0.0 if r["at_store"] == sid else self.router.time(r["pos"], store_pos(sid))

    def _anchor(self, r: dict) -> str | None:
        """The store a free rider is at or heading to (None if idle near a customer)."""
        if r["state"] == "idle":
            return r["at_store"]
        if r["state"] == "moving":
            return r["target"]
        return None

    def _orders_per_trip(self, t: float) -> float:
        """Average orders per rider trip over the last 15 minutes (1.0 until there is data)."""
        recent = [n for (x, n) in self.trips_recent if t - 900 < x <= t]
        return max(1.0, sum(recent) / len(recent)) if len(recent) >= 5 else 1.0

    def _reserve(self, sid: str, t: float) -> int:
        """Riders a store should keep free: from its order rate over the last 15 minutes."""
        n = sum(1 for rec in self.recs.values() if rec["store_id"] == sid and t - 900 < rec["stage_t"].get("STORE_ASSIGNED", -1e9) <= t)
        return max(1, min(RESERVE_MAX, math.ceil(n / 15 * RESERVE_MIN_PER_ORDER_RATE)))

    def _reposition(self, t: float, r: dict):
        best, best_v = None, -1e9
        for s in W.stores:
            sid = s["id"]
            supply = sum(1 for x in self.riders.values()
                         if (x["state"] == "idle" and x["at_store"] == sid) or (x["state"] == "moving" and x["target"] == sid))
            # refill a store below its reserve first, then go where orders are waiting
            deficit = max(0, self._reserve(sid, t) - supply)
            need = RESERVE_PULL * deficit + max(0, len(self.awaiting_rider[sid]) - supply)
            v = need - self.router.time(r["pos"], store_pos(sid)) / REPOSITION_S_PER_NEED
            if v > best_v:
                best, best_v = sid, v
        self._move(t, r, best, "reposition")
        if best != r["home"]:
            self.emit(t, "REPOSITION", None, f"{r['id']} heads to {STORE_NAME[best]} (riders needed there) "
                      f"instead of home store {STORE_NAME[r['home']]}.", rider=r["id"], store=best)

    def _move(self, t: float, r: dict, sid: str, kind: str):
        sp = store_pos(sid)
        dur = self.router.time(r["pos"], sp)
        km = self.router.km(r["pos"], sp)
        leg = {"rider": r["id"], "kind": kind, "t0": round(t, 1), "t1": round(t + dur, 1),
               "from": list(r["pos"]), "to": list(sp), "orders": []}
        self.legs.append(leg)
        r.update(state="moving", target=sid, busy_until=t + dur, at_store=None, move_leg=leg, move_start=t,
                 move_km=km, move_orders=list(r["trip_orders"]), move_id=r.get("move_id", 0) + 1)
        self.push(t + dur, "RIDER_ARRIVE", (r["id"], r["move_id"]))

    def _cut_move(self, t: float, r: dict):
        """Stop a repositioning rider where they are now (HyperSpeed re-dispatch en route)."""
        leg = r["move_leg"]
        span = max(1e-9, leg["t1"] - leg["t0"])
        f = min(1.0, max(0.0, (t - leg["t0"]) / span))
        pos = (leg["from"][0] + (leg["to"][0] - leg["from"][0]) * f, leg["from"][1] + (leg["to"][1] - leg["from"][1]) * f)
        leg["t1"], leg["to"] = round(t, 1), list(pos)
        self._charge(r, t - r["move_start"], r["move_km"] * f, r["move_orders"])
        r.update(state="idle", pos=pos, at_store=None, target=None, move_id=r["move_id"] + 1)

    def _charge(self, r: dict, dur: float, km: float, oids: list[str]):
        c = dur / 3600 * RIDER_PER_H + km * PER_KM
        self.cost_rider += c
        self.km_total += km
        r["dist_km"] += km
        r["active_s"] += dur
        r["cont_s"] += dur
        for oid in oids:
            self.recs[oid]["cost"] += c / len(oids)
            self.recs[oid]["dist_km"] += km / len(oids)

    def assign(self, t: float, r: dict, sid: str, oids: list[str], info: dict):
        sp = store_pos(sid)
        reach = 0.0 if r["at_store"] == sid else self.router.time(r["pos"], sp)
        reach_km = 0.0 if r["at_store"] == sid else self.router.km(r["pos"], sp)
        arrive_store = t + reach
        ready = max(self.recs[x]["stage_t"]["PACKED"] for x in oids)
        depart = max(arrive_store, ready) + PICKUP_S
        route = self.best_route(sid, oids)
        self.trips_recent.append((t, len(oids)))
        bid = None
        if len(oids) > 1:
            bid = f"B-{next(self.batch_no):03d}"
            self.emit(t, "BATCH_CREATED", None, f"{bid}: {len(oids)} orders from {STORE_NAME[sid]} in one trip "
                      f"({' → '.join(route['seq'])}).", batch=bid, orders=route["seq"])
        for oid in oids:
            self.pending[sid].remove(oid)
            self.awaiting_rider[sid].discard(oid)
        r["trip_orders"] = list(oids)
        if reach > 0:
            self.legs.append({"rider": r["id"], "kind": "to_store", "t0": round(t, 1), "t1": round(arrive_store, 1),
                              "from": list(r["pos"]), "to": list(sp), "orders": list(oids)})
        self._charge(r, reach, reach_km, oids)
        # wait at the store + pickup is paid rider time too
        self._charge(r, depart - arrive_store, 0.0, oids)
        stops = []
        pos, leg_t = sp, depart
        for oid, off in zip(route["seq"], route["offs"]):
            c = _pos(self.orders[oid])
            arr = depart + off
            km = self.router.km(pos, c)
            self.legs.append({"rider": r["id"], "kind": "deliver", "t0": round(leg_t, 1), "t1": round(arr, 1),
                              "from": list(pos), "to": list(c), "orders": [oid]})
            self._charge(r, arr - leg_t + HANDOFF_S, km, oids)
            stops.append({"orderId": oid, "lat": c[0], "lng": c[1], "arrive": round(arr, 1),
                          "delivered": round(arr + 30, 1)})
            pos, leg_t = c, arr + HANDOFF_S
        end = leg_t
        for k, oid in enumerate(oids):
            rec = self.recs[oid]
            rec["rider_id"] = r["id"]
            rec["batch_id"] = bid
            rec["stages"]["PACKED"].update({
                "batchId": bid, "sequence": route["seq"],
                "batch": [{"orderId": x, "lat": self.orders[x]["lat"], "lng": self.orders[x]["lng"],
                           "judge": self.orders[x]["judge"]} for x in route["seq"]],
                "readyAt": round(ready, 1),
            })
            rec["stages"]["RIDER_ASSIGNED"] = {**info, "reachMin": round(reach / 60, 1),
                                               "arriveStore": round(arrive_store, 1),
                                               "fromLat": r["pos"][0], "fromLng": r["pos"][1]}
            stop = next(s for s in stops if s["orderId"] == oid)
            rec["stages"]["OUT_FOR_DELIVERY"] = {
                "rider": r["id"], "depart": round(depart, 1), "stops": stops, "store": sid,
                "stopIndex": route["seq"].index(oid) + 1, "routeKm": round(route["km"], 2),
            }
            rec["delivered_t"] = stop["delivered"]
            if bid:
                txt = f"{bid} formed with {len(oids) - 1} other order(s); stop {route['seq'].index(oid) + 1} of {len(oids)}."
                self.stage(oid, "BATCH_CREATED", t, txt, batch=bid)
                rec["stage_t"].pop("BATCH_CREATED", None)
            self.stage(oid, "RIDER_ASSIGNED", t, info["reason"], rider=r["id"])
            self.stage(oid, "OUT_FOR_DELIVERY", depart,
                       f"{r['id']} leaves {STORE_NAME[sid]} with {len(oids)} bag(s); this order is stop "
                       f"{route['seq'].index(oid) + 1}.", rider=r["id"])
            if self.hs:
                planned = depart + self.plan_route_est(sid, oids)["offs"][self.plan_route_est(sid, oids)["seq"].index(oid)] + 30
                rec["eta_updates"].append([round(t, 1), round(planned, 1)])
            self.stage(oid, "DELIVERED", stop["delivered"], "Handed over to the customer.")
            rec["status"] = "DELIVERED"
            self.terminal += 1
        r["deliveries"] += len(oids)
        r.update(state="busy", busy_until=end, at_store=None, pos=_pos(self.orders[route["seq"][-1]]))
        self.push(end, "RIDER_FREE", r["id"])

    def on_rider_free(self, t: float, rid: str):
        r = self.riders[rid]
        if r.get("off_until", 0) > t:
            r.update(state="offline", busy_until=r["off_until"], at_store=None)
            self.push(r["off_until"], "RIDER_BACK", rid)
            return
        if r["cont_s"] >= BREAK_AFTER_S:
            r.update(state="break", busy_until=t + BREAK_S)
            r["cont_s"] = 0.0
            self.emit(t, "RIDER_BREAK", None, f"{rid} takes a {BREAK_S // 60}-min break after 90 min of work.", rider=rid)
            self.push(t + BREAK_S, "RIDER_FREE", rid)
            return
        if self.hs:
            r.update(state="idle", idle_since=t, at_store=None)
            self._reposition(t, r)       # head for the store that needs riders; can be redirected en route
            r["trip_orders"] = []
        else:
            self._move(t, r, r["home"], "return")
            r["trip_orders"] = []

    def on_rider_arrive(self, t: float, data):
        rid, mid = data
        r = self.riders[rid]
        if r.get("move_id") != mid or r["state"] != "moving":
            return  # this move was cut short by a new assignment
        self._charge(r, t - r["move_start"], r["move_km"], r["move_orders"])
        r.update(state="idle", idle_since=t, at_store=r["target"], pos=store_pos(r["target"]), target=None)

    def on_restock(self, t: float, key):
        sid, sku = key
        if self.blocked.get(key, 0) > t + 1:
            self.push(self.blocked[key], "RESTOCK", key)     # the supplier truck is late
            return
        units = self.restock_units.pop(key, RESTOCK_UNITS)
        self.inv[sid][sku] += units
        self.restock_pending.discard(key)
        self.restocks += 1
        self.emit(t, "RESTOCKED", None, f"{units} × {W.product_by_sku[sku]['name']} arrived at {sid}.", store=sid)

    # ------------------------------------------------------------------- run
    def run(self) -> dict:
        for o in self.orders.values():
            self.push(o["created_t"], "ARRIVE", o["id"])
        self.push(0.0, "TICK")
        for i, d in enumerate(self.disruptions):
            self.push(d["t0"], "DISRUPT", (i, "start"))
            self.push(d["t1"], "DISRUPT", (i, "end"))
        n = len(self.orders)
        while self.heap:
            t, _, kind, data = heapq.heappop(self.heap)
            self.router.now = t          # weather of this moment (WeatherRouter)
            if kind == "TICK":
                self.on_tick(t)
                if self.terminal < n and t < 6 * 3600:
                    self.push(t + TICK_S, "TICK")
            elif kind == "ARRIVE":
                self.on_arrive(t, data)
            elif kind == "PACKED":
                self.on_packed(t, data)
            elif kind == "RIDER_FREE":
                self.on_rider_free(t, data)
            elif kind == "RIDER_ARRIVE":
                self.on_rider_arrive(t, data)
            elif kind == "RESTOCK":
                self.on_restock(t, data)
            elif kind == "TRANSFER":
                self.on_transfer(t, data)
            elif kind == "DISRUPT":
                self.on_disrupt(t, data)
            elif kind == "RIDER_BACK":
                self.on_rider_back(t, data)
        for rec in self.recs.values():
            rec.pop("_plan", None)
            rec.pop("_packed", None)
        self.events.sort(key=lambda e: (e["t"], STAGES.index(e["type"]) if e["type"] in STAGES else 9))
        self.legs.sort(key=lambda l: l["t0"])
        for l in self.legs:
            if self.router.raining(l["t0"]):
                l["rain"] = True
        return {
            "policy": self.policy, "orders": self.recs, "events": self.events, "legs": self.legs,
            "riders": [{"id": r["id"], "home": r["home"], "deliveries": r["deliveries"],
                        "activeMin": round(r["active_s"] / 60, 1), "distKm": round(r["dist_km"], 2)}
                       for r in self.riders.values()],
            "totals": {"riderCost": self.cost_rider, "pickerCost": self.cost_picker, "km": self.km_total,
                       "restocks": self.restocks, "transfers": self.transfers},
        }


class _StoreNames:
    """STORE_NAME[sid]: the store's name in the world in use."""
    def __getitem__(self, sid: str) -> str:
        return W.store_by_id[sid]["name"]


STORE_NAME = _StoreNames()


def scenario_points(scen: Scenario) -> list:
    pts = [(s["lat"], s["lng"]) for s in W.stores]
    pts += [(o["lat"], o["lng"]) for o in scen.orders]
    pts += [(r["lat"], r["lng"]) for r in scen.riders]
    return pts


def rain_windows(scen: Scenario) -> list[tuple[float, float]]:
    return [(d["t0"], d["t1"]) for d in scen.disruptions if d["type"] == "rain"]


def simulate(scen: Scenario, policy: str, router: Router | None = None, rain_router: Router | None = None) -> dict:
    router = router or Router(scenario_points(scen))
    windows = rain_windows(scen)
    if windows:
        router = WeatherRouter(router, rain_router, windows)   # per run: it carries the clock
    return Env(scen, policy, router).run()
