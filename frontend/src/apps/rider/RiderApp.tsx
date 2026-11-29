// Rider screen. Mobile-first. Shows no countdowns and applies no penalties.
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, newKey } from "../../shared/api/client";
import type { AcceptOut, RiderMe, Task } from "../../shared/api/types";
import { useSession } from "../../shared/auth/session";
import { LoginGate } from "../../shared/components/LoginGate";
import { Shell } from "../../shared/components/Shell";
import * as I from "../../shared/components/icons";
import { useToast } from "../../shared/components/toast";
import { Button, Chip, ErrorState, InlineError, Loading, Progress } from "../../shared/components/ui";
import { useLive } from "../../shared/live/useLive";
import { RoadMap, type RoadMapData } from "../../shared/map/RoadMap";
import { clock, duration, initials, riderLabel, riderTone, shortId } from "../../shared/util/format";
import { RiderStep6 } from "../../shared/components/step6";

export default function RiderApp() {
  return (
    <LoginGate role="rider">
      <RiderHome />
    </LoginGate>
  );
}

function useTick(ms = 1000) {
  const [, set] = useState(0);
  useEffect(() => {
    const t = setInterval(() => set((n) => n + 1), ms);
    return () => clearInterval(t);
  }, [ms]);
}

function RiderHome() {
  const s = useSession("rider")!;
  const toast = useToast();
  const meKey = ["rider", s.subjectId, "me"];
  const me = useQuery({ queryKey: meKey, queryFn: () => api.get<RiderMe>("/rider/me", "rider"), refetchInterval: 15_000 });

  const live = useLive({
    role: "rider",
    enabled: true,
    snapshotKeys: [meKey],
    versionsFrom: (get) => {
      const d = get(meKey) as RiderMe | undefined;
      if (!d) return [];
      const v = [{ entity_type: "rider", entity_id: d.rider.id, version: d.rider.version }];
      for (const t of [d.offer, d.active, ...d.recent]) if (t) v.push({ entity_type: "assignment", entity_id: t.assignment_id, version: t.version });
      return v;
    },
    onEvent: (ev) => {
      if (ev.type === "AssignmentOffered") toast("New delivery offer", "ok");
      if (ev.type === "AlertRaised") toast(String(ev.payload?.message ?? "Safety alert"), "bad");
    },
  });

  return (
    <Shell role="rider" live={live.status} narrow>
      {me.isPending && <Loading rows={3} label="Loading your day" />}
      {me.isError && <ErrorState error={me.error} onRetry={() => me.refetch()} />}
      {me.data && <RiderBody me={me.data} />}
    </Shell>
  );
}

function useRiderCmd() {
  const qc = useQueryClient();
  const s = useSession("rider")!;
  const toast = useToast();
  return useMutation({
    mutationFn: ({ path, key }: { path: string; key: string }) => api.cmd<RiderMe | AcceptOut>(path, "rider", {}, key),
    onSuccess: (res) => {
      const me = "me" in res ? res.me : res;
      qc.setQueryData(["rider", s.subjectId, "me"], me);
      if ("accepted" in res && !res.accepted) toast("Offer withdrawn by the Safety Guard: " + res.reasons.join(", ").replaceAll("_", " "), "bad");
    },
    onError: (e) => toast((e as Error).message, "bad"),
  });
}

function RiderBody({ me }: { me: RiderMe }) {
  useTick(1000);
  const cmd = useRiderCmd();
  const r = me.rider;
  const w = me.work;
  const holding = !!(me.offer || me.active);
  const returning = r.status === "RETURNING";
  const onDuty = r.status !== "OFF_DUTY";
  const breakLeft = Math.max(0, w.required_break_s - w.break_elapsed_s);

  return (
    <div className="stack" data-testid="rider-home" data-status={r.status}>
      <section className="rider-hero">
        <div className="row">
          <span className="avatar lg" style={{ background: "var(--brand)", color: "var(--accent)" }}>{initials(r.name)}</span>
          <div className="grow">
            <div className="small" style={{ color: "#b9bcd6" }}>{r.name}</div>
            <div className="status-big" data-testid="rider-status">{riderLabel(r.status)}</div>
          </div>
          <Chip tone={riderTone(r.status)} dot>{r.status.replace("_", " ")}</Chip>
        </div>
        <div className="meter">
          <div className="lbl"><span>Continuous work</span><span>{duration(w.work_s)} / {duration(w.max_work_s)}</span></div>
          <Progress value={w.work_s} max={w.max_work_s} tone={w.work_s / w.max_work_s > 0.9 ? "bad" : w.work_s / w.max_work_s > 0.75 ? "warn" : "ok"} />
        </div>
        <div className="meter">
          <div className="lbl"><span>Shift today (breaks included)</span><span>{duration(w.shift_s)} / {duration(w.max_shift_s)}</span></div>
          <Progress value={w.shift_s} max={w.max_shift_s} tone={w.shift_s / w.max_shift_s > 0.9 ? "bad" : ""} />
        </div>
        <div className="row wrap">
          {!onDuty ? (
            <Button variant="primary" size="lg" block disabled={w.shift_exhausted} loading={cmd.isPending}
              onClick={() => cmd.mutate({ path: "/rider/duty/on", key: newKey() })} data-testid="go-on-duty">
              <I.Power size={18} /> Go on duty
            </Button>
          ) : r.status === "ON_BREAK" ? (
            <Button variant="primary" size="lg" block disabled={w.break_required && breakLeft > 0} loading={cmd.isPending}
              onClick={() => cmd.mutate({ path: "/rider/break/end", key: newKey() })}>
              <I.Coffee size={18} /> {w.break_required && breakLeft > 0 ? `Required break · ${Math.ceil(breakLeft / 60)} min left` : "End break"}
            </Button>
          ) : (
            <>
              <Button className="btn-ghost grow" disabled={holding || returning} loading={cmd.isPending}
                onClick={() => cmd.mutate({ path: "/rider/break/start", key: newKey() })} data-testid="start-break">
                <I.Coffee size={16} /> Start break
              </Button>
              <Button className="btn-ghost grow" disabled={holding || returning} loading={cmd.isPending}
                onClick={() => cmd.mutate({ path: "/rider/duty/off", key: newKey() })} data-testid="go-off-duty">
                <I.Power size={16} /> Go off duty
              </Button>
            </>
          )}
          {r.status === "ON_BREAK" && (
            <Button className="btn-ghost" loading={cmd.isPending} onClick={() => cmd.mutate({ path: "/rider/duty/off", key: newKey() })}>Off duty</Button>
          )}
        </div>
        {holding && onDuty && r.status !== "ON_BREAK" && (
          <p className="tiny" style={{ color: "#b9bcd6" }}>Break and off duty are available once you finish or decline your task.</p>
        )}
        {w.needs_break && r.status === "IDLE" && (
          <div className="banner warn small"><I.Coffee size={16} /> You have reached the continuous-work limit. Take a 30-minute break to get new offers.</div>
        )}
        {w.shift_exhausted && <div className="banner warn small"><I.Shield size={16} /> Today's shift limit is reached. Thank you. See you tomorrow.</div>}
        <p className="tiny" style={{ color: "#8a8fa8" }}>{w.note}</p>
      </section>

      <InlineError error={cmd.error} />

      {me.alerts.length > 0 && (
        <section className="card stack-sm" data-testid="rider-alerts">
          <h3 className="row"><I.Shield size={16} /> Safety notices</h3>
          {me.alerts.map((a) => (
            <div key={a.id} className={`banner ${a.severity === "critical" ? "bad" : "warn"} small`}>{a.message}</div>
          ))}
          <p className="tiny muted">Ride safely. You will never be asked to speed up.</p>
        </section>
      )}

      {r.status === "IDLE" && !me.offer && !me.active && <StandbyCard />}
      <RiderStep6 idle={r.status === "IDLE" && !me.offer && !me.active} />
      {returning && (
        <section className="card stack-sm" data-testid="returning-card">
          <h3 className="row"><I.Store size={16} /> Riding back to store {r.return_store_id ?? ""}</h3>
          <p className="small subtle">
            After a delivery you ride back to the nearest store by road. You get new offers once you arrive there.
            {r.return_eta_at ? ` Planned arrival around ${clock(r.return_eta_at)}.` : ""} Ride safely; there is no countdown.
          </p>
          <Button variant="primary" size="lg" block loading={cmd.isPending}
            onClick={() => cmd.mutate({ path: "/rider/return/arrived", key: newKey() })} data-testid="return-arrived">
            <I.Check size={18} /> I am at the store
          </Button>
        </section>
      )}

      {me.offer && <OfferCard t={me.offer} batch={me.offer_batch ?? []} />}
      {me.active && <ActiveTask t={me.active} batch={me.active_batch ?? []} />}
      {(me.offer || me.active) && <TaskMap riderId={r.id} t={(me.active ?? me.offer)!} />}
      {!me.offer && !me.active && onDuty && r.status === "IDLE" && (
        <section className="card" style={{ textAlign: "center" }}>
          <div className="state" style={{ padding: 20 }}>
            <div className="icon"><I.Bike size={24} /></div>
            <h3>Waiting for an offer</h3>
            <span className="small subtle">Offers appear here live. You may decline any offer without penalty.</span>
          </div>
        </section>
      )}
      {!onDuty && (
        <section className="card" style={{ textAlign: "center" }}>
          <div className="state" style={{ padding: 20 }}>
            <div className="icon"><I.Power size={24} /></div>
            <h3>You are off duty</h3>
            <span className="small subtle">Go on duty to receive delivery offers.</span>
          </div>
        </section>
      )}

      {me.recent.length > 0 && (
        <section className="card">
          <div className="section-title" style={{ marginBottom: 8 }}>Recent</div>
          {me.recent.map((t) => (
            <div key={t.assignment_id} className="row between small" style={{ padding: "6px 0", borderBottom: "1px solid var(--line-2)" }}>
              <span className="mono">{shortId(t.order_id)}</span>
              <span className="muted">{t.store.name.replace("HyperSpeed ", "")}</span>
              <Chip tone={t.status === "COMPLETED" ? "ok" : ""}>{t.status.toLowerCase()}</Chip>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function TaskMap({ riderId, t }: { riderId: string; t: Task }) {
  const q = useQuery({
    queryKey: ["rider", riderId, "map", t.assignment_id, t.status],
    queryFn: () => api.get<RoadMapData>("/rider/map", "rider"),
    placeholderData: (p) => p,
  });
  return (
    <section className="card" data-testid="rider-map">
      <div className="card-head"><h3>Planned route</h3><span className="tiny muted">your saved point · no live tracking</span></div>
      {q.isPending && <Loading label="Loading map" />}
      {q.isError && <ErrorState error={q.error} onRetry={() => q.refetch()} title="Map unavailable" />}
      {q.data && <RoadMap role="rider" data={q.data} height={280} testId="road-map-rider" />}
    </section>
  );
}

function Trip({ t }: { t: Task }) {
  return (
    <div className="trip">
      <span className="pin a">A</span>
      <div><div className="strong">{t.store.name}</div><div className="tiny muted">Pick up · {t.plan.to_store_min} min away</div></div>
      <span className="line" /><span />
      <span className="pin b">B</span>
      <div><div className="strong">{t.delivery_label}</div><div className="tiny muted">Drop · {t.plan.to_customer_min} min from store</div></div>
    </div>
  );
}

// Step 4: a batch shows BOTH drops of the rider's own offered or accepted trip (never anyone else's).
function BatchDrops({ t, batch }: { t: Task; batch: Task[] }) {
  if (!batch.length) return null;
  const drops = [t, ...batch].sort((a, b) => (a.drop_index ?? 1) - (b.drop_index ?? 1));
  return (
    <div className="stack-sm" data-testid="batch-drops">
      <div className="section-title">Batch · {drops.length} drops from one store, in this order</div>
      {drops.map((d) => (
        <div key={d.assignment_id} className="row between small" style={{ padding: "4px 0", borderBottom: "1px solid var(--line-2)" }}>
          <span><b>Drop {d.drop_index ?? 1}</b> · {d.delivery_label}</span>
          <span className="muted">{d.items.reduce((s, i) => s + i.qty, 0)} units · {d.order_status.replace("_", " ").toLowerCase()}</span>
        </div>
      ))}
      <p className="tiny muted">Both bags are collected together. Ride safely; there is no countdown.</p>
    </div>
  );
}

function OfferCard({ t, batch = [] }: { t: Task; batch?: Task[] }) {
  const cmd = useRiderCmd();
  const [acceptKey] = useState(newKey);
  const [declineKey] = useState(newKey);
  return (
    <section className="card offer-card stack" data-testid="offer-card">
      <div className="row between">
        <h2 className="row"><I.Bolt size={18} /> New offer</h2>
        <span className="small mono">{shortId(t.order_id)}</span>
      </div>
      <Trip t={t} />
      <div className="stats-3">
        <div className="stat-mini"><div className="v">{t.plan.distance_km}</div><div className="k">km</div></div>
        <div className="stat-mini"><div className="v">{t.items.reduce((s, i) => s + i.qty, 0)}</div><div className="k">units</div></div>
        <div className="stat-mini"><div className="v">{Math.round(t.plan.to_store_min + t.plan.to_customer_min)}</div><div className="k">min ride</div></div>
      </div>
      <BatchDrops t={t} batch={batch} />
      <p className="tiny muted">Distances and times are a {t.plan.label}. {batch.length ? "Accepting takes the whole batch." : "One order on this trip."}</p>
      <div className="row">
        <Button block loading={cmd.isPending} onClick={() => cmd.mutate({ path: `/rider/assignments/${t.assignment_id}/decline`, key: declineKey })} data-testid="decline-offer">
          Decline
        </Button>
        <Button variant="primary" block loading={cmd.isPending} onClick={() => cmd.mutate({ path: `/rider/assignments/${t.assignment_id}/accept`, key: acceptKey })} data-testid="accept-offer">
          Accept
        </Button>
      </div>
    </section>
  );
}

const STEPS = [
  { s: "ACCEPTED", label: "Go to store" },
  { s: "AT_STORE", label: "At store" },
  { s: "COLLECTED", label: "Delivering" },
  { s: "COMPLETED", label: "Done" },
];

function ActiveTask({ t, batch = [] }: { t: Task; batch?: Task[] }) {
  const cmd = useRiderCmd();
  const idx = STEPS.findIndex((x) => x.s === t.status);
  const [keys] = useState(() => ({ arrive: newKey(), collect: newKey(), deliver: newKey() }));
  const go = (action: "arrive" | "collect" | "deliver") => cmd.mutate({ path: `/rider/assignments/${t.assignment_id}/${action}`, key: keys[action] });
  return (
    <section className="card stack" data-testid="active-task" data-status={t.status}>
      <div className="row between">
        <h2 className="row"><I.Bike size={18} /> Current task</h2>
        <span className="small mono">{shortId(t.order_id)}</span>
      </div>
      <div className="steps">
        {STEPS.map((x, i) => (
          <div key={x.s} className={`s ${i < idx ? "done" : i === idx ? "cur" : ""}`}><span className="b" />{x.label}</div>
        ))}
      </div>
      <Trip t={t} />
      <BatchDrops t={t} batch={batch} />
      <div className="small">
        {t.items.map((i, n) => <span key={n}>{i.name} × {i.qty}{n < t.items.length - 1 ? " · " : ""}</span>)}
      </div>
      {t.status === "ACCEPTED" && (
        <Button variant="primary" size="lg" block loading={cmd.isPending} onClick={() => go("arrive")} data-testid="mark-arrived">
          <I.Store size={18} /> I'm at the store
        </Button>
      )}
      {t.status === "AT_STORE" && (
        <>
          <Button variant="primary" size="lg" block disabled={!t.can_collect || batch.some((b) => b.status === "AT_STORE" && !b.can_collect)} loading={cmd.isPending} onClick={() => go("collect")} data-testid="collect">
            <I.Box size={18} /> Collect order
          </Button>
          {!t.can_collect && (
            <div className="banner info small" data-testid="collect-reason"><I.Clock size={16} /> {t.collect_blocked_reason} Collect unlocks as soon as it is packed.</div>
          )}
        </>
      )}
      {t.status === "COLLECTED" && (
        <Button variant="success" size="lg" block loading={cmd.isPending} onClick={() => go("deliver")} data-testid="mark-delivered">
          <I.Check size={18} /> Mark delivered
        </Button>
      )}
    </section>
  );
}


// Step 5: own standby suggestion. Advice only: declining has no penalty; no countdown.
function StandbyCard() {
  const qc = useQueryClient();
  const s = useSession("rider")!;
  const toast = useToast();
  const q = useQuery({ queryKey: ["rider", s.subjectId, "standby"], queryFn: () => api.get<any>("/rider/standby", "rider"), refetchInterval: 20_000 });
  const [keys] = useState(() => ({ accept: newKey(), decline: newKey() }));
  const act = useMutation({
    mutationFn: (what: "accept" | "decline") => api.cmd(`/rider/standby/${q.data.advice.id}/${what}`, "rider", {}, keys[what]),
    onSuccess: (_, what) => { qc.invalidateQueries(); toast(what === "accept" ? "Thanks - ride safely to the store" : "Suggestion declined (no penalty)", "ok"); },
    onError: (e) => toast((e as Error).message, "bad"),
  });
  const a = q.data?.advice;
  if (!a || a.status !== "SUGGESTED") return null;
  return (
    <section className="card stack-sm" data-testid="standby-card">
      <h3 className="row"><I.Store size={16} /> Suggestion</h3>
      <p className="small">{a.message}</p>
      <p className="tiny muted">Why: about {a.reason?.expected_pickups_15min} pickups expected there in 15 min; {a.reason?.gap} more rider(s) needed. Approx. {a.travel_min} min ride.</p>
      <div className="row">
        <Button block loading={act.isPending} onClick={() => act.mutate("decline")} data-testid="standby-decline">No thanks</Button>
        <Button variant="primary" block loading={act.isPending} onClick={() => act.mutate("accept")} data-testid="standby-accept">Go there</Button>
      </div>
    </section>
  );
}
