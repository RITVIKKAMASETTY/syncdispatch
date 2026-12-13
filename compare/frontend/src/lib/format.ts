export const mmss = (s: number) => {
  const sign = s < 0 ? "-" : "";
  s = Math.abs(Math.round(s));
  return `${sign}${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
export const clock = (s: number) => {
  // simulation starts at 19:00 (evening peak)
  const t = 19 * 3600 + Math.max(0, Math.round(s));
  const h = Math.floor(t / 3600) % 24, m = Math.floor((t % 3600) / 60), sec = t % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
};
export const min1 = (s: number) => (s / 60).toFixed(1);
export const inr = (v: number) => `₹${v.toFixed(0)}`;
export const pctDelta = (a: number, b: number, lowerBetter = true) => {
  if (!a) return 0;
  return lowerBetter ? ((a - b) / a) * 100 : ((b - a) / a) * 100;
};
