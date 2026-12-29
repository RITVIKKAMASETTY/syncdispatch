/** Per-order figures measured in the simulator (compare/README.md). Used by the calculator and the Dispatch Desk. */
export type Side = { avg: number; onTime: number; cost: number; eta: number; complete: number };
export const SCENARIOS: { id: string; label: string; hint: string; t: Side; h: Side }[] = [
  { id: "normal", label: "Normal evening", hint: "steady demand", t: { avg: 16.5, onTime: 74, cost: 103, eta: 5.8, complete: 98.8 }, h: { avg: 13.8, onTime: 93, cost: 90, eta: 0.9, complete: 99.8 } },
  { id: "peak", label: "Evening peak", hint: "the default benchmark", t: { avg: 20.0, onTime: 57, cost: 102, eta: 6.8, complete: 98.4 }, h: { avg: 16.5, onTime: 76, cost: 86, eta: 1.4, complete: 99.8 } },
  { id: "surge", label: "Surge", hint: "demand spike", t: { avg: 19.9, onTime: 58, cost: 104, eta: 6.7, complete: 98.8 }, h: { avg: 16.9, onTime: 75, cost: 88, eta: 1.7, complete: 99.6 } },
  { id: "rain", label: "Rain", hint: "slower roads, +50% orders", t: { avg: 33.6, onTime: 25, cost: 105, eta: 15.3, complete: 97.5 }, h: { avg: 27.2, onTime: 31, cost: 88, eta: 3.6, complete: 98.6 } },
  { id: "riders", label: "Rider shortage", hint: "half of one store offline", t: { avg: 24.8, onTime: 48, cost: 115, eta: 11.7, complete: 98.4 }, h: { avg: 19.2, onTime: 59, cost: 96, eta: 2.4, complete: 99.6 } },
  { id: "stockout", label: "Stock-out", hint: "top items run out", t: { avg: 23.4, onTime: 49, cost: 121, eta: 8.4, complete: 96.0 }, h: { avg: 17.1, onTime: 72, cost: 90, eta: 1.5, complete: 99.6 } },
  { id: "all", label: "All three", hint: "worst night", t: { avg: 41.0, onTime: 20, cost: 122, eta: 21.5, complete: 94.7 }, h: { avg: 31.7, onTime: 23, cost: 95, eta: 4.1, complete: 98.6 } },
];
