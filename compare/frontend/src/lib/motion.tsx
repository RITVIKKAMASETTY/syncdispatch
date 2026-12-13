/**
 * Small motion toolkit (no animation library): count-up numbers, reveal-on-scroll,
 * pointer-driven 3D tilt and enter/exit state for drawers and dialogs.
 * Everything respects the "reduce motion" system setting.
 */
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";

export const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const easeOut = (f: number) => 1 - Math.pow(1 - f, 3);

/** The displayed value glides toward `value`; a new target mid-flight continues from where it is. */
export function useCountUp(value: number, duration = 700, from = 0): number {
  const [shown, setShown] = useState(() => (reducedMotion() ? value : from));
  const cur = useRef(shown);
  const raf = useRef(0);
  useEffect(() => {
    if (reducedMotion() || !Number.isFinite(value)) { cur.current = value; setShown(value); return; }
    const a = cur.current, t0 = performance.now();
    cancelAnimationFrame(raf.current);
    const step = (now: number) => {
      const f = Math.min(1, (now - t0) / duration);
      cur.current = a + (value - a) * easeOut(f);
      setShown(cur.current);
      if (f < 1) raf.current = requestAnimationFrame(step);
    };
    raf.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf.current);
  }, [value, duration]);
  return shown;
}

export function CountUp({ value, decimals = 0, duration = 700, prefix = "", suffix = "" }: {
  value: number; decimals?: number; duration?: number; prefix?: string; suffix?: string;
}) {
  const v = useCountUp(value, duration);
  return <>{prefix}{v.toFixed(decimals)}{suffix}</>;
}

/** True once the element has scrolled into view (stays true). */
export function useInView<T extends Element>(margin = "0px 0px -8% 0px") {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || reducedMotion() || typeof IntersectionObserver === "undefined") { setInView(true); return; }
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setInView(true); io.disconnect(); } }, { rootMargin: margin });
    io.observe(el);
    return () => io.disconnect();
  }, [margin]);
  return [ref, inView] as const;
}

/** Fades and lifts its content in when it scrolls into view; `delay` staggers siblings. */
export function Reveal({ children, delay = 0, className = "" }: { children: ReactNode; delay?: number; className?: string }) {
  const [ref, inView] = useInView<HTMLDivElement>();
  return (
    <div ref={ref} className={`reveal ${inView ? "in" : ""} ${className}`} style={{ "--d": `${delay}ms` } as CSSProperties}>
      {children}
    </div>
  );
}

/**
 * Card that tilts in 3D toward the pointer, with a soft light glare. Children with the class
 * `pop` lift off the surface while hovered. Off on touch screens and with reduced motion.
 */
export function Tilt({ children, className = "", max = 8, scale = 1.02, glare = true, style, onClick }: {
  children: ReactNode; className?: string; max?: number; scale?: number; glare?: boolean; style?: CSSProperties; onClick?: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const raf = useRef(0);
  const enabled = useMemo(() => typeof window !== "undefined" && !reducedMotion()
    && window.matchMedia("(hover: hover) and (pointer: fine)").matches, []);
  useEffect(() => () => cancelAnimationFrame(raf.current), []);
  const move = (e: React.PointerEvent) => {
    const el = ref.current;
    if (!enabled || !el) return;
    const r = el.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
    cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => {
      el.style.setProperty("--rx", `${((0.5 - y) * max).toFixed(2)}deg`);
      el.style.setProperty("--ry", `${((x - 0.5) * max).toFixed(2)}deg`);
      el.style.setProperty("--gx", `${(x * 100).toFixed(1)}%`);
      el.style.setProperty("--gy", `${(y * 100).toFixed(1)}%`);
      el.dataset.tilt = "on";
    });
  };
  const leave = () => {
    const el = ref.current;
    if (!el) return;
    cancelAnimationFrame(raf.current);
    el.style.setProperty("--rx", "0deg");
    el.style.setProperty("--ry", "0deg");
    delete el.dataset.tilt;
  };
  return (
    <div ref={ref} onPointerMove={move} onPointerLeave={leave} onClick={onClick}
      className={`tilt ${glare ? "tilt-glare" : ""} ${className}`} style={{ ...style, "--ts": scale } as CSSProperties}>
      {children}
    </div>
  );
}

/** Keeps a drawer or dialog mounted while it plays its closing animation. */
export function usePresence(open: boolean, exitMs = 260) {
  const [mounted, setMounted] = useState(open);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (open) {
      setMounted(true);
      const id = requestAnimationFrame(() => requestAnimationFrame(() => setShown(true)));
      return () => cancelAnimationFrame(id);
    }
    setShown(false);
    const id = window.setTimeout(() => setMounted(false), reducedMotion() ? 0 : exitMs);
    return () => window.clearTimeout(id);
  }, [open, exitMs]);
  return { mounted, state: shown ? "open" : "closed" } as const;
}
