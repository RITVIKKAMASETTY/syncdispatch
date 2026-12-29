import { StrictMode, useEffect } from "react";
import type React from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, Outlet, RouterProvider, ScrollRestoration, useLocation, useNavigation } from "react-router";
import "./index.css";
import Rail from "./components/Rail";
import { ThemeToggle } from "./components/NavFun";
import Broken from "./components/Broken";
import AskDesk from "./components/AskDesk";
import { PresenterKeys } from "./lib/presenter";

const TITLES: [RegExp, string][] = [
  [/^\/$/, "SyncDispatch · two delivery systems, one order"], [/^\/shop\/checkout/, "Checkout · SyncDispatch"], [/^\/shop/, "Shop · SyncDispatch"],
  [/^\/lab/, "The Lab · SyncDispatch"], [/^\/city/, "Live 3D city · SyncDispatch"], [/^\/track\//, "Your order · SyncDispatch"], [/^\/ops\/.+/, "Dashboard · SyncDispatch"], [/^\/ops/, "Runs · SyncDispatch"], [/^\/plan\/stock/, "Stock for tomorrow · SyncDispatch"], [/^\/plan/, "Plan tomorrow · SyncDispatch"], [/^\/learn/, "ETA learning · SyncDispatch"], [/^\/bill/, "Pricing for companies · SyncDispatch"], [/^\/results\//, "Results · SyncDispatch"], [/^\/m\//, "Your order, live · SyncDispatch"], [/^\/integrate/, "Integrate · SyncDispatch"], [/^\/setup/, "Set up your stores · SyncDispatch"], [/^\/conditions/, "Rush, rain, riders, stock · SyncDispatch"], [/^\/story\//, "The story · SyncDispatch"],
];

// Each page loads its own code on first visit (maps and charts are only fetched where used).
const page = (load: () => Promise<{ default: React.ComponentType }>) => async () => ({ Component: (await load()).default });

/** Every page fades in; a thin accent bar runs along the top while the next page's code loads. */
function Root() {
  const { pathname } = useLocation();
  const loading = useNavigation().state !== "idle";
  useEffect(() => { document.title = TITLES.find(([re]) => re.test(pathname))?.[1] ?? "SyncDispatch"; }, [pathname]);
  return (
    <>
      <PresenterKeys />
      {!pathname.startsWith("/m/") && !pathname.startsWith("/story/") && <><Rail /><ThemeToggle /><AskDesk /></>}
      <div className="zig-top" aria-hidden="true" />
      <div className={`route-progress ${loading ? "on" : ""}`} />
      <div key={pathname} className="page-enter h-full">
        <Outlet />
      </div>
      <ScrollRestoration />
    </>
  );
}

const router = createBrowserRouter([{
  Component: Root,
  children: [{ ErrorBoundary: Broken, children: [
    { path: "/", lazy: page(() => import("./pages/Landing")) },
    { path: "/shop", lazy: page(() => import("./pages/Shop")) },
    { path: "/shop/checkout", lazy: page(() => import("./pages/Checkout")) },
    { path: "/track/:runId", lazy: page(() => import("./pages/Track")) },
    { path: "/ops", lazy: page(() => import("./pages/Runs")) },
    { path: "/ops/:runId", lazy: page(() => import("./pages/Ops")) },
    { path: "/city", lazy: page(() => import("./pages/City")) },
    { path: "/plan", lazy: page(() => import("./pages/Plan")) },
    { path: "/learn", lazy: page(() => import("./pages/Learn")) },
    { path: "/plan/stock", lazy: page(() => import("./pages/StockPlan")) },
    { path: "/bill", lazy: page(() => import("./pages/Bill")) },
    { path: "/results/:runId", lazy: page(() => import("./pages/Results")) },
    { path: "/m/:runId", lazy: page(() => import("./pages/Phone")) },
    { path: "/integrate", lazy: page(() => import("./pages/Integrate")) },
    { path: "/setup", lazy: page(() => import("./pages/Setup")) },
    { path: "/conditions", lazy: page(() => import("./pages/Conditions")) },
    { path: "/story/:kase", lazy: page(() => import("./pages/StoryPage")) },
    { path: "/lab", lazy: page(() => import("./pages/Lab")) },
    { path: "*", lazy: page(() => import("./pages/NotFound")) },
  ] }],
}]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
