import { useMemo, useState } from "react";
import { Check, Circle, Printer } from "lucide-react";
import { Link } from "react-router";
import { PILOT_DAYS, PILOT_STORES, pricePerStore, storeFee } from "../../lib/pricing";
import type { Check as C, WorkspaceIn, WorkspaceView } from "../../lib/workspace";

const rs = (v: number) => `₹${Math.round(v).toLocaleString("en-IN")}`;
const day = (d: Date) => d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const add = (d: Date, n: number) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
function nextMonday(from = new Date()) { const d = new Date(from); d.setHours(0, 0, 0, 0); d.setDate(d.getDate() + ((8 - d.getDay()) % 7 || 7)); return d; }
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export default function PlanStep({ draft, view, tested }: { draft: WorkspaceIn; view: WorkspaceView; tested: boolean }) {
  const stores = view.workspace.stores;
  const [start, setStart] = useState(() => iso(nextMonday()));
  const [pilot, setPilot] = useState<string[]>(() => stores.slice(0, PILOT_STORES).map((s) => s.id!));
  const begin = useMemo(() => new Date(`${start}T00:00:00`), [start]);
  const chosen = stores.filter((s) => pilot.includes(s.id!));
  const rest = stores.length - chosen.length;
  const pace = 5;                                                  // stores switched on per week after the pilot
  const rollWeeks = Math.ceil(rest / pace);
  const fee = storeFee(stores.length);

  const checks: C[] = [
    ...view.checks,
    { id: "test", ok: tested, label: "Test order sent", detail: tested ? "Decisions came back for your stores" : "Send one in Connect" },
  ];
  const ready = checks.every((c) => c.ok);
  const toggle = (id: string) => setPilot((p) => (p.includes(id) ? p.filter((x) => x !== id) : p.length < PILOT_STORES ? [...p, id] : p));

  const phases = [
    { w: 0, len: 7, name: "Shadow", who: "Your engineers", what: `Your order system calls SyncDispatch for every order at ${names(chosen)}, and keeps using its own rules. Each day you see both: cost per order, on-time rate, walk metres.` },
    { w: 1, len: 7, name: "Advisory", who: "Store leads", what: "Pickers see SyncDispatch's walking order and store leads see its rider suggestion. They can follow it or not; we measure both." },
    { w: 2, len: 7, name: "Autopilot: picking and ETA", who: "Pickers, checkout", what: "Pick lists follow SyncDispatch's route, and checkout shows its delivery promise. Lowest risk: nobody's job changes." },
    { w: 3, len: 9, name: "Autopilot: store choice and riders", who: "Dispatch", what: `SyncDispatch picks the store and the rider. Day ${PILOT_DAYS}: review the measured saving per order and decide on the rollout.` },
  ];
  const after = add(begin, PILOT_DAYS);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Your go-live plan</h2>
          <p className="mt-1 text-sm text-fg/60">A {PILOT_DAYS}-day free pilot on up to {PILOT_STORES} stores, then the rest, {pace} stores a week.</p>
        </div>
        <button onClick={() => window.print()} className="btn-soft h-10 px-4 text-sm print:hidden"><Printer size={15} /> Print plan</button>
      </div>

      <div className="hidden print:block">
        <p className="text-xl font-semibold">{draft.name}: SyncDispatch go-live plan</p>
        <p className="text-sm text-neutral-500">Prepared {day(new Date())}. Proposed prices; no customer has tested them yet.</p>
      </div>

      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
        <div className="card min-w-0 p-5 sm:p-6">
          <p className="font-semibold">Ready to start?</p>
          <ul className="mt-3 space-y-2.5">
            {checks.map((c) => (
              <li key={c.id} className="flex gap-2.5 text-sm">
                {c.ok ? <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-hs text-white"><Check size={13} strokeWidth={3} /></span>
                  : <Circle size={20} className="mt-0.5 shrink-0 text-fg/25" />}
                <span className="min-w-0"><span className="font-medium">{c.label}</span><span className="block text-xs text-fg/55">{c.detail}</span></span>
              </li>
            ))}
          </ul>
          <p className={`mt-4 rounded-2xl px-3.5 py-2.5 text-sm ${ready ? "bg-[#e7f6ee] text-[#13744a]" : "bg-fg/[0.04] text-fg/60"}`}>
            {ready ? "Everything the pilot needs is in place." : "Finish the open items, then start the shadow week."}
          </p>

          <div className="mt-6 border-t border-line pt-5">
            <p className="font-semibold">Pilot stores <span className="num text-sm font-normal text-fg/50">{chosen.length} of {PILOT_STORES}</span></p>
            <p className="text-xs text-fg/50">Pick your busiest stores: that's where the saving shows first.</p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {stores.map((s) => {
                const on = pilot.includes(s.id!);
                return (
                  <button key={s.id} onClick={() => toggle(s.id!)} aria-pressed={on} disabled={!on && pilot.length >= PILOT_STORES}
                    className={`rounded-full px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-40 ${on ? "bg-fg text-white" : "bg-fg/[0.05] text-fg/65 hover:bg-fg/10"}`}>{s.name}</button>
                );
              })}
              {!stores.length && <span className="text-sm text-fg/50">Add stores first.</span>}
            </div>
            <label className="mt-4 flex items-center gap-3 text-sm">
              <span className="text-fg/65">Shadow week starts</span>
              <input type="date" value={start} onChange={(e) => e.target.value && setStart(e.target.value)} className="setup-input w-auto" />
            </label>
          </div>
        </div>

        <div className="card min-w-0 p-5 sm:p-6">
          <ol className="relative space-y-5 before:absolute before:top-2 before:bottom-2 before:left-[11px] before:w-[2px] before:bg-line">
            {phases.map((p, i) => (
              <li key={p.name} className="relative pl-9">
                <span className="num absolute top-0.5 left-0 grid h-6 w-6 place-items-center rounded-full bg-hs text-[11px] font-semibold text-white">{i + 1}</span>
                <p className="flex flex-wrap items-baseline gap-x-2"><span className="font-semibold">{p.name}</span>
                  <span className="num text-xs text-fg/50">{day(add(begin, p.w * 7))} – {day(add(begin, p.w * 7 + p.len - 1))}</span></p>
                <p className="mt-0.5 text-sm text-fg/65">{p.what}</p>
                <p className="mt-0.5 text-xs text-fg/60">Who changes how they work: {p.who}</p>
              </li>
            ))}
            <li className="relative pl-9">
              <span className="absolute top-0.5 left-0 grid h-6 w-6 place-items-center rounded-full bg-fg text-[11px] font-semibold text-white">5</span>
              <p className="flex flex-wrap items-baseline gap-x-2"><span className="font-semibold">Roll out</span>
                <span className="num text-xs text-fg/50">{rest > 0 ? `${day(after)} – ${day(add(after, rollWeeks * 7 - 1))}` : `from ${day(after)}`}</span></p>
              <p className="mt-0.5 text-sm text-fg/65">
                {rest > 0 ? `The other ${rest} store${rest === 1 ? "" : "s"}, ${pace} a week (${rollWeeks} week${rollWeeks === 1 ? "" : "s"}), each starting with one shadow day.` : "All your stores are in the pilot already."}
              </p>
            </li>
          </ol>

          <div className="num mt-6 grid gap-3 border-t border-line pt-5 sm:grid-cols-3">
            <div className="rounded-2xl bg-fg/[0.035] p-3.5"><p className="text-xs text-fg/50">Pilot</p><p className="mt-0.5 text-lg font-semibold">Free</p><p className="text-xs text-fg/55">{PILOT_DAYS} days, {chosen.length || PILOT_STORES} stores</p></div>
            <div className="rounded-2xl bg-fg/[0.035] p-3.5"><p className="text-xs text-fg/50">Price after the pilot</p><p className="mt-0.5 text-lg font-semibold">{rs(fee)}<span className="text-xs font-normal text-fg/50"> /month</span></p><p className="text-xs text-fg/55">{stores.length} stores, before GST</p></div>
            <div className="rounded-2xl bg-fg/[0.035] p-3.5"><p className="text-xs text-fg/50">Price per store</p><p className="mt-0.5 text-lg font-semibold">{rs(pricePerStore(stores.length))}<span className="text-xs font-normal text-fg/50"> /month</span></p><p className="text-xs text-fg/55">lower above 50 stores</p></div>
          </div>
          <p className="mt-3 text-xs text-fg/50 print:hidden">Proposed prices. See the price for any number of stores on the <Link to="/bill" className="underline underline-offset-2 hover:text-fg">pricing page</Link>.</p>
        </div>
      </div>
    </div>
  );
}

function names(stores: { name: string }[]) {
  if (!stores.length) return "your pilot stores";
  if (stores.length === 1) return stores[0].name;
  return `${stores.slice(0, -1).map((s) => s.name).join(", ")} and ${stores[stores.length - 1].name}`;
}
