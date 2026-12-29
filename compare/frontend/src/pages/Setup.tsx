import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { ArrowLeft, ArrowRight, CalendarCheck, Check, Copy, KeyRound, LayoutGrid, Loader2, LogOut, MapPin, Package, PlugZap, Store, X, type LucideIcon } from "lucide-react";
import DarkNav from "../components/DarkNav";
import CatalogStep from "../components/setup/CatalogStep";
import ConnectStep from "../components/setup/ConnectStep";
import LayoutStep from "../components/setup/LayoutStep";
import PlanStep from "../components/setup/PlanStep";
import StoresStep from "../components/setup/StoresStep";
import { Banner } from "../components/setup/ui";
import { forgetLogin, saveLogin, savedLogin, setupApi, type WorkspaceIn, type WorkspaceView } from "../lib/workspace";

type Login = { id: string; key: string };
type Save = { state: "idle" | "pending" | "saving" | "saved" | "error"; error?: string };
type StepId = "stores" | "catalog" | "layout" | "connect" | "plan";

const STEPS: { id: StepId; label: string; icon: LucideIcon; checks: string[]; blurb: string }[] = [
  { id: "stores", label: "Stores", icon: MapPin, checks: ["stores", "area", "riders"], blurb: "Drop pins on a map or paste your store list, with pickers and riders for each." },
  { id: "catalog", label: "Catalogue", icon: Package, checks: ["catalog"], blurb: "Start with ours, or import your SKUs and how well each one sells." },
  { id: "layout", label: "Store layout", icon: LayoutGrid, checks: ["layout"], blurb: "Aisles, bays and the packing desk. The picker's walk redraws as you edit." },
  { id: "connect", label: "Connect", icon: PlugZap, checks: [], blurb: "Your API key, and a test order on your own stores." },
  { id: "plan", label: "Go-live plan", icon: CalendarCheck, checks: [], blurb: "A dated 30-day pilot on three stores, then the rest." },
];
const TEMPLATES = [
  { id: "blank", title: "Empty", text: "Your own stores and products from the start." },
  { id: "demo", title: "Demo city", text: "3 stores and 48 products in central Bengaluru, to look around first." },
] as const;

const testedKey = (id: string) => `hs.setup.tested.${id}`;
const statusOf = (e: unknown) => (e as { status?: number }).status;
const gone = (e: unknown) => [401, 403, 404].includes(statusOf(e) ?? 0);

/** "stores.0.name: String should have at least 1 character" -> "Store 1 name: String should ..." */
const friendly = (msg: string) => msg
  .replace(/\bstores\.(\d+)\.(\w+)/g, (_, i, f) => `Store ${+i + 1} ${f}`)
  .replace(/\bcatalog\.(\d+)\.(\w+)/g, (_, i, f) => `Product ${+i + 1} ${f}`)
  .replace(/\blayouts\.(\d+)\.(\w+)/g, (_, i, f) => `Format ${+i + 1} ${f.replace(/_/g, " ")}`);

export default function Setup() {
  const [login, setLogin] = useState<Login | null>(null);
  const [view, setView] = useState<WorkspaceView | null>(null);
  const [draft, setDraft] = useState<WorkspaceIn | null>(null);
  const [opening, setOpening] = useState(() => savedLogin() !== null);
  const [openErr, setOpenErr] = useState<{ msg: string; canRetry: boolean } | null>(null);
  const [boot, setBoot] = useState(0);
  const [fresh, setFresh] = useState<string | null>(null);          // a key just made, shown once
  const [save, setSave] = useState<Save>({ state: "idle" });
  const [retry, setRetry] = useState(0);
  const [tested, setTested] = useState(false);
  const [params, setParams] = useSearchParams();
  // The open step is local state, set in the click itself; the URL follows (for links and the back button).
  // Driven by the URL alone, the switch would render as a router transition, leaving the old step on screen,
  // and clickable, for a few frames after Next.
  const urlStep = params.get("step");
  const [at, setAt] = useState(() => Math.max(0, STEPS.findIndex((s) => s.id === urlStep)));
  useEffect(() => { setAt(Math.max(0, STEPS.findIndex((s) => s.id === urlStep))); }, [urlStep]);
  const step = STEPS[at];

  // rev counts edits; saved is the last edit the server has; applied guards against an older save answering late
  const rev = useRef(0), saved = useRef(0), applied = useRef(0);
  const pending = useRef<{ l: Login; ws: WorkspaceIn } | null>(null);

  const begin = useCallback((l: Login, v: WorkspaceView) => {
    saveLogin(l.id, l.key);
    rev.current = saved.current = applied.current = 0;
    pending.current = null;
    setLogin(l); setView(v); setDraft(v.workspace); setSave({ state: "idle" }); setOpenErr(null);
    setTested(localStorage.getItem(testedKey(l.id)) === "1");
  }, []);

  // open the setup this browser last used
  useEffect(() => {
    const l = savedLogin();
    if (!l) return;
    let off = false;
    setupApi.get(l.id, l.key).then((v) => { if (!off) begin(l, v); }, (e: Error) => {
      if (off) return;
      if (gone(e)) forgetLogin();
      setOpenErr(gone(e) ? { msg: "The setup saved in this browser can't be opened with its key any more. Open it with your newest key, or start a new one.", canRetry: false }
        : { msg: `Couldn't reach SyncDispatch. ${e.message}`, canRetry: true });
    }).finally(() => { if (!off) setOpening(false); });
    return () => { off = true; };
  }, [begin, boot]);

  const edit = useCallback((f: (w: WorkspaceIn) => WorkspaceIn) => {
    rev.current += 1;
    setSave({ state: "pending" });
    setDraft((d) => (d ? f(d) : d));
  }, []);

  // save 0.7 s after the last edit
  useEffect(() => {
    if (!login || !draft || rev.current === saved.current) return;
    const mine = rev.current, l = login, ws = draft;
    pending.current = { l, ws };
    const t = setTimeout(() => {
      setSave({ state: "saving" });
      setupApi.put(l.id, l.key, ws).then((v) => {
        if (mine < applied.current) return;
        applied.current = saved.current = mine;
        setView(v);
        if (rev.current === mine) { pending.current = null; setDraft(v.workspace); setSave({ state: "saved" }); }  // picks up ids given to new stores
      }, (e: Error) => {
        if (mine < applied.current) return;
        applied.current = mine;
        if (rev.current === mine) setSave({ state: "error", error: friendly(e.message) });
      });
    }, 700);
    return () => clearTimeout(t);
  }, [draft, login, retry]);

  // leaving the page (another page here, or closing the tab) sends what is still waiting
  useEffect(() => {
    const flush = () => {
      const p = pending.current;
      pending.current = null;
      if (p) setupApi.put(p.l.id, p.l.key, p.ws, true).catch(() => {});
    };
    window.addEventListener("pagehide", flush);
    return () => { window.removeEventListener("pagehide", flush); flush(); };
  }, []);

  const unsaved = save.state === "pending" || save.state === "saving" || save.state === "error";
  useEffect(() => {
    if (!unsaved) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [unsaved]);

  const go = (id: StepId) => {
    window.scrollTo(0, 0);
    setAt(STEPS.findIndex((s) => s.id === id));
    setParams({ step: id });
  };
  const signOut = () => {
    if (!confirm("Sign out of this setup in this browser? You'll need your API key to open it again.")) return;
    const p = pending.current;
    if (p) setupApi.put(p.l.id, p.l.key, p.ws, true).catch(() => {});
    pending.current = null;
    forgetLogin();
    setLogin(null); setView(null); setDraft(null); setFresh(null); setSave({ state: "idle" });
    setParams({});
  };
  const onKey = (key: string) => { if (login) { saveLogin(login.id, key); setLogin({ id: login.id, key }); } };
  const onTested = () => { if (login) localStorage.setItem(testedKey(login.id), "1"); setTested(true); };

  const ready = login && view && draft;
  return (
    <div className="dark-app min-h-full pb-24">
      <DarkNav right={ready ? <button onClick={signOut} className="pill flex items-center gap-1.5 border border-line hover:border-fg/40"><LogOut size={14} /> Sign out</button> : undefined} />
      <main className="mx-auto max-w-6xl px-5 sm:px-8">
        {opening ? (
          <div className="grid min-h-[50vh] place-items-center text-sm text-fg/55">
            <span className="flex items-center gap-2"><Loader2 size={16} className="animate-spin" /> Opening your setup…</span>
          </div>
        ) : ready ? (
          <>
            <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2 pt-8 pb-5 sm:pt-10">
              <div className="min-w-0">
                <p className="text-sm text-fg/55">Setup for</p>
                <h1 className="truncate text-[clamp(28px,3.6vw,42px)] leading-tight font-semibold tracking-[-0.035em]">{draft.name}</h1>
              </div>
              <SaveStatus save={save} onRetry={() => setRetry((n) => n + 1)} />
            </div>

            {fresh && <KeyBanner k={fresh} onClose={() => setFresh(null)} />}
            <Stepper at={at} onGo={go} states={STEPS.map((s) => stateOf(s.id, view, tested))} subs={STEPS.map((s) => subOf(s.id, draft, view, tested))} />

            <div key={step.id} className="page-enter mt-6">
              {step.id === "stores" ? <StoresStep draft={draft} edit={edit} />
                : step.id === "catalog" ? <CatalogStep draft={draft} edit={edit} view={view} />
                  : step.id === "layout" ? <LayoutStep draft={draft} edit={edit} view={view} />
                    : step.id === "connect" ? <ConnectStep draft={draft} view={view} login={login} onKey={onKey} onTested={onTested} />
                      : <PlanStep draft={draft} view={view} tested={tested} />}
            </div>

            <div className="mt-10 flex items-center justify-between gap-3 border-t border-line pt-6 print:hidden">
              {at > 0 ? <button onClick={() => go(STEPS[at - 1].id)} className="btn-soft"><ArrowLeft size={16} /> {STEPS[at - 1].label}</button> : <span />}
              {at < STEPS.length - 1
                ? <button onClick={() => go(STEPS[at + 1].id)} className="btn-black">Next: {STEPS[at + 1].label} <ArrowRight size={16} /></button>
                : <Link to="/bill" className="btn-black">Compare plans <ArrowRight size={16} /></Link>}
            </div>
          </>
        ) : (
          <Start onOpen={begin} onCreate={(l, v) => { begin(l, v); setFresh(l.key); setParams({}); }}
            notice={openErr} onRetry={() => { setOpenErr(null); setOpening(true); setBoot((n) => n + 1); }} />
        )}
      </main>
    </div>
  );
}

function stateOf(id: StepId, v: WorkspaceView, tested: boolean): "done" | "warn" | "todo" {
  if (id === "connect") return tested ? "done" : "todo";
  if (id === "plan") return "todo";
  const mine = v.checks.filter((c) => STEPS.find((s) => s.id === id)!.checks.includes(c.id));
  if (mine.every((c) => c.ok)) return "done";
  return id === "stores" && v.workspace.stores.length === 0 ? "todo" : "warn";
}

function subOf(id: StepId, w: WorkspaceIn, v: WorkspaceView, tested: boolean): string {
  const n = (k: number, one: string) => `${k} ${one}${k === 1 ? "" : "s"}`;
  if (id === "stores") return w.stores.length ? n(w.stores.length, "store") : "Not started";
  if (id === "catalog") return w.catalog ? n(w.catalog.length, "product") : `Demo, ${v.products.length} products`;
  if (id === "layout") return n(w.layouts.length, "format");
  if (id === "connect") return tested ? "Test order sent" : "Not tested yet";
  return "30-day pilot";
}

function Stepper({ at, onGo, states, subs }: { at: number; onGo: (id: StepId) => void; states: ("done" | "warn" | "todo")[]; subs: string[] }) {
  const nav = useRef<HTMLElement>(null);
  useEffect(() => {
    // on a narrow screen keep the open step in view
    const n = nav.current, el = n?.children[at] as HTMLElement | undefined;
    if (n && el && n.scrollWidth > n.clientWidth) n.scrollTo({ left: el.offsetLeft - (n.clientWidth - el.offsetWidth) / 2, behavior: "smooth" });
  }, [at]);
  return (
    <nav ref={nav} aria-label="Setup steps" className="card no-scrollbar relative flex gap-1 overflow-x-auto p-1.5 print:hidden">
      {STEPS.map((s, i) => {
        const on = i === at, st = states[i];
        return (
          <button key={s.id} onClick={() => onGo(s.id)} aria-current={on ? "step" : undefined}
            className={`flex min-w-max flex-1 items-center gap-2.5 rounded-[13px] px-3 py-2.5 text-left transition-[background-color,box-shadow] ${on ? "bg-white shadow-[var(--shadow-soft)]" : "hover:bg-white/55"}`}>
            <span className={`num grid h-7 w-7 shrink-0 place-items-center rounded-full text-xs font-semibold transition-colors ${
              st === "done" ? "bg-hs text-white" : st === "warn" ? "bg-[#fff1dc] text-[#8a4b08]" : on ? "bg-fg text-white" : "bg-fg/[0.07] text-fg/55"}`}>
              {st === "done" ? <Check size={14} strokeWidth={3} /> : st === "warn" ? "!" : i + 1}
            </span>
            <span className="leading-tight">
              <span className={`block text-sm font-semibold ${on ? "" : "text-fg/75"}`}>{s.label}</span>
              <span className="block text-xs text-fg/50">{subs[i]}</span>
            </span>
          </button>
        );
      })}
    </nav>
  );
}

function SaveStatus({ save, onRetry }: { save: Save; onRetry: () => void }) {
  if (save.state === "error") {
    return (
      <p role="alert" className="flex max-w-md items-start gap-2 text-sm text-[#9f1d35]">
        <span>Not saved. {save.error}</span>
        <button onClick={onRetry} className="shrink-0 font-medium underline underline-offset-2">Try again</button>
      </p>
    );
  }
  const busy = save.state === "pending" || save.state === "saving";
  return (
    <p aria-live="polite" className="flex items-center gap-1.5 text-sm text-fg/55">
      {busy ? <Loader2 size={14} className="animate-spin" /> : <Check size={14} className={save.state === "saved" ? "text-hs" : "text-fg/60"} />}
      {busy ? "Saving…" : save.state === "saved" ? "All changes saved" : "Changes save as you go"}
    </p>
  );
}

function KeyBanner({ k, onClose }: { k: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard.writeText(k).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1600); }, () => {});
  return (
    <div className="card mb-5 flex flex-wrap items-center gap-x-4 gap-y-3 p-4 sm:p-5">
      <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-hs text-white"><KeyRound size={17} /></span>
      <div className="min-w-0 flex-1 basis-64">
        <p className="font-semibold">Setup created. This is your API key.</p>
        <p className="text-sm text-fg/60">It's saved in this browser. Keep a copy as well: we store only a fingerprint of it, so it can't be shown on another device.</p>
        <p className="mt-2 truncate rounded-xl bg-white px-3 py-2 font-mono text-[12.5px] text-fg/80">{k}</p>
      </div>
      <div className="flex items-center gap-1.5">
        <button onClick={copy} className="btn-black h-9 min-w-[7.5rem] justify-center px-4 text-sm">{copied ? <Check size={14} /> : <Copy size={14} />}{copied ? "Copied" : "Copy key"}</button>
        <button onClick={onClose} aria-label="Hide the key" className="grid h-9 w-9 place-items-center rounded-full text-fg/55 hover:bg-white hover:text-fg"><X size={16} /></button>
      </div>
    </div>
  );
}

function Start({ onOpen, onCreate, notice, onRetry }: {
  onOpen: (l: Login, v: WorkspaceView) => void; onCreate: (l: Login, v: WorkspaceView) => void;
  notice: { msg: string; canRetry: boolean } | null; onRetry: () => void;
}) {
  const [name, setName] = useState("");
  const [tpl, setTpl] = useState<"blank" | "demo">("blank");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<"create" | "open" | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setBusy("create"); setErr(null);
    try { const v = await setupApi.create(name.trim() || "My company", tpl); onCreate({ id: v.id, key: v.key }, v); }
    catch (x) { setErr((x as Error).message); setBusy(null); }
  };
  const open = async (e: FormEvent) => {
    e.preventDefault();
    const k = key.trim(), p = k.split("_");
    if (p.length < 4 || p[0] !== "hsk" || p[1] !== "ws") { setErr("That isn't a setup key. Setup keys start with hsk_ws_."); return; }
    setBusy("open"); setErr(null);
    const l = { id: `ws_${p[2]}`, key: k };
    try { onOpen(l, await setupApi.get(l.id, l.key)); }
    catch (x) { setErr(gone(x) ? "That key doesn't open a setup. If you made a new key, use the new one." : (x as Error).message); setBusy(null); }
  };

  return (
    <div className="grid items-start gap-8 pt-10 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)] lg:gap-14 lg:pt-16">
      <div>
        <p className="hero-in glass inline-flex items-center gap-2 rounded-full px-3.5 py-1.5 text-[13px] text-fg/70"><Store size={13} className="text-hs" /> For operations teams</p>
        <h1 className="hero-in mt-5 text-[clamp(38px,5.4vw,64px)] leading-[1] font-semibold tracking-[-0.045em]" style={{ "--d": "80ms" } as React.CSSProperties}>
          Set up your stores.<br /><span className="text-fg/60">Go live in a month.</span>
        </h1>
        <p className="hero-in mt-5 max-w-xl text-[17px] text-fg/60" style={{ "--d": "160ms" } as React.CSSProperties}>
          Add your dark stores, your products and how your shelves are laid out. SyncDispatch then makes its decisions on your own setup,
          behind one API key. Your current systems keep running while you try it.
        </p>
        <ol className="mt-8 space-y-3.5">
          {STEPS.map((s, i) => (
            <li key={s.id} className="flex gap-3.5">
              <span className="num grid h-8 w-8 shrink-0 place-items-center rounded-full bg-white text-sm font-semibold shadow-[var(--shadow-soft)]">{i + 1}</span>
              <span className="pt-0.5"><span className="font-semibold">{s.label}</span><span className="block text-sm text-fg/55">{s.blurb}</span></span>
            </li>
          ))}
        </ol>
      </div>

      <div className="card p-6 sm:p-8">
        {notice && (
          <div className="mb-5">
            <Banner tone="warn">
              {notice.msg}
              {notice.canRetry && <button onClick={onRetry} className="ml-1.5 font-medium underline underline-offset-2">Try again</button>}
            </Banner>
          </div>
        )}
        <form onSubmit={create}>
          <p className="text-lg font-semibold">New setup</p>
          <label className="mt-4 block">
            <span className="text-sm font-medium text-fg/70">Company name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="e.g. QuickBasket" autoComplete="organization"
              className="setup-input mt-1.5 h-11 text-[15px]" />
          </label>
          <fieldset className="mt-5">
            <legend className="text-sm font-medium text-fg/70">Start from</legend>
            <div className="mt-1.5 grid gap-2.5 sm:grid-cols-2">
              {TEMPLATES.map((t) => (
                <label key={t.id} className={`cursor-pointer rounded-2xl border-[1.5px] bg-white p-3.5 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-hs/40 ${tpl === t.id ? "border-hs" : "border-white hover:border-line"}`}>
                  <input type="radio" name="template" value={t.id} checked={tpl === t.id} onChange={() => setTpl(t.id)} className="sr-only" />
                  <span className="flex items-center justify-between gap-2">
                    <span className="font-semibold">{t.title}</span>
                    <span className={`grid h-5 w-5 place-items-center rounded-full transition-colors ${tpl === t.id ? "bg-hs text-white" : "border-[1.5px] border-line"}`}>{tpl === t.id && <Check size={12} strokeWidth={3} />}</span>
                  </span>
                  <span className="mt-0.5 block text-xs text-fg/55">{t.text}</span>
                </label>
              ))}
            </div>
          </fieldset>
          <button type="submit" disabled={busy !== null} className="btn-black mt-6 w-full justify-center disabled:opacity-60">
            {busy === "create" ? <Loader2 size={16} className="animate-spin" /> : null} Create setup <ArrowRight size={16} />
          </button>
        </form>

        <div className="my-6 flex items-center gap-3 text-xs text-fg/60"><span className="h-px flex-1 bg-line" />Already set up?<span className="h-px flex-1 bg-line" /></div>
        <form onSubmit={open} className="flex gap-2">
          <input value={key} onChange={(e) => setKey(e.target.value)} placeholder="hsk_ws_…" aria-label="Your API key" spellCheck={false} autoComplete="off"
            className="setup-input h-11 min-w-0 font-mono text-[13px]" />
          <button type="submit" disabled={busy !== null || !key.trim()} className="btn-soft h-11 shrink-0 px-4 disabled:opacity-50">
            {busy === "open" ? <Loader2 size={15} className="animate-spin" /> : <KeyRound size={15} />} Open
          </button>
        </form>
        {err && <div className="mt-4"><Banner tone="error">{err}</Banner></div>}
        <p className="mt-5 text-xs text-fg/50">Your key stays in this browser. We keep only a fingerprint of it, so save a copy: it's how you get back in from another device.</p>
      </div>
    </div>
  );
}
