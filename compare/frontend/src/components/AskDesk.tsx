import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { MessagesSquare } from "lucide-react";

const Desk = lazy(() => import("./Desk"));   // loaded the first time it is opened

/** The launcher for the Dispatch Desk. Ctrl/⌘ + K opens and closes it from anywhere. */
export default function AskDesk() {
  const [open, setOpen] = useState(false);
  const [used, setUsed] = useState(false);   // stays mounted once opened, so the conversation is kept
  const button = useRef<HTMLButtonElement>(null);
  const show = useCallback((v: boolean) => { setOpen(v); if (v) setUsed(true); else window.setTimeout(() => button.current?.focus(), 0); }, []);
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); show(!open); } };
    window.addEventListener("keydown", on, true);
    return () => window.removeEventListener("keydown", on, true);
  }, [open, show]);
  return (
    <>
      <button ref={button} onClick={() => show(true)} title="Ask the Dispatch Desk (Ctrl+K)" aria-label="Ask the desk" className={`desk-launch print:hidden ${open ? "hidden" : ""}`}>
        <MessagesSquare size={18} /><span>Ask the desk</span>
      </button>
      {used && <Suspense fallback={null}><Desk open={open} onClose={() => show(false)} /></Suspense>}
    </>
  );
}
