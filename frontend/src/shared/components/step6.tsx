// Step 6 (ruleset v2) screen parts: rain / shortage notices, two-step checkout hold, stock-out recovery choices,
// store transfers and missing-item report, rider pause / road report / stop, and the operations "Rain, shortage
// & recovery" tab with judge test buttons, "Why this decision?" and the response timeline.
// Every action goes through the API with an idempotency key; role access is enforced on the server.
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../api/client";
import type { Order } from "../api/types";
import * as I from "./icons";
import { useToast } from "./toast";
import { Button, Card, Chip, Empty, ErrorState, InlineError, Loading } from "./ui";
import { clock } from "../util/format";

type Role = "customer" | "store" | "rider" | "ops";
const levelTone = (lv?: string) =>
  lv === "SEVERE" || lv === "CRITICAL" ? "bad" : lv === "HEAVY" || lv === "SHORTAGE" ? "warn" : lv === "LIGHT" || lv === "WATCH" ? "info" : "ok";

function useCmd(role: Role, after?: () => void) {
  const qc = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: ({ path, body, key }: { path: string; body?: unknown; key?: string }) => api.cmd<any>(path, role, body ?? {}, key ?? newKey()),
    onSuccess: () => { qc.invalidateQueries(); after?.(); },
    onError: (e) => toast((e as Error).message, "bad"),
  });
}

// ------------------------------------------------------------------ notices (customer / store / rider)
export function ConditionsBanner({ role }: { role: "customer" | "store" | "rider" }) {
  const q = useQuery({ queryKey: [role, "conditions"], queryFn: () => api.get<any>(`/${role}/conditions`, role), refetchInterval: 20_000 });
  if (!q.data) return null;
  const msgs: string[] = q.data.messages ?? q.data.tips ?? [];
  if (!msgs.length && (q.data.rain_level ?? "DRY") === "DRY" && !(q.data.shortage_level && q.data.shortage_level !== "NORMAL")) return null;
  return (
    <div className={`banner ${levelTone(q.data.rain_level)} small`} data-testid={`${role}-conditions`} role="status" style={{ alignItems: "flex-start" }}>
      <I.Alert size={16} />
      <div className="stack-sm">
        <b>
          Rain: {q.data.rain_level?.toLowerCase()}
          {q.data.rain_prepare ? " · heavy rain likely soon" : ""}
          {q.data.shortage_level && q.data.shortage_level !== "NORMAL" ? ` · riders: ${q.data.shortage_level.toLowerCase()}` : ""}
          {q.data.weather_stale ? " · weather data old" : ""}
        </b>
        {msgs.map((m) => <span key={m}>{m}</span>)}
        {role === "store" && q.data.packed_waiting_for_rider > 0 && (
          <span>{q.data.packed_waiting_for_rider} packed bag(s) waiting for a rider (oldest {q.data.oldest_packed_wait_min} min). {q.data.packing_suggestion}</span>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ customer: hold + recovery
export function HoldCard({ o, onDone }: { o: Order; onDone?: () => void }) {
  const keys = useMemo(() => ({ confirm: newKey(), release: newKey() }), [o.id]);
  const cmd = useCmd("customer", onDone);
  if (o.status !== "HELD") return null;
  const left = o.hold_expires_at ? Math.max(0, Math.round((new Date(o.hold_expires_at).getTime() - Date.now()) / 1000)) : null;
  return (
    <section className="card stack-sm" data-testid="hold-card">
      <h2>Confirm your order</h2>
      <p className="small">Your items are held at {o.store_name}. Estimated delivery {o.first_eta_at ? clock(o.first_eta_at) : "—"} (capacity check, includes the current rain level).</p>
      <p className="tiny muted">If an item turns out missing we follow your choice: {o.missing_item_mode.replace("_", " ").toLowerCase()}{o.missing_item_backup ? `, backup ${o.missing_item_backup.replace("_", " ").toLowerCase()}` : ""}. No payment is taken in this simulation.</p>
      {left !== null && <p className="tiny muted">The hold is released if not confirmed within {Math.ceil(left / 60)} min.</p>}
      <InlineError error={cmd.error} />
      <div className="row">
        <Button block onClick={() => cmd.mutate({ path: `/customer/orders/${o.id}/release`, key: keys.release })} data-testid="release-hold">Release items</Button>
        <Button variant="primary" block loading={cmd.isPending} onClick={() => cmd.mutate({ path: `/customer/orders/${o.id}/confirm`, key: keys.confirm })} data-testid="confirm-hold">Confirm order</Button>
      </div>
    </section>
  );
}

const CHOICE_TEXT: Record<string, string> = {
  MOVE: "Send everything from another store", SPLIT: "Two deliveries (from two stores)", SEND_REST: "Send what is available",
  CANCEL: "Cancel the order", YES: "Yes, a later time is fine",
};

export function RecoveryCard({ orderId }: { orderId: string }) {
  const q = useQuery({ queryKey: ["customer", "recovery", orderId], queryFn: () => api.get<any>(`/customer/orders/${orderId}/recovery`, "customer"), refetchInterval: 5_000 });
  const keys = useMemo(() => Object.fromEntries(Object.keys(CHOICE_TEXT).map((k) => [k, newKey()])), [orderId]);
  const cmd = useCmd("customer");
  const d = q.data;
  if (!d || (!d.case && !d.shipments?.length && !d.substituted && !d.partial)) return null;
  const c = d.case;
  const open = c && c.status === "ASKED";
  const left = open && c.deadline_at ? Math.max(0, Math.round((new Date(c.deadline_at).getTime() - Date.now()) / 1000)) : 0;
  return (
    <section className="card stack-sm" data-testid="recovery-card">
      <h2>{open ? "An item is not available" : "Change to your order"}</h2>
      {c && <p className="small">Missing: {Object.entries(c.missing ?? {}).map(([k, n]) => `${k} × ${n}`).join(", ")}</p>}
      {open && (
        <>
          <p className="small">Choose within {left} s. With no reply we follow your saved backup: <b>{(CHOICE_TEXT[c.default] ?? c.default ?? "").toLowerCase()}</b>.</p>
          <div className="stack-sm">
            {(c.options ?? []).map((opt: string) => (
              <Button key={opt} block onClick={() => cmd.mutate({ path: `/customer/orders/${orderId}/recovery/reply`, body: { choice: opt }, key: keys[opt] })} data-testid={`recovery-${opt}`}>
                {CHOICE_TEXT[opt] ?? opt}
              </Button>
            ))}
          </div>
        </>
      )}
      {c && !open && <p className="small">Decision: <b>{(c.decision ?? "").replace("_", " ").toLowerCase()}</b> ({c.consent})</p>}
      {d.substituted && <p className="small">Your named substitute was used (charged at its price).</p>}
      {d.partial && <p className="small">Sent without the missing item(s), as you chose.</p>}
      {(d.shipments ?? []).map((s: any) => (
        <p key={s.order_id} className="small">{s.kind === "split" ? "Second delivery" : "Replacement"} from store {s.store_id}: {Object.entries(s.lines).map(([k, n]) => `${k} × ${n}`).join(", ")} · {s.status.toLowerCase()}</p>
      ))}
    </section>
  );
}

// ------------------------------------------------------------------ store: missing item, transfers
export function MissingButton({ orderId, sku, qty }: { orderId: string; sku: string; qty: number }) {
  const [open, setOpen] = useState(false);
  const [n, setN] = useState(1);
  const key = useMemo(() => newKey(), [orderId, sku, n]);
  const toast = useToast();
  const cmd = useCmd("store", () => setOpen(false));
  if (!open) return <button className="btn btn-ghost btn-sm" onClick={() => setOpen(true)} data-testid={`missing-${sku}`}>Missing?</button>;
  return (
    <span className="row small" style={{ gap: 6 }}>
      <span>Shelf checked (≤ 1 min). Missing</span>
      <input className="input" type="number" min={1} max={qty} value={n} style={{ width: 56 }} onChange={(e) => setN(Math.max(1, Math.min(qty, Number(e.target.value))))} />
      <Button size="sm" variant="danger" loading={cmd.isPending}
        onClick={() => cmd.mutate({ path: `/store/orders/${orderId}/missing`, body: { sku, qty: n, shelf_checked: true }, key },
          { onSuccess: (r: any) => toast(`Recovery: ${String(r.action).replace("_", " ").toLowerCase()}`, "ok") })}>Report</Button>
      <button className="btn btn-ghost btn-sm" onClick={() => setOpen(false)}>×</button>
    </span>
  );
}

export function StoreTransfers({ storeId }: { storeId: string }) {
  const q = useQuery({ queryKey: ["store", storeId, "transfers"], queryFn: () => api.get<any>("/store/transfers", "store"), refetchInterval: 20_000 });
  const cmd = useCmd("store");
  const rows = q.data?.transfers ?? [];
  if (!rows.length) return null;
  return (
    <Card title="Stock transfers" icon={<I.Box size={18} />} actions={<span className="tiny muted">prevent future shortages · ambient items · one stock vehicle</span>}>
      <table className="t"><thead><tr><th>SKU</th><th>From → To</th><th className="num">Qty</th><th>State</th><th>Why</th><th /></tr></thead>
        <tbody>{rows.map((t: any) => {
          const acts = t.state === "SUGGESTED" ? ["approve", "cancel"] : t.state === "RESERVED" && t.from_store === storeId ? ["dispatch", "cancel"]
            : t.state === "IN_TRANSIT" && t.to_store === storeId ? ["receive"] : [];
          return (
            <tr key={t.id}><td>{t.sku}</td><td>{t.from_store} → {t.to_store}</td><td className="num">{t.qty}</td><td><Chip>{t.state.toLowerCase()}</Chip></td>
              <td className="tiny">{(t.reasons ?? []).join(" · ")}</td>
              <td>{acts.map((a) => <Button key={a} size="sm" onClick={() => cmd.mutate({ path: `/store/transfers/${t.id}/${a}`, body: { version: t.version } })}>{a}</Button>)}</td></tr>
          );
        })}</tbody></table>
    </Card>
  );
}

// ------------------------------------------------------------------ rider: pause, road report, stop
export function RiderStep6({ idle }: { idle: boolean }) {
  const q = useQuery({ queryKey: ["rider", "conditions"], queryFn: () => api.get<any>("/rider/conditions", "rider"), refetchInterval: 15_000 });
  const cmd = useCmd("rider");
  const [stopAsk, setStopAsk] = useState(false);
  const [section, setSection] = useState("");
  if (!q.data) return null;
  const d = q.data;
  return (
    <section className="card stack-sm" data-testid="rider-step6">
      {(d.messages ?? []).map((m: string) => <div key={m} className={`banner ${levelTone(d.rain_level)} small`}><I.Alert size={14} /> {m}</div>)}
      <p className="tiny muted">No countdown on offers. Declining or pausing has no penalty. Breaks are always kept.</p>
      {d.paused_until ? (
        <div className="row between small"><span>Paused until {clock(d.paused_until)}</span><Button size="sm" onClick={() => cmd.mutate({ path: "/rider/resume" })}>Resume</Button></div>
      ) : idle && !d.stopped && (
        <div className="row small" style={{ gap: 6 }}>
          <span className="grow">Need a pause (rain, safety)?</span>
          {[10, 20, 30].map((m) => <Button key={m} size="sm" onClick={() => cmd.mutate({ path: "/rider/pause", body: { minutes: m } })} data-testid={`pause-${m}`}>{m} min</Button>)}
        </div>
      )}
      <div className="row small" style={{ gap: 6 }}>
        <span className="grow">Road blocked or flooded?</span>
        <select className="select" value={section} onChange={(e) => setSection(e.target.value)} style={{ maxWidth: 200 }}>
          <option value="">Choose the road…</option>
          {(d.closures ?? []).map((c: any) => <option key={c.section_id} value={c.section_id}>{c.name} ({c.status.toLowerCase()})</option>)}
        </select>
        <Button size="sm" disabled={!section} onClick={() => cmd.mutate({ path: "/rider/road-report", body: { section_id: section } })} data-testid="road-report">Report</Button>
      </div>
      {!d.stopped && (stopAsk ? (
        <div className="stack-sm">
          <span className="small">Stop now? You get no new work. A bag you carry stays tracked; operations will check on you.</span>
          <div className="row"><Button block onClick={() => setStopAsk(false)}>Keep going</Button>
            <Button variant="danger" block onClick={() => cmd.mutate({ path: "/rider/stop" }, { onSuccess: () => setStopAsk(false) })} data-testid="rider-stop">Yes, I have to stop</Button></div>
        </div>
      ) : <button className="btn btn-ghost btn-sm" onClick={() => setStopAsk(true)}>I have to stop</button>)}
      {d.stopped && <div className="banner warn small">You have stopped. No new work will be offered.</div>}
    </section>
  );
}

// ------------------------------------------------------------------ operations tab
const JUDGE: { kind: string; label: string; params: Record<string, unknown> }[] = [
  { kind: "rain_level", label: "Heavy rain (14 mm/h)", params: { mm: 14 } },
  { kind: "rain_level", label: "Severe rain (35 mm/h)", params: { mm: 35 } },
  { kind: "rain_level", label: "Dry (0 mm/h)", params: { mm: 0 } },
  { kind: "flooded_road", label: "Flood Mother Teresa Rd (C2)", params: { section_id: "C2" } },
  { kind: "rider_shortage", label: "Rider shortage (pause 8 idle riders, 20 min)", params: { riders: 8, minutes: 20 } },
  { kind: "stopped_rider", label: "A rider stops mid-trip", params: {} },
  { kind: "stock_error", label: "Stock record error at S1 (next 3 picks)", params: { store_id: "S1", units: 3 } },
  { kind: "demand_surge", label: "Demand surge ×1.8 for 20 min", params: { factor: 1.8, minutes: 20 } },
];

export function OpsStep6Tab() {
  const q = useQuery({ queryKey: ["ops", "step6"], queryFn: () => api.get<any>("/ops/step6", "ops"), refetchInterval: 5_000 });
  const cmd = useCmd("ops");
  const toast = useToast();
  const [ask, setAsk] = useState<(typeof JUDGE)[number] | null>(null);
  const [why, setWhy] = useState<string | null>(null);
  const [mm, setMm] = useState("");
  if (q.isPending) return <Loading label="Loading conditions" />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => q.refetch()} />;
  const d = q.data;
  return (
    <div className="ops-grid" data-testid="step6-tab">
      <div className="stack">
        <Card title="Rain and riders" icon={<I.Gauge size={18} />} actions={<span className="tiny muted">{d.rules_version}</span>}>
          <div className="row wrap" style={{ gap: 8 }}>
            <Chip tone={levelTone(d.rain_level)} dot>rain {d.rain_level}</Chip>
            {d.rain_prepare && <Chip tone="warn">PREPARE</Chip>}
            {d.weather_stale && <Chip tone="bad">weather data old</Chip>}
            <Chip tone={levelTone(d.shortage_level)} dot>riders {d.shortage_level}</Chip>
            <Chip>{d.new_trips_allowed ? "new trips allowed" : "NO new trips (severe)"}</Chip>
            <span className="small muted">load {d.load === null ? "—" : `${Math.round(d.load * 100)}%`} · safe/planned {d.shortage_ratio === null ? "—" : `${Math.round(d.shortage_ratio * 100)}%`}</span>
          </div>
          <p className="tiny muted">{[...(d.rain_reasons ?? []), ...(d.shortage_reasons ?? [])].join(" · ")}</p>
          {d.critical_stores?.length > 0 && <p className="small">Immediate orders paused at: {d.critical_stores.join(", ")}</p>}
          <div className="row small" style={{ gap: 6 }}>
            <span>Weather reading</span>
            <input className="input" value={mm} onChange={(e) => setMm(e.target.value)} placeholder="mm/h" style={{ width: 80 }} />
            <Button size="sm" disabled={mm === ""} onClick={() => cmd.mutate({ path: "/ops/weather", body: { mm: Number(mm) } })}>Send</Button>
          </div>
        </Card>
        <Card title="Roads" icon={<I.Map size={18} />}>
          <table className="t"><thead><tr><th>Section</th><th>Status</th><th /></tr></thead>
            <tbody>{(d.closures ?? []).map((c: any) => (
              <tr key={c.section_id}><td className="small"><b>{c.section_id}</b> {c.name}</td><td><Chip tone={c.status === "OPEN" ? "ok" : "bad"}>{c.status.toLowerCase()}</Chip></td>
                <td className="row" style={{ gap: 4 }}>
                  {c.status === "REPORTED" && <><Button size="sm" onClick={() => cmd.mutate({ path: `/ops/closures/${c.section_id}/check`, body: { blocked: true } })}>Confirm flooded</Button>
                    <Button size="sm" onClick={() => cmd.mutate({ path: `/ops/closures/${c.section_id}/check`, body: { blocked: false } })}>Not blocked</Button></>}
                  {c.status === "CLOSED" && <Button size="sm" onClick={() => cmd.mutate({ path: `/ops/closures/${c.section_id}/clear-seen` })}>Seen clear</Button>}
                  {c.status === "CLEAR_SEEN" && <Button size="sm" variant="primary" onClick={() => cmd.mutate({ path: `/ops/closures/${c.section_id}/reopen` })}>Confirm reopen</Button>}
                  <button className="btn btn-ghost btn-sm" onClick={() => setWhy(c.section_id)}>Why?</button>
                </td></tr>))}</tbody></table>
          <p className="tiny muted">A closed road is closed at every rain level. New routes that cannot be proved to avoid it are held. Reopening needs both: seen clear and operator confirmation.</p>
        </Card>
        <Card title="Riders" icon={<I.Bike size={18} />}>
          <p className="small">Paused: {(d.paused_riders ?? []).map((r: any) => `${r.id} until ${clock(r.until)}`).join(", ") || "none"}</p>
          <p className="small">Stopped: {(d.stopped_riders ?? []).map((r: any) => r.id).join(", ") || "none"}</p>
          {(d.bags_waiting_decision ?? []).map((oid: string) => (
            <div key={oid} className="row small" style={{ gap: 6 }}>
              <span className="grow">Bag with a stopped rider: order {oid.slice(0, 8)}</span>
              <Button size="sm" onClick={() => cmd.mutate({ path: `/ops/orders/${oid}/bag-decision`, body: { action: "duplicate", customer_consent: true } })}>Duplicate (customer agreed)</Button>
              <Button size="sm" variant="danger" onClick={() => cmd.mutate({ path: `/ops/orders/${oid}/bag-decision`, body: { action: "cancel" } })}>Cancel + tell customer</Button>
            </div>
          ))}
          <p className="small">Delayed orders: {Object.entries(d.delayed_orders ?? {}).map(([k, n]) => `${k.toLowerCase().replaceAll("_", " ")} ${n}`).join(" · ") || "none"} · holds open {d.holds_open}</p>
        </Card>
        <Card title="Judge test buttons" icon={<I.Bolt size={18} />} actions={<span className="tiny muted">{d.judge_buttons_enabled ? "live simulation run" : "only during a live simulation run"}</span>}>
          <div className="row wrap" style={{ gap: 6 }}>
            {JUDGE.map((j) => <Button key={j.label} size="sm" disabled={!d.judge_buttons_enabled} onClick={() => setAsk(j)} data-testid={`judge-${j.kind}`}>{j.label}</Button>)}
          </div>
          {ask && (
            <div className="card stack-sm" style={{ marginTop: 8 }}>
              <b>Run “{ask.label}”?</b>
              <span className="small subtle">Goes through world.events and is logged with the simulated time. It never changes benchmark tapes or results.</span>
              <div className="row"><Button block onClick={() => setAsk(null)}>Cancel</Button>
                <Button variant="primary" block onClick={() => cmd.mutate({ path: `/ops/judge/${ask.kind}`, body: { confirm: true, params: ask.params } },
                  { onSuccess: () => { toast("Test action applied", "ok"); setAsk(null); } })}>Confirm</Button></div>
            </div>
          )}
        </Card>
      </div>
      <div className="stack">
        <Card title="Response timeline" icon={<I.Activity size={18} />}>
          {(d.timeline ?? []).length === 0 ? <Empty title="Nothing yet" /> : (
            <table className="t"><thead><tr><th>Time</th><th>What</th><th className="num">Response</th><th /></tr></thead>
              <tbody>{d.timeline.map((x: any, i: number) => (
                <tr key={i}><td className="small">{clock(x.at)}</td><td className="small"><Chip>{x.kind}</Chip> {x.summary}</td>
                  <td className="num small">{x.response_s === null ? "—" : `${x.response_s}s`}</td>
                  <td>{x.entity_id && <button className="btn btn-ghost btn-sm" onClick={() => setWhy(x.entity_id)}>Why?</button>}</td></tr>))}</tbody></table>
          )}
          <p className="tiny muted">Event detected → level or plan changed → effect on orders. Response = time from detection to the change.</p>
        </Card>
        {why && <WhyStep6 entityId={why} onClose={() => setWhy(null)} />}
        <Card title="Stock-out recovery" icon={<I.Bag size={18} />}>
          {(d.recovery_cases ?? []).length === 0 ? <p className="small muted">No cases.</p> : (
            <table className="t"><thead><tr><th>Order</th><th>Status</th><th>Missing</th><th>Decision</th><th /></tr></thead>
              <tbody>{d.recovery_cases.map((c: any) => (
                <tr key={c.order_id + c.status}><td className="mono small">{c.order_id.slice(0, 8)}</td><td><Chip>{c.status.toLowerCase()}</Chip></td>
                  <td className="small">{Object.entries(c.missing).map(([k, n]) => `${k}×${n}`).join(", ")}</td>
                  <td className="small">{c.decision ?? (c.options ?? []).join(" / ")} {c.consent ? `(${c.consent})` : ""}</td>
                  <td><button className="btn btn-ghost btn-sm" onClick={() => setWhy(c.order_id)}>Why?</button></td></tr>))}</tbody></table>
          )}
        </Card>
        <Card title="Transfers" icon={<I.Box size={18} />}>
          {(d.transfers ?? []).length === 0 ? <p className="small muted">No transfers.</p> : (
            <table className="t"><thead><tr><th>#</th><th>SKU</th><th>From → To</th><th className="num">Qty</th><th>State</th><th /></tr></thead>
              <tbody>{d.transfers.map((t: any) => (
                <tr key={t.id}><td>{t.id}</td><td>{t.sku}</td><td>{t.from_store} → {t.to_store}</td><td className="num">{t.qty}</td><td><Chip>{t.state.toLowerCase()}</Chip></td>
                  <td className="row" style={{ gap: 4 }}>{t.state === "SUGGESTED" && <Button size="sm" onClick={() => cmd.mutate({ path: `/ops/transfers/${t.id}/approve`, body: { version: t.version } })}>Approve</Button>}
                    {["SUGGESTED", "RESERVED"].includes(t.state) && <Button size="sm" onClick={() => cmd.mutate({ path: `/ops/transfers/${t.id}/cancel`, body: { version: t.version } })}>Cancel</Button>}
                    <button className="btn btn-ghost btn-sm" onClick={() => setWhy(String(t.id))}>Why?</button></td></tr>))}</tbody></table>
          )}
        </Card>
        <Card title="Safety alerts" icon={<I.Shield size={18} />}>
          {(d.safety_alerts ?? []).slice(0, 12).map((a: any, i: number) => <p key={i} className="small"><Chip tone={a.severity === "critical" ? "bad" : "warn"}>{a.kind}</Chip> {a.message}</p>)}
          {(d.safety_alerts ?? []).length === 0 && <p className="small muted">None in the last 2 hours.</p>}
        </Card>
      </div>
    </div>
  );
}

function WhyStep6({ entityId, onClose }: { entityId: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["ops", "why6", entityId], queryFn: () => api.get<any>(`/ops/step6/why?entity_id=${encodeURIComponent(entityId)}`, "ops") });
  return (
    <Card title={`Why this decision? (${entityId.slice(0, 12)})`} icon={<I.Shield size={18} />} actions={<button className="btn btn-ghost btn-sm" onClick={onClose}>Close</button>}>
      {q.isPending && <Loading label="Loading" />}
      {(q.data?.decisions ?? []).map((x: any, i: number) => (
        <div key={i} className="stack-sm" style={{ marginBottom: 8 }}>
          <b className="small">{clock(x.at)} · {x.summary}</b>
          <pre className="tiny" style={{ whiteSpace: "pre-wrap", margin: 0 }}>{JSON.stringify({ why: x.why, effect: x.effect }, null, 1)}</pre>
        </div>
      ))}
      {q.data && q.data.decisions.length === 0 && <p className="small muted">No recorded decision for this item.</p>}
    </Card>
  );
}
