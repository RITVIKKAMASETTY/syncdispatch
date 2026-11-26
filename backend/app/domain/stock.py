"""Stock rules. available = on_hand - reserved."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StockLine:
    sku: str
    on_hand: int
    reserved: int

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved


def shortfalls(stock: dict[str, StockLine], wanted: dict[str, int]) -> dict[str, int]:
    """Return {sku: missing_qty} for every line the store cannot fill. Empty = can fill all."""
    out: dict[str, int] = {}
    for sku, qty in wanted.items():
        line = stock.get(sku)
        have = line.available if line else 0
        if have < qty:
            out[sku] = qty - max(have, 0)
    return out
