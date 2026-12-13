import { create } from "zustand";
import { persist } from "zustand/middleware";

interface CartState {
  items: Record<string, number>;
  location: { lat: number; lng: number } | null;
  add: (sku: string) => void;
  dec: (sku: string) => void;
  remove: (sku: string) => void;
  clear: () => void;
  fill: (items: Record<string, number>) => void;
  setLocation: (p: { lat: number; lng: number }) => void;
}

export const useCart = create<CartState>()(persist((set) => ({
  items: {},
  location: null,
  add: (sku) => set((s) => ({ items: { ...s.items, [sku]: Math.min(20, (s.items[sku] ?? 0) + 1) } })),
  dec: (sku) => set((s) => {
    const n = (s.items[sku] ?? 0) - 1;
    const items = { ...s.items };
    if (n <= 0) delete items[sku]; else items[sku] = n;
    return { items };
  }),
  remove: (sku) => set((s) => { const items = { ...s.items }; delete items[sku]; return { items }; }),
  clear: () => set({ items: {} }),
  fill: (items) => set({ items: { ...items } }),
  setLocation: (location) => set({ location }),
}), { name: "hs-cart" }));
