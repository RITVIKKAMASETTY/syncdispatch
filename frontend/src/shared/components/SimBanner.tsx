// Live replay (Step 3): every screen shows the SHARED simulated clock, so nobody mistakes it for real time.
// Outside live replay the API answers enabled=false and nothing is shown.
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { Role, SimClock } from "../api/types";
import { getSession } from "../auth/session";
import { clockSec, nowMs, setSimClock } from "../util/format";
import * as I from "./icons";

export const SIM_CLOCK = ["sim", "clock"];

export function useSimClock(role: Role) {
  const signedIn = !!getSession(role);
  const q = useQuery({
    queryKey: [...SIM_CLOCK, role],
    queryFn: () => api.get<SimClock>("/sim/clock", role),
    enabled: signedIn,
    refetchInterval: 2_000,
    retry: false,
  });
  useEffect(() => {
    setSimClock(q.data?.enabled ? q.data : null);
  }, [q.data]);
  return q.data?.enabled ? q.data : null;
}

export function SimBanner({ role }: { role: Role }) {
  const c = useSimClock(role);
  const [, tick] = useState(0);
  useEffect(() => {
    if (!c) return;
    const t = setInterval(() => tick((n) => n + 1), 500);
    return () => clearInterval(t);
  }, [c]);
  if (!c) return null;
  const state = c.state === "running" ? `${c.speed}× speed` : c.state === "resetting" ? "resetting…" : c.state;
  return (
    <div className={`sim-banner ${c.state ?? ""}`} role="status" data-testid="sim-banner" data-state={c.state} data-run={c.run_id}>
      <I.Clock size={14} />
      <b>Live replay</b>
      <span className="mono" data-testid="sim-clock">{clockSec(new Date(nowMs()).toISOString())}</span>
      <span>simulated clock · {state}</span>
      <span className="muted hide-sm">{c.scenario} seed {c.seed} · run {c.run_id}</span>
    </div>
  );
}
