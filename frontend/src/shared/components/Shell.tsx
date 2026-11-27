import type { ReactNode } from "react";
import { Link } from "react-router";
import type { Role } from "../api/types";
import { clearSession, useSession } from "../auth/session";
import type { LiveStatus } from "../live/useLive";
import * as I from "./icons";
import { SimBanner } from "./SimBanner";

const ROLE_NAME: Record<Role, string> = { customer: "Customer", store: "Store", rider: "Rider", ops: "Operations" };
const LIVE_TEXT: Record<LiveStatus, string> = { connecting: "Connecting", live: "Live", reconnecting: "Reconnecting", offline: "Offline" };

export function LivePill({ status }: { status: LiveStatus }) {
  return (
    <span className={`live-pill ${status}`} data-testid="live-status" data-status={status}>
      <span className="dot" /> {LIVE_TEXT[status]}
    </span>
  );
}

export function Shell({ role, live, children, narrow, tabbar, onSwitch }: {
  role: Role; live: LiveStatus; children: ReactNode; narrow?: boolean; tabbar?: ReactNode; onSwitch?: () => void;
}) {
  const s = useSession(role);
  return (
    <div className="shell">
      <div className="demo-ribbon">
        <b>Simulation</b> · synthetic data · demo login, not production authentication
      </div>
      {s && <SimBanner role={role} />}
      <header className="topbar">
        <Link to="/" className="brand" aria-label="HyperSpeed home">
          <span className="brand-mark"><I.Bolt size={16} /></span>
          HyperSpeed <small>{ROLE_NAME[role]}</small>
        </Link>
        <div className="who">
          <LivePill status={live} />
          {s && <span className="who-name" title={s.displayName}>{s.displayName}</span>}
          {s && (
            <button
              className="btn btn-ghost btn-sm"
              onClick={() => { clearSession(role); onSwitch?.(); }}
              title="Switch demo user"
            >
              <I.Logout size={14} /><span className="hide-sm">Switch</span>
            </button>
          )}
        </div>
      </header>
      {(live === "reconnecting" || live === "offline") && (
        <div className={`main ${narrow ? "narrow" : ""}`} style={{ paddingBottom: 0 }}>
          <div className={`banner ${live === "offline" ? "bad" : "warn"} reconnect-bar`} role="status">
            <span className="spin" style={{ width: 14, height: 14, borderWidth: 2 }} />
            {live === "offline"
              ? "Live updates are offline. Still retrying; the data below may be out of date."
              : "Reconnecting to live updates… the data below may be out of date."}
          </div>
        </div>
      )}
      <main className={`main ${narrow ? "narrow" : ""} ${tabbar ? "with-tabbar" : ""}`}>{children}</main>
      {tabbar}
    </div>
  );
}

export function TabBar({ items, value, onChange }: {
  items: { id: string; label: string; icon: ReactNode; badge?: number }[]; value: string; onChange: (id: string) => void;
}) {
  return (
    <nav className="tabbar" aria-label="Sections">
      <div className="inner">
        {items.map((t) => (
          <button key={t.id} className={value === t.id ? "on" : ""} onClick={() => onChange(t.id)} aria-current={value === t.id}>
            {t.icon}
            {t.label}
            {!!t.badge && <span className="badge-count">{t.badge}</span>}
          </button>
        ))}
      </div>
    </nav>
  );
}
