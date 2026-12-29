import { useEffect, useState } from "react";
import { Link, NavLink, useLocation } from "react-router";
import { Building2, ChartLine, CloudLightning, Ellipsis, FlaskConical, History, House, IndianRupee, Plug, ShoppingBasket, Store, TrendingUp } from "lucide-react";
import Logo from "./Logo";

/** The main menu: a side bar on wide screens, a bottom tab bar with "More" on phones. */
const GROUPS = [
  [
    { to: "/", label: "HQ", tip: "Back to base", icon: House, end: true },
    { to: "/shop", label: "Snacks", tip: "Raid the snack aisle", icon: ShoppingBasket },
    { to: "/conditions", label: "Stress", tip: "Rush, rain, riders, stock: rule by rule", icon: CloudLightning, wide: true },
    { to: "/city", label: "3D city", tip: "Change the weather, watch the city react", icon: Building2, wide: true },
    { to: "/lab", label: "The Lab", tip: "Race the algorithm yourself", icon: FlaskConical, wide: true },
  ],
  [
    { to: "/plan", label: "Forecast", tip: "Peek at tomorrow", icon: ChartLine },
    { to: "/learn", label: "Brain", tip: "Watch the ETA model learn", icon: TrendingUp, wide: true },
  ],
  [
    { to: "/integrate", label: "Plug in", tip: "Integrate with your system", icon: Plug, wide: true },
    { to: "/setup", label: "Set up", tip: "Set up your stores", icon: Store, wide: true },
  ],
  [
    { to: "/ops", label: "Replays", tip: "Relive past races", icon: History, end: true },
    { to: "/bill", label: "The bill", tip: "What it costs", icon: IndianRupee, wide: true },
  ],
];

/** What sits behind "More" on phones. */
const MORE = [
  { to: "/conditions", label: "Stress test", icon: CloudLightning },
  { to: "/city", label: "3D city", icon: Building2 },
  { to: "/lab", label: "The Lab", icon: FlaskConical },
  { to: "/learn", label: "ETA brain", icon: TrendingUp },
  { to: "/bill", label: "The bill", icon: IndianRupee },
  { to: "/integrate", label: "Integrate", icon: Plug },
  { to: "/setup", label: "Set up stores", icon: Store },
];

export default function Rail() {
  const { pathname } = useLocation();
  const [more, setMore] = useState(false);
  useEffect(() => setMore(false), [pathname]);
  return (
    <aside className="rail print:hidden">
      <Link to="/" aria-label="SyncDispatch home" className="shrink-0 rounded-[13px] shadow-sm"><Logo size={44} /></Link>
      <nav aria-label="Main" className="mt-4 flex w-full flex-col items-center">
        {GROUPS.map((group) => (
          <div key={group[0].to} className="rail-group">
            {group.map(({ to, label, tip, icon: Icon, end, wide }: { to: string; label: string; tip: string; icon: typeof House; end?: boolean; wide?: boolean }) => (
              <NavLink key={to} to={to} end={end} title={tip} className={({ isActive }) => `rail-link ${wide ? "rail-wide" : ""} ${isActive ? "active" : ""}`}>
                <span><Icon size={18} /></span>{label}
              </NavLink>
            ))}
          </div>
        ))}
        <button onClick={() => setMore((m) => !m)} aria-expanded={more} className={`rail-link rail-more ${more || MORE.some((m) => m.to === pathname) ? "active" : ""}`}>
          <span><Ellipsis size={18} /></span>More
        </button>
      </nav>
      {more && (
        <>
          <button aria-label="Close menu" className="more-shade" onClick={() => setMore(false)} />
          <div className="more-sheet card fade-up">
            {MORE.map(({ to, label, icon: Icon }) => (
              <NavLink key={to} to={to} className={({ isActive }) => `flex items-center gap-3 rounded-xl px-4 py-3 ${isActive ? "text-hs" : ""}`}><Icon size={18} />{label}</NavLink>
            ))}
          </div>
        </>
      )}
    </aside>
  );
}
