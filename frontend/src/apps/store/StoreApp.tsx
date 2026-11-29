import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../../shared/api/client";
import type { InventoryOut, Order, StoreQueue } from "../../shared/api/types";
import { useSession } from "../../shared/auth/session";
import { LoginGate } from "../../shared/components/LoginGate";
import { Shell } from "../../shared/components/Shell";
import * as I from "../../shared/components/icons";
import { useToast } from "../../shared/components/toast";
import { Button, Chip, Empty, ErrorState, Loading, Progress } from "../../shared/components/ui";
import { useLive } from "../../shared/live/useLive";
import { RoadMap, type RoadMapData } from "../../shared/map/RoadMap";
import { ago, assignmentLabel, clock, shortId, waitLabel } from "../../shared/util/format";
import { ConditionsBanner, MissingButton, StoreTransfers } from "../../shared/components/step6";

export default function StoreApp() {
  return (
    <LoginGate role="store">
      <StoreHome />
    </LoginGate>
  );
}

function StoreHome() {
  const s = useSession("store")!;
  const [tab, setTab] = useState<"queue" | "stock" | "map">("queue");
  const toast = useToast();
  const queueKey = ["store", s.subjectId, "queue"];
  const [flash, setFlash] = useState<Set<string>>(new Set());

  const live = useLive({
    role: "store",
    enabled: true,
    snapshotKeys: [queueKey],
    versionsFrom: (get) =>
      ((get(queueKey) as StoreQueue | undefined)?.orders ?? []).map((o) => ({ entity_type: "order", entity_id: o.id, version: o.version })),
    invalidate: (ev) => (ev.entity_type === "store_inventory" ? [["store", s.subjectId, "inventory"]]
      : [queueKey, ["store", s.subjectId, "inventory"], ["store", s.subjectId, "map"]]),
    onEvent: (ev) => {
      if (ev.type === "OrderConfirmed") toast(`New order ${shortId(String(ev.order_id))}`, "ok");
      if (ev.order_id) {
        const id = String(ev.order_id);
        setFlash((f) => new Set(f).add(id));
        setTimeout(() => setFlash((f) => { const n = new Set(f); n.delete(id); return n; }), 1300);
      }
    },
  });

  return (
    <Shell role="store" live={live.status}>
      <div className="row between wrap" style={{ marginBottom: 10 }}>
        <h1>{s.displayName}</h1>
        <span className="small muted">Store {s.subjectId}</span>
      </div>
      <StoreForecast />
      <ConditionsBanner role="store" />
      <StoreTransfers storeId={s.subjectId} />
      <div className="tabs">
        <button className={tab === "queue" ? "on" : ""} onClick={() => setTab("queue")}><I.Box size={16} /> Order queue</button>
        <button className={tab === "stock" ? "on" : ""} onClick={() => setTab("stock")} data-testid="tab-stock"><I.Store size={16} /> Stock</button>
        <button className={tab === "map" ? "on" : ""} onClick={() => setTab("map")} data-testid="tab-map"><I.Map size={16} /> Map</button>
      </div>
      {tab === "queue" && <Queue storeId={s.subjectId} flash={flash} />}
      {tab === "stock" && <Stock storeId={s.subjectId} />}
      {tab === "map" && <StoreMap storeId={s.subjectId} />}
    </Shell>
  );
}

function Queue({ storeId, flash }: { storeId: string; flash: Set<string> }) {
  const q = useQuery({ queryKey: ["store", storeId, "queue"], queryFn: () => api.get<StoreQueue>("/store/queue", "store"), refetchInterval: 30_000 });
  if (q.isPending) return <Loading rows={3} label="Loading queue" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const orders = q.data.orders;
  const lanes = [
    { id: "CONFIRMED", title: "New", icon: <I.Bolt size={16} />, list: orders.filter((o) => o.status === "CONFIRMED") },
    // packing priority (Step 4): bags whose rider arrives soonest first; picking itself stays first-come
    { id: "PICKING", title: "Picking · pack first at top", icon: <I.Bag size={16} />, list: orders.filter((o) => o.status === "PICKING")
      .sort((a, b) => (a.assignment?.rider_arrival_at ?? "~") .localeCompare(b.assignment?.rider_arrival_at ?? "~") || a.created_at.localeCompare(b.created_at)) },
    { id: "PACKED", title: "Packed", icon: <I.Box size={16} />, list: orders.filter((o) => o.status === "PACKED") },
  ];
  const out = orders.filter((o) => o.status === "PICKED_UP");
  return (
    <div className="stack">
      <div className="kanban">
        {lanes.map((l) => (
          <section className="lane" key={l.id} data-testid={`lane-${l.id}`}>
            <div className="lane-head">
              <h2>{l.icon}{l.title}</h2>
              <span className="lane-count">{l.list.length}</span>
            </div>
            {l.list.length === 0 && <p className="small muted" style={{ padding: "18px 6px", textAlign: "center" }}>Nothing here.</p>}
            {l.list.map((o) => <Ticket key={o.id} o={o} storeId={storeId} flash={flash.has(o.id)} />)}
          </section>
        ))}
      </div>
      {out.length > 0 && (
        <section className="card flat">
          <div className="section-title" style={{ marginBottom: 8 }}>Collected by rider (last 2 hours)</div>
          <div className="row wrap">
            {out.map((o) => <Chip key={o.id} tone="ok">{shortId(o.id)} · {clock(o.created_at)}</Chip>)}
          </div>
        </section>
      )}
    </div>
  );
}

function RiderStatus({ o }: { o: Order }) {
  const a = o.assignment;
  if (a && ["OFFERED", "ACCEPTED", "AT_STORE"].includes(a.status))
    return <Chip tone={a.status === "AT_STORE" ? "ok" : a.status === "ACCEPTED" ? "brand" : "info"} dot>
      <I.Bike size={12} /> {a.status === "OFFERED" ? "Offer sent" : `${a.rider_name.replace(" (demo rider)", "")} · ${assignmentLabel(a.status)}`}
      {a.rider_arrival_at && a.status !== "AT_STORE" ? ` · arrives ~${clock(a.rider_arrival_at)}` : ""}
      {(a.trip_orders ?? 1) > 1 ? " · batch: pack both bags" : ""}
    </Chip>;
  if (o.waiting_since) return <Chip tone="warn" dot title={`Waiting since ${clock(o.waiting_since)}`}>{waitLabel(o.waiting_reason)}</Chip>;
  return <Chip>Finding rider</Chip>;
}

function useAction(storeId: string) {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: ({ path, body, key }: { path: string; body?: unknown; key: string }) => api.cmd<Order>(path, "store", body, key),
    onSuccess: (o) => {
      qc.setQueryData<StoreQueue>(["store", storeId, "queue"], (prev) =>
        prev ? { ...prev, orders: prev.orders.map((x) => (x.id === o.id && o.version >= x.version ? o : x)) } : prev);
    },
    onError: (e) => toast((e as Error).message, "bad"),
  });
}

function Ticket({ o, storeId, flash }: { o: Order; storeId: string; flash: boolean }) {
  const act = useAction(storeId);
  const [startKey] = useState(newKey);
  const [packKey] = useState(newKey);
  const picked = o.items.filter((i) => i.picked).length;
  const all = picked === o.items.length;
  const units = o.items.reduce((s, i) => s + i.qty, 0);
  return (
    <article className={`ticket ${flash ? "flash" : ""}`} data-testid={`ticket-${o.id}`}>
      <div className="row between">
        <span className="ticket-id">{shortId(o.id)}</span>
        <span className="small muted">{ago(o.created_at)}</span>
      </div>
      <div className="row wrap"><RiderStatus o={o} />{o.late && <Chip tone="bad">Late</Chip>}</div>
      {o.status === "PICKING" ? (
        <div className="stack-sm">
          {o.items.map((i) => (
            <div key={i.id} className="row" style={{ gap: 4 }}>
              <span className="grow"><PickRow o={o} itemId={i.id} storeId={storeId} name={i.name} qty={i.qty} picked={i.picked} sub={i.substitute_name} /></span>
              {!i.picked && <MissingButton orderId={o.id} sku={i.sku} qty={i.qty} />}
            </div>
          ))}
          <div className="row between small"><span className="muted">{picked} of {o.items.length} ticked</span></div>
          <Progress value={picked} max={o.items.length} tone={all ? "ok" : ""} />
        </div>
      ) : (
        <ul style={{ margin: 0, paddingLeft: 18 }} className="small">
          {o.items.map((i) => <li key={i.id}>{i.name} <b>× {i.qty}</b></li>)}
        </ul>
      )}
      <div className="row between small muted"><span>{o.items.length} lines · {units} units</span><span>If missing: {o.missing_item_mode.replace("_", " ").toLowerCase()}</span></div>
      {o.status === "CONFIRMED" && (
        <Button variant="primary" block loading={act.isPending} onClick={() => act.mutate({ path: `/store/orders/${o.id}/start-picking`, key: startKey })} data-testid="start-picking">
          Start picking
        </Button>
      )}
      {o.status === "PICKING" && (
        <>
          <Button variant="success" block disabled={!all} loading={act.isPending} onClick={() => act.mutate({ path: `/store/orders/${o.id}/pack`, key: packKey })} data-testid="mark-packed">
            <I.Check size={16} /> Mark packed
          </Button>
          {!all && <span className="tiny muted" style={{ textAlign: "center" }}>Tick every item to pack.</span>}
        </>
      )}
      {o.status === "PACKED" && <div className="banner ok small"><I.Check size={16} /> Ready for pickup at the counter.</div>}
      {o.recovery_status && <div className="banner warn small"><I.Alert size={16} /> Recovery: {o.recovery_status.replaceAll("_", " ").toLowerCase()}</div>}
    </article>
  );
}

function PickRow({ o, itemId, storeId, name, qty, picked, sub }: {
  o: Order; itemId: string; storeId: string; name: string; qty: number; picked: boolean; sub: string | null;
}) {
  const act = useAction(storeId);
  const [local, setLocal] = useState<boolean | null>(null);
  const shown = local ?? picked;
  return (
    <label className={`check ${shown ? "on" : ""}`} data-testid={`pick-${itemId}`}>
      <input
        type="checkbox"
        checked={shown}
        onChange={(e) => {
          const next = e.target.checked;
          setLocal(next); // optimistic: the tick shows at once, reverted if the server refuses
          act.mutate(
            { path: `/store/orders/${o.id}/items/${itemId}/pick`, body: { picked: next }, key: newKey() },
            { onError: () => setLocal(null), onSuccess: () => setLocal(null) },
          );
        }}
      />
      <span className="grow">
        {name}
        {sub && <span className="tiny muted" style={{ display: "block" }}>Substitute if missing: {sub}</span>}
      </span>
      <span className="qty">× {qty}</span>
    </label>
  );
}

function StoreMap({ storeId }: { storeId: string }) {
  const q = useQuery({ queryKey: ["store", storeId, "map"], queryFn: () => api.get<RoadMapData>("/store/map", "store"),
    refetchInterval: 30_000, placeholderData: (p) => p });
  if (q.isPending) return <Loading label="Loading map" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} title="Map unavailable" />;
  const riders = q.data.points.filter((p) => p.kind === "rider");
  return (
    <div className="stack">
      <RoadMap role="store" data={q.data} height={460} testId="road-map-store" />
      {riders.length === 0 ? <Empty title="No assigned riders right now" icon={<I.Bike size={24} />}>
        Riders appear here at their saved or last-known point once an order from this store is assigned.</Empty> : (
        <div className="table-wrap">
          <table className="t">
            <thead><tr><th>Rider</th><th>Task</th><th>Shown at</th></tr></thead>
            <tbody>{riders.map((r) => (
              <tr key={r.id}><td className="small"><b>{r.id}</b> {r.name}</td><td className="small">{(r.status ?? "").replace("_", " ").toLowerCase()}</td>
                <td className="small muted">{r.label}</td></tr>))}</tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Stock({ storeId }: { storeId: string }) {
  const [q, setQ] = useState("");
  const [dq, setDq] = useState("");
  const [low, setLow] = useState(false);
  const [page, setPage] = useState(0);
  useEffect(() => {
    const t = setTimeout(() => { setDq(q); setPage(0); }, 250);
    return () => clearTimeout(t);
  }, [q]);
  const size = 50;
  const inv = useQuery({
    queryKey: ["store", storeId, "inventory", dq, low, page],
    queryFn: () => api.get<InventoryOut>(`/store/inventory?limit=${size}&offset=${page * size}&low=${low}${dq ? `&q=${encodeURIComponent(dq)}` : ""}`, "store"),
    placeholderData: (p) => p,
  });
  return (
    <div className="stack">
      <div className="row wrap">
        <div className="search grow" style={{ minWidth: 220 }}>
          <I.Search size={16} />
          <input className="input" placeholder="Search by name or SKU" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="seg">
          <button className={!low ? "on" : ""} onClick={() => { setLow(false); setPage(0); }}>All</button>
          <button className={low ? "on" : ""} onClick={() => { setLow(true); setPage(0); }}>Low (≤ 3 available)</button>
        </div>
      </div>
      {inv.isPending && <Loading rows={4} label="Loading stock" />}
      {inv.isError && <ErrorState error={inv.error} onRetry={() => inv.refetch()} />}
      {inv.data && (
        <>
          <div className="row wrap small subtle">
            <span>Totals for this store: <b>{inv.data.sum_on_hand}</b> on hand · <b>{inv.data.sum_reserved}</b> reserved · <b>{inv.data.sum_on_hand - inv.data.sum_reserved}</b> available</span>
            {inv.isFetching && <span className="spin" style={{ width: 14, height: 14, borderWidth: 2 }} />}
          </div>
          {inv.data.items.length === 0 ? (
            <Empty title="No matching stock" />
          ) : (
            <div className="table-wrap">
              <table className="t" data-testid="stock-table">
                <thead><tr><th>Product</th><th className="hide-sm">Category</th><th className="num">On hand</th><th className="num">Reserved</th><th className="num">Available</th></tr></thead>
                <tbody>
                  {inv.data.items.map((i) => (
                    <tr key={i.sku} className={i.available <= 0 ? "hl" : ""}>
                      <td><div className="strong">{i.name}</div><div className="tiny muted mono">{i.sku}</div></td>
                      <td className="hide-sm small subtle">{i.category}</td>
                      <td className="num">{i.on_hand}</td>
                      <td className="num">{i.reserved}</td>
                      <td className="num"><b style={{ color: i.available <= 0 ? "var(--bad)" : i.available <= 3 ? "var(--warn)" : undefined }}>{i.available}</b></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="row between small">
            <span className="muted">{inv.data.total} products · page {page + 1} of {Math.max(1, Math.ceil(inv.data.total / size))}</span>
            <div className="row">
              <Button size="sm" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>Previous</Button>
              <Button size="sm" disabled={(page + 1) * size >= inv.data.total} onClick={() => setPage((p) => p + 1)}>Next</Button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}


// Step 5: own store only - rush warning (expected pickups vs packing capacity) and low-stock risk. Warnings only.
function StoreForecast() {
  const q = useQuery({ queryKey: ["store", "forecast"], queryFn: () => api.get<any>("/store/forecast", "store"), refetchInterval: 30_000 });
  const st = q.data?.available ? q.data.store : null;
  if (!st) return null;
  return (
    <div className="stack-sm" style={{ marginBottom: 10 }} data-testid="store-forecast">
      {st.rush_warning && <div className="banner warn small"><I.Alert size={16} /> Rush expected: about {Math.round(st.expected_pickups_15min)} pickups in the next 15 min, more than the pickers can usually pack ({st.pack_capacity_15min}). Warning only.</div>}
      {st.stock_risk?.length > 0 && <div className="banner info small"><I.Box size={16} /> Low-stock risk before restock: {st.stock_risk.slice(0, 4).map((x: any) => `${x.sku} (${x.unreserved} left, ~${x.expected_units} expected)`).join(", ")}.</div>}
    </div>
  );
}
