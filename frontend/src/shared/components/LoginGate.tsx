import { useMemo, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { publicGet } from "../api/client";
import type { DemoSubjects, Role } from "../api/types";
import { demoLogin, useSession } from "../auth/session";
import { initials } from "../util/format";
import * as I from "./icons";
import { ErrorState, Loading } from "./ui";

const COPY: Record<Role, { title: string; pick: string }> = {
  customer: { title: "Shop as a demo customer", pick: "Choose a customer" },
  store: { title: "Open a dark store", pick: "Choose a store" },
  rider: { title: "Ride as a demo rider", pick: "Choose a rider" },
  ops: { title: "Operations control room", pick: "" },
};

/** Renders children only once a demo session for this role exists. */
export function LoginGate({ role, children }: { role: Role; children: ReactNode }) {
  const session = useSession(role);
  if (session) return <>{children}</>;
  return <Picker role={role} />;
}

function Picker({ role }: { role: Role }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [q, setQ] = useState("");
  const subjects = useQuery({
    queryKey: ["demo-subjects"],
    queryFn: () => publicGet<DemoSubjects>("/auth/demo-subjects"),
    enabled: role !== "ops",
  });
  const list = useMemo(() => {
    const d = subjects.data;
    if (!d) return [];
    const all = role === "customer" ? d.customers : role === "store" ? d.stores : d.riders;
    const needle = q.trim().toLowerCase();
    return needle ? all.filter((s) => `${s.id} ${s.name} ${s.detail}`.toLowerCase().includes(needle)) : all;
  }, [subjects.data, role, q]);

  const go = async (id: string) => {
    setBusy(id);
    setErr(null);
    try {
      await demoLogin(role, id);
    } catch (e) {
      setErr(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="gate">
      <div className="gate-card">
        <Link to="/" className="brand">
          <span className="brand-mark"><I.Bolt size={16} /></span> HyperSpeed
        </Link>
        <h1>{COPY[role].title}</h1>
        <p className="small subtle" style={{ marginTop: 6 }}>
          Demo login with synthetic data. This is <b>not</b> production authentication.
        </p>
        {role === "ops" ? (
          <div style={{ marginTop: 18 }}>
            <button className="btn btn-primary btn-lg btn-block" onClick={() => go("ops")} disabled={!!busy} data-testid="login-ops">
              {busy ? "Signing in…" : "Enter operations"}
            </button>
          </div>
        ) : (
          <>
            {role !== "store" && (
              <div className="search" style={{ marginTop: 16 }}>
                <I.Search size={16} />
                <input className="input" placeholder={`Search ${role}s`} value={q} onChange={(e) => setQ(e.target.value)} />
              </div>
            )}
            <div className="section-title" style={{ marginTop: 16 }}>{COPY[role].pick}</div>
            {subjects.isPending && <Loading rows={4} />}
            {subjects.isError && <ErrorState error={subjects.error} onRetry={() => subjects.refetch()} />}
            <div className="gate-list">
              {list.map((s) => (
                <button key={s.id} className="gate-item" onClick={() => go(s.id)} disabled={!!busy} data-testid={`login-${s.id}`}>
                  <span className="avatar">{initials(s.name) || s.id}</span>
                  <span className="grow">
                    <span className="strong">{s.name}</span>
                    <span className="tiny muted" style={{ display: "block" }}>
                      {s.id}{s.detail ? ` · ${s.detail.replace("_", " ").toLowerCase()}` : ""}
                    </span>
                  </span>
                  {busy === s.id && <span className="spin" style={{ width: 16, height: 16, borderWidth: 2 }} />}
                </button>
              ))}
              {subjects.isSuccess && list.length === 0 && <p className="small muted">No match.</p>}
            </div>
          </>
        )}
        {!!err && <p className="small" style={{ color: "var(--bad)", marginTop: 10 }}>{String((err as Error).message)}</p>}
      </div>
    </div>
  );
}
