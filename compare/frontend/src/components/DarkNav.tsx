import { Link, NavLink } from "react-router";
import { Zap } from "lucide-react";

export default function DarkNav({ runId, right }: { runId?: string; right?: React.ReactNode }) {
  const tab = ({ isActive }: { isActive: boolean }) =>
    `pill ${isActive ? "bg-white text-black" : "text-white/80 hover:text-white"}`;
  return (
    <header className="flex items-center justify-between px-6 py-4">
      <Link to="/" className="flex items-center gap-2.5">
        <span className="grid h-10 w-10 place-items-center rounded-full bg-white text-black"><Zap size={20} fill="black" /></span>
        <span className="text-xl font-semibold">HyperSpeed</span>
      </Link>
      <nav className="flex items-center gap-1 rounded-full border border-line bg-panel p-1">
        <NavLink to="/shop" className={tab}>Shop</NavLink>
        {runId ? <NavLink to={`/ops/${runId}`} className={tab}>Dashboard</NavLink> : <NavLink to="/ops" end className={tab}>Dashboard</NavLink>}
        {runId && <NavLink to={`/track/${runId}`} className={tab}>Track order</NavLink>}
        {runId && <NavLink to={`/results/${runId}`} className={tab}>Results</NavLink>}
        <NavLink to="/bill" className={tab}>Pricing</NavLink>
        <NavLink to="/ops" end className={tab}>Runs</NavLink>
      </nav>
      <div className="flex min-w-[160px] justify-end">{right}</div>
    </header>
  );
}
