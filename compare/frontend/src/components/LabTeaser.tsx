import { lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { ArrowRight } from "lucide-react";
import Safe3D from "./Safe3D";
import { Reveal, reducedMotion } from "../lib/motion";
import { randomBasket, shortestOrder, walkFor } from "../lib/lab";
import { HS, TR } from "../theme";

const Store3D = lazy(() => import("./Store3D"));

/** Home page: two pickers race for the same random basket, over and over. */
export default function LabTeaser() {
  const [basket, setBasket] = useState(() => randomBasket(6)), [done, setDone] = useState(false), [seen, setSeen] = useState(false);
  const metres = useRef(0), box = useRef<HTMLDivElement>(null);
  const list = useMemo(() => walkFor(basket), [basket]), best = useMemo(() => walkFor(shortestOrder(basket)), [basket]);
  const walkers = useMemo(() => [{ id: "list", color: TR, walk: list }, { id: "best", color: HS, walk: best }], [list, best]);
  const still = reducedMotion();
  const finish = useCallback(() => setDone(true), []);
  useEffect(() => {
    const o = new IntersectionObserver(([e]) => setSeen(e.isIntersecting)); o.observe(box.current!); return () => o.disconnect();
  }, []);
  useEffect(() => {
    if (still) { metres.current = 1e4; setDone(true); return; }
    if (!done || !seen) return;
    const t = setTimeout(() => { metres.current = 0; setBasket(randomBasket(6)); setDone(false); }, 3500);
    return () => clearTimeout(t);
  }, [done, seen, still]);
  const saved = Math.round(list.total - best.total);
  return (
    <section className="mx-auto max-w-7xl px-5 pt-24 sm:px-8">
      <Reveal>
        <div ref={box} className="card grid overflow-hidden lg:grid-cols-[1fr_1.5fr]">
          <div className="flex flex-col items-start justify-center gap-5 p-6 sm:p-10">
            <h2 className="text-4xl font-semibold sm:text-5xl">Think you can <span className="hl">outshop</span> an algorithm?</h2>
            <p className="text-lg text-fg/70">Two pickers, one basket. Orange walks the list as written. Blue takes the shortest way round. Step in and race them both.</p>
            <dl className="num grid w-full grid-cols-2 gap-3">
              <div className="tile p-4"><dt className="text-sm text-muted">List order</dt><dd className="text-3xl font-semibold text-tr-soft">{Math.round(list.total)} m</dd></div>
              <div className="tile p-4"><dt className="text-sm text-muted">Shortest walk</dt><dd className="text-3xl font-semibold text-hs">{Math.round(best.total)} m</dd></div>
            </dl>
            <p className="min-h-6 text-sm text-fg/70">{!done ? "Walking now, both at the same speed." : saved > 0 ? `${saved} m saved on this basket. Next one coming up.` : "A tie: this list was already in the best order."}</p>
            <Link to="/lab" className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim">Beat the picker <ArrowRight size={18} /></Link>
          </div>
          <Safe3D className="h-[380px] bg-panel2 sm:h-[560px]">
            <Store3D basket={basket} walkers={walkers} metres={metres} playing={!done} paused={!seen} speed={11} onDone={finish} />
          </Safe3D>
        </div>
      </Reveal>
    </section>
  );
}
