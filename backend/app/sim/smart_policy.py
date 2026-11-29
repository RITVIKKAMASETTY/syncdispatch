"""Step 4 SmartDispatchPolicy: store choice, rider-trip matching, just-in-time release and safe batching.

Behind the same dispatch interface family as the baseline (app/sim/policies.py). The policy sees ONLY a PlanView:
present estimates (bag ready estimates, riders' planned free times and saved points, work ledgers, base road data).
It never sees the scenario tape, future orders, hidden picking or handover times or hidden travel variation.

Each dispatch cycle (one consistent state):
  1. waiting orders + riders idle now or free within the planning window (10 min, current trip and return included)
  2. solo trips: up to `shortlist_riders` SAFE riders per order by predicted arrival (fixed id tie-breaks)
  3. pair candidates (same store, bounded partners per order), both drop sequences, safe-batching rules
  4. non-overlapping pairs chosen deterministically by benefit; a pair is kept only if it beats two realistic solos
  5. scipy.optimize.linear_sum_assignment over riders x trips with explicit wait/idle choices; unsafe = impossible
  6. expansion: trips left without a rider are tried with further riders (greedy, safe only)
  7. only DUE matches become offers (idle rider, just-in-time release reached); the rest stay tentative
Benchmark decisions never depend on wall-clock deadlines; the greedy matcher is used only above a fixed problem
size (deterministic). Every offer carries a bounded explanation.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from app.domain import dispatch_plan as dp
from app.domain.dispatch_plan import OrderSnap, PlanCtx, RiderSnap, TripCalc
from app.domain.safety_guard import GuardDecision
from app.domain.store_selection import EarliestCompletionStoreSelection, RoadTimeStoreSelection

ROOT = Path(__file__).resolve().parents[3]
SMART_CONFIG = ROOT / "sim" / "smart-dispatch.json"
INF = 1e12


def load_smart_config(path: Path | None = None, **features) -> dict:
    cfg = json.loads((path or SMART_CONFIG).read_text())
    cfg["features"] = {**cfg["features"], **features}
    return cfg


@dataclass(frozen=True)
class PlanView:
    ctx: PlanCtx
    orders: tuple[OrderSnap, ...]  # waiting for a rider (accepted, not assigned), oldest first
    riders: tuple[RiderSnap, ...]  # idle now, or free within the planning window
    now_s: float  # simulated seconds (for logs only)


@dataclass(frozen=True)
class Offer:
    rider_id: str
    orders: tuple[str, ...]  # drop sequence
    calc: TripCalc
    decision: GuardDecision
    explanation: dict


@dataclass
class CycleResult:
    offers: list = field(default_factory=list)
    considered: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    waiting_reasons: dict = field(default_factory=dict)


class SmartDispatchPolicy:
    """Full Step 4 method; features switch through configuration (ablation) with all shared rules unchanged."""
    cycle = True

    def __init__(self, cfg: dict | None = None, name: str = "smart"):
        self.cfg = cfg or load_smart_config()
        self.name = name
        f = self.cfg["features"]
        self.store_policy = EarliestCompletionStoreSelection() if f["store_choice"] else RoadTimeStoreSelection()
        self.tentative: dict[str, str] = {}
        self.stats = {"cycles": 0, "offers": 0, "pairs_offered": 0, "greedy_cycles": 0, "expansions": 0,
                      "pair_partners_considered": 0, "pair_partners_removed_by_bound": 0, "pairs_checked": 0,
                      "pairs_rejected": {}, "tentative_switches": 0}

    # ------------------------------------------------------------ one cycle
    def plan(self, v: PlanView) -> CycleResult:
        cfg, ctx = self.cfg, v.ctx
        feats = cfg["features"]
        res = CycleResult(considered=[o.id for o in v.orders])
        self.stats["cycles"] += 1
        cap_o = cfg["limits"].get("max_orders_considered", 150)
        considered = sorted(v.orders, key=lambda o: (-o.age_s, o.id))[:cap_o]  # fixed problem size, oldest first
        for o in sorted(v.orders, key=lambda o: (-o.age_s, o.id))[cap_o:]:
            res.waiting_reasons[o.id] = "outside_problem_size_bound"
        orders = {o.id: o for o in considered}
        riders = {r.id: r for r in v.riders}
        if not orders or not riders or not any(r.idle for r in v.riders):
            # nothing can be offered now: keep tentative choices only for orders still waiting
            self.tentative = {o: r for o, r in self.tentative.items() if o in orders}
            for oid in orders:
                res.waiting_reasons[oid] = "no_rider_idle_now" if riders else "no_rider_available"
            return res
        cache: dict[tuple, tuple] = {}  # (rider, orders) -> (calc, decision)

        def evaluate(r: RiderSnap, seq: tuple[str, ...]):
            k = (r.id, seq)
            if k not in cache:
                calc = dp.plan_trip(ctx, r, [orders[o] for o in seq])
                dec = dp.guard(ctx, r, calc) if calc is not None else GuardDecision(False, ("no_road_data",))
                cache[k] = (calc, dec)
            return cache[k]

        # arrival order per store (shared by all orders of that store): free time + planned travel, then rider id
        by_store: dict[str, list[RiderSnap]] = {}
        for st in sorted({o.store for o in v.orders}):
            arr = []
            for r in v.riders:
                b = (0.0, 0.0) if r.location == st else ctx.leg(ctx.profile, r.location, st)
                if b is not None:
                    arr.append((r.free_in_s + (ctx.planned(b[0], r.free_in_s) if b[0] else 0.0), r.id, r))
            by_store[st] = [x[2] for x in sorted(arr, key=lambda x: (round(x[0], 6), x[1]))]

        # ---- solo shortlists
        k_short = cfg["shortlist_riders"]
        shortlist: dict[str, list[tuple[float, str, TripCalc, GuardDecision, dict]]] = {}
        rejected: dict[str, list] = {}
        for oid, o in orders.items():
            got, tried = [], 0
            for r in by_store.get(o.store, []):
                if len(got) >= k_short or tried >= 4 * k_short:
                    break
                if r.id in o.excluded:
                    continue
                tried += 1
                calc, dec = evaluate(r, (oid,))
                if calc is None or not dec.allowed:
                    rejected.setdefault(oid, []).append({"rider": r.id, "reason": ",".join(dec.reasons) or "no_road_data"})
                    continue
                sc, parts = dp.score(cfg, ctx, calc, orders, r, self.tentative)
                got.append((sc, r.id, calc, dec, parts))
            shortlist[oid] = sorted(got, key=lambda x: (round(x[0], 6), x[1]))

        # ---- pairs
        trips: list[tuple[str, ...]] = []
        pair_info: dict[tuple, dict] = {}
        paired: set[str] = set()
        if feats["batching"] and cfg["batching"]["max_added_delay_s"].get(ctx.condition) is not None:
            cands: set[tuple[str, str]] = set()
            kpart = cfg["batching"]["pair_candidates_per_order"]
            gap = cfg["batching"]["max_ready_gap_s"]
            ids = sorted(orders)
            for i, a in enumerate(ids):
                oa = orders[a]
                if not shortlist[a]:
                    continue
                partners = []
                for b in ids:
                    if b == a or orders[b].store != oa.store or not shortlist[b]:
                        continue
                    if abs(orders[b].ready_in_s - oa.ready_in_s) > gap:
                        continue
                    lg = (0.0, 0.0) if orders[b].point == oa.point else ctx.leg(ctx.profile, oa.point, orders[b].point)
                    if lg is not None:
                        partners.append((lg[0], b))
                partners.sort()
                self.stats["pair_partners_considered"] += len(partners)
                self.stats["pair_partners_removed_by_bound"] += max(0, len(partners) - kpart)
                for _, b in partners[:kpart]:
                    cands.add((a, b) if a < b else (b, a))
            cands = sorted(cands)
            scored = []
            for a, b in cands:
                ref = riders[shortlist[a][0][1]]  # best solo rider of the first order as the reference rider
                best = None
                for seq in ((a, b), (b, a)):
                    calc, dec = evaluate(ref, seq)
                    self.stats["pairs_checked"] += 1
                    if calc is None or not dec.allowed:
                        self._reject("unsafe_or_no_data")
                        continue
                    solos = {o: evaluate(ref, (o,))[0] for o in seq}
                    if any(s is None for s in solos.values()):
                        continue
                    pc = dp.check_pair(ctx, cfg, calc, solos, orders)
                    if not pc.ok:
                        self._reject(pc.reason)
                        continue
                    sc, parts = dp.score(cfg, ctx, calc, orders, ref, self.tentative)
                    if best is None or (sc, seq) < (best[0], best[1]):
                        best = (sc, seq, calc, pc, parts)
                if best is None:
                    continue
                solo_a, solo_b = shortlist[a][0], shortlist[b][0]
                alt = solo_a[0] + (solo_b[0] if solo_b[1] != solo_a[1] else
                                   (shortlist[b][1][0] if len(shortlist[b]) > 1 else INF))
                if best[0] >= alt:  # keep the solo alternative: two realistic solo plans are as good or better
                    self._reject("solo_alternative_better")
                    continue
                scored.append((-(alt - best[0]), best[1], best))
            for neg_gain, seq, best in sorted(scored):
                if paired & set(seq):
                    continue
                paired |= set(seq)
                trips.append(seq)
                pair_info[seq] = {"added_delay_s": {k2: round(x, 1) for k2, x in best[3].added_delay_s.items()},
                                  "saving_s": round(best[3].saving_s, 1), "gain_vs_solos": round(-neg_gain, 1)}
        for oid in sorted(orders, key=lambda x: (-orders[x].age_s, x)):
            if oid not in paired:
                trips.append((oid,))

        # ---- cost matrix over candidate riders x trips
        cand_riders = sorted({r for oid in orders for _, r, *_ in shortlist[oid]})
        for seq in trips:
            if len(seq) == 2:
                cand_riders = sorted(set(cand_riders) | {r for o in seq for _, r, *_ in shortlist[o]})
        lim = cfg["limits"]
        for seq in trips[lim["max_trips_in_match"]:]:  # fixed problem-size bound: these wait one more cycle
            for o in seq:
                res.waiting_reasons[o] = "outside_problem_size_bound"
        trips = trips[: lim["max_trips_in_match"]]
        cand_riders = cand_riders[: lim["max_riders_in_match"]] if len(cand_riders) > lim["max_riders_in_match"] \
            else cand_riders
        cell: dict[tuple[int, int], tuple] = {}
        for ti, seq in enumerate(trips):
            names = {r for o in seq for _, r, *_ in shortlist[o]}
            for ri, rid in enumerate(cand_riders):
                if rid not in names or any(rid in orders[o].excluded for o in seq):
                    continue
                r = riders[rid]
                calc, dec = evaluate(r, seq)
                if calc is None or not dec.allowed:
                    continue
                if len(seq) == 2:
                    solos = {o: evaluate(r, (o,))[0] for o in seq}
                    if any(s is None for s in solos.values()):
                        continue
                    pc = dp.check_pair(ctx, cfg, calc, solos, orders)
                    if not pc.ok:
                        continue
                sc, parts = dp.score(cfg, ctx, calc, orders, r, self.tentative)
                cell[(ri, ti)] = (sc, calc, dec, parts)
        best_completion = {}
        for (ri, ti), (_, calc, _, _) in cell.items():
            for o in trips[ti]:
                best_completion[o] = min(best_completion.get(o, INF), calc.completion[o])
        if getattr(ctx, "shortage", "NORMAL") in ("SHORTAGE", "CRITICAL"):  # Step 6 (v2) proposed priority
            wait = [sum(dp.wait_cost_shortage(cfg, ctx, orders[o], dp.urgent(cfg, ctx, orders[o], best_completion.get(o)),
                                              best_completion.get(o)) for o in seq) for seq in trips]
        else:
            wait = [sum(dp.wait_cost(cfg, orders[o], dp.urgent(cfg, ctx, orders[o], best_completion.get(o))) for o in seq)
                    for seq in trips]
        n_r, n_t = len(cand_riders), len(trips)
        method = "hungarian"
        pairs_rt: list[tuple[int, int]] = []
        if not feats["matching"] or n_r * n_t > lim["greedy_above_cells"]:
            method = "greedy"
            self.stats["greedy_cycles"] += 1
            pairs_rt = self._greedy(cell, trips, wait, n_r)
        elif cell:
            size = n_r + n_t
            m = np.full((size, size), INF)
            for (ri, ti), x in cell.items():
                m[ri, ti] = x[0]
            m[:n_r, n_t:] = 0.0  # a rider may stay unassigned this cycle
            for ti in range(n_t):
                m[n_r + ti, ti] = wait[ti]  # a trip may wait (never cheap: base + age + urgency)
            m[n_r:, n_t:] = 0.0
            rows, cols = linear_sum_assignment(m)
            pairs_rt = [(ri, ti) for ri, ti in zip(rows, cols) if ri < n_r and ti < n_t and m[ri, ti] < INF / 10]

        # ---- expansion: trips without a rider try further riders (safe only), oldest first
        used_r = {ri for ri, _ in pairs_rt}
        used_t = {ti for _, ti in pairs_rt}
        taken = {cand_riders[ri] for ri in used_r}
        extra = []
        for ti in sorted(set(range(n_t)) - used_t, key=lambda t: (-wait[t], trips[t])):
            seq = trips[ti]
            store = orders[seq[0]].store
            for r in by_store.get(store, []):
                if r.id in taken or any(r.id in orders[o].excluded for o in seq):
                    continue
                calc, dec = evaluate(r, seq)
                if calc is None or not dec.allowed:
                    continue
                if len(seq) == 2:
                    solos = {o: evaluate(r, (o,))[0] for o in seq}
                    if any(s is None for s in solos.values()) or not dp.check_pair(ctx, cfg, calc, solos, orders).ok:
                        continue
                sc, parts = dp.score(cfg, ctx, calc, orders, r, self.tentative)
                extra.append((r.id, ti, sc, calc, dec, parts))
                taken.add(r.id)
                self.stats["expansions"] += 1
                break

        matches = [(cand_riders[ri], ti, *cell[(ri, ti)]) for ri, ti in pairs_rt] + list(extra)
        new_tentative: dict[str, str] = {}
        for rid, ti, sc, calc, dec, parts in sorted(matches, key=lambda x: (trips[x[1]], x[0])):
            seq, r = trips[ti], riders[rid]
            for o in seq:
                if self.tentative.get(o) not in (None, rid):
                    self.stats["tentative_switches"] += 1
            if dp.release_due(cfg, calc, r, feats["just_in_time"]):
                expl = self._explain(ctx, v, seq, r, calc, dec, sc, parts, shortlist, rejected, pair_info, method,
                                     method != "hungarian")
                res.offers.append(Offer(rid, seq, calc, dec, expl))
                self.stats["offers"] += 1
                self.stats["pairs_offered"] += len(seq) == 2
            else:
                for o in seq:
                    new_tentative[o] = rid
                    res.waiting_reasons[o] = ("tentative_until_release" if r.idle else "tentative_rider_free_later")
        for oid in orders:
            if oid not in new_tentative and not any(oid in x.orders for x in res.offers):
                res.waiting_reasons.setdefault(oid, "no_safe_rider" if not shortlist[oid] else
                                               "riders_used_for_higher_value_trips")
        self.tentative = new_tentative
        res.stats = {"orders": len(orders), "riders": len(riders), "trips": n_t, "pairs": sum(len(t) == 2 for t in trips),
                     "matrix": [n_r, n_t], "method": method, "offers": len(res.offers)}
        return res

    # ------------------------------------------------------------ helpers
    def _reject(self, reason: str) -> None:
        self.stats["pairs_rejected"][reason] = self.stats["pairs_rejected"].get(reason, 0) + 1

    @staticmethod
    def _greedy(cell, trips, wait, n_r):
        """Deterministic greedy fallback: trips by priority (highest waiting cost first, then ids), each to its
        lowest-score SAFE rider. Same rules and checks as the optimal matcher; only the assignment is greedy."""
        out, used = [], set()
        for ti in sorted(range(len(trips)), key=lambda t: (-wait[t], trips[t])):
            options = [(round(cell[(ri, ti)][0], 6), ri) for ri in range(n_r) if (ri, ti) in cell and ri not in used]
            if options:
                ri = min(options)[1]
                used.add(ri)
                out.append((ri, ti))
        return out

    def _explain(self, ctx, v, seq, r, calc, dec, sc, parts, shortlist, rejected, pair_info, method, fallback) -> dict:
        keep = self.cfg["explanations"]["rejected_kept"]
        alts = []
        for o in seq:
            for s2, rid2, *_ in shortlist.get(o, [])[: keep + 1]:
                if rid2 != r.id and len(alts) < keep:
                    alts.append({"rider": rid2, "score": round(s2, 1), "reason": "higher score or used elsewhere"})
        rej = [x for o in seq for x in rejected.get(o, [])][:keep]
        return {
            "policy": self.name, "policy_version": self.cfg["policy_version"], "store": calc.store, "rider": r.id,
            "orders": list(seq), "batched": len(seq) == 2, "condition": ctx.condition,
            "predicted": {"rider_start_s": round(calc.start_s, 1), "arrive_store_s": round(calc.arrive_s, 1),
                          "bags_ready_s": round(calc.ready_s, 1), "leave_store_s": round(calc.leave_s, 1),
                          "completion_s": {o: round(t, 1) for o, t in calc.completion.items()},
                          "back_at_store_s": round(calc.end_s, 1)},
            "pair": pair_info.get(seq), "score": round(sc, 1), "score_parts": {k: round(x, 1) if isinstance(x, float)
                                                                               else x for k, x in parts.items()},
            "safety_guard": {"allowed": dec.allowed, "cautious_trip_s": round(dec.cautious_trip_s or 0, 1)},
            "rejected_riders": rej, "alternatives": alts, "matching": method, "fallback": fallback,
        }


class BaselineStoreChoicePolicy:
    """Ablation B: the frozen baseline dispatcher (longest idle, one order, immediate offer) with ONLY the new
    store choice. Delegates dispatch to the baseline policy unchanged."""
    cycle = False

    def __init__(self):
        from app.sim.policies import BaselinePolicy
        self._base = BaselinePolicy()
        self.name = "B-store-choice"
        self.store_policy = EarliestCompletionStoreSelection()

    def rank(self, v):
        return self._base.rank(v)

    def choose(self, v):
        return self._base.choose(v)


def make_policy(name: str, config_path: Path | None = None):
    """Named variants for ablation; all shared rules are unchanged."""
    variants = {
        "smart": {},
        "C-matching": {"just_in_time": False, "batching": False},
        "D-jit": {"batching": False},
        "smart-no-jit": {"just_in_time": False},
        "smart-no-batching": {"batching": False},
    }
    if name == "B-store-choice":
        return BaselineStoreChoicePolicy()
    step5 = {"P4-E": (None, True), "P4-A": ("historical_average", False), "P4-M": ("lightgbm", False),
             "P5": ("selected", True)}
    base_name, _, acc = name.partition("@")  # e.g. "P4-A@50" = standby acceptance 50 %
    if base_name in step5:  # Step 5: the frozen Step 4 method plus standby advice and/or the display-only customer ETA
        model, eta = step5[base_name]
        pol = SmartDispatchPolicy(load_smart_config(config_path), name=name)
        if model is not None:
            pol.standby = {"model": model, **({"acceptance": int(acc) / 100} if acc else {})}
        if eta:
            from app.ml.eta import EtaModel
            pol.eta_model = EtaModel.load()
        return pol
    if name not in variants:
        raise KeyError(name)
    return SmartDispatchPolicy(load_smart_config(config_path, **variants[name]), name=name)
