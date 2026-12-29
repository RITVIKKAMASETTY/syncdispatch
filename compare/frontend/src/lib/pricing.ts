/**
 * Business model: one monthly price per store, lower for every store as a company adds stores.
 * Used by /bill, the landing-page calculator and the go-live plan so all show the same numbers.
 * Mirrored in mcp_server/syncdispatch_mcp/sim.py (quote_price): change both together.
 * Proposed prices, not tested with a customer.
 */

/** Our own monthly costs and the price at three company sizes, at ORDERS_PER_DAY orders a day per store. */
export const SIZES = [
  { stores: 50, cities: 1, team: 586_667, cloud: 43_576, price: 22_000 },
  { stores: 150, cities: 1, team: 1_400_000, cloud: 43_576, price: 17_500 },
  { stores: 500, cities: 2, team: 2_800_000, cloud: 87_152, price: 12_000 },
] as const;
export const SUPPORT_PER_STORE = 2617;
export const SALES_SHARE = 0.10;   // of revenue
/** DAM Capital estimate for Zepto, Jan–Mar 2026. */
export const ORDERS_PER_DAY = 2140;
export const GST = 0.18;
export const DAYS = 30;
export const PILOT_DAYS = 30, PILOT_STORES = 3;

/** Rider cost a store saves in a month at ORDERS_PER_DAY (simulator estimate, low and high). */
export const SAVING_PER_STORE = { low: 200_000, high: 400_000 } as const;

/** Full monthly cost, revenue and profit for one row of SIZES. */
export function economics(s: (typeof SIZES)[number]) {
  const revenue = s.stores * s.price;
  const support = s.stores * SUPPORT_PER_STORE;
  const sales = Math.round(revenue * SALES_SHARE);
  const cost = s.team + s.cloud + support + sales;
  return { ...s, revenue, support, sales, cost, costPerStore: cost / s.stores, profit: revenue - cost };
}

/**
 * Monthly price of each store for a company with `stores` stores. Flat up to the first size and from the
 * last one; in between it falls in a straight line, so adding a store never lowers the total bill.
 */
export function pricePerStore(stores: number): number {
  if (stores <= SIZES[0].stores) return SIZES[0].price;
  for (let i = 1; i < SIZES.length; i++) {
    const a = SIZES[i - 1], b = SIZES[i];
    if (stores <= b.stores) return Math.round(a.price - ((a.price - b.price) * (stores - a.stores)) / (b.stores - a.stores));
  }
  return SIZES[SIZES.length - 1].price;
}

/** Monthly fee for the whole company, before GST. */
export const storeFee = (stores: number) => stores * pricePerStore(stores);

/** Fee against the estimated rider-cost saving, which is scaled in proportion to orders. */
export function estimate(stores: number, perDay: number) {
  const price = pricePerStore(stores), fee = storeFee(stores);
  const scale = (stores * perDay) / ORDERS_PER_DAY;
  const low = SAVING_PER_STORE.low * scale, high = SAVING_PER_STORE.high * scale;
  return {
    orders: stores * perDay * DAYS, price, fee,
    saved: { low, high }, keep: { low: low - fee, high: high - fee },
    // orders a day per store at which even the low saving covers the fee
    breakEven: (price / SAVING_PER_STORE.low) * ORDERS_PER_DAY,
  };
}
