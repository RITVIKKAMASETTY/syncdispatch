"""Dark-store picking: list-order walk (Traditional) vs shortest walk (HyperSpeed).

Walks are measured on the store's own floor layout (world.Layout): the demo store format,
or a company's format from its setup.
"""
from __future__ import annotations

import itertools

from .world import (PACK_BASE_S, PACK_PER_ITEM_S, PICK_BASE_S, PICK_PER_UNIT_S, WALK_MPS, W, Layout, walk_m,
                    walk_points)


def _route_len(seq: list[str], L: Layout) -> float:
    pts = [L.pack] + [L.shelf(s) for s in seq] + [L.pack]
    return sum(walk_m(a, b, L) for a, b in zip(pts, pts[1:]))


def shortest_sequence(skus: list[str], L: Layout | None = None) -> list[str]:
    """Exact for baskets up to 7 lines; nearest neighbour + 2-opt above that."""
    L = L or W.layout_for()
    uniq = list(dict.fromkeys(skus))
    if len(uniq) <= 7:
        return list(min(itertools.permutations(uniq), key=lambda p: _route_len(list(p), L)))
    seq, pos, left = [], L.pack, set(uniq)
    while left:
        nxt = min(left, key=lambda s: walk_m(pos, L.shelf(s), L))
        seq.append(nxt); left.remove(nxt); pos = L.shelf(nxt)
    improved = True
    while improved:
        improved = False
        for i in range(len(seq) - 1):
            for j in range(i + 1, len(seq)):
                cand = seq[:i] + seq[i:j + 1][::-1] + seq[j + 1:]
                if _route_len(cand, L) < _route_len(seq, L) - 1e-9:
                    seq, improved = cand, True
    return seq


def pick_plan(items: list[dict], optimise: bool, store: str | None = None, layout: Layout | None = None) -> dict:
    """Pick list for `items` at `store` (its format's layout), or on an explicit `layout`."""
    L = layout or W.layout_for(store)
    skus = [i["sku"] for i in items]
    seq = shortest_sequence(skus, L) if optimise else list(dict.fromkeys(skus))
    stops = [L.pack] + [L.shelf(s) for s in seq] + [L.pack]
    path: list[tuple[float, float]] = []
    for a, b in zip(stops, stops[1:]):
        seg = walk_points(a, b, L)
        path.extend(seg if not path else seg[1:])
    dist = _route_len(seq, L)
    units = sum(i["qty"] for i in items)
    pick_s = PICK_BASE_S + dist / WALK_MPS + PICK_PER_UNIT_S * units
    pack_s = PACK_BASE_S + PACK_PER_ITEM_S * units
    return {"sequence": seq, "path": [[round(x, 2), round(y, 2)] for x, y in path],
            "walk_m": round(dist, 1), "pick_s": round(pick_s, 1), "pack_s": round(pack_s, 1)}
