/**
 * The Dispatch Desk's brain: a built-in guide for business clients, not a generative model.
 * It reads a question, uses the client's own numbers, and answers only from the site's pricing,
 * measured figures and live simulator. Nothing is sent to an outside service.
 */
import { api, type ConditionCase } from "../api";
import { DAYS, GST, ORDERS_PER_DAY, PILOT_DAYS, PILOT_STORES, SIZES, economics, estimate, pricePerStore, storeFee } from "./pricing";
import { SCENARIOS } from "./scenarios";

export interface Profile { stores: number; perDay: number }
export interface Reply {
  text: string;
  stats?: { label: string; value: string }[];
  table?: { head: string[]; rows: string[][] };
  steps?: { title: string; when: string; detail: string }[];
  links?: { label: string; to: string }[];
  next?: string[];
}
export interface Answer extends Reply { topic: TopicId | null; profile: Profile }

export const TOPICS = [
  { id: "price", label: "Price", questions: ["What would we pay each month?", "Why is it cheaper with more stores?", "How many stores fit a budget of ₹10 lakh?", "Compare 50, 150 and 500 stores"] },
  { id: "value", label: "Value", questions: ["What would we save?", "How does it do in heavy rain?", "What happens in a rider shortage?", "Write a summary for my manager"] },
  { id: "rollout", label: "Go live", questions: ["How would a rollout work?", "What does the free pilot include?", "How do I set up my stores?"] },
  { id: "connect", label: "Connect", questions: ["How does it connect to our system?", "What if your service is down?", "What data do you need from us?"] },
  { id: "ops", label: "Tomorrow", questions: ["How many riders do we need tomorrow?", "Which items could run out tomorrow?"] },
  { id: "trust", label: "Limits", questions: ["What is not built yet?", "Are these numbers from real customers?", "Can we cancel?"] },
] as const;
export type TopicId = (typeof TOPICS)[number]["id"];
export const ALL_QUESTIONS: string[] = TOPICS.flatMap((t) => [...t.questions]);

const n = (v: number) => Math.round(v).toLocaleString("en-IN");
const rs = (v: number) => `₹${n(v)}`;
export const big = (v: number) => {
  const a = Math.abs(v), s = v < 0 ? "−" : "";
  if (a >= 1e7) return `${s}₹${(a / 1e7).toFixed(2)} Cr`;
  if (a >= 1e5) return `${s}₹${(a / 1e5).toFixed(2)} L`;
  return `${s}${rs(a)}`;
};
export const LIMITS = { stores: 5000, perDay: 20000 };
const clamp = (v: number, hi: number) => Math.min(hi, Math.max(1, Math.round(v)));

const UNIT: Record<string, number> = { k: 1e3, thousand: 1e3, l: 1e5, lakh: 1e5, lakhs: 1e5, lac: 1e5, cr: 1e7, crore: 1e7, crores: 1e7 };
const NUM = String.raw`(\d+(?:\.\d+)?)\s*(k|thousand|lakhs?|lac|l|crores?|cr)?\b`;
const val = (m: RegExpMatchArray) => Number(m[1]) * (UNIT[m[2] ?? ""] ?? 1);

/** Numbers the client mentioned, so later answers use them. */
export function readNumbers(question: string): { stores?: number; perDay?: number; budget?: number; sizes: number[] } {
  const q = question.toLowerCase().replace(/(\d),(?=\d)/g, "$1");
  const out: { stores?: number; perDay?: number; budget?: number; sizes: number[] } = { sizes: [] };
  const budget = q.match(new RegExp(String.raw`(?:budget|afford|spend)\D{0,20}?${NUM}`)) ?? q.match(new RegExp(`(?:₹|rs\\.? ?)${NUM}`));
  if (budget) out.budget = val(budget);
  const perDay = q.match(new RegExp(`${NUM}\\s*orders?`));
  if (perDay) out.perDay = clamp(val(perDay), LIMITS.perDay);
  const stores = q.match(new RegExp(`${NUM}\\s*(?:dark\\s*)?(?:stores?|outlets?|shops?)`));
  if (stores) out.stores = clamp(val(stores), LIMITS.stores);
  const list = q.match(/((?:\d+\s*(?:,|and|vs\.?|or)\s*)+\d+)\s*stores?/);
  if (list) out.sizes = list[1].split(/\D+/).filter(Boolean).map((x) => clamp(Number(x), LIMITS.stores)).slice(0, 5);
  return out;
}

/** Most stores whose monthly fee (before GST) fits the budget. The fee never falls as stores are added. */
export function storesForBudget(budget: number) {
  let lo = 0, hi = 100_000;
  while (lo < hi) { const m = Math.ceil((lo + hi) / 2); if (storeFee(m) <= budget) lo = m; else hi = m - 1; }
  return lo;
}

type Ctx = { p: Profile; q: string; budget?: number; sizes: number[] };
type Intent = { id: string; topic: TopicId; match: [RegExp, number][]; run: (c: Ctx) => Reply | Promise<Reply> };

const priceTable = (sizes: number[]) => ({
  head: ["Stores", "Per store", "Monthly fee"],
  rows: sizes.map((s) => [n(s), rs(pricePerStore(s)), big(storeFee(s))]),
});

async function condition(kind: ConditionCase, id: string): Promise<Reply> {
  const links = [{ label: "See it side by side", to: "/conditions" }];
  try {
    const c = await api.condition(kind, 42);
    const t = c.policies.TRADITIONAL.window, h = c.policies.HYPERSPEED.window;
    return {
      text: `I just ran "${c.label}" in the simulator: the same ${n(t.orders)} orders through a rule-based traditional system and through SyncDispatch. This is one simulated run, not field data.`,
      table: {
        head: ["Measure", "Traditional", "SyncDispatch"],
        rows: [["Average delivery", `${t.avgMin.toFixed(1)} min`, `${h.avgMin.toFixed(1)} min`], ["On time", `${Math.round(t.onTimePct)}%`, `${Math.round(h.onTimePct)}%`],
          ["Late orders", n(t.late), n(h.late)], ["Arrival promise off by", `${t.etaErrMin.toFixed(1)} min`, `${h.etaErrMin.toFixed(1)} min`]],
      },
      links, next: ["What would we save?", "How does it do in heavy rain?", "What happens in a rider shortage?"].filter((x) => !x.toLowerCase().includes(kind)),
    };
  } catch {
    const s = SCENARIOS.find((x) => x.id === id)!;
    return {
      text: `The live simulator did not answer, so these are the saved averages for "${s.label}" (5 simulated runs).`,
      table: { head: ["Measure", "Traditional", "SyncDispatch"], rows: [["Average delivery", `${s.t.avg} min`, `${s.h.avg} min`], ["On time", `${s.t.onTime}%`, `${s.h.onTime}%`], ["Delivery cost per order", `₹${s.t.cost}`, `₹${s.h.cost}`]] },
      links,
    };
  }
}

const INTENTS: Intent[] = [
  { id: "budget", topic: "price", match: [[/budget|afford|how many stores/, 6]], run: ({ budget, p }) => {
    if (!budget) return { text: "Tell me your monthly budget before GST, for example “a budget of ₹10 lakh”.", next: ["How many stores fit a budget of ₹10 lakh?"] };
    const s = storesForBudget(budget);
    if (!s) return { text: `${big(budget)} is below the price of one store, ${rs(pricePerStore(1))} a month. The ${PILOT_DAYS}-day pilot on up to ${PILOT_STORES} stores is free.` };
    return { text: `${big(budget)} a month covers up to ${n(s)} stores, before GST.`,
      stats: [{ label: "Stores covered", value: n(s) }, { label: "Price per store", value: rs(pricePerStore(s)) }, { label: "Fee with GST", value: big(storeFee(s) * (1 + GST)) }],
      next: ["What would we save?", `Your current size is ${n(p.stores)} stores. What would we pay each month?`].slice(0, 1), links: [{ label: "Open pricing", to: "/bill" }] };
  } },
  { id: "compare", topic: "price", match: [[/compare .*stores|\bvs\b.*stores|tiers?|price list|all plans/, 6]], run: ({ sizes }) => ({
    text: "One price per store, and it falls for every store as you grow. Before 18% GST:",
    table: priceTable(sizes.length > 1 ? sizes : SIZES.map((s) => s.stores)), next: ["Why is it cheaper with more stores?"], links: [{ label: "Open pricing", to: "/bill" }] }) },
  { id: "whyCheaper", topic: "price", match: [[/why.*(cheap|fall|lower|discount)|your cost|cost.*you|margin|profit/, 7]], run: () => ({
    text: "Our team and servers are shared, so each extra store costs us less. Our costs per month:",
    table: { head: ["Stores", "Our cost per store", "Your price"], rows: SIZES.map(economics).map((e) => [n(e.stores), rs(e.costPerStore), rs(e.price)]) },
    links: [{ label: "Full cost table", to: "/bill" }], next: ["What would we pay each month?"] }) },
  { id: "savings", topic: "value", match: [[/sav(e|ing)|roi|return|worth|payback|benefit|pay ?off/, 5]], run: ({ p }) => {
    const e = estimate(p.stores, p.perDay);
    return { text: `For ${n(p.stores)} stores at ${n(p.perDay)} orders a day each, this is the monthly estimate. It comes from the simulator, so the pilot is what measures your real figure.`,
      stats: [{ label: "Rider cost saved", value: `${big(e.saved.low)} to ${big(e.saved.high)}` }, { label: "Our fee", value: big(e.fee) }, { label: "You keep", value: `${big(e.keep.low)} to ${big(e.keep.high)}` }],
      next: ["Write a summary for my manager", "What does the free pilot include?"], links: [{ label: "Adjust on the pricing page", to: "/bill" }] };
  } },
  { id: "price", topic: "price", match: [[/price|pricing|pay\b|cost|fee|charge|quote|how much|per month|monthly|yearly|annual|gst/, 4]], run: ({ p, q }) => {
    const fee = storeFee(p.stores), year = /year|annual/.test(q);
    return { text: `For ${n(p.stores)} stores the price is ${rs(pricePerStore(p.stores))} per store a month, with unlimited orders and no setup fee. These are proposed prices.`,
      stats: [{ label: year ? "A year, before GST" : "A month, before GST", value: big(fee * (year ? 12 : 1)) }, { label: "With 18% GST", value: big(fee * (year ? 12 : 1) * (1 + GST)) }, { label: "Per order", value: `₹${(fee / (p.stores * p.perDay * DAYS)).toFixed(2)}` }],
      next: ["What would we save?", "Compare 50, 150 and 500 stores"], links: [{ label: "Sample invoice", to: "/bill" }] };
  } },
  { id: "rain", topic: "value", match: [[/rain|monsoon|weather/, 8]], run: () => condition("rain", "rain") },
  { id: "riders", topic: "value", match: [[/rider shortage|short.*riders|riders?.*(short|offline|absent|leave)/, 9]], run: () => condition("riders", "riders") },
  { id: "rush", topic: "value", match: [[/rush|peak|surge|busy|festival/, 7]], run: () => condition("rush", "peak") },
  { id: "stockoutSim", topic: "value", match: [[/stock ?-?outs?\b|out of stock/, 7]], run: () => condition("stockout", "stockout") },
  { id: "summary", topic: "value", match: [[/summar|proposal|brief|email|manager|boss|one.?pager/, 9]], run: ({ p }) => {
    const e = estimate(p.stores, p.perDay);
    return { text: `SyncDispatch for our ${n(p.stores)} dark stores (${n(p.perDay)} orders a day each)\n\nWhat it does: decides the store, picking order, batch, rider and arrival time for each order. Our apps, payments and riders stay as they are.\n\nPrice (proposed): ${rs(pricePerStore(p.stores))} per store a month, ${big(e.fee)} in total before 18% GST.\nEstimated rider cost saved: ${big(e.saved.low)} to ${big(e.saved.high)} a month.\n\nNext step: a free ${PILOT_DAYS}-day pilot on up to ${PILOT_STORES} stores, which measures the real saving.\n\nCaveat: the savings are simulator estimates, not results from a customer.`,
      next: ["How would a rollout work?"] };
  } },
  { id: "rollout", topic: "rollout", match: [[/roll ?out|timeline|go.?live|how long|onboard|implement|phases?/, 6]], run: ({ p }) => {
    const rest = Math.max(0, p.stores - PILOT_STORES);
    return { text: rest ? `A free pilot first, then your other ${n(rest)} stores at about 5 a week, roughly ${n(Math.ceil(rest / 5))} weeks.` : "All your stores fit inside the free pilot.",
      steps: [{ title: "Shadow", when: "Week 1", detail: "SyncDispatch decides alongside you; your rules still run." }, { title: "Advisory", when: "Week 2", detail: "Staff see suggestions and can accept or override." },
        { title: "Autopilot", when: "Weeks 3–4", detail: "Picking and ETA first, then store choice and riders." }, ...(rest ? [{ title: "Roll out", when: "After day 30", detail: "About 5 stores a week, each with one shadow day." }] : [])],
      links: [{ label: "Get a dated plan", to: "/setup" }], next: ["How do I set up my stores?"] };
  } },
  { id: "pilot", topic: "rollout", match: [[/pilot|trial|free|try/, 7]], run: () => ({
    text: `The pilot is free: ${PILOT_DAYS} days on up to ${PILOT_STORES} stores. It runs beside your current system and ends with your measured saving per order. Some hours stay on your own rules so the two can be compared fairly.`,
    links: [{ label: "Plan a pilot", to: "/setup" }], next: ["How would a rollout work?", "Can we cancel?"] }) },
  { id: "setup", topic: "rollout", match: [[/set ?up|sign ?up|register|get started|start|add (my|our)? ?stores|csv|catalog/, 5]], run: () => ({
    text: "Set up takes five steps, saved as you go. At the end you have an API key that runs on your own stores, products and shelves.",
    steps: [["Stores", "Pin them on a map or paste a spreadsheet."], ["Catalogue", "Import your products as CSV."], ["Store layout", "Enter aisles, bays and the packing desk."], ["Connect", "Send a test order."], ["Go-live plan", "Get dated pilot phases."]].map(([title, detail], i) => ({ title, detail, when: `Step ${i + 1}` })),
    links: [{ label: "Start set up", to: "/setup" }] }) },
  { id: "down", topic: "connect", match: [[/down\b|outage|offline|fail|fallback|fail.?over|uptime|sla|crash/, 8]], run: () => ({
    text: "If SyncDispatch does not answer in time, your own rules take over, so orders keep moving. During rollout each store can also be switched back to its old rules with one setting. No uptime guarantee is published yet.",
    next: ["How does it connect to our system?"] }) },
  { id: "data", topic: "connect", match: [[/data|privacy|secur|personal|share with|need from/, 7]], run: () => ({
    text: "Each decision needs the order (items and drop point), your stores, catalogue and shelf layout, and rider numbers. Today stock is simulated and riders and pickers are the numbers you enter; live stock and rider GPS feeds are planned. A full security review is pilot work, so ask for it before sharing customer data.",
    links: [{ label: "See the API", to: "/integrate" }], next: ["What is not built yet?"] }) },
  { id: "api", topic: "connect", match: [[/api|integrat|connect|webhook|erp|system|developer|code/, 5]], run: () => ({
    text: "Your order system makes one call per order: POST /api/v1/decide. It returns the store, pick list in walking order, batch, rider, route and arrival time. Your own apps carry those out, so checkout, payments and inventory do not change.",
    links: [{ label: "Try the API", to: "/integrate" }, { label: "Get an API key", to: "/setup" }], next: ["What if your service is down?", "What data do you need from us?"] }) },
  { id: "staff", topic: "ops", match: [[/riders?.*(need|tomorrow)|staff|picker|shift|forecast|tomorrow/, 6]], run: async ({ q }) => {
    const d = await api.plan(/rain/.test(q) ? "evening" : "none");
    const peak = d.hours.find((h) => h.hour === d.peakHour)!;
    return { text: `From the demo city's forecast for ${d.weekday} (synthetic history, not your stores). The busiest hour starts at ${d.peakHour}:00.`,
      stats: [{ label: "Orders that day", value: n(d.totals.orders) }, { label: "Riders at peak", value: n(peak.riders) }, { label: "Pickers at peak", value: n(peak.pickers) }],
      table: { head: ["Store", "Orders", "Riders", "Pickers"], rows: peak.stores.map((s) => [d.stores.find((x) => x.id === s.store)?.name ?? s.store, n(s.orders), n(s.riders), n(s.pickers)]) },
      links: [{ label: "Plan tomorrow", to: "/plan" }], next: ["Which items could run out tomorrow?"] };
  } },
  { id: "stock", topic: "ops", match: [[/items?.*run out|run out|restock|inventory plan|stock plan/, 8]], run: () => ({
    text: "The stock page forecasts tomorrow evening's demand for every item in each demo store, shows what would run short and suggests van moves between stores.",
    links: [{ label: "Open the stock plan", to: "/plan/stock" }], next: ["How many riders do we need tomorrow?"] }) },
  { id: "limits", topic: "trust", match: [[/not built|limit|missing|can'?t|cannot|roadmap|planned|drawback|weakness/, 8]], run: () => ({
    text: "Planned, not built: live stock feeds, rider GPS and webhooks. Stock is still simulated and staff numbers are entered per store. It has run on real Bengaluru roads with synthetic orders, and no customer has used it or tested the prices.",
    next: ["Are these numbers from real customers?"] }) },
  { id: "real", topic: "trust", match: [[/real|proof|evidence|customer|actual|accura|trust|source|simulat/, 4]], run: () => ({
    text: `No. Delivery results come from our simulator. Savings per store are a simulator estimate, and ${n(ORDERS_PER_DAY)} orders a day per store is DAM Capital's estimate for Zepto (Jan–Mar 2026). The traditional system we compare against is a simple rule-based baseline, not any company's real system.`,
    links: [{ label: "Watch the comparison", to: "/conditions" }], next: ["What does the free pilot include?"] }) },
  { id: "cancel", topic: "trust", match: [[/cancel|contract|lock.?in|refund|notice|terms/, 8]], run: () => ({
    text: "The proposal is month to month: you can cancel at the end of any month, and the pilot is free. Final terms would be agreed in a contract.", next: ["What does the free pilot include?"] }) },
  { id: "hello", topic: "value", match: [[/^\s*(hi|hello|hey|help|what can you do)\b/, 3]], run: () => ({
    text: "Hello. Tell me your number of stores and daily orders, then ask about price, savings, rollout or your system. You can also pick a topic above.", next: ["What would we pay each month?", "What would we save?", "How would a rollout work?"] }) },
];

/** Answer one question. `last` is the previous topic, so "what about 300 stores?" still makes sense. */
export async function ask(question: string, profile: Profile, last: TopicId | null): Promise<Answer> {
  const q = question.toLowerCase();
  const found = readNumbers(question);
  const bare = q.match(/^\s*(?:and |what about |how about |for )?(\d[\d,]*)\s*\??\s*$/);
  if (bare) found.stores = clamp(Number(bare[1].replace(/,/g, "")), LIMITS.stores);
  const p: Profile = { stores: found.sizes.length > 1 ? profile.stores : found.stores ?? profile.stores, perDay: found.perDay ?? profile.perDay };
  let best: Intent | undefined, score = 0;
  for (const i of INTENTS) {
    const s = i.match.reduce((a, [re, w]) => a + (re.test(q) ? w : 0), 0);
    if (s > score) { best = i; score = s; }
  }
  if (!best && (found.stores || found.perDay)) best = INTENTS.find((i) => i.id === (last === "value" ? "savings" : "price"));
  if (!best) return { topic: null, profile: p, text: "I don't have an answer for that. I cover price, savings, rollout, connecting your system, tomorrow's staffing and what is not built yet.", next: ["What would we pay each month?", "How does it connect to our system?", "What is not built yet?"] };
  try {
    return { ...(await best.run({ p, q, budget: found.budget, sizes: found.sizes })), topic: best.topic, profile: p };
  } catch {
    return { topic: best.topic, profile: p, text: "I couldn't reach the simulator just now. Please try again in a moment." };
  }
}

/** Plain text of a reply, for the copy button. */
export const asText = (r: Reply) => [r.text,
  ...(r.stats ?? []).map((s) => `${s.label}: ${s.value}`),
  ...(r.table ? [r.table.head, ...r.table.rows].map((row) => row.join(" | ")) : []),
  ...(r.steps ?? []).map((s) => `${s.when} - ${s.title}: ${s.detail}`)].join("\n");
