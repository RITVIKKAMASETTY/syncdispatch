import { useEffect, useRef, useState, type ReactNode } from "react";
import { Download, Upload, X } from "lucide-react";
import { download, parseCsv } from "../../lib/workspace";

export function Field({ label, hint, children, className = "" }: { label: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <label className={`block min-w-0 ${className}`}>
      <span className="text-[13px] font-medium text-fg/70">{label}</span>
      {hint && <span className="ml-1.5 text-xs text-fg/45">{hint}</span>}
      <span className="mt-1 block">{children}</span>
    </label>
  );
}

/** Number input that only commits valid values (typing "1." or clearing the box never breaks the setup). */
export function NumberInput({ value, onChange, min, max, step = 1, unit, className = "", label }: {
  value: number; onChange: (v: number) => void; min: number; max: number; step?: number; unit?: string; className?: string; label?: string;
}) {
  const [text, setText] = useState(String(value));
  const focused = useRef(false);
  useEffect(() => { if (!focused.current) setText(String(value)); }, [value]);
  const commit = (t: string) => {
    const v = Number(t);
    if (t.trim() !== "" && Number.isFinite(v)) onChange(Math.min(max, Math.max(min, step >= 1 ? Math.round(v) : Math.round(v * 10) / 10)));
  };
  return (
    <span className={`relative flex items-center ${className}`}>
      <input type="number" inputMode="decimal" aria-label={label} value={text} min={min} max={max} step={step}
        onFocus={() => { focused.current = true; }}
        onBlur={() => { focused.current = false; setText(String(value)); }}
        onChange={(e) => { setText(e.target.value); commit(e.target.value); }}
        className={`setup-input num ${unit ? "pr-9" : ""}`} />
      {unit && <span className="pointer-events-none absolute right-3 text-xs text-fg/45">{unit}</span>}
    </span>
  );
}

export function Segmented<T extends string>({ value, options, onChange, label }: {
  value: T; options: { id: T; label: string }[]; onChange: (v: T) => void; label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-full bg-fg/[0.06] p-1">
      {options.map((o) => (
        <button key={o.id} type="button" role="radio" aria-checked={o.id === value} onClick={() => onChange(o.id)}
          className={`rounded-full px-3.5 py-1.5 text-[13px] font-medium transition-colors ${o.id === value ? "bg-white text-fg shadow-sm" : "text-fg/60 hover:text-fg"}`}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Banner({ tone = "info", children }: { tone?: "info" | "warn" | "error"; children: ReactNode }) {
  const c = tone === "error" ? "bg-[#fdecee] text-[#9f1d35]" : tone === "warn" ? "bg-[#fff4e5] text-[#8a4b08]" : "bg-hs/[0.07] text-fg/75";
  return <div className={`rounded-2xl px-4 py-3 text-sm ${c}`}>{children}</div>;
}

/**
 * Paste or upload a CSV, see how many rows it read, then import. `columns` is shown as the expected
 * header; `onImport` gets the parsed rows (keys are lower-case header names).
 */
export function CsvDialog({ title, columns, template, templateName, onImport, onClose, note }: {
  title: string; columns: string; template: string; templateName: string; note?: ReactNode;
  onImport: (rows: Record<string, string>[], mode: "replace" | "add") => string | null; onClose: () => void;
}) {
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const rows = text.trim() ? parseCsv(text) : [];
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", k);
    box.current?.querySelector("textarea")?.focus();
    return () => removeEventListener("keydown", k);
  }, [onClose]);
  const go = (mode: "replace" | "add") => { const e = onImport(rows, mode); if (e) setErr(e); else onClose(); };
  return (
    <div className="fixed inset-0 z-[1000] grid place-items-center bg-black/30 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={box} role="dialog" aria-modal="true" aria-label={title} className="card w-full max-w-2xl p-6 sm:p-7">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h3 className="text-lg font-semibold">{title}</h3>
            <p className="mt-1 text-sm text-fg/60">Columns: <code className="rounded bg-fg/[0.06] px-1.5 py-0.5 text-[12px]">{columns}</code>. Paste from a spreadsheet or upload a .csv file.</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="grid h-9 w-9 shrink-0 place-items-center rounded-full hover:bg-fg/[0.06]"><X size={18} /></button>
        </div>
        {note && <div className="mt-3 text-sm text-fg/60">{note}</div>}
        <textarea value={text} onChange={(e) => { setText(e.target.value); setErr(null); }} rows={8} spellCheck={false}
          placeholder={template} className="setup-input mt-4 font-mono text-[12.5px] leading-relaxed" />
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <label className="btn-soft h-9 cursor-pointer px-4 text-sm"><Upload size={15} /> Upload file
            <input type="file" accept=".csv,text/csv,text/plain" className="sr-only" onChange={async (e) => {
              const f = e.target.files?.[0]; if (f) { setText(await f.text()); setErr(null); }
            }} />
          </label>
          <button onClick={() => download(templateName, template)} className="btn-soft h-9 px-4 text-sm"><Download size={15} /> Template</button>
          <span className="num ml-auto text-sm text-fg/60">{text.trim() ? `${rows.length} row${rows.length === 1 ? "" : "s"} read` : ""}</span>
        </div>
        {err && <div className="mt-3"><Banner tone="error">{err}</Banner></div>}
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <button onClick={() => go("add")} disabled={!rows.length} className="btn-soft h-10 px-4 text-sm disabled:opacity-40">Add to the list</button>
          <button onClick={() => go("replace")} disabled={!rows.length} className="btn-black h-10 px-4 text-sm disabled:opacity-40">Replace the list</button>
        </div>
      </div>
    </div>
  );
}
