import { lazy, useCallback, useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { Flag, Footprints, RefreshCw, Shuffle, Undo2, Wand2 } from "lucide-react";
import DarkNav from "../components/DarkNav";
import Safe3D from "../components/Safe3D";
import type { Show } from "../components/Match3D";
import { reducedMotion } from "../lib/motion";
import { allTogether, FIRST_BOARD, minutes, nameOf, oneByOne, randomBasket, randomBoard, shortestOrder, walkFor, type P } from "../lib/lab";
import { HS, TR, YOU } from "../theme";

const Store3D = lazy(() => import("../components/Store3D"));
const Match3D = lazy(() => import("../components/Match3D"));

export default function Lab() {
  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className="space-y-4 px-3 sm:px-6">
        <div>
          <h1 className="text-3xl">The Lab</h1>
          <p className="mt-1 text-sm text-fg/60">Two of the engine's seven decisions, in your hands. Everything here is worked out live in your browser.</p>
        </div>
        <Picker />
        <Matcher />
      </main>
    </div>
  );
}

/* ------------------------------------------------------------------ beat the picker */

function Meter({ label, color, total, metres, racing }: { label: string; color: string; total: number; metres: RefObject<number>; racing: boolean }) {
  const text = useRef<HTMLSpanElement>(null), bar = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    let id = 0;
    const draw = () => {
      const m = Math.min(total, metres.current);
      if (text.current) text.current.textContent = `${Math.round(m)} m`;
      if (bar.current) bar.current.style.transform = `scaleX(${total ? m / total : 0})`;
      if (racing) id = requestAnimationFrame(draw);
    };
    draw(); return () => cancelAnimationFrame(id);
  }, [total, metres, racing]);
  return (
    <div>
      <div className="flex justify-between text-sm"><span className="flex items-center gap-2"><i className="h-2.5 w-2.5 rounded-full" style={{ background: color }} />{label}</span><span ref={text} className="num font-semibold">0 m</span></div>
      <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-panel2"><span ref={bar} className="block h-full origin-left rounded-full" style={{ background: color, transform: "scaleX(0)" }} /></div>
    </div>
  );
}

type Phase = "pick" | "race" | "done";
function Picker() {
  const [basket, setBasket] = useState(() => randomBasket(6)), [order, setOrder] = useState<string[]>([]), [phase, setPhase] = useState<Phase>("pick");
  const [score, setScore] = useState({ perfect: 0, played: 0 });
  const metres = useRef(0);
  const list = useMemo(() => walkFor(basket), [basket]), best = useMemo(() => walkFor(shortestOrder(basket)), [basket]), mine = useMemo(() => walkFor(order), [order]);
  const ready = order.length === basket.length, played = ready && phase !== "pick";
  const walkers = useMemo(() => phase === "pick" ? [] : [
    { id: "list", color: TR, walk: list }, { id: "best", color: HS, walk: best }, ...(order.length === basket.length ? [{ id: "you", color: YOU, walk: mine }] : []),
  ], [phase, list, best, mine, order.length, basket.length]);
  const extra = Math.round(mine.total - best.total);

  const pick = useCallback((sku: string) => setOrder((o) => (o.includes(sku) ? o : [...o, sku])), []);
  const race = () => { metres.current = 0; setPhase("race"); if (reducedMotion()) { metres.current = 1e4; finish(); } };
  const finish = () => {
    setPhase("done");
    if (ready) setScore((s) => ({ played: s.played + 1, perfect: s.perfect + (extra === 0 ? 1 : 0) }));
  };
  const reset = (fresh: boolean) => { metres.current = 0; setOrder([]); setPhase("pick"); if (fresh) setBasket(randomBasket(6)); };

  return (
    <section className="card grid overflow-hidden lg:grid-cols-[minmax(0,1fr)_360px]">
      <Safe3D className="h-[430px] bg-panel2 sm:h-[620px]">
        <Store3D basket={basket} picked={order} walkers={walkers} metres={metres} playing={phase === "race"} onPick={phase === "pick" ? pick : undefined} onDone={finish} />
      </Safe3D>
      <div className="flex flex-col gap-4 p-5">
        <div>
          <h2 className="text-lg">Beat the picker</h2>
          <p className="mt-1 text-sm text-fg/60">Tap the six products in the order you would collect them. You start and finish at the blue packing desk.</p>
        </div>
        <ul className="grid grid-cols-2 gap-2">
          {basket.map((sku) => {
            const n = order.indexOf(sku) + 1;
            return (
              <li key={sku}>
                <button disabled={phase !== "pick" || n > 0} onClick={() => pick(sku)} aria-label={n ? `${nameOf(sku)}, stop ${n}` : `Collect ${nameOf(sku)} next`} className="tile flex w-full items-center gap-2 p-2 text-left text-sm">
                  <img src={`/products/${sku}.jpg`} alt="" className="h-9 w-9 shrink-0 rounded-lg object-cover" />
                  <span className="min-w-0 flex-1 truncate">{nameOf(sku)}</span>
                  {n > 0 && <b className="num grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs text-white" style={{ background: YOU }}>{n}</b>}
                </button>
              </li>
            );
          })}
        </ul>
        {phase === "pick" ? (
          <div className="flex flex-wrap gap-2">
            <button onClick={race} disabled={!ready} className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim disabled:opacity-40"><Flag size={16} /> Race</button>
            <button onClick={() => setOrder((o) => o.slice(0, -1))} disabled={!order.length} className="btn-soft disabled:opacity-40"><Undo2 size={16} /> Undo</button>
            {!order.length && <button onClick={race} className="btn-soft"><Wand2 size={16} /> Just show me</button>}
          </div>
        ) : (
          <div className="space-y-3">
            {ready && <Meter label="You" color={YOU} total={mine.total} metres={metres} racing={phase === "race"} />}
            <Meter label="SyncDispatch" color={HS} total={best.total} metres={metres} racing={phase === "race"} />
            <Meter label="Traditional, list order" color={TR} total={list.total} metres={metres} racing={phase === "race"} />
          </div>
        )}
        <div aria-live="polite">
          {phase === "done" && (
            <div className="tile p-4">
              <p className="text-lg font-semibold">{!played ? `${Math.round(list.total - best.total)} m saved by changing the order.` : extra === 0 ? "Perfect. You matched the algorithm." : `So close: ${extra} m longer than the best walk.`}</p>
              <p className="mt-1 text-sm text-fg/60">{played && extra === 0 ? "There is no shorter walk for this basket. Bet you can't do it a hundred times an hour." : "It tried all 720 possible orders and kept the shortest."}</p>
            </div>
          )}
        </div>
        {phase === "done" && (
          <div className="flex flex-wrap gap-2">
            <button onClick={() => reset(true)} className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim"><RefreshCw size={16} /> New basket</button>
            <button onClick={() => reset(false)} className="btn-soft"><Footprints size={16} /> Same basket again</button>
          </div>
        )}
        <p className="mt-auto text-xs text-muted">{score.played > 0 && <span className="num mr-1 font-semibold text-fg">{score.perfect} perfect of {score.played}.</span>}Same store floor and walking rules as the simulator. Baskets are random.</p>
      </div>
    </section>
  );
}

/* ------------------------------------------------------------------ match the riders */

const VIEWS: [Show, string][] = [["one", "One by one"], ["all", "All together"], ["both", "Both"]];
function Matcher() {
  const [board, setBoard] = useState(FIRST_BOARD), [show, setShow] = useState<Show>("both");
  const one = useMemo(() => oneByOne(board), [board]), all = useMemo(() => allTogether(board), [board]);
  const move = useCallback((kind: "riders" | "orders", i: number, p: P) => setBoard((b) => ({ ...b, [kind]: b[kind].map((q, j) => (j === i ? p : q)) })), []);
  const stat = (m: number[]) => { const t = minutes(board, m); return { total: t.reduce((a, b) => a + b, 0), worst: Math.max(...t) }; };
  const a = stat(one), b = stat(all), saved = a.total - b.total;
  return (
    <section className="card grid overflow-hidden lg:grid-cols-[minmax(0,1fr)_360px]">
      <Safe3D className="h-[380px] bg-panel2 sm:h-[560px]"><Match3D board={board} one={one} all={all} show={show} onMove={move} /></Safe3D>
      <div className="flex flex-col gap-4 p-5">
        <div>
          <h2 className="text-lg">Match the riders</h2>
          <p className="mt-1 text-sm text-fg/60">Drag any scooter or violet bag. The matches are worked out again as you move it.</p>
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Which matching to show">
          {VIEWS.map(([v, label]) => <button key={v} onClick={() => setShow(v)} aria-pressed={show === v} className={`btn-soft !px-3.5 text-sm ${show === v ? "!border-hs !bg-hs !text-white" : ""}`}>{label}</button>)}
        </div>
        <table className="num w-full text-sm">
          <thead><tr className="text-left text-muted"><th className="pb-2 font-normal">Riding to pick up</th><th className="pb-2 text-right font-normal">Total</th><th className="pb-2 text-right font-normal">Longest</th></tr></thead>
          <tbody>
            {([["One by one", TR, a], ["All together", HS, b]] as const).map(([label, color, s]) => (
              <tr key={label} className="border-t border-line"><td className="py-2.5"><i className="mr-2 inline-block h-2.5 w-2.5 rounded-full" style={{ background: color }} />{label}</td><td className="text-right font-semibold">{s.total.toFixed(1)} min</td><td className="text-right">{s.worst.toFixed(1)} min</td></tr>
            ))}
          </tbody>
        </table>
        <div className="tile p-4">
          <p className="text-lg font-semibold">{saved > 0.05 ? `${saved.toFixed(1)} rider-minutes saved.` : "A tie on this board."}</p>
          <p className="mt-1 text-sm text-fg/60">{saved > 0.05 ? "Taking the nearest rider first leaves someone else with a long ride. Looking at every pair at once avoids it." : "The nearest rider was the right one every time. Move a few pieces closer together and watch it change."}</p>
        </div>
        <button onClick={() => setBoard(randomBoard())} className="btn-soft self-start"><Shuffle size={16} /> Shuffle the board</button>
        <p className="mt-auto text-xs text-muted">Simplified: this board counts riding distance only, and "one by one" sends the nearest free rider. The real engine also weighs lateness, fairness and shared trips.</p>
      </div>
    </section>
  );
}
