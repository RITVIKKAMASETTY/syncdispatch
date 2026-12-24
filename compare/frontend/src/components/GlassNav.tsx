import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router";

/**
 * A row of links inside one glass capsule. The active link sits under a white "lens" that slides
 * (with a small spring) to whichever link is active, instead of each tab switching colour on its own.
 */
export default function GlassNav({ links, className = "" }: { links: { to: string; label: ReactNode; end?: boolean }[]; className?: string }) {
  const box = useRef<HTMLElement>(null);
  const loc = useLocation();
  const [lens, setLens] = useState<{ left: number; width: number } | null>(null);
  useLayoutEffect(() => {
    const place = () => {
      const el = box.current?.querySelector<HTMLElement>("a.active");
      setLens(el ? { left: el.offsetLeft, width: el.offsetWidth } : null);
    };
    place();
    const ro = new ResizeObserver(place);
    if (box.current) ro.observe(box.current);
    document.fonts?.ready.then(place);
    return () => ro.disconnect();
  }, [loc.pathname, links.length]);
  return (
    <nav ref={box} className={`glass relative flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full p-1 ${className}`}>
      <span aria-hidden="true" className="nav-lens" style={{ left: lens?.left ?? 0, width: lens?.width ?? 0, opacity: lens ? 1 : 0 }} />
      {links.map((l) => (
        <NavLink key={l.to} to={l.to} end={l.end}
          className={({ isActive }) => `relative z-10 rounded-full px-3.5 py-1.5 text-sm font-medium whitespace-nowrap transition-colors duration-300 ${isActive ? "text-fg" : "text-fg/55 hover:text-fg"}`}>
          {l.label}
        </NavLink>
      ))}
    </nav>
  );
}
