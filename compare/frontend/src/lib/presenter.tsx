import { useEffect, useState } from "react";
import { Keyboard, X } from "lucide-react";

/** True while typing in a form field: page shortcuts must not fire then. */
export const typing = (e: KeyboardEvent) => {
  const el = e.target as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "SELECT", "TEXTAREA"].includes(el.tagName));
};

const KEY = "hs-presenter";

/**
 * App-wide presentation keys: P = presenter mode (larger text for a projector), F = full screen,
 * ? = list of shortcuts. Pages add their own (Track: arrows/space/clicker; Dashboard: space/arrows).
 */
export function PresenterKeys() {
  const [big, setBig] = useState(() => localStorage.getItem(KEY) === "1");
  const [help, setHelp] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  useEffect(() => {
    document.documentElement.classList.toggle("presenter", big);
    localStorage.setItem(KEY, big ? "1" : "0");
  }, [big]);
  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 1600);
    return () => window.clearTimeout(id);
  }, [toast]);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      if (typing(e) || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "p" || e.key === "P") { setBig((b) => { setToast(b ? "Presenter mode off" : "Presenter mode: larger text"); return !b; }); }
      else if (e.key === "f" || e.key === "F") {
        if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen?.().catch(() => {});
      } else if (e.key === "?") setHelp((h) => !h);
      else if (e.key === "Escape") setHelp(false);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  return (
    <>
      {toast && <div className="fade-up fixed bottom-6 left-1/2 z-[6000] -translate-x-1/2 rounded-full bg-fg px-4 py-2 text-sm font-semibold text-white shadow-lg">{toast}</div>}
      <button onClick={() => setHelp((h) => !h)} title="Keyboard shortcuts (?)"
        className="presenter-btn fixed right-4 bottom-4 z-[5500] grid h-10 w-10 place-items-center rounded-full border border-fg/10 bg-panel/80 text-neutral-700 shadow-lg backdrop-blur hover:bg-panel">
        <Keyboard size={17} />
      </button>
      {help && (
        <div className="fixed inset-0 z-[6000] grid place-items-center bg-fg/40 p-4 backdrop-blur-sm" onClick={() => setHelp(false)}>
          <div className="fade-up w-full max-w-md rounded-[16px] bg-panel p-6 text-neutral-900 shadow-lg" onClick={(e) => e.stopPropagation()}>
            <div className="mb-3 flex items-center justify-between">
              <h2 className="text-lg font-semibold">Presenting</h2>
              <button onClick={() => setHelp(false)}><X size={18} /></button>
            </div>
            {[
              ["Everywhere", [["P", "presenter mode (larger text)"], ["F", "full screen"], ["?", "this list"]]],
              ["Your order (Track)", [["→  Space  Enter", "next stage (press again to skip the animation)"], ["←", "previous stage"], ["R", "replay this stage"], ["Home", "start over"]]],
              ["Dashboard", [["Space", "play / pause"], ["←  →", "back / forward 1 minute"]]],
            ].map(([title, rows]) => (
              <div key={title as string} className="mb-3">
                <p className="mb-1 text-xs font-semibold tracking-wide text-neutral-500 uppercase">{title as string}</p>
                {(rows as string[][]).map(([k, d]) => (
                  <p key={k} className="flex items-center justify-between gap-4 py-0.5 text-sm">
                    <span>{d}</span>
                    <span className="flex gap-1">{k.split("  ").map((x) => <kbd key={x} className="rounded-md border border-neutral-300 bg-neutral-50 px-1.5 py-0.5 font-mono text-xs">{x}</kbd>)}</span>
                  </p>
                ))}
              </div>
            ))}
            <p className="mt-2 text-xs text-neutral-500">A presentation clicker works too: it sends Page Down / Page Up, which act as next / previous.</p>
          </div>
        </div>
      )}
    </>
  );
}
