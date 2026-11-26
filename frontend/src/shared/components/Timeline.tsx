import type { TimelineEntry } from "../api/types";
import { clock } from "../util/format";
import * as I from "./icons";

export function Timeline({ items }: { items: TimelineEntry[] }) {
  return (
    <ol className="timeline" style={{ listStyle: "none", margin: 0, padding: 0 }} data-testid="timeline">
      {items.map((t) => (
        <li key={t.key} className={`tl-item ${t.state}`} data-state={t.state} data-key={t.key}>
          <span className="tl-dot">
            {t.state === "done" && <I.Check size={14} />}
            {t.state === "cancelled" && <I.X size={14} />}
          </span>
          <div className="tl-text row between">
            <span className="t">{t.label}</span>
            <span className="small muted">{t.at ? clock(t.at) : ""}</span>
          </div>
        </li>
      ))}
    </ol>
  );
}
