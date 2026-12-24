import { Link } from "react-router";
import { Zap } from "lucide-react";
import GlassNav from "./GlassNav";

export default function DarkNav({ runId, right }: { runId?: string; right?: React.ReactNode }) {
  const links = [
    { to: "/shop", label: "Shop" },
    ...(runId ? [
      { to: `/ops/${runId}`, label: "Dashboard" },
      { to: `/track/${runId}`, label: "Track order" },
      { to: `/results/${runId}`, label: "Results" },
    ] : []),
    { to: "/plan", label: "Plan tomorrow" },
    { to: "/learn", label: "ETA learning" },
    { to: "/bill", label: "Pricing" },
    { to: "/ops", label: "Runs", end: true },
  ];
  return (
    <header className="sticky-glass flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
      <Link to="/" className="glass flex items-center gap-2 rounded-full py-1.5 pr-4 pl-1.5">
        <span className="grid h-8 w-8 place-items-center rounded-full bg-fg text-white"><Zap size={15} fill="currentColor" /></span>
        <span className="text-[15px] font-semibold tracking-tight">HyperSpeed</span>
      </Link>
      <GlassNav links={links} className="order-last lg:order-none" />
      <div className="flex justify-end lg:min-w-[160px]">{right}</div>
    </header>
  );
}
