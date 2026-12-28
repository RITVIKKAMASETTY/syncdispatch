import type { ReactNode } from "react";
import { Link } from "react-router";
import GlassNav from "./GlassNav";
import Logo from "./Logo";
import { Quip, ScrollScooter } from "./NavFun";

/** The one header every page uses: name on the left, pages in the middle, that page's buttons on the right. */
export default function DarkNav({ runId, right, tight }: { runId?: string; right?: ReactNode; tight?: boolean }) {
  // The Rail (side bar or bottom tabs) is the menu, so phones only show the current run's tabs here.
  const links = [
    ...(runId ? [
      { to: `/ops/${runId}`, label: "Dashboard" },
      { to: `/track/${runId}`, label: "Track order" },
      { to: `/results/${runId}`, label: "Results" },
    ] : []),
  ];
  return (
    <header className="sticky-glass flex flex-wrap items-center gap-x-6 px-4 sm:px-6 print:hidden">
      <Link to="/" className="flex h-14 items-center gap-2">
        <Logo size={32} className="lg:hidden" />
        {/* `tight`: several buttons on this page, so narrow phones show the mark alone */}
        <span className={`text-[16px] font-semibold tracking-tight ${tight ? "max-[429px]:sr-only" : ""}`}>SyncDispatch</span>
      </Link>
      <GlassNav links={links} className="order-last w-full lg:order-none lg:w-auto" />
      <div className="header-actions ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2 py-2">
        {!runId && <Quip />}
        {right}
      </div>
      <ScrollScooter />
    </header>
  );
}
