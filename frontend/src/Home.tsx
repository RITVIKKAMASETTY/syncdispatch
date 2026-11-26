import { Link } from "react-router";
import * as I from "./shared/components/icons";

const SCREENS = [
  { to: "/customer", title: "Customer", icon: <I.Bag size={22} />, text: "Browse, build a cart, place an order and watch it arrive live." },
  { to: "/store", title: "Store", icon: <I.Store size={22} />, text: "Pick and pack the queue. See on hand, reserved and available stock." },
  { to: "/rider", title: "Rider", icon: <I.Bike size={22} />, text: "Go on duty, accept offers, collect and deliver, within safety limits." },
  { to: "/ops", title: "Operations", icon: <I.Gauge size={22} />, text: "Live orders, riders, store load, streams, breakers and alerts." },
];

export default function Home() {
  return (
    <div className="home">
      <div className="home-inner">
        <div className="brand" style={{ marginBottom: 28 }}>
          <span className="brand-mark"><I.Bolt size={16} /></span> HyperSpeed
        </div>
        <h1>Quick commerce, <em>planned safely.</em></h1>
        <p className="lead">
          Step 1 of a delivery simulation: one complete order flow across four live screens. Open each one in its own tab.
        </p>
        <div className="home-grid">
          {SCREENS.map((s) => (
            <Link key={s.to} to={s.to} className="home-card" data-testid={`home-${s.title.toLowerCase()}`}>
              <span className="ic">{s.icon}</span>
              <h2>{s.title}</h2>
              <p>{s.text}</p>
            </Link>
          ))}
        </div>
        <p className="home-note">
          Simulation with synthetic data only. Demo login is not production authentication. Routing times are a temporary
          straight-line estimate. Safety limits are assumed project limits, not verified legal limits.
        </p>
      </div>
    </div>
  );
}
