import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ArrowRight, ArrowUp, Check, Copy, Maximize2, Minimize2, RotateCcw, X } from "lucide-react";
import { ALL_QUESTIONS, LIMITS, TOPICS, asText, ask, type Answer, type Profile, type TopicId } from "../lib/assistant";
import { ORDERS_PER_DAY, SIZES } from "../lib/pricing";

/** One "stop" on the conversation's route: a question and its answer (null while working). */
interface Stop { id: number; q: string; a: Answer | null }
const KEY = "hs.desk.profile";
function savedProfile(): Profile {
  try { const p = JSON.parse(localStorage.getItem(KEY) ?? "null"); if (p?.stores > 0 && p?.perDay > 0) return p; } catch { /* use defaults */ }
  return { stores: SIZES[0].stores, perDay: ORDERS_PER_DAY };
}

export default function Desk({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [stops, setStops] = useState<Stop[]>([]);
  const [profile, setProfile] = useState(savedProfile);
  const [topic, setTopic] = useState<TopicId>("price");
  const [text, setText] = useState("");
  const [wide, setWide] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);
  const busy = stops.some((s) => !s.a);

  useEffect(() => localStorage.setItem(KEY, JSON.stringify(profile)), [profile]);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  const jump = (id: number) => {
    const el = list.current?.querySelector<HTMLElement>(`[data-stop="${id}"]`);
    if (el) list.current!.scrollTo({ top: el.offsetTop - 8, behavior: "smooth" });
  };
  // show each new question, then its answer, from the top
  useEffect(() => { const s = stops[stops.length - 1]; if (s) jump(s.id); }, [stops]);

  async function send(q: string) {
    const clean = q.trim();
    if (!clean || busy) return;
    const id = nextId.current++;
    const last = [...stops].reverse().find((s) => s.a?.topic)?.a?.topic ?? null;
    setStops((s) => [...s, { id, q: clean, a: null }]);
    setText("");
    const a = await ask(clean, profile, last);
    setProfile(a.profile);
    if (a.topic) setTopic(a.topic);
    setStops((s) => s.map((x) => (x.id === id ? { ...x, a } : x)));
  }
  const submit = (e: FormEvent) => { e.preventDefault(); send(text); };
  const matches = text.trim().length > 1
    ? ALL_QUESTIONS.filter((q) => text.toLowerCase().split(/\s+/).every((w) => q.toLowerCase().includes(w))).slice(0, 3) : [];

  return (
    // keys stop here, so the page's own shortcuts (arrows, space, P, F) don't fire while using the desk
    <section role="dialog" aria-label="Dispatch Desk" hidden={!open} className={`desk card print:hidden ${wide ? "desk-wide" : ""}`}
      onKeyDown={(e) => { if (e.key === "Escape") onClose(); e.stopPropagation(); }}>
      <header className="flex items-center gap-2 px-4 pt-3 pb-2">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold">Dispatch Desk</h2>
          <p className="truncate text-xs text-fg/55">Answers for business clients · built-in guide</p>
        </div>
        {stops.length > 0 && <Icon label="Start over" onClick={() => setStops([])}><RotateCcw size={16} /></Icon>}
        <span className="hidden sm:block"><Icon label={wide ? "Smaller" : "Larger"} onClick={() => setWide((w) => !w)}>{wide ? <Minimize2 size={16} /> : <Maximize2 size={16} />}</Icon></span>
        <Icon label="Close (Esc)" onClick={onClose}><X size={18} /></Icon>
      </header>

      <div className="mx-3 flex gap-2 rounded-2xl bg-hs/10 p-2 text-xs">
        <Field label="Your stores" value={profile.stores} max={LIMITS.stores} onChange={(stores) => setProfile((p) => ({ ...p, stores }))} />
        <Field label="Orders a day per store" value={profile.perDay} max={LIMITS.perDay} onChange={(perDay) => setProfile((p) => ({ ...p, perDay }))} />
      </div>

      <nav aria-label="Topics" className="desk-scroll flex shrink-0 gap-1.5 overflow-x-auto px-3 py-2">
        {TOPICS.map((t) => (
          <button key={t.id} onClick={() => { setTopic(t.id); list.current?.scrollTo({ top: list.current.scrollHeight, behavior: "smooth" }); }} aria-pressed={t.id === topic}
            className={`shrink-0 rounded-full px-3 py-1.5 text-[13px] font-semibold ${t.id === topic ? "bg-fg text-panel" : "bg-fg/5 text-fg/70 hover:text-fg"}`}>{t.label}</button>
        ))}
      </nav>

      {stops.length > 1 && (
        <div className="desk-scroll flex shrink-0 items-center overflow-x-auto px-4 pb-2" aria-label="Jump to a question">
          {stops.map((s, i) => (
            <span key={s.id} className="flex shrink-0 items-center">
              {i > 0 && <i className="h-0.5 w-4 bg-hs/30" />}
              <button title={s.q} aria-label={`Question ${i + 1}: ${s.q}`} onClick={() => jump(s.id)} className="num grid size-6 place-items-center rounded-full border-2 border-hs text-[11px] font-bold text-hs hover:bg-hs hover:text-white">{i + 1}</button>
            </span>
          ))}
        </div>
      )}

      <div ref={list} className="relative min-h-0 flex-1 overflow-y-auto border-t border-line px-3 py-3" aria-live="polite">
        {stops.map((s, i) => (
          <article key={s.id} data-stop={s.id} className="desk-stop">
            <span className="desk-dot num">{i + 1}</span>
            <p className="font-semibold">{s.q}</p>
            {s.a ? <Reply a={s.a} onAsk={send} /> : <p className="mt-2 animate-pulse text-sm text-fg/60">Working it out…</p>}
          </article>
        ))}
        <div className="mt-1">
          <p className="mb-2 text-xs font-semibold tracking-wide text-fg/50 uppercase">{stops.length ? "Ask next" : "Where would you like to start?"}</p>
          <div className="grid gap-1.5">
            {TOPICS.find((t) => t.id === topic)!.questions.map((q) => (
              <button key={q} onClick={() => send(q)} className="tile flex items-center justify-between gap-3 px-3 py-2 text-left text-sm hover:text-hs">{q}<ArrowRight size={14} className="shrink-0" /></button>
            ))}
          </div>
        </div>
      </div>

      <form onSubmit={submit} className="relative border-t border-line p-3">
        {matches.length > 0 && (
          <div className="tile absolute right-3 bottom-full left-3 mb-1 overflow-hidden">
            {matches.map((q) => <button type="button" key={q} onClick={() => send(q)} className="block w-full px-3 py-2 text-left text-sm hover:bg-hs/10">{q}</button>)}
          </div>
        )}
        <div className="flex items-center gap-2">
          <input ref={input} value={text} onChange={(e) => setText(e.target.value)} maxLength={300} aria-label="Your question"
            placeholder="e.g. price for 120 stores" className="min-w-0 flex-1 rounded-full border border-line bg-panel px-4 py-2.5 text-sm outline-none focus:border-hs" />
          <button type="submit" aria-label="Send" disabled={!text.trim() || busy} className="grid size-10 shrink-0 place-items-center rounded-full bg-hs text-white disabled:opacity-40"><ArrowUp size={18} /></button>
        </div>
      </form>
    </section>
  );
}

function Reply({ a, onAsk }: { a: Answer; onAsk: (q: string) => void }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard?.writeText(asText(a)).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1500); }).catch(() => {});
  return (
    <div className="mt-2 space-y-2.5 text-sm">
      <p className="whitespace-pre-line text-fg/80">{a.text}</p>
      {a.stats && (
        <dl className="num grid gap-1.5">
          {a.stats.map((s) => <div key={s.label} className="tile flex items-baseline justify-between gap-3 px-3 py-2"><dt className="text-fg/60">{s.label}</dt><dd className="text-right text-base font-bold">{s.value}</dd></div>)}
        </dl>
      )}
      {a.table && (
        <div className="tile overflow-x-auto px-3 py-1">
          <table className="num w-full text-left text-[13px]">
            <thead><tr className="text-hs">{a.table.head.map((h) => <th key={h} className="py-1.5 pr-2 font-semibold">{h}</th>)}</tr></thead>
            <tbody>{a.table.rows.map((r) => <tr key={r[0]} className="border-t border-line">{r.map((c, i) => <td key={i} className="py-1.5 pr-2">{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      )}
      {a.steps && (
        <ol className="space-y-1.5 border-l-2 border-dashed border-hs/40 pl-3">
          {a.steps.map((s) => <li key={s.title}><b className="font-semibold">{s.title}</b> <span className="text-xs text-hs">{s.when}</span><span className="block text-fg/65">{s.detail}</span></li>)}
        </ol>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {a.links?.map((l) => <Link key={l.to + l.label} to={l.to} className="flex items-center gap-1 rounded-full bg-hs px-3 py-1.5 text-xs font-semibold text-white">{l.label}<ArrowRight size={12} /></Link>)}
        {a.next?.map((q) => <button key={q} onClick={() => onAsk(q)} className="rounded-full border border-line px-3 py-1.5 text-left text-xs hover:border-hs hover:text-hs">{q}</button>)}
        <button onClick={copy} className="ml-auto flex items-center gap-1 px-1 py-1.5 text-xs text-fg/50 hover:text-fg">{copied ? <Check size={13} /> : <Copy size={13} />}{copied ? "Copied" : "Copy"}</button>
      </div>
    </div>
  );
}

function Icon({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return <button type="button" title={label} aria-label={label} onClick={onClick} className="grid size-8 place-items-center rounded-full text-fg/60 hover:bg-fg/5 hover:text-fg">{children}</button>;
}

/** A number the desk remembers. Typed freely; applied when it is a sensible whole number. */
function Field({ label, value, max, onChange }: { label: string; value: number; max: number; onChange: (v: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <label className="min-w-0 flex-1">
      <span className="block truncate text-fg/60">{label}</span>
      <input type="number" inputMode="numeric" min={1} max={max} value={draft ?? value} onBlur={() => setDraft(null)}
        onChange={(e) => { setDraft(e.target.value); const v = Math.round(Number(e.target.value)); if (v >= 1) onChange(Math.min(max, v)); }}
        className="num w-full bg-transparent text-base font-bold outline-none" />
    </label>
  );
}
