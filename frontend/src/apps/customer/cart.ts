// Cart state per demo customer, kept in localStorage.
import { useCallback, useEffect, useState } from "react";
import type { Product } from "../../shared/api/types";

export interface CartLine {
  sku: string;
  name: string;
  unit: string;
  category: string;
  price_paise: number;
  max: number;
  qty: number;
  substitute_sku?: string;
}

export interface CartState {
  lines: CartLine[];
  mode: "SUBSTITUTE" | "SEND_REST" | "CANCEL" | "ASK_ME";
  backup: "SEND_REST" | "CANCEL";
}

const EMPTY: CartState = { lines: [], mode: "SEND_REST", backup: "CANCEL" };

export function useCart(customerId: string) {
  const k = `hs.cart.${customerId}`;
  const [cart, setCart] = useState<CartState>(() => {
    try {
      return { ...EMPTY, ...(JSON.parse(localStorage.getItem(k) ?? "null") ?? {}) };
    } catch {
      return EMPTY;
    }
  });
  useEffect(() => localStorage.setItem(k, JSON.stringify(cart)), [k, cart]);

  const setQty = useCallback((p: Product | CartLine, qty: number) => {
    setCart((c) => {
      const max = "max_available" in p ? Math.min(20, p.max_available) : p.max;
      const q = Math.max(0, Math.min(max, qty));
      const others = c.lines.filter((l) => l.sku !== p.sku);
      if (q === 0) return { ...c, lines: others };
      const existing = c.lines.find((l) => l.sku === p.sku);
      const line: CartLine = existing
        ? { ...existing, qty: q }
        : { sku: p.sku, name: p.name, unit: p.unit, category: p.category, price_paise: p.price_paise, max, qty: q };
      return { ...c, lines: existing ? c.lines.map((l) => (l.sku === p.sku ? line : l)) : [...c.lines, line] };
    });
  }, []);

  const qtyOf = useCallback((sku: string) => cart.lines.find((l) => l.sku === sku)?.qty ?? 0, [cart.lines]);
  const total = cart.lines.reduce((s, l) => s + l.price_paise * l.qty, 0);
  const count = cart.lines.reduce((s, l) => s + l.qty, 0);

  return {
    cart,
    setCart,
    setQty,
    qtyOf,
    total,
    count,
    setMode: (mode: CartState["mode"]) => setCart((c) => ({ ...c, mode })),
    setBackup: (backup: CartState["backup"]) => setCart((c) => ({ ...c, backup })),
    setSubstitute: (sku: string, sub: string) =>
      setCart((c) => ({ ...c, lines: c.lines.map((l) => (l.sku === sku ? { ...l, substitute_sku: sub || undefined } : l)) })),
    clear: () => setCart((c) => ({ ...EMPTY, mode: c.mode, backup: c.backup })),
  };
}

export type Cart = ReturnType<typeof useCart>;
