"""Dark-store picking: list-order walk (Traditional) vs shortest walk (HyperSpeed)."""
from __future__ import annotations

import itertools

from .world import (PACK_BASE_S, PACK_PER_ITEM_S, PACK_STATION, PICK_BASE_S, PICK_PER_UNIT_S, WALK_MPS,
                    shelf_xy, walk_m, walk_points)


def _route_len(seq: list[str]) -> float:
    pts = [PACK_STATION] + [shelf_xy(s) for s in seq] + [PACK_STATION]
    return sum(walk_m(a, b) for a, b in zip(pts, pts[1:]))


def shortest_sequence(skus: list[str]) -> list[str]:
    """Exact for baskets up to 7 lines; nearest neighbour + 2-opt above that."""
    uniq = list(dict.fromkeys(skus))
    if len(uniq) <= 7:
        return list(min(itertools.permutations(uniq), key=lambda p: _route_len(list(p))))
    seq, pos, left = [], PACK_STATION, set(uniq)
    while left:
        nxt = min(left, key=lambda s: walk_m(pos, shelf_xy(s)))
        seq.append(nxt); left.remove(nxt); pos = shelf_xy(nxt)
    improved = True
    while improved:
        improved = False
        for i in range(len(seq) - 1):
            for j in range(i + 1, len(seq)):
                cand = seq[:i] + seq[i:j + 1][::-1] + seq[j + 1:]
                if _route_len(cand) < _route_len(seq) - 1e-9:
                    seq, improved = cand, True
    return seq


def pick_plan(items: list[dict], optimise: bool) -> dict:
    skus = [i["sku"] for i in items]
    seq = shortest_sequence(skus) if optimise else list(dict.fromkeys(skus))
    stops = [PACK_STATION] + [shelf_xy(s) for s in seq] + [PACK_STATION]
    path: list[tuple[float, float]] = []
    for a, b in zip(stops, stops[1:]):
        seg = walk_points(a, b)
        path.extend(seg if not path else seg[1:])
    dist = _route_len(seq)
    units = sum(i["qty"] for i in items)
    pick_s = PICK_BASE_S + dist / WALK_MPS + PICK_PER_UNIT_S * units
    pack_s = PACK_BASE_S + PACK_PER_ITEM_S * units
    return {"sequence": seq, "path": [[round(x, 2), round(y, 2)] for x, y in path],
            "walk_m": round(dist, 1), "pick_s": round(pick_s, 1), "pack_s": round(pack_s, 1)}
