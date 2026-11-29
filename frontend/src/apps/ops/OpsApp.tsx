import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../../shared/api/client";
import type { OpsHealth, OpsOverview, Order } from "../../shared/api/types";
import { LoginGate } from "../../shared/components/LoginGate";
import { Shell } from "../../shared/components/Shell";
import * as I from "../../shared/components/icons";
import { useToast } from "../../shared/components/toast";
import { Button, Card, Chip, Empty, ErrorState, Kpi, Loading } from "../../shared/components/ui";
import { useLive } from "../../shared/live/useLive";
import { RoadMap, type RoadMapData } from "../../shared/map/RoadMap";
import { SimPanel, useSimStatus } from "./SimPanel";
import { OpsStep6Tab } from "../../shared/components/step6";
import { ReplayTab } from "../../shared/components/replay";
import {
  DASH, ago, assignmentLabel, clock, duration, orderLabel, orderTone, riderLabel, riderTone, shortId, waitLabel,
} from "../../shared/util/format";

export default function OpsApp() {
  return (
    <LoginGate role="ops">
      <OpsHome />
    </LoginGate>
  );
}

const OV = ["ops", "overview"];
const MAP = ["ops", "road-map"];
const HEALTH = ["ops", "health"];

function OpsHome() {
  const [tab, setTab] = useState<"live" | "health" | "map" | "sim" | "forecast" | "step6" | "replay">("live");
  const sim = useSimStatus();
  const simOn = !!sim.data?.clock.enabled;
  const live = useLive({
    role: "ops",
    enabled: true,
    snapshotKeys: [OV],
    versionsFrom: (get) =>
      ((get(OV) as OpsOverview | undefined)?.orders ?? []).map((o) => ({ entity_type: "order", entity_id: o.id, version: o.version })),
    invalidate: (ev) => (ev.entity_type === "alert" ? [HEALTH] : [OV, MAP]),
  });
  const ov = useQuery({ queryKey: OV, queryFn: () => api.get<OpsOverview>("/ops/overview", "ops"), refetchInterval: 10_000 });
  const health = useQuery({ queryKey: HEALTH, queryFn: () => api.get<OpsHealth>("/ops/health", "ops"), refetchInterval: 3_000 });

  const openAlerts = health.data?.alerts.length ?? 0;
  return (
    <div className="ops-body" style={{ minHeight: "100%" }}>
      <Shell role="ops" live={live.status}>
        <div className="row between wrap" style={{ marginBottom: 12 }}>
          <h1>Operations</h1>
          <span className="small muted">{ov.data ? `Updated ${clock(ov.data.generated_at)}` : ""}</span>
        </div>
        {ov.isPending && <Loading rows={2} label="Loading operations" />}
        {ov.isError && <ErrorState error={ov.error} onRetry={() => ov.refetch()} />}
        {ov.data && <Kpis ov={ov.data} />}
        <div className="tabs" style={{ marginTop: 16 }}>
          <button className={tab === "live" ? "on" : ""} onClick={() => setTab("live")}><I.Activity size={16} /> Live orders</button>
          <button className={tab === "health" ? "on" : ""} onClick={() => setTab("health")} data-testid="tab-health">
            <I.Gauge size={16} /> Service health {openAlerts > 0 && <span className="badge-count">{openAlerts}</span>}
          </button>
          <button className={tab === "map" ? "on" : ""} onClick={() => setTab("map")}><I.Map size={16} /> Location view</button>
          <button className={tab === "forecast" ? "on" : ""} onClick={() => setTab("forecast")} data-testid="tab-forecast">
            <I.Gauge size={16} /> Forecast & standby
          </button>
          <button className={tab === "step6" ? "on" : ""} onClick={() => setTab("step6")} data-testid="tab-step6">
            <I.Alert size={16} /> Rain, shortage & recovery
          </button>
          <button className={tab === "replay" ? "on" : ""} onClick={() => setTab("replay")} data-testid="tab-replay">
            <I.Clock size={16} /> Side-by-side replay
          </button>
          {simOn && (
            <button className={tab === "sim" ? "on" : ""} onClick={() => setTab("sim")} data-testid="tab-sim">
              <I.Clock size={16} /> Live replay
            </button>
          )}
        </div>
        {tab === "live" && ov.data && <LiveTab ov={ov.data} />}
        {tab === "health" && <HealthTab q={health} />}
        {tab === "map" && <MapTab health={health.data} />}
        {tab === "sim" && simOn && sim.data && <SimPanel status={sim.data} />}
        {tab === "forecast" && <ForecastTab />}
        {tab === "step6" && <OpsStep6Tab />}
        {tab === "replay" && <ReplayTab />}
      </Shell>
    </div>
  );
}

function Kpis({ ov }: { ov: OpsOverview }) {
  const m = ov.metrics;
  return (
    <div className="kpis" data-testid="kpis">
      <Kpi label="Active orders" value={<span data-testid="kpi-active">{m.active}</span>} />
      <Kpi label="Delivered" value={<span data-testid="kpi-delivered">{m.delivered}</span>} />
      <Kpi label="Cancelled" value={m.cancelled} />
      <Kpi label="Avg delivery time" value={m.avg_delivery_s === null ? DASH : duration(m.avg_delivery_s)} note="order placed → delivered" />
      <Kpi
        label="Delivered by first ETA"
        value={m.delivered_by_first_eta_pct === null ? DASH : `${m.delivered_by_first_eta_pct}%`}
        note={<span title={m.delivered_by_first_eta_note}>{m.delivered_by_first_eta} of {m.delivered_with_first_eta} · temporary measure, not the final SLA</span>}
      />
    </div>
  );
}

// Step 4: "Why this decision?" - the bounded explanation saved with each smart-dispatch offer.
type Explanation = { order_id: string; created_at: string | null; explanation: Record<string, any> };

function WhyPanel({ orderId, onClose }: { orderId: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["ops", "why", orderId], queryFn: () => api.get<Explanation>(`/ops/orders/${orderId}/explanation`, "ops"), retry: false });
  const e = q.data?.explanation;
  const min = (s?: number) => (s === undefined || s === null ? DASH : `${(s / 60).toFixed(1)} min`);
  return (
    <tr><td colSpan={8}>
      <div className="card stack-sm" data-testid="why-panel" style={{ margin: "6px 0" }}>
        <div className="row between"><b>Why this decision? · {shortId(orderId)}</b><Button size="sm" onClick={onClose}>Close</Button></div>
        {q.isPending && <Loading label="Loading explanation" />}
        {q.isError && <p className="small muted">{(q.error as Error).message}</p>}
        {e && (
          <div className="small stack-sm">
            <div>Policy <b>{e.policy}</b> ({e.policy_version}) · store <b>{e.store}</b> · rider <b>{e.rider}</b> · {e.batched ? <Chip tone="brand">batch of {e.orders.length}</Chip> : "solo trip"} · condition {e.condition} · matching {e.matching}{e.fallback ? " (fallback)" : ""}</div>
            <div>Predicted: rider at store in {min(e.predicted?.arrive_store_s)} · bags ready in {min(e.predicted?.bags_ready_s)} · leaves in {min(e.predicted?.leave_store_s)} · back at a store in {min(e.predicted?.back_at_store_s)}</div>
            <div>Drops (in order): {(e.orders as string[]).map((x) => `${shortId(x)} in ${min(e.predicted?.completion_s?.[x])}`).join(" → ")}</div>
            {e.pair && <div>Batch: added delay {Object.entries(e.pair.added_delay_s as Record<string, number>).map(([k, v]) => `${shortId(k)} +${(v / 60).toFixed(1)} min`).join(", ")} · rider time saved {min(e.pair.saving_s)}</div>}
            <div>Score {e.score} (lower is better): {Object.entries(e.score_parts ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</div>
            <div>Safety Guard: {e.safety_guard?.allowed ? "passed" : "blocked"} · cautious trip {min(e.safety_guard?.cautious_trip_s)}</div>
            {(e.alternatives?.length > 0 || e.rejected_riders?.length > 0) && (
              <div>Not chosen: {[...(e.alternatives ?? []), ...(e.rejected_riders ?? [])].map((x: any) => `${x.rider} (${x.reason}${x.score ? `, score ${x.score}` : ""})`).join("; ")}</div>
            )}
          </div>
        )}
      </div>
    </td></tr>
  );
}

function OrderRow({ o }: { o: Order }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [key] = useState(newKey);
  const [why, setWhy] = useState(false);
  const cancel = useMutation({
    mutationFn: () => api.cmd<Order>(`/ops/orders/${o.id}/cancel`, "ops", { reason: "ops_cancel" }, key),
    onSuccess: () => { qc.invalidateQueries({ queryKey: OV }); toast("Order cancelled", "ok"); },
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const a = o.assignment;
  return (
    <>
    <tr className={o.late ? "hl" : ""} data-testid={`ops-order-${o.id}`} data-status={o.status}>
      <td className="mono strong">{shortId(o.id)}</td>
      <td><Chip tone={orderTone(o.status)}>{orderLabel(o.status)}</Chip></td>
      <td className="small">{o.store_id}</td>
      <td className="small">{a ? <span>{a.rider_name.replace(" (demo rider)", "")}<span className="muted"> · {assignmentLabel(a.status)}{(a.trip_orders ?? 1) > 1 ? " · batch" : ""}</span></span>
        : o.waiting_since ? <Chip tone="warn">{waitLabel(o.waiting_reason)}</Chip> : <span className="muted">{DASH}</span>}</td>
      <td className="small nowrap">{o.eta_at ? `${clock(o.eta_at)} · ${o.eta_label}` : o.status === "DELIVERED" || o.status === "CANCELLED" ? DASH : "ETA unavailable"}</td>
      <td className="small nowrap">{clock(o.first_eta_at)} {o.late && <Chip tone="bad">late</Chip>}</td>
      <td className="small muted nowrap">{ago(o.created_at)}</td>
      <td className="right nowrap">
        {a && <Button size="sm" onClick={() => setWhy((x) => !x)} data-testid={`why-${o.id}`}>Why?</Button>}{" "}
        {o.cancellable && <Button size="sm" variant="danger" loading={cancel.isPending} onClick={() => cancel.mutate()}>Cancel</Button>}
      </td>
    </tr>
    {why && <WhyPanel orderId={o.id} onClose={() => setWhy(false)} />}
    </>
  );
}

function LiveTab({ ov }: { ov: OpsOverview }) {
  const [filter, setFilter] = useState<"open" | "all">("open");
  const orders = filter === "open" ? ov.orders.filter((o) => !["DELIVERED", "CANCELLED"].includes(o.status)) : ov.orders;
  const rc = ov.rider_counts;
  const totalR = Object.values(rc).reduce((a, b) => a + b, 0) || 1;
  return (
    <div className="ops-grid">
      <div className="stack">
        <Card title="Orders" icon={<I.Activity size={18} />} actions={
          <div className="seg"><button className={filter === "open" ? "on" : ""} onClick={() => setFilter("open")}>Open</button>
            <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>Last 30 min</button></div>}>
          {orders.length === 0 ? <Empty title="No orders right now" icon={<I.Bag size={24} />}>New orders appear here live.</Empty> : (
            <div className="table-wrap">
              <table className="t" data-testid="ops-orders">
                <thead><tr><th>Order</th><th>Status</th><th>Store</th><th>Rider</th><th>ETA</th><th>First ETA</th><th>Age</th><th /></tr></thead>
                <tbody>{orders.map((o) => <OrderRow key={o.id} o={o} />)}</tbody>
              </table>
            </div>
          )}
        </Card>
        <div className="row top wrap" style={{ gap: 14, alignItems: "stretch" }}>
          <Card title={`Waiting for a rider (${ov.waiting.length})`} className="grow" icon={<I.Clock size={18} />}>
            {ov.waiting.length === 0 ? <p className="small muted">No orders waiting.</p> : ov.waiting.map((o) => (
              <div key={o.id} className="row between small" style={{ padding: "6px 0", borderBottom: "1px solid var(--line-2)" }}>
                <span className="mono">{shortId(o.id)}</span><span>{waitLabel(o.waiting_reason)}</span><span className="muted">{ago(o.waiting_since)}</span>
              </div>
            ))}
          </Card>
          <Card title={`Later than first ETA (${ov.late.length})`} className="grow" icon={<I.Alert size={18} />}>
            {ov.late.length === 0 ? <p className="small muted">Nothing late.</p> : ov.late.map((o) => (
              <div key={o.id} className="row between small" style={{ padding: "6px 0", borderBottom: "1px solid var(--line-2)" }}>
                <span className="mono">{shortId(o.id)}</span><span>{orderLabel(o.status)}</span><span className="muted">first ETA {clock(o.first_eta_at)}</span>
              </div>
            ))}
          </Card>
        </div>
      </div>
      <div className="stack">
        <Card title="Store load" icon={<I.Store size={18} />}>
          <div className="stack-sm">
            {ov.store_load.map((s) => {
              const tot = s.new + s.picking + s.packed + s.out;
              const max = Math.max(1, ...ov.store_load.map((x) => x.new + x.picking + x.packed + x.out));
              return (
                <div key={s.store_id} className="bar-row" title={s.name}>
                  <span className="strong">{s.store_id} <span className="tiny muted">{s.name.split(" ").slice(-1)[0]}</span></span>
                  <div className="stackbar" style={{ width: `${(tot / max) * 100}%`, minWidth: tot ? 12 : 0 }}>
                    <div style={{ flex: s.new, background: "#2876d8" }} /><div style={{ flex: s.picking, background: "#5b4cf0" }} />
                    <div style={{ flex: s.packed, background: "#c77700" }} /><div style={{ flex: s.out, background: "#12a26a" }} />
                  </div>
                  <span className="right strong">{tot}</span>
                </div>
              );
            })}
            <div className="legend"><span><i style={{ background: "#2876d8" }} />New</span><span><i style={{ background: "#5b4cf0" }} />Picking</span>
              <span><i style={{ background: "#c77700" }} />Packed</span><span><i style={{ background: "#12a26a" }} />Out</span></div>
          </div>
        </Card>
        <Card title="Riders" icon={<I.Bike size={18} />}>
          <div className="stackbar" style={{ height: 14, marginBottom: 8 }}>
            <div style={{ width: `${(rc.IDLE / totalR) * 100}%`, background: "#12a26a" }} /><div style={{ width: `${(rc.BUSY / totalR) * 100}%`, background: "#5b4cf0" }} />
            <div style={{ width: `${(rc.ON_BREAK / totalR) * 100}%`, background: "#c77700" }} />
            <div style={{ width: `${((rc.RETURNING ?? 0) / totalR) * 100}%`, background: "#2876d8" }} />
          </div>
          <div className="legend" style={{ marginBottom: 10 }}>
            <span><i style={{ background: "#12a26a" }} />Available {rc.IDLE}</span><span><i style={{ background: "#5b4cf0" }} />Busy {rc.BUSY}</span>
            <span><i style={{ background: "#c77700" }} />Break {rc.ON_BREAK}</span>
            {(rc.RETURNING ?? 0) > 0 && <span><i style={{ background: "#2876d8" }} />Returning {rc.RETURNING}</span>}
            <span><i style={{ background: "#dfe1ea" }} />Off duty {rc.OFF_DUTY}</span>
          </div>
          <div className="table-wrap" style={{ maxHeight: 360, overflowY: "auto" }}>
            <table className="t">
              <thead><tr><th>Rider</th><th>Status</th><th className="num">Work</th><th className="num">Shift</th></tr></thead>
              <tbody>
                {ov.riders.filter((r) => r.status !== "OFF_DUTY").map((r) => (
                  <tr key={r.id}>
                    <td className="small"><b>{r.id}</b> {r.name.replace(" (demo rider)", "")}</td>
                    <td><Chip tone={riderTone(r.status)}>{riderLabel(r.status)}</Chip>{r.needs_break && <Chip tone="warn">needs break</Chip>}</td>
                    <td className="num small">{duration(r.work_s)}</td>
                    <td className="num small">{duration(r.shift_s)}</td>
                  </tr>
                ))}
                {ov.riders.every((r) => r.status === "OFF_DUTY") && <tr><td colSpan={4} className="small muted">All riders are off duty.</td></tr>}
              </tbody>
            </table>
          </div>
        </Card>
      </div>
    </div>
  );
}

function HealthTab({ q }: { q: ReturnType<typeof useQuery<OpsHealth>> }) {
  const qc = useQueryClient();
  const toast = useToast();
  const fault = useMutation({
    mutationFn: (mode: string) => api.cmd("/ops/dev/routing-fault", "ops", { mode }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: HEALTH }); toast("Routing fault mode updated", "ok"); },
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const condition = useMutation({
    mutationFn: (c: string) => api.cmd("/ops/dev/travel-condition", "ops", { condition: c }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: HEALTH }); toast("Travel condition updated (routing preview)", "ok"); },
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const resolve = useMutation({
    mutationFn: (id: number) => api.cmd(`/ops/alerts/${id}/resolve`, "ops", {}),
    onSuccess: () => qc.invalidateQueries({ queryKey: HEALTH }),
  });
  if (q.isPending) return <Loading rows={3} label="Checking services" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const h = q.data;
  const names = ["api", "outbox-relay", "store-worker", "dispatch-worker", "scheduler"];
  return (
    <div className="ops-grid">
      <div className="stack">
        <Card title="Processes" icon={<I.Activity size={18} />} actions={<span className="row small">
          <Chip tone={h.db_ok ? "ok" : "bad"} dot>PostgreSQL</Chip><Chip tone={h.redis_ok ? "ok" : "bad"} dot>Redis</Chip></span>}>
          {names.map((n) => {
            const ps = h.processes.filter((p) => p.name === n);
            const up = ps.filter((p) => p.healthy);
            return (
              <div key={n} className="proc" data-testid={`proc-${n}`}>
                <span className={`dot ${up.length ? "" : "bad"}`} />
                <span><b>{n}</b> <span className="muted small">{up.length ? `${up.length} running` : "no heartbeat"}</span></span>
                <span className="small muted">{ps[0] ? `beat ${ps[0].age_s}s ago` : DASH}</span>
              </div>
            );
          })}
          <p className="tiny muted" style={{ marginTop: 8 }}>Heartbeats every 5 s; unhealthy after 20 s without one.</p>
        </Card>
        <Card title="Streams" icon={<I.Refresh size={18} />} actions={<span className="small muted">outbox waiting: <b>{h.outbox_unpublished}</b></span>}>
          <div className="table-wrap">
            <table className="t">
              <thead><tr><th>Stream</th><th className="num">Length</th><th>Group</th><th className="num">Pending</th><th className="num">Backlog</th><th className="num">DLQ</th></tr></thead>
              <tbody>
                {h.streams.map((s) => {
                  const dlq = h.dlq.find((d) => d.stream === `${s.stream}.dlq`)?.length ?? 0;
                  const groups = s.groups.length ? s.groups : [{ name: "live readers only", pending: 0, lag: null, consumers: 0 }];
                  return groups.map((g, i) => (
                    <tr key={s.stream + g.name}>
                      {i === 0 && <td rowSpan={groups.length} className="mono small">{s.stream}</td>}
                      {i === 0 && <td rowSpan={groups.length} className="num">{s.length}</td>}
                      <td className="small">{g.name}</td>
                      <td className="num">{g.pending}</td>
                      <td className="num">{g.lag ?? DASH}</td>
                      {i === 0 && <td rowSpan={groups.length} className="num">{dlq ? <Chip tone="bad">{dlq}</Chip> : 0}</td>}
                    </tr>
                  ));
                })}
              </tbody>
            </table>
          </div>
          <p className="tiny muted" style={{ marginTop: 8 }}>Dead letters saved in PostgreSQL: {h.dead_letters}.</p>
        </Card>
      </div>
      <div className="stack">
        <Card title="Routing circuit breakers" icon={<I.Shield size={18} />}>
          {h.breakers.length === 0 ? <p className="small muted">No process has reported a breaker yet.</p> : h.breakers.map((b) => (
            <div key={b.process + b.instance} className="proc" data-testid="breaker">
              <span className={`dot ${b.state === "CLOSED" ? "" : "bad"}`} style={b.state === "HALF_OPEN" ? { background: "var(--warn)" } : undefined} />
              <span className="small">
                <b>{b.process.split("@")[0]}</b> → OSRM {b.instance}{" "}
                <span className="muted">
                  {b.failures_in_window}/{b.calls_in_window} failed · p50 {b.latency_p50_ms ?? DASH} ms · p95 {b.latency_p95_ms ?? DASH} ms
                  {" · "}{Object.entries(b.sources).map(([k, v]) => `${k} ${v}`).join(", ") || "no calls yet"}
                </span>
              </span>
              <Chip tone={b.state === "CLOSED" ? "ok" : b.state === "OPEN" ? "bad" : "warn"}>{b.state.replace("_", "-")}</Chip>
            </div>
          ))}
          {h.dev_controls.enabled && (
            <>
              <hr className="divider" />
              <div className="section-title">Development control · routing</div>
              <div className="row wrap" style={{ marginTop: 8 }}>
                <div className="seg">
                  {(["none", "fail", "slow"] as const).map((m) => (
                    <button key={m} className={h.dev_controls.routing_fault === m ? "on" : ""} onClick={() => fault.mutate(m)} data-testid={`fault-${m}`}>
                      {m === "none" ? "Normal" : m === "fail" ? "Force failure" : "Force slow"}
                    </button>
                  ))}
                </div>
              </div>
              <p className="tiny muted" style={{ marginTop: 6 }}>Applied inside every process that makes routing calls (API and dispatch worker) within about a second.</p>
              <div className="section-title" style={{ marginTop: 12 }}>Development control · travel condition (routing preview, not full Rain Mode)</div>
              <div className="row wrap" style={{ marginTop: 8 }}>
                <div className="seg">
                  {(["DRY", "LIGHT", "HEAVY"] as const).map((c) => (
                    <button key={c} className={h.routing.condition === c ? "on" : ""} onClick={() => condition.mutate(c)} data-testid={`condition-${c}`}>
                      {c === "DRY" ? "Dry" : c === "LIGHT" ? "Light rain" : "Heavy rain"}
                    </button>
                  ))}
                </div>
              </div>
              <p className="tiny muted" style={{ marginTop: 6 }}>
                Now {h.routing.condition} (version {h.routing.condition_version}). Heavy rain uses the 20 km/h rain road data. ETAs and active trips are re-planned.
              </p>
            </>
          )}
        </Card>
        <Card title={`Alerts (${h.alerts.length})`} icon={<I.Alert size={18} />}>
          {h.alerts.length === 0 ? <p className="small muted">No open alerts.</p> : (
            <div className="stack-sm">
              {h.alerts.map((a) => (
                <div key={a.id} className="alert-item">
                  <span className={`sev ${a.severity}`} />
                  <div><div className="small">{a.message}</div><div className="tiny muted">{a.kind} · {ago(a.created_at)}</div></div>
                  <Button size="sm" onClick={() => resolve.mutate(a.id)}>Resolve</Button>
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}

function MapTab({ health }: { health: OpsHealth | undefined }) {
  const m = useQuery({ queryKey: MAP, queryFn: () => api.get<RoadMapData>("/ops/road-map", "ops"), refetchInterval: 15_000,
    placeholderData: (p) => p });
  const rt = health?.routing;
  return (
    <div className="ops-grid">
      <Card title="Road map" icon={<I.Map size={18} />} actions={<span className="small muted">planned routes · saved / last-known rider points</span>}>
        {m.isPending && <Loading label="Loading road map" />}
        {m.isError && <ErrorState error={m.error} onRetry={() => m.refetch()} title="Map unavailable" />}
        {m.data && <RoadMap role="ops" data={m.data} height={560} testId="road-map-ops" />}
        {m.data?.routes_truncated && <p className="tiny muted">Showing the first 80 route legs.</p>}
      </Card>
      <Card title="Routing" icon={<I.Gauge size={18} />}>
        {!rt ? <Loading label="Loading routing status" /> : (
          <div className="stack-sm small" data-testid="routing-status">
            <div className="row between"><span className="muted">Mode</span><b>{rt.mode}</b></div>
            <div className="row between"><span className="muted">Travel condition</span>
              <b>{rt.condition} (v{rt.condition_version}) · {rt.condition_label}</b></div>
            <div className="row between"><span className="muted">Closure version</span><b>{rt.closure_version}</b></div>
            <div className="row between"><span className="muted">Road data (dry)</span><span className="mono tiny">{rt.data_versions.dry ?? DASH}</span></div>
            <div className="row between"><span className="muted">Road data (rain)</span><span className="mono tiny">{rt.data_versions.rain ?? DASH}</span></div>
            <div className="row between"><span className="muted">Matrix (fallback)</span>
              <span className="mono tiny">{rt.matrix_versions ? `dry ${rt.matrix_versions.dry?.slice(-12)} · rain ${rt.matrix_versions.rain?.slice(-12)}` : "not loaded"}</span></div>
            <div className="row between"><span className="muted">Map data as of</span><span>{rt.map_source_osm_timestamp ?? DASH}</span></div>
            <hr className="divider" />
            {health!.breakers.map((b) => (
              <div key={b.process + b.instance} className="row between">
                <span>{b.process.split("@")[0]} → {b.instance}</span>
                <span className="row">
                  <span className="muted tiny">p50 {b.latency_p50_ms ?? DASH} / p95 {b.latency_p95_ms ?? DASH} ms</span>
                  <Chip tone={b.state === "CLOSED" ? "ok" : b.state === "OPEN" ? "bad" : "warn"}>{b.state.replace("_", "-")}</Chip>
                </span>
              </div>
            ))}
            <hr className="divider" />
            <div className="section-title">Open alerts</div>
            {health!.alerts.length === 0 ? <span className="muted">None.</span> : health!.alerts.slice(0, 5).map((a) => (
              <div key={a.id} className="tiny">{a.message}</div>))}
            <p className="tiny muted">Map data © OpenStreetMap contributors (ODbL). It may be incomplete or out of date; there is no live traffic.</p>
          </div>
        )}
      </Card>
    </div>
  );
}


// Step 5: hotspot forecast, store need / gap, standby suggestions ("Why this suggestion?"), model source and fallbacks.
function ForecastTab() {
  const q = useQuery({ queryKey: ["ops", "forecast"], queryFn: () => api.get<any>("/ops/forecast", "ops"), refetchInterval: 15_000 });
  const [why, setWhy] = useState<string | null>(null);
  if (q.isPending) return <Loading label="Loading forecast" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const f = q.data.forecast;
  if (!f) return <Empty title="No forecast yet" icon={<I.Gauge size={24} />}>The forecast worker publishes every 5 minutes once a demand model is trained (python3 scripts/ml.py train-demand).</Empty>;
  return (
    <div className="ops-grid" data-testid="forecast-tab">
      <div className="stack">
        <Card title="Stores: next 15 minutes" icon={<I.Store size={18} />} actions={<span className="small muted">model {f.model}{f.stale ? " · STALE (standby paused)" : ""} · {f.condition}</span>}>
          <table className="t"><thead><tr><th>Store</th><th className="num">Expected pickups</th><th className="num">Need</th><th className="num">Riders counted</th><th className="num">Gap</th><th>Warnings</th></tr></thead>
            <tbody>{Object.entries(f.stores as Record<string, any>).map(([id, st]) => (
              <tr key={id}><td><b>{id}</b></td><td className="num">{st.expected_pickups_15min}</td><td className="num">{st.need}</td><td className="num">{st.counted_riders}</td>
                <td className="num">{st.gap > 0 ? <Chip tone="warn">{st.gap}</Chip> : 0}</td>
                <td className="small">{st.rush_warning ? "rush · " : ""}{st.stock_risk?.length ? `${st.stock_risk.length} SKU at risk` : ""}</td></tr>))}</tbody></table>
          <p className="tiny muted">Need = expected pickups ÷ planned orders per trip (checked per 5-minute slice). Forecasts count every attempt, refused ones included. Standby advice can improve availability but cannot guarantee a free rider in a peak.</p>
        </Card>
        <Card title="Hotspots (top cells, ~500 m)" icon={<I.Map size={18} />}>
          <div className="small">{(f.top_cells ?? []).map((c: any) => `cell ${c.cell}: ${c.expected}`).join(" · ") || "none"}</div>
        </Card>
      </div>
      <div className="stack">
        <Card title="Standby suggestions" icon={<I.Bike size={18} />}>
          {(q.data.advice ?? []).length === 0 ? <p className="small muted">No suggestions yet.</p> : (
            <table className="t"><thead><tr><th>Rider</th><th>To</th><th>Status</th><th className="num">Ride</th><th /></tr></thead>
              <tbody>{q.data.advice.map((a: any) => (
                <tr key={a.id}><td>{a.rider_id}</td><td>{a.store_id}</td><td><Chip>{a.status.toLowerCase()}</Chip></td><td className="num">{a.travel_min} min</td>
                  <td><Button size="sm" onClick={() => setWhy(why === a.id ? null : a.id)}>Why?</Button>
                    {why === a.id && <div className="tiny muted">Expected pickups {a.why?.expected_pickups_15min}, gap {a.why?.gap}, net benefit {a.why?.net_benefit_s} s, model {a.why?.model}</div>}</td></tr>))}</tbody></table>
          )}
          <p className="tiny muted">Suggestions only: declining has no penalty; advice changes at most every 5 minutes; every move passes the Safety Guard.</p>
        </Card>
      </div>
    </div>
  );
}
