import { Link, NavLink } from "react-router";
import { ChartLine, History, House, IndianRupee, ShoppingBasket, TrendingUp } from "lucide-react";
import Logo from "./Logo";

/** The main menu on wide screens, in three groups. On smaller screens the header carries these links instead. */
const GROUPS = [
  [
    { to: "/", label: "HQ", tip: "Back to base", icon: House, end: true },
    { to: "/shop", label: "Snacks", tip: "Raid the snack aisle", icon: ShoppingBasket },
  ],
  [
    { to: "/plan", label: "Forecast", tip: "Peek at tomorrow", icon: ChartLine },
    { to: "/learn", label: "Brain", tip: "Watch the ETA model learn", icon: TrendingUp },
  ],
  [
    { to: "/ops", label: "Replays", tip: "Relive past races", icon: History, end: true },
    { to: "/bill", label: "The bill", tip: "What it costs", icon: IndianRupee },
  ],
];

export default function Rail() {
  return (
    <aside className="rail print:hidden">
      <Link to="/" aria-label="HyperSpeed home" className="shrink-0 rounded-[13px] shadow-sm"><Logo size={44} /></Link>
      <nav aria-label="Main" className="mt-4 flex w-full flex-col items-center">
        {GROUPS.map((group) => (
          <div key={group[0].to} className="rail-group">
            {group.map(({ to, label, tip, icon: Icon, end }) => (
              <NavLink key={to} to={to} end={end} title={tip} className={({ isActive }) => `rail-link ${isActive ? "active" : ""}`}>
                <span><Icon size={18} /></span>{label}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
    </aside>
  );
}
