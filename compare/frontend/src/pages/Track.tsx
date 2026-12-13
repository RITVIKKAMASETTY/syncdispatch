import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { ArrowRight, BarChart3, LayoutDashboard, Loader2, ReceiptText, RotateCcw, ShoppingBasket, SkipForward, Trophy, Zap } from "lucide-react";
import { useRun } from "../components/useRun";
import Loading from "../components/Loading";
import PlaybackBar from "../components/PlaybackBar";
import { CityPulse, TimeBreakdown } from "../components/Compare";
import { usePlayback } from "../lib/playback";
import { stageAt, stageIndex } from "../lib/sim";
import { clock, mmss } from "../lib/format";
import { LIGHT, StageBody, stageReason } from "../stages/StageViews";
import StageStory from "../stages/StageStory";
import { DisruptionBar } from "../components/Disruptions";
import { CountUp, Tilt } from "../lib/motion";
import { typing } from "../lib/presenter";
import { POLICIES, STAGES, STAGE_LABEL, type Policy, type Run, type Stage } from "../types";

export default function Track() {
  const { runId } = useParams();
  const { run, error } = useRun(runId);
  if (!run) return <Loading error={error} dark={false} />;
  if (!run.judgeOrderId) return <NoJudge runId={run.runId} />;
  return <TrackInner run={run} orderId={run.judgeOrderId} />;
}

function NoJudge({ runId }: { runId: string }) {
  return (
    <div className="grid h-full place-items-center">
      <div className="text-center">
        <p className="mb-3">This run has no customer order of yours (bulk simulation only).</p>
        <Link className="underline" to={`/ops/${runId}`}>Open the dashboard</Link>
      </div>
    </div>
  );
}

function TrackInner({ run, orderId }: { run: Run; orderId: string }) {
  const order = run.orders.find((o) => o.id === orderId)!;
  const recs = { TRADITIONAL: run.policies.TRADITIONAL.orders[orderId], HYPERSPEED: run.policies.HYPERSPEED.orders[orderId] };
  const end = Math.max(...POLICIES.map((p) => recs[p].delivered_t ?? recs[p].stage_t.CANCELLED ?? order.created_t)) + 30;
  const pb = usePlayback(order.created_t, end, 10, run.runId);
  // Guided: the page stays on one stage until you press Next. Free play: ordinary clock, panels follow it.
  const [guided, setGuided] = useState(true);
  const [stage, setStage] = useState<Stage>("PLACED");
  const [moving, setMoving] = useState(false);
  const anim = useRef(0);
  const storyRef = useRef<HTMLDivElement>(null);
  useEffect(() => () => cancelAnimationFrame(anim.current), []);

  // Last stage each system has reached at the clock (a cancelled order stays on its last real stage).
  const reached = (p: Policy) => {
    let i = 0;
    STAGES.forEach((st, k) => { const at = recs[p].stage_t[st]; if (at !== undefined && at <= pb.t) i = k; });
    return i;
  };
  const live = { TRADITIONAL: reached("TRADITIONAL"), HYPERSPEED: reached("HYPERSPEED") };
  const sIdx = STAGES.indexOf(stage);
  // In guided mode a system that is ahead waits at the chosen stage (shown with an "already at" chip).
  const viewOf = (p: Policy): Stage => guided ? STAGES[Math.min(live[p], sIdx)] : STAGES[live[p]];

  /** Clock time at which both systems have finished showing stage s. */
  const target = (s: Stage) => {
    const ts = POLICIES.map((p) => (s === "PICKING" ? recs[p].stages.PICKING?.end
      : s === "RIDER_ASSIGNED" ? recs[p].stages.RIDER_ASSIGNED?.arriveStore     // run until the rider is at the store
      : recs[p].stage_t[s])).filter((x): x is number => x !== undefined);
    return ts.length ? Math.max(...ts) + 0.5 : pb.t;
  };

  /** Run the clock smoothly to `to` (about 1–7 s of real time), so pickers walk and riders drive on screen. */
  const animateTo = (to: number) => {
    cancelAnimationFrame(anim.current);
    pb.setPlaying(false);
    const from = pb.t;
    if (to <= from) { pb.seek(to); setMoving(false); return; }
    const dur = Math.min(7000, 1200 + (to - from) * 4);
    const t0 = performance.now();
    let last = 0;
    setMoving(true);
    const step = (now: number) => {
      const f = Math.min(1, (now - t0) / dur);
      if (now - last > 45 || f === 1) { last = now; pb.seek(from + (to - from) * f); }
      if (f < 1) anim.current = requestAnimationFrame(step);
      else setMoving(false);
    };
    anim.current = requestAnimationFrame(step);
  };

  const goto = (s: Stage) => {
    setGuided(true);
    setStage(s);
    const to = target(s);
    if (to >= pb.t) animateTo(to); else { cancelAnimationFrame(anim.current); setMoving(false); pb.seek(to); }
    const el = storyRef.current;
    if (el) {
      const top = el.getBoundingClientRect().top;
      if (top < 60 || top > window.innerHeight * 0.45) el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };
  /** Next stage; while the clock is still running to this stage, finish it at once instead. */
  const next = () => {
    if (moving) { cancelAnimationFrame(anim.current); pb.seek(target(stage)); setMoving(false); return; }
    if (sIdx < STAGES.length - 1) goto(STAGES[sIdx + 1]); else restart();
  };
  const prev = () => { if (sIdx > 0) goto(STAGES[sIdx - 1]); };
  const replay = () => { cancelAnimationFrame(anim.current); pb.seek(sIdx ? target(STAGES[sIdx - 1]) : order.created_t); animateTo(target(stage)); };
  const restart = () => { cancelAnimationFrame(anim.current); setMoving(false); pb.setPlaying(false); pb.seek(order.created_t); setStage("PLACED"); };

  // keyboard and presentation clickers (they send PageDown / PageUp)
  const keys = useRef({ next, prev, replay, restart, guided });
  keys.current = { next, prev, replay, restart, guided };
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (typing(e) || e.metaKey || e.ctrlKey || e.altKey || !keys.current.guided) return;
      const k = keys.current;
      if (["ArrowRight", "PageDown", " ", "Enter"].includes(e.key)) { e.preventDefault(); k.next(); }
      else if (["ArrowLeft", "PageUp"].includes(e.key)) { e.preventDefault(); k.prev(); }
      else if (e.key === "r" || e.key === "R") k.replay();
      else if (e.key === "Home") { e.preventDefault(); k.restart(); }
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  const toFree = () => { cancelAnimationFrame(anim.current); setMoving(false); setGuided(false); };

  // live ETA: latest HyperSpeed estimate published before now
  const hs = recs.HYPERSPEED;
  const etaNow = [...hs.eta_updates].reverse().find(([at]) => at <= pb.t)?.[1] ?? hs.eta_pred_t ?? 0;
  const hsDone = hs.delivered_t !== null && hs.delivered_t <= pb.t;
  const gain = gainText(recs, pb.t);
  const bothDone = POLICIES.every((p) => recs[p].delivered_t !== null && recs[p].delivered_t! <= pb.t);
  const nextLabel = sIdx < STAGES.length - 1 ? `Next: ${sIdx + 2}. ${STAGE_LABEL[STAGES[sIdx + 1]]}` : "Start over";

  return (
    <div className="min-h-full bg-cream pb-10">
      <header className="sticky top-0 z-[1000] border-b border-neutral-200 bg-white/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center gap-4 px-6 py-3">
          <Link to="/shop" className="flex items-center gap-2">
            <span className="grid h-9 w-9 place-items-center rounded-full bg-black text-lime"><Zap size={18} fill="#c6f15a" /></span>
            <span className="text-lg font-semibold">HyperSpeed</span>
          </Link>
          <span className="text-sm text-neutral-500">Order <b className="text-black">{order.id}</b> · {order.items.length} items · {run.orders.length - 1} other orders this hour</span>
          <div className="ml-auto flex gap-2">
            {guided && (
              <button onClick={next} title={moving ? "Skip the animation (→)" : "Next stage (→, Space, clicker)"}
                className={`pill btn-depth flex items-center gap-1.5 bg-lime font-semibold text-black ${moving ? "opacity-80" : "shine"}`}>
                {moving ? <Loader2 size={15} className="animate-spin" /> : <SkipForward size={15} />} {moving ? "Skip ahead" : nextLabel}
              </button>
            )}
            <Link to={`/ops/${run.runId}`} className="pill flex items-center gap-1.5 border border-neutral-300 hover:bg-neutral-50"><LayoutDashboard size={15} /> All orders</Link>
            <Link to={`/results/${run.runId}`} className="pill flex items-center gap-1.5 bg-black text-white"><BarChart3 size={15} /> Results</Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-6 pt-5">
        {/* hero */}
        <section className="grid gap-4 lg:grid-cols-[1.3fr_1fr]">
          <Tilt className="relative overflow-hidden rounded-[26px] bg-black px-6 py-5 text-white" max={4} scale={1.01}>
            <div className="pointer-events-none absolute -top-20 -right-10 h-56 w-56 rounded-full bg-lime/15 blur-3xl" />
            <p className="text-sm text-white/60">Your order · placed at {clock(order.created_t)}</p>
            <div className="mt-1 flex items-end gap-6">
              <div>
                <p className="text-xs text-white/50">{hsDone ? "Delivered at" : "Estimated arrival (HyperSpeed)"}</p>
                <p className="num pop-sm text-4xl font-semibold text-lime drop-shadow-[0_0_18px_rgba(198,241,90,.35)]">{hsDone ? clock(hs.delivered_t!) : clock(etaNow)}</p>
              </div>
              <div className="pb-1 text-sm text-white/70">
                {hsDone ? `in ${((hs.delivered_t! - order.created_t) / 60).toFixed(1)} min` : `≈ ${Math.max(0, (etaNow - pb.t) / 60).toFixed(0)} min from now`}
                <p className="text-xs text-white/40">updated {hs.eta_updates.filter(([at]) => at <= pb.t).length}× as the order moves</p>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap gap-1.5">
              {order.items.map((i) => <span key={i.sku} className="pop-sm rounded-full bg-white/10 px-2.5 py-1 text-xs">{i.emoji} {i.name} ×{i.qty}</span>)}
            </div>
          </Tilt>
          <Tilt className="card-light flex flex-col justify-center px-6 py-5" max={4} scale={1.01}>
            <p className="text-sm text-neutral-500">Same order, two systems</p>
            <p key={gain.title} className="fade-up mt-1 text-2xl leading-tight font-semibold">{gain.title}</p>
            <p key={gain.sub} className="fade-up mt-1 text-sm text-neutral-500">{gain.sub}</p>
          </Tilt>
        </section>

        {run.disruptions?.length ? <div className="mt-4"><DisruptionBar run={run} t={pb.t} /></div> : null}

        {/* progress rows + controls */}
        <section className="card-light mt-4 p-5">
          {POLICIES.map((p) => <ProgressRow key={p} policy={p} rec={recs[p]} t={pb.t} created={order.created_t} view={viewOf(p)}
            onPick={goto} />)}
          <div className="mt-2 flex items-center gap-3">
            <div className="flex rounded-full border border-neutral-200 p-0.5 text-xs font-semibold">
              <button onClick={() => goto(stage)} className={`rounded-full px-3 py-1.5 ${guided ? "bg-black text-white" : "text-neutral-500"}`}>Guided: stop at each stage</button>
              <button onClick={toFree} className={`rounded-full px-3 py-1.5 ${!guided ? "bg-black text-white" : "text-neutral-500"}`}>Free play</button>
            </div>
            {guided ? (
              <div className="flex flex-1 items-center gap-3">
                <button onClick={next} title={moving ? "Skip the animation (→)" : "Next stage (→, Space, clicker)"}
                  className={`btn-depth flex items-center gap-2 rounded-full bg-lime px-5 py-2.5 text-sm font-semibold text-black ${moving ? "opacity-80" : "shine"}`}>
                  {moving ? <Loader2 size={16} className="animate-spin" /> : <SkipForward size={16} />} {moving ? "Moving to the stage… (skip)" : nextLabel}
                </button>
                <button onClick={replay}
                  disabled={moving} className="flex items-center gap-1 rounded-full border border-neutral-300 px-3 py-2 text-xs font-semibold disabled:opacity-50">
                  <RotateCcw size={13} /> Replay this stage
                </button>
                <button onClick={restart} className="text-xs text-neutral-500 underline">Start over</button>
                <span className="hidden text-[11px] text-neutral-400 xl:inline">keys: <kbd className="rounded border px-1">←</kbd> <kbd className="rounded border px-1">→</kbd> <kbd className="rounded border px-1">R</kbd></span>
                <span className="num ml-auto text-sm font-semibold">{clock(pb.t)}</span>
              </div>
            ) : (
              <div className="flex-1"><PlaybackBar pb={pb} dark={false} speeds={[1, 5, 10, 30]} /></div>
            )}
          </div>
        </section>

        {/* what happens in this stage */}
        <div ref={storyRef} className="scroll-mt-header mt-5">
          {guided && stage === "DELIVERED" && !moving && bothDone && <Verdict run={run} recs={recs} order={order} />}
          {guided && <StageStory key={stage} run={run} recs={recs} order={order} stage={stage} t={pb.t} moving={moving} />}
        </div>

        {/* stage tabs */}
        <section className="mt-3 flex flex-wrap items-center gap-2">
          {STAGES.map((s, i) => (
            <button key={s} onClick={() => goto(s)}
              className={`pill border ${guided && stage === s ? "-translate-y-0.5 border-black bg-black text-white shadow-[0_8px_18px_-10px_rgba(0,0,0,.8)]" : !guided && (STAGES[live.TRADITIONAL] === s || STAGES[live.HYPERSPEED] === s) ? "border-black bg-white" : "border-neutral-200 bg-white hover:border-neutral-400"}`}>
              {i + 1}. {STAGE_LABEL[s]}
            </button>
          ))}
        </section>

        {/* side by side */}
        <section className="mt-3 grid gap-4 lg:grid-cols-2">
          {POLICIES.map((p, side) => {
            const v = viewOf(p);
            const ahead = guided && live[p] > sIdx;
            const behind = guided && live[p] < sIdx;
            return (
              <div key={`${p}-${v}`} className={`card-light overflow-hidden ${side ? "swing-r" : "swing-l"}`}>
                <div className="flex items-center justify-between px-5 pt-4 pb-3">
                  <div className="flex items-center gap-2">
                    <span className="h-3 w-3 rounded-full" style={{ background: LIGHT[p].main }} />
                    <span className="font-semibold">{LIGHT[p].name}</span>
                    {behind && <span className="fade-up rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">still at {STAGE_LABEL[v]}…</span>}
                    {ahead && <span className="fade-up rounded-full px-2 py-0.5 text-[11px] font-semibold" style={{ background: LIGHT[p].soft, color: LIGHT[p].main }}>already at {live[p] + 1}. {STAGE_LABEL[STAGES[live[p]]]}</span>}
                  </div>
                  <span className="text-xs text-neutral-500">
                    <b className="mr-1.5 text-black">{STAGES.indexOf(v) + 1}. {STAGE_LABEL[v]}</b>
                    {recs[p].stage_t[v] !== undefined ? `at +${mmss(recs[p].stage_t[v]! - order.created_t)}` : ""}
                  </span>
                </div>
                <div className="px-5"><StageBody run={run} policy={p} rec={recs[p]} order={order} t={pb.t} stage={v} /></div>
                <p className="mt-3 border-t px-5 py-3 text-sm" style={{ background: LIGHT[p].soft }}>
                  <b className={LIGHT[p].text}>Why: </b>{stageReason(run, recs[p], v, p)}
                </p>
              </div>
            );
          })}
        </section>

        {/* comparison */}
        <section className="mt-5 grid gap-4 lg:grid-cols-[1.25fr_1fr]">
          <TimeBreakdown recs={recs} order={order} t={pb.t} />
          <CityPulse run={run} order={order} t={pb.t} />
        </section>
      </main>
    </div>
  );
}

/** The ending: both totals side by side, the gap, and where to go next. */
function Verdict({ run, recs, order }: { run: Run; recs: Record<Policy, Run["policies"]["HYPERSPEED"]["orders"][string]>; order: Run["orders"][number] }) {
  const mins = (p: Policy) => (recs[p].delivered_t! - order.created_t) / 60;
  const tr = mins("TRADITIONAL"), hs = mins("HYPERSPEED"), gap = tr - hs;
  const promise = (order.promised_t - order.created_t) / 60;
  const eta = (p: Policy) => Math.abs(recs[p].delivered_t! - (recs[p].eta_pred_t ?? recs[p].delivered_t!)) / 60;
  const won = gap > 0.5;
  return (
    <section className="flip-up relative mb-4 overflow-hidden rounded-[26px] bg-black p-6 text-white">
      <div className={`pointer-events-none absolute -top-24 left-1/2 h-72 w-[60%] -translate-x-1/2 rounded-full blur-3xl ${won ? "bg-lime/25" : "bg-violet/25"}`} />
      <div className="relative flex flex-wrap items-center gap-6">
        <span className={`grid h-14 w-14 place-items-center rounded-2xl ${won ? "bg-lime text-black" : "bg-white/10 text-white"}`}><Trophy size={26} /></span>
        <div className="min-w-[220px] flex-1">
          <p className="text-sm text-white/60">Same order · same city · same moment</p>
          <p className="text-3xl font-semibold">
            {won ? <>HyperSpeed delivered <span className="text-lime"><CountUp value={gap} decimals={1} duration={1200} /> min sooner</span></>
              : Math.abs(gap) <= 0.5 ? "Both arrived at about the same time" : <>Traditional was <CountUp value={-gap} decimals={1} /> min quicker this time</>}
          </p>
          {!won && Math.abs(gap) > 0.5 && <p className="mt-1 text-sm text-white/60">It happens: see stages 2 and 5 for why. Over many orders HyperSpeed is faster on average (Results).</p>}
        </div>
        {POLICIES.map((p) => {
          const m = mins(p), late = m > promise;
          return (
            <div key={p} className={`rounded-2xl px-5 py-3 ${p === "HYPERSPEED" ? "bg-lime/10 ring-1 ring-lime/40" : "bg-white/5 ring-1 ring-white/10"}`}>
              <p className={`text-xs font-semibold uppercase tracking-wide ${p === "HYPERSPEED" ? "text-lime" : "text-violet-soft"}`}>{LIGHT[p].name}</p>
              <p className="num text-3xl font-semibold"><CountUp value={m} decimals={1} duration={1000} /> <span className="text-base font-normal text-white/60">min</span></p>
              <p className="text-xs text-white/55">{late ? `${(m - promise).toFixed(1)} min late` : "on time"} · ETA off by {eta(p).toFixed(1)} min{recs[p].missing.length ? ` · ${recs[p].missing.length} item(s) removed` : ""}</p>
            </div>
          );
        })}
      </div>
      <div className="relative mt-5 flex flex-wrap gap-2">
        <Link to={`/ops/${run.runId}`} className="btn-depth shine inline-flex items-center gap-2 rounded-full bg-lime px-5 py-2.5 text-sm font-semibold text-black">
          <LayoutDashboard size={16} /> Watch all {run.orders.length} orders <ArrowRight size={16} />
        </Link>
        <Link to={`/results/${run.runId}`} className="inline-flex items-center gap-2 rounded-full border border-white/20 px-5 py-2.5 text-sm font-semibold hover:bg-white/10">
          <BarChart3 size={16} /> Full results
        </Link>
        <Link to="/bill" className="inline-flex items-center gap-2 rounded-full border border-white/20 px-5 py-2.5 text-sm font-semibold hover:bg-white/10">
          <ReceiptText size={16} /> Pricing for companies
        </Link>
        <Link to="/shop" className="inline-flex items-center gap-2 rounded-full border border-white/20 px-5 py-2.5 text-sm font-semibold hover:bg-white/10">
          <ShoppingBasket size={16} /> New order
        </Link>
      </div>
    </section>
  );
}

function ProgressRow({ policy, rec, t, created, view, onPick }: {
  policy: Policy; rec: Run["policies"]["HYPERSPEED"]["orders"][string]; t: number; created: number; view: Stage; onPick: (s: Stage) => void;
}) {
  const cur = stageIndex(stageAt(rec, t));
  const c = LIGHT[policy];
  return (
    <div className="mb-7 flex items-center gap-3">
      <span className={`w-28 text-sm font-semibold ${c.text}`}>{c.name}</span>
      <div className="flex flex-1 items-center">
        {STAGES.map((s, i) => {
          const done = i <= cur;
          const at = rec.stage_t[s];
          return (
            <div key={s} className="flex flex-1 items-center last:flex-none">
              <button onClick={() => onPick(s)} title={STAGE_LABEL[s]} className="relative flex flex-col items-center">
                <span key={done ? "done" : "todo"} className={`relative grid h-7 w-7 place-items-center rounded-full border-2 text-[11px] font-bold transition-[box-shadow,transform] duration-300 ${done ? "node-flip" : ""} ${view === s ? "scale-110 ring-2 ring-black/20 ring-offset-2" : ""}`}
                  style={{ background: done ? c.main : "#fff", borderColor: done ? c.main : "#d4d4d4", color: done ? "#fff" : "#a3a3a3",
                    boxShadow: done ? `0 4px 12px -4px ${c.main}` : undefined }}>
                  {i + 1}
                  {i === cur && i < 6 && <span className="pulse absolute inset-0 rounded-full" style={{ color: c.main + "55" }} />}
                </span>
                <span className="num absolute top-8 text-[10px] whitespace-nowrap text-neutral-400">{done && at !== undefined ? `+${mmss(at - created)}` : ""}</span>
              </button>
              {i < 6 && (
                <div className="mx-1 h-1 flex-1 overflow-hidden rounded-full bg-neutral-200">
                  <div className="h-full rounded-full transition-[width] duration-700 ease-out" style={{ width: i < cur ? "100%" : "0%", background: c.main }} />
                </div>
              )}
            </div>
          );
        })}
      </div>
      {rec.status === "CANCELLED" && rec.stage_t.CANCELLED! <= t && <span className="text-xs font-semibold text-red-600">Cancelled</span>}
    </div>
  );
}

function gainText(recs: Record<Policy, Run["policies"]["HYPERSPEED"]["orders"][string]>, t: number) {
  const tr = recs.TRADITIONAL, hs = recs.HYPERSPEED;
  if (hs.delivered_t !== null && tr.delivered_t !== null && hs.delivered_t <= t && tr.delivered_t <= t) {
    const d = (tr.delivered_t - hs.delivered_t) / 60;
    const cost = tr.cost - hs.cost;
    if (d < 0 && tr.missing.length > hs.missing.length)
      return {
        title: `HyperSpeed kept your full order; Traditional was ${(-d).toFixed(1)} min quicker but had to remove ${tr.missing.length} item${tr.missing.length > 1 ? "s" : ""}`,
        sub: `Removed at checkout by Traditional: ${tr.missing.join(", ")}. HyperSpeed found the items or a close substitute (see stage 2).`,
      };
    return {
      title: d >= 0 ? `Arrived ${d.toFixed(1)} min sooner with HyperSpeed` : `HyperSpeed was ${(-d).toFixed(1)} min slower this time`,
      sub: [
        Math.abs(cost) < 1 ? "About the same delivery cost" : cost > 0 ? `Delivery cost ₹${cost.toFixed(0)} lower` : `Delivery cost ₹${(-cost).toFixed(0)} higher`,
        hs.missing.length ? `HyperSpeed removed ${hs.missing.length} item(s) at checkout` : "all items delivered",
        tr.missing.length ? `Traditional removed ${tr.missing.length} item(s) at checkout` : "",
      ].filter(Boolean).join(" · "),
    };
  }
  if (hs.status === "DELIVERED" && hs.delivered_t! <= t) return { title: "Delivered by HyperSpeed", sub: "Traditional is still on its way." };
  const ti = stageIndex(stageAt(tr, t)), hi = stageIndex(stageAt(hs, t));
  if (ti < 0 && hi < 0) return { title: "Order received", sub: "Both systems start at the same moment." };
  const common = STAGES[Math.min(ti, hi)];
  const lead = ((tr.stage_t[common] ?? 0) - (hs.stage_t[common] ?? 0)) / 60;
  const where = `HyperSpeed: ${STAGE_LABEL[STAGES[hi]]} · Traditional: ${STAGE_LABEL[STAGES[ti]]}`;
  if (hi > ti) return { title: `HyperSpeed is ${hi - ti} stage${hi - ti > 1 ? "s" : ""} ahead`, sub: where };
  if (ti > hi) return { title: `Traditional is ${ti - hi} stage${ti - hi > 1 ? "s" : ""} ahead`, sub: where };
  if (Math.abs(lead) < 0.1) return { title: "Level so far", sub: where };
  return { title: lead > 0 ? `HyperSpeed ${lead.toFixed(1)} min ahead` : `Traditional ${(-lead).toFixed(1)} min ahead`, sub: `Both at “${STAGE_LABEL[common]}”` };
}
