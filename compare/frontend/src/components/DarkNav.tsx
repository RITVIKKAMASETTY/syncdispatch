import type { ReactNode } from "react";
import { Link } from "react-router";
import GlassNav from "./GlassNav";
import Logo from "./Logo";
import { Quip, ScrollScooter } from "./NavFun";

/** The one header every page uses: name on the left, pages in the middle, that page's buttons on the right. */
export default function DarkNav({ runId, right }: { runId?: string; right?: ReactNode }) {
  // On wide screens the Rail is the menu, so only the current run's tabs show here.
  const menu = (to: string, label: string, end?: boolean) => ({ to, label, end, className: "lg:hidden" });
  const links = [
    menu("/shop", "Snack aisle"),
    ...(runId ? [
      { to: `/ops/${runId}`, label: "Dashboard" },
      { to: `/track/${runId}`, label: "Track order" },
      { to: `/results/${runId}`, label: "Results" },
    ] : []),
    menu("/plan", "Crystal ball"),
    menu("/learn", "ETA brain"),
    menu("/bill", "The bill"),
    { to: "/integrate", label: "Integrate" },
    { to: "/setup", label: "Set up" },
    menu("/ops", "Replays", true),
  ];
  return (
    <header className="sticky-glass flex flex-wrap items-center gap-x-6 px-4 sm:px-6 print:hidden">
      <Link to="/" className="flex h-14 items-center gap-2">
        <Logo size={32} className="lg:hidden" />
        <span className="text-[16px] font-semibold tracking-tight">HyperSpeed</span>
      </Link>
      <GlassNav links={links} className="order-last w-full lg:order-none lg:w-auto" />
      <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2 py-2">
        {!runId && <Quip />}
        {right}
      </div>
      <ScrollScooter />
    </header>
  );
}
