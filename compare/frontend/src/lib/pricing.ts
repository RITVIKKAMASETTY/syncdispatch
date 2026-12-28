/**
 * Proposed prices (not tested with a customer) and the measured savings they are compared with.
 * Used by /bill and the landing-page calculator so both always show the same numbers.
 */

/** Measured delivery cost per order, Traditional → SyncDispatch (compare/README.md: clustered customers,
 * 40 riders, average of 5 seeds). No saving was measured for quiet hours, so they count as zero. */
export const SAVING_PER_ORDER = {
  rush: { before: 102, after: 86 },     // evening peak
  normal: { before: 103, after: 90 },   // normal evening
  quiet: { before: 0, after: 0 },       // "Quiet evening": both systems look alike
} as const;
export const saving = (k: keyof typeof SAVING_PER_ORDER) => SAVING_PER_ORDER[k].before - SAVING_PER_ORDER[k].after;

/** Per-store plan: graduated like tax slabs, so adding a store never raises the price of the others. */
export const STORE_TIERS = [
  { upTo: 10, price: 15000 },
  { upTo: 50, price: 12500 },
  { upTo: Infinity, price: 10000 },
] as const;
/** Pay-from-savings plan: this share of the saving measured against hours kept on your old system. */
export const SAVINGS_SHARE = 0.25;
export const GST = 0.18;
export const DAYS = 30;
export const PILOT_DAYS = 30, PILOT_STORES = 3;

/** Monthly per-store fee for `stores` stores, split into tier lines. */
export function storeFee(stores: number) {
  const lines: { from: number; to: number; count: number; price: number; amount: number }[] = [];
  let prev = 0;
  for (const t of STORE_TIERS) {
    const count = Math.max(0, Math.min(stores, t.upTo) - prev);
    if (count > 0) lines.push({ from: prev + 1, to: prev + count, count, price: t.price, amount: count * t.price });
    prev = t.upTo;
    if (stores <= prev) break;
  }
  return { total: lines.reduce((s, l) => s + l.amount, 0), lines };
}

export interface Mix { rush: number; quiet: number }   // shares of orders, 0..1; normal is the rest

/** Average saving per order for a day split into rush, normal and quiet hours. */
export const blendedSaving = (m: Mix) => m.rush * saving("rush") + (1 - m.rush - m.quiet) * saving("normal") + m.quiet * saving("quiet");

export function estimate(stores: number, perDay: number, mix: Mix) {
  const orders = stores * perDay * DAYS;
  const perOrder = blendedSaving(mix);
  const saved = orders * perOrder;
  const perStore = storeFee(stores).total;
  const share = saved * SAVINGS_SHARE;
  const best: "store" | "share" = perStore <= share ? "store" : "share";
  // orders a day per store at which the per-store plan costs the same as the savings plan
  const crossover = perOrder > 0 ? perStore / stores / (perOrder * SAVINGS_SHARE * DAYS) : Infinity;
  // orders a day per store at which the per-store fee is paid back by the saving
  const breakEven = perOrder > 0 ? perStore / stores / (perOrder * DAYS) : Infinity;
  return { orders, perOrder, saved, perStore, share, best, crossover, breakEven };
}
