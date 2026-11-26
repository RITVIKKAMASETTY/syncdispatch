// UI primitives: buttons, chips, loading / empty / error states, stats.
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Tone } from "../util/format";
import * as I from "./icons";

export function Spinner({ small }: { small?: boolean }) {
  return <span className="spin" style={small ? { width: 14, height: 14, borderWidth: 2 } : undefined} aria-label="Loading" />;
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "success" | "danger" | "ghost" | "default";
  size?: "sm" | "lg";
  block?: boolean;
  loading?: boolean;
};

export function Button({ variant = "default", size, block, loading, className = "", children, disabled, ...rest }: BtnProps) {
  const cls = ["btn", variant !== "default" && `btn-${variant}`, size && `btn-${size}`, block && "btn-block", className]
    .filter(Boolean)
    .join(" ");
  return (
    <button className={cls} disabled={disabled || loading} {...rest}>
      {loading && <Spinner small />}
      {children}
    </button>
  );
}

export function Chip({ tone = "", children, dot, title }: { tone?: Tone; children: ReactNode; dot?: boolean; title?: string }) {
  return (
    <span className={`chip ${tone}`} title={title}>
      {dot && <span className="dot" />}
      {children}
    </span>
  );
}

export function Loading({ label = "Loading…", rows = 0 }: { label?: string; rows?: number }) {
  if (rows > 0)
    return (
      <div className="stack-sm" aria-busy="true" aria-label={label}>
        {Array.from({ length: rows }).map((_, i) => (
          <div key={i} className="skeleton" style={{ height: 64 }} />
        ))}
      </div>
    );
  return (
    <div className="state" aria-busy="true">
      <Spinner />
      <span className="small">{label}</span>
    </div>
  );
}

export function Empty({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="state">
      <div className="icon">{icon ?? <I.Box size={24} />}</div>
      <h3>{title}</h3>
      {children && <div className="small subtle" style={{ maxWidth: 360 }}>{children}</div>}
    </div>
  );
}

export function ErrorState({ error, onRetry, title = "Something went wrong" }: { error: unknown; onRetry?: () => void; title?: string }) {
  const msg = error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error);
  const trace = error instanceof ApiError ? error.traceId : undefined;
  return (
    <div className="state error" role="alert">
      <div className="icon"><I.Alert size={24} /></div>
      <h3>{title}</h3>
      <div className="small subtle">{msg}</div>
      {trace && <div className="tiny muted mono">trace {trace.slice(0, 12)}</div>}
      {onRetry && <Button size="sm" onClick={onRetry}><I.Refresh size={14} /> Try again</Button>}
    </div>
  );
}

export function InlineError({ error }: { error: unknown }) {
  if (!error) return null;
  const msg = error instanceof ApiError ? error.message : error instanceof Error ? error.message : String(error);
  return (
    <div className="banner bad small" role="alert">
      <I.Alert size={16} />
      <span>{msg}</span>
    </div>
  );
}

export function Card({ title, actions, children, className = "", icon }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; icon?: ReactNode;
}) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          {title && <h2>{icon}{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function Progress({ value, max, tone = "" }: { value: number; max: number; tone?: string }) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  return (
    <div className={`progress ${tone}`} role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
      <div style={{ width: `${pct}%` }} />
    </div>
  );
}

export function Kpi({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="kpi">
      <div className="k">{label}</div>
      <div className="v">{value}</div>
      {note && <div className="n">{note}</div>}
    </div>
  );
}
