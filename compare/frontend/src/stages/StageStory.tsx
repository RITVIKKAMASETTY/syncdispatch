import { Loader2 } from "lucide-react";
import { mmss } from "../lib/format";
import { STAGES, STAGE_LABEL, type Order, type OrderRecord, type Policy, type Run, type Stage } from "../types";
import { LIGHT } from "./StageViews";
import { activeAt, DISRUPTION_META } from "../components/Disruptions";
import type { Disruption } from "../types";

function during(run: Run, d: Disruption): string {
  const store = run.world.stores.find((s) => s.id === d.store)?.name ?? d.store;
  if (d.type === "rain") return "Roads are wet (max 20 km/h), so every ride takes longer. HyperSpeed's estimates and choices use wet-road times; Traditional's ETA formula does not.";
  if (d.type === "riders") return `${d.riders?.length ?? 0} riders based at ${store} are offline. Traditional can only use the riders left there; HyperSpeed can borrow riders from other stores.`;
  const names = (d.skus ?? []).map((k) => run.world.products.find((p) => p.sku === k)?.name ?? k).join(", ");
  return `Supplier truck late at ${store}: ${names} out. Traditional sends whole orders to the next store with everything; HyperSpeed weighs that against queues, moves stock between stores and offers substitutes.`;
}

const storeName = (run: Run, id: string | null | undefined) => run.world.stores.find((s) => s.id === id)?.name ?? id ?? "";
const min = (s: number) => `${(s / 60).toFixed(1)} min`;

/** What this stage is, in one sentence anyone can follow. */
const WHAT: Record<Stage, string> = {
  PLACED: "Your basket enters both systems at the same second. From here on each system makes its own decisions.",
  STORE_ASSIGNED: "Which dark store packs your order? The nearest one is not always the best: it may be out of stock or already swamped.",
  PICKING: "A picker walks the aisles to collect your items. Watch the pink dot: the walking route decides how long this takes.",
  PACKED: "Your bag is ready on the counter. Now it needs a rider, and in a rush the riders are the bottleneck.",
  RIDER_ASSIGNED: "Who carries your bag? The map shows every rider in the city at that moment: free ones that can be used, free ones that are not allowed, and busy ones.",
  OUT_FOR_DELIVERY: "The rider leaves the store and drives the real road route to your door.",
  DELIVERED: "Your order arrives. Compare total time, the promise, missing items and cost.",
};

function lines(run: Run, rec: OrderRecord, order: Order, stage: Stage, p: Policy): string[] {
  const hs = p === "HYPERSPEED";
  const c = order.created_t;
  switch (stage) {
    case "PLACED": {
      const d = rec.stages.PLACED;
      if (!d) return [];
      return hs
        ? [`Checks your ${d.items.length} item(s) at all ${run.world.stores.length} stores.`,
          d.demand ? `Demand in your zone: ${d.demand.last15} orders in the last 15 min, ${d.demand.trend}.` : "Reads local demand."]
        : [`Puts the order in the queue (position ${d.queuePosition ?? "?"}).`, "Checks stock store by store, nearest first. No demand forecast."];
    }
    case "STORE_ASSIGNED": {
      const d = rec.stages.STORE_ASSIGNED;
      if (!d) return ["Cancelled: nothing in stock."];
      const ch = d.candidates.find((x) => x.store === d.chosen)!;
      return [`${storeName(run, d.chosen)}: ${ch.distKm} km away, ${ch.itemsAvailable}/${ch.itemsTotal} items in stock, ${ch.queue} order(s) ahead in the picking queue.`,
        hs ? (d.chosen === d.nearest ? "The nearest store is also the fastest overall." : `Skipped the nearest store (${storeName(run, d.nearest)}): ${d.reason.split(":").slice(1).join(":").trim() || "slower overall"}.`)
          : d.missing.length ? `Not in stock anywhere: ${d.missing.join(", ")}, removed at checkout before you pay.`
            : d.chosen === d.nearest ? "Nearest store with every item. Picking queue and riders are not checked." : "Nearest store was missing items, so it went to the next store with everything."];
    }
    case "PICKING": {
      const d = rec.stages.PICKING;
      if (!d) return [];
      return [`Waited ${d.queueWaitMin} min for a free picker, then picked in ${min(d.pickS)}.`,
        hs ? `Shortest aisle route: ${d.walkM.toFixed(0)} m (list order would be ${d.otherMethodWalkM.toFixed(0)} m).`
          : `Items picked in list order: ${d.walkM.toFixed(0)} m of walking.`];
    }
    case "PACKED": {
      const d = rec.stages.PACKED;
      if (!d) return [];
      const ra = rec.stage_t.RIDER_ASSIGNED;
      return [`Bag ready at +${mmss(d.packedAt - c)}.`,
        ra !== undefined ? `Waits ${min(ra - d.packedAt)} on the counter for a rider.` : "Waiting for a rider…",
        ...(hs && d.batchId ? [`Shares a trip with ${d.batch.length - 1} nearby order(s) (${d.batchId}).`] : [])];
    }
    case "RIDER_ASSIGNED": {
      const d = rec.stages.RIDER_ASSIGNED;
      if (!d) return [];
      const home = d.candidates.find((x) => x.rider === d.chosen)?.home;
      return [`${d.chosen} assigned at +${mmss(rec.stage_t.RIDER_ASSIGNED! - c)}, reaches the store ${d.reachMin > 0 ? `in ${d.reachMin} min` : "immediately"}.`,
        hs ? (d.crossStore ? `Borrowed from ${storeName(run, home)}: any free rider in the city can be used.` : "Picked from all free riders in the city by joint assignment.")
          : `Only riders based at ${storeName(run, rec.store_id)} are allowed, first free one wins.`];
    }
    case "OUT_FOR_DELIVERY": {
      const d = rec.stages.OUT_FOR_DELIVERY;
      if (!d) return [];
      return [`Leaves the store at +${mmss(d.depart - c)}: ${d.routeKm} km by road.`,
        d.stops.length > 1 ? `You are stop ${d.stopIndex} of ${d.stops.length}.` : "Direct trip, no other stops."];
    }
    case "DELIVERED": {
      if (rec.delivered_t === null) return ["Not delivered."];
      const tot = rec.delivered_t - c;
      return [`Delivered in ${min(tot)}, ${rec.delivered_t <= order.promised_t ? "within" : "after"} the ${Math.round((order.promised_t - c) / 60)}-min promise.`,
        rec.missing.length ? `Removed at checkout (out of stock): ${rec.missing.join(", ")}.` : "Every item you ordered delivered.", `Cost of this delivery: ₹${rec.cost.toFixed(0)}.`];
    }
  }
}

/** When each system finished this stage (used for the running gap). */
function doneAt(rec: OrderRecord, s: Stage): number | undefined {
  if (s === "PICKING") return rec.stages.PICKING?.end;
  if (s === "RIDER_ASSIGNED") return rec.stages.RIDER_ASSIGNED?.arriveStore;   // rider actually at the store, not just named
  if (s === "DELIVERED") return rec.delivered_t ?? undefined;
  return rec.stage_t[s];
}

export default function StageStory({ run, recs, order, stage, t, moving }: {
  run: Run; recs: Record<Policy, OrderRecord>; order: Order; stage: Stage; t: number; moving: boolean;
}) {
  const i = STAGES.indexOf(stage);
  const tr = doneAt(recs.TRADITIONAL, stage), hs = doneAt(recs.HYPERSPEED, stage);
  const both = tr !== undefined && hs !== undefined && t >= Math.max(tr, hs);
  const gap = both ? (tr! - hs!) / 60 : 0;
  return (
    <section className="flip-up card-light overflow-hidden">
      <div className="flex flex-wrap items-center gap-3 border-b px-5 py-3">
        <span className="node-flip grid h-9 w-9 place-items-center rounded-full bg-black text-sm font-bold text-lime shadow-[0_6px_16px_-6px_rgba(0,0,0,.6)]">{i + 1}</span>
        <div className="flex-1">
          <h2 className="text-lg font-semibold">Stage {i + 1} of 7 · {STAGE_LABEL[stage]}</h2>
          <p className="text-sm text-neutral-600">{WHAT[stage]}</p>
        </div>
        {moving ? (
          <span className="flex items-center gap-1.5 rounded-full bg-neutral-100 px-3 py-1.5 text-xs font-semibold"><Loader2 size={13} className="animate-spin" /> clock running…</span>
        ) : both ? (
          <span className={`fade-up rounded-full px-3 py-1.5 text-sm font-semibold ${Math.abs(gap) < 0.1 ? "bg-neutral-100" : gap > 0 ? "bg-lime text-black" : "bg-[#ece7ff] text-[#5b3bf0]"}`}>
            {Math.abs(gap) < 0.1 ? "Level at this stage" : gap > 0 ? `HyperSpeed ${gap.toFixed(1)} min ahead` : `Traditional ${(-gap).toFixed(1)} min ahead`}
          </span>
        ) : null}
      </div>
      {activeAt(run, t).map((d, k) => {
        const m = DISRUPTION_META[d.type];
        const Icon = m.icon;
        return (
          <div key={k} className="flex items-start gap-2 border-b px-5 py-2 text-sm" style={{ background: m.color + "14" }}>
            <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full text-white" style={{ background: m.color }}><Icon size={12} /></span>
            <p><b>During this stage: {d.label}.</b> {during(run, d)}</p>
          </div>
        );
      })}
      <div className="grid md:grid-cols-2">
        {(["TRADITIONAL", "HYPERSPEED"] as Policy[]).map((p, k) => (
          <div key={p} className={`px-5 py-3 ${k ? "md:border-l" : ""}`} style={{ background: LIGHT[p].soft + "80" }}>
            <p className={`mb-1 text-xs font-semibold uppercase tracking-wide ${LIGHT[p].text}`}>{LIGHT[p].name}</p>
            {(recs[p].stage_t[stage] !== undefined && recs[p].stage_t[stage]! <= t) || (stage === "PLACED")
              ? <ul className="space-y-0.5 text-sm">{lines(run, recs[p], order, stage, p).map((l) => <li key={l}>• {l}</li>)}</ul>
              : <p className="text-sm text-neutral-500">Not there yet…</p>}
          </div>
        ))}
      </div>
    </section>
  );
}
