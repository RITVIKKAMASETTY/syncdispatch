import { Link, useRouteError } from "react-router";
import DarkNav from "./DarkNav";

/** Shown instead of a page that failed to load or crashed. */
export default function Broken() {
  console.error(useRouteError());
  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className="mx-auto max-w-xl px-5 pt-24 text-center">
        <h1 className="text-4xl font-semibold">We dropped a bag.</h1>
        <p className="mt-3 text-fg/60">Something on this page broke. Loading it again usually fixes it.</p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <button onClick={() => location.reload()} className="btn-soft">Try again</button>
          <Link to="/" reloadDocument className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim">Back to base</Link>
        </div>
      </main>
    </div>
  );
}
