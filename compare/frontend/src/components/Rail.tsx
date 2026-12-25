import { Link, NavLink } from "react-router";
import { History, House, IndianRupee, Zap } from "lucide-react";

/** Icon rail down the left side on wide screens. On smaller screens the header carries these links instead. */
export default function Rail() {
  const links = [
    { to: "/", label: "Home", icon: House },
    { to: "/ops", label: "Runs", icon: History },
    { to: "/bill", label: "Pricing", icon: IndianRupee },
  ];
  return (
    <aside className="rail print:hidden" aria-label="Main">
      <Link to="/" aria-label="HyperSpeed home" className="grid h-11 w-11 place-items-center rounded-full bg-white text-hs shadow-sm"><Zap size={20} fill="currentColor" /></Link>
      <nav className="my-auto flex flex-col gap-3">
        {links.map(({ to, label, icon: Icon }) => (
          <NavLink key={to} to={to} end className={({ isActive }) => `rail-link ${isActive ? "active" : ""}`}>
            <span><Icon size={18} /></span>{label}
          </NavLink>
        ))}
      </nav>
    </aside>
  );
}
