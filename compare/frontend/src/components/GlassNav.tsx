import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { NavLink, useLocation } from "react-router";

/**
 * A row of links in the header. The active link sits on a raised capsule that slides
 * (with a small spring) to whichever link is active, instead of each tab switching colour on its own.
 */
export default function GlassNav({ links, className = "" }: { links: { to: string; label: ReactNode; end?: boolean; className?: string }[]; className?: string }) {
  const box = useRef<HTMLElement>(null);
  const loc = useLocation();
  const [lens, setLens] = useState<{ left: number; width: number } | null>(null);
  useLayoutEffect(() => {
    const place = () => {
      const el = box.current?.querySelector<HTMLElement>("a[aria-current=page]");
      setLens(el?.offsetWidth ? { left: el.offsetLeft, width: el.offsetWidth } : null);
    };
    place();
    const ro = new ResizeObserver(place);
    if (box.current) ro.observe(box.current);
    document.fonts?.ready.then(place);
    return () => ro.disconnect();
  }, [loc.pathname, links.length]);
  return (
    <nav ref={box} className={`relative flex max-w-full items-center gap-1 self-stretch overflow-x-auto ${className}`}>
      <span aria-hidden="true" className="nav-lens" style={{ left: lens?.left ?? 0, width: lens?.width ?? 0, opacity: lens ? 1 : 0 }} />
      {links.map((l) => (
        <NavLink key={l.to} to={l.to} end={l.end}
          className={({ isActive }) => `relative flex min-h-11 items-center px-4 text-sm font-medium whitespace-nowrap transition-colors duration-300 ${l.className ?? ""} ${isActive ? "text-fg" : "text-muted hover:text-fg"}`}>
          {l.label}
        </NavLink>
      ))}
    </nav>
  );
}
