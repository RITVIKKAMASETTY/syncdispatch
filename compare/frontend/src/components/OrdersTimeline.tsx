import type { Run } from "../types";
import { HS, TR } from "../theme";
import { clock } from "../lib/format";

const COLS = 12;
const hhmm = (s: number) => clock(s).slice(0, 5);

/**
 * "Orders tonight": one row per order, a yellow bar for Traditional and a blue bar for SyncDispatch, each from
 * the moment the order was placed to the moment it reached the door. Bars grow with playback; striped bands are disruptions.
 */
export default function OrdersTimeline({ run, t, start, end, onOpen }: { run: Run; t: number; start: number; end: number; onOpen?: (id: string) => void }) {
  const span = Math.max(1, end - start);
  const x = (s: number) => `${(100 * (Math.min(end, Math.max(start, s)) - start)) / span}%`;
  const w = (a: number, b: number) => `${(100 * Math.max(0, Math.min(end, b) - Math.max(start, a))) / span}%`;
  const judge = run.orders.find((o) => o.judge);
  const others = run.orders.filter((o) => !o.judge)
    .sort((a, b) => Math.abs(a.created_t - (judge?.created_t ?? start)) - Math.abs(b.created_t - (judge?.created_t ?? start)))
    .slice(0, judge ? 7 : 8).sort((a, b) => a.created_t - b.created_t);
  const rows = judge ? [judge, ...others] : others;
  const T = run.policies.TRADITIONAL.orders, H = run.policies.HYPERSPEED.orders;
  const ticks = Array.from({ length: COLS }, (_, i) => start + (i * span) / COLS);
  const nowCol = Math.min(COLS - 1, Math.floor(((t - start) / span) * COLS));

  const bar = (created: number, done: number | null, color: string, text: string, label: string) => {
    if (t < created) return null;
    const stop = done !== null && done <= t ? done : t;
    const fin = done !== null && done <= t;
    return (
      <div className="absolute flex h-[16px] items-center overflow-hidden rounded-[7px] px-2 text-[11px] font-medium whitespace-nowrap transition-[width] duration-300"
        style={{ left: x(created), width: w(created, stop), background: color, color: text, minWidth: 6 }} title={label}>
        {fin && `${((done! - created) / 60).toFixed(1)} min`}
      </div>
    );
  };

  return (
    <div className="card p-5">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
        <div>
          <p className="text-xl font-semibold tracking-tight">Orders tonight</p>
          <p className="text-xs text-fg/50">Placed → at the door, for your order and the orders around it. The bar grows while the order is open.</p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-fg/60">
          <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px]" style={{ background: TR }} />Traditional</span>
          <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px]" style={{ background: HS }} />SyncDispatch</span>
          {!!run.disruptions?.length && <span className="flex items-center gap-1.5"><i className="h-2.5 w-2.5 rounded-[3px] bg-[repeating-linear-gradient(45deg,#cdd1d8_0_3px,#eceef1_3px_6px)]" />Disruption</span>}
        </div>
      </div>
      <div className="overflow-x-auto">
        <div className="min-w-[760px]">
          <div className="grid grid-cols-[150px_1fr] items-center gap-2 pb-2">
            <span />
            <div className="grid gap-1.5" style={{ gridTemplateColumns: `repeat(${COLS}, minmax(0,1fr))` }}>
              {ticks.map((s, i) => (
                <span key={i} className={`rounded-full py-1 text-center text-[11px] font-medium ${i === nowCol ? "bg-hs text-white" : "text-fg/60"}`}>{hhmm(s)}</span>
              ))}
            </div>
          </div>
          <div className="space-y-1.5">
            {rows.map((o) => (
              <div key={o.id} className="grid grid-cols-[150px_1fr] items-center gap-2">
                <button onClick={() => onOpen?.(o.id)} className={`truncate text-left text-sm ${o.judge ? "font-semibold" : "text-fg/70"}`}>
                  {o.judge && <span className="mr-1.5 inline-block h-2 w-2 rounded-full bg-[#7c4dff]" />}{o.judge ? "Your order" : o.id}
                  <span className="block text-[11px] font-normal text-fg/60">{o.zone} · {hhmm(o.created_t)}</span>
                </button>
                <div className="relative h-[40px]">
                  <div className="absolute inset-0 grid gap-1.5" style={{ gridTemplateColumns: `repeat(${COLS}, minmax(0,1fr))` }}>
                    {ticks.map((_, i) => <span key={i} className="rounded-[10px] border border-[#e6e8ec] bg-white" />)}
                  </div>
                  {(run.disruptions ?? []).map((d, i) => (
                    <span key={i} title={d.label} className="absolute inset-y-0 rounded-[10px] bg-[repeating-linear-gradient(45deg,rgba(208,212,219,.55)_0_6px,transparent_6px_12px)]"
                      style={{ left: x(d.t0), width: w(d.t0, d.t1) }} />
                  ))}
                  <div className="absolute inset-x-0 top-[3px] h-[16px]">{bar(o.created_t, T[o.id]?.delivered_t ?? null, TR, "#17191e", `Traditional · ${o.id}`)}</div>
                  <div className="absolute inset-x-0 bottom-[3px] h-[16px]">{bar(o.created_t, H[o.id]?.delivered_t ?? null, HS, "#ffffff", `SyncDispatch · ${o.id}`)}</div>
                  <span className="absolute inset-y-[-3px] w-[2px] rounded-full bg-hs" style={{ left: x(t) }} />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
