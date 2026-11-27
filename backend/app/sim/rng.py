"""Seeded random streams keyed by (scenario seed, purpose, stable entity id).

SHA-256 of the key gives the stream seed: never Python's hash() (salted per process), never shared state.
A policy's choices cannot change the values any other order or road leg receives, because every draw
comes from its own key.
"""
from __future__ import annotations

import hashlib
import math
import random


def key_int(*parts) -> int:
    return int.from_bytes(hashlib.sha256("|".join(str(p) for p in parts).encode()).digest()[:8], "big")


def stream(seed: int, purpose: str, key="") -> random.Random:
    return random.Random(key_int(seed, purpose, key))


def clipped_lognormal(r: random.Random, sigma: float, lo: float, hi: float) -> float:
    """Median 1.0 log-normal, clipped to [lo, hi]."""
    return min(hi, max(lo, math.exp(r.gauss(0.0, sigma))))


def weighted_choice(r: random.Random, items: list, weights: list[float]):
    total = sum(weights)
    x = r.random() * total
    acc = 0.0
    for it, w in zip(items, weights):
        acc += w
        if x < acc:
            return it
    return items[-1]
