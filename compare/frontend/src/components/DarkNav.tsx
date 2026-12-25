import type { ReactNode } from "react";
import { Link } from "react-router";
import { Zap } from "lucide-react";
import GlassNav from "./GlassNav";

/** The one header every page uses: name on the left, pages in the middle, that page's buttons on the right. */
export default function DarkNav({ runId, right }: { runId?: string; right?: ReactNode }) {
  const links = [
    { to: "/shop", label: "Shop" },
    ...(runId ? [
      { to: `/ops/${runId}`, label: "Dashboard" },
      { to: `/track/${runId}`, label: "Track order" },
      { to: `/results/${runId}`, label: "Results" },
    ] : []),
    { to: "/plan", label: "Plan tomorrow" },
    { to: "/learn", label: "ETA learning" },
    { to: "/bill", label: "Pricing", className: "lg:hidden" }, // on wide screens these two are in the Rail
    { to: "/integrate", label: "Integrate" },
    { to: "/setup", label: "Set up" },
    { to: "/ops", label: "Runs", end: true, className: "lg:hidden" },
  ];
  return (
    <header className="sticky-glass flex flex-wrap items-center gap-x-6 px-4 sm:px-6 print:hidden">
      <Link to="/" className="flex h-14 items-center gap-2">
        <span className="grid h-8 w-8 place-items-center rounded-full bg-white text-hs shadow-sm lg:hidden"><Zap size={15} fill="currentColor" /></span>
        <span className="text-[16px] font-semibold tracking-tight">HyperSpeed</span>
      </Link>
      <GlassNav links={links} className="order-last w-full lg:order-none lg:w-auto" />
      <div className="ml-auto flex flex-wrap items-center justify-end gap-2 py-2">{right}</div>
    </header>
  );
}
