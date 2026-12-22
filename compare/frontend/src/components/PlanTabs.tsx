import { NavLink } from "react-router";

/** Switch between the planning views for tomorrow. */
export default function PlanTabs() {
  const tab = ({ isActive }: { isActive: boolean }) => `rounded-full px-4 py-1.5 text-sm whitespace-nowrap ${isActive ? "bg-lime font-semibold text-black" : "text-white/70 hover:text-white"}`;
  return (
    <nav className="flex w-fit max-w-full overflow-x-auto rounded-full border border-line p-0.5">
      <NavLink to="/plan" end className={tab}>Demand & staff</NavLink>
      <NavLink to="/plan/stock" className={tab}>Stock</NavLink>
    </nav>
  );
}
