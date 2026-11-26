import { lazy, Suspense, type ReactNode } from "react";
import { createBrowserRouter, Link } from "react-router";
import Home from "./Home";
import { Loading } from "./shared/components/ui";

const CustomerApp = lazy(() => import("./apps/customer/CustomerApp"));
const StoreApp = lazy(() => import("./apps/store/StoreApp"));
const RiderApp = lazy(() => import("./apps/rider/RiderApp"));
const OpsApp = lazy(() => import("./apps/ops/OpsApp"));

const wrap = (el: ReactNode) => <Suspense fallback={<Loading label="Loading screen" />}>{el}</Suspense>;

function NotFound() {
  return (
    <div className="state" style={{ minHeight: "100%" }}>
      <h3>Page not found</h3>
      <Link to="/">Go to HyperSpeed home</Link>
    </div>
  );
}

export const router = createBrowserRouter([
  { path: "/", element: <Home /> },
  { path: "/customer", element: wrap(<CustomerApp />) },
  { path: "/store", element: wrap(<StoreApp />) },
  { path: "/rider", element: wrap(<RiderApp />) },
  { path: "/ops", element: wrap(<OpsApp />) },
  { path: "*", element: <NotFound /> },
]);
