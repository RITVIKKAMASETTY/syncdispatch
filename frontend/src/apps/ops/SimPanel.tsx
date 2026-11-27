// Live replay controls for operations (Step 3): one shared simulated clock for every process and screen.
// Pause / resume / speed apply everywhere at once; reset destroys ONLY the live-replay data (typed confirmation).
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../../shared/api/client";
import type { SimPositions, SimStatus } from "../../shared/api/types";
import * as I from "../../shared/components/icons";
import { useToast } from "../../shared/components/toast";
import { Button, Card, Chip, ErrorState, Kpi, Loading } from "../../shared/components/ui";
import { RoadMap, type RoadMapData } from "../../shared/map/RoadMap";
import { DASH, duration } from "../../shared/util/format";

export const SIM_STATUS = ["ops", "sim", "status"];
const SIM_POS = ["ops", "sim", "positions"];
const MAP = ["ops", "road-map"];

export function useSimStatus() {
  return useQuery({ queryKey: SIM_STATUS, queryFn: () => api.get<SimStatus>("/ops/sim/status", "ops"), refetchInterval: 2_000 });
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? DASH : `${(v * 100).toFixed(1)}%`);

export function SimPanel({ status }: { status: SimStatus }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [confirm, setConfirm] = useState("");
  const c = status.clock;
  const k = status.kpis;
  const d = status.driver as Record<string, number | string | undefined>;
  const control = useMutation({
    mutationFn: (body: { action: string; speed?: number; confirm?: string }) =>
      api.cmd("/ops/sim/control", "ops", { ...body, run_id: c.run_id }, newKey()),
    onSuccess: (_, v) => {
      qc.invalidateQueries();
      toast(v.action === "reset" ? "Reset requested: a fresh run starts in a moment" : "Run clock updated for every process", "ok");
      setConfirm("");
    },
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const manual = useMutation({
    mutationFn: (body: { kind: "rider" | "store"; id: string; manual: boolean }) => api.cmd("/ops/sim/manual", "ops", body, newKey()),
    onSuccess: () => qc.invalidateQueries({ queryKey: SIM_STATUS }),
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const [riderId, setRiderId] = useState("");
  const tape = status.tape as Record<string, unknown>;
  const window = k?.service_window_s ?? 900;

  return (
    <div className="sim-grid" data-testid="sim-panel">
      <div className="stack">
        <Card title="Run clock (shared by every process)" icon={<I.Clock size={18} />}
          actions={<Chip tone={c.state === "running" ? "ok" : c.state === "resetting" ? "bad" : "warn"} dot>{c.state}</Chip>}>
          <div className="sim-controls">
            {c.state === "running" ? (
              <Button onClick={() => control.mutate({ action: "pause" })} loading={control.isPending} data-testid="sim-pause">Pause</Button>
            ) : (
              <Button variant="primary" onClick={() => control.mutate({ action: "resume" })} loading={control.isPending}
                disabled={c.state === "resetting"} data-testid="sim-resume">{d?.sim_t !== undefined && Number(d.sim_t) > 0 ? "Resume" : "Start"}</Button>
            )}
            <div className="seg" role="group" aria-label="Speed">
              {[1, 10, 60].map((s) => (
                <button key={s} className={c.speed === s ? "on" : ""} onClick={() => control.mutate({ action: "speed", speed: s })}
                  data-testid={`sim-speed-${s}`}>{s}×</button>
              ))}
            </div>
            <span className="grow" />
            <input className="input" style={{ width: 120 }} placeholder="type reset" value={confirm}
              onChange={(e) => setConfirm(e.target.value)} aria-label="Type reset to confirm" data-testid="sim-reset-confirm" />
            <Button variant="danger" disabled={confirm.trim().toLowerCase() !== "reset"} loading={control.isPending}
              onClick={() => control.mutate({ action: "reset", confirm })} data-testid="sim-reset">Reset run</Button>
          </div>
          <p className="tiny muted" style={{ marginTop: 8 }}>
            Run <span className="mono">{c.run_id}</span> · {c.scenario} seed {c.seed} · tape{" "}
            <span className="mono">{String(tape.tape_sha256 ?? "").slice(0, 12)}</span> · roster {String(tape.roster_size ?? DASH)} ·
            service window {Math.round(window / 60)} min. Reset destroys only this live replay's own database and Redis data;
            the demo data is never touched. Every record and event carries the run id; commands from an earlier run are rejected.
          </p>
        </Card>

        <div className="kpis" data-testid="sim-kpis">
          <Kpi label="Order attempts" value={k?.attempts ?? DASH} note={`${String(d?.answered ?? DASH)} of ${String(tape.orders_on_tape ?? DASH)} on the tape answered`} />
          <Kpi label="Delivered" value={k?.delivered ?? DASH} note={`${k?.active ?? 0} active now`} />
          <Kpi label={`On time (≤ ${Math.round(window / 60)} min)`} value={pct(k?.on_time_share)} note="share of ALL attempts" />
          <Kpi label="Service-window breaches" value={<span data-testid="sim-breaches">{k?.window_breaches ?? DASH}</span>} note="late deliveries + open orders past the window" />
          <Kpi label="Refused" value={`${k?.refused_capacity ?? 0} capacity · ${k?.refused_stock ?? 0} stock`} />
          <Kpi label="Avg delivery" value={k?.avg_delivery_s == null ? DASH : duration(k.avg_delivery_s)} />
          <Kpi label="Safety violations" value={k?.safety_violations ?? DASH} note="recorded by the scheduler" />
        </div>

        <PositionsMap />
      </div>

      <div className="stack">
        <Card title="Simulated actors" icon={<I.Activity size={18} />}>
          <div className="stack-sm small">
            <div className="row between"><span className="muted">Simulated day time</span><b>{d?.sim_t !== undefined ? duration(Number(d.sim_t)) : DASH}</b></div>
            <div className="row between"><span className="muted">Behind schedule (simulated)</span><b>{d?.lag_s !== undefined ? `${d.lag_s} s` : DASH}</b></div>
            <div className="row between"><span className="muted">API actions sent</span><b>{String(d?.actions ?? DASH)}</b></div>
            <div className="row between"><span className="muted">Errors · stale rejected</span><b>{String(d?.errors ?? 0)} · {String(d?.stale_rejected ?? 0)}</b></div>
            <div className="row between"><span className="muted">Riders absent (revealed at shift start)</span><b>{String(d?.absent ?? 0)}</b></div>
            <div className="row between"><span className="muted">Legs re-planned for worse weather</span><b>{String(d?.replans ?? 0)}</b></div>
            <p className="tiny muted">Customers, stores and riders are simulated. They act only through the same API commands people use.
              Live replay is for watching and testing; the benchmark report is the reference for numbers.</p>
          </div>
        </Card>
        <Card title="Manual switch" icon={<I.Power size={18} />}>
          <div className="section-title">Stores</div>
          <div className="manual-list" style={{ margin: "6px 0 12px" }}>
            {status.stores.map((s) => {
              const on = status.manual.store?.includes(s);
              return (
                <button key={s} className={`btn btn-sm ${on ? "btn-primary" : "btn-ghost"}`} data-testid={`manual-store-${s}`}
                  onClick={() => manual.mutate({ kind: "store", id: s, manual: !on })}>
                  {s}: {on ? "manual (use the Store screen)" : "simulated"}
                </button>
              );
            })}
          </div>
          <div className="section-title">Riders</div>
          <div className="row" style={{ margin: "6px 0" }}>
            <input className="input" placeholder="rider id, e.g. SR001" value={riderId} onChange={(e) => setRiderId(e.target.value.trim())}
              data-testid="manual-rider-id" />
            <Button size="sm" disabled={!riderId} onClick={() => manual.mutate({ kind: "rider", id: riderId, manual: true })}
              data-testid="manual-rider-take">Take over</Button>
          </div>
          <div className="manual-list">
            {(status.manual.rider ?? []).length === 0 && <span className="small muted">All riders are simulated.</span>}
            {(status.manual.rider ?? []).map((r) => (
              <button key={r} className="btn btn-sm btn-primary" onClick={() => manual.mutate({ kind: "rider", id: r, manual: false })}>
                {r} · manual (give back)
              </button>
            ))}
          </div>
          <p className="tiny muted" style={{ marginTop: 8 }}>A manual store or rider is driven from its own screen (sign in as it); the simulator stops acting for it and
            picks it up again from its current state when switched back.</p>
        </Card>
      </div>
    </div>
  );
}

function PositionsMap() {
  const pos = useQuery({ queryKey: SIM_POS, queryFn: () => api.get<SimPositions>("/ops/sim/positions", "ops"), refetchInterval: 2_000 });
  const base = useQuery({ queryKey: MAP, queryFn: () => api.get<RoadMapData>("/ops/road-map", "ops"), refetchInterval: 15_000,
    placeholderData: (p) => p });
  if (base.isPending) return <Loading label="Loading road map" />;
  if (base.isError) return <ErrorState error={base.error} onRetry={() => base.refetch()} title="Map unavailable" />;
  const sim = (pos.data?.positions ?? []).map((p) => ({
    id: p.rider_id, kind: "rider" as const, lat: p.lat, lng: p.lng, status: p.status, name: p.rider_id,
    label: `simulated position${p.leg ? ` · ${p.leg.replace("_", " ")}` : ""} (not GPS)`, order_id: p.order_id ?? null,
  }));
  const data: RoadMapData = {
    ...base.data!,
    points: [...base.data!.points.filter((p) => p.kind !== "rider"), ...sim],
    note: "Rider markers are SIMULATED positions along planned road routes (live replay), not GPS.",
  };
  return (
    <Card title={`Simulated rider positions (${sim.length})`} icon={<I.Map size={18} />}
      actions={<span className="small muted">updated every 2 s · simulated, not GPS</span>}>
      <RoadMap role="ops" data={data} height={460} testId="sim-map" />
    </Card>
  );
}
