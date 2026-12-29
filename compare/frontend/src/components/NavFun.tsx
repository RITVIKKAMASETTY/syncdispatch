import { useEffect, useState, type MouseEvent } from "react";
import { Bike } from "lucide-react";

export function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));

  const flip = (e: MouseEvent<HTMLButtonElement>) => {
    const next = !dark;
    const apply = () => {
      document.documentElement.classList.toggle("dark", next);
      try { localStorage.setItem("hs-theme", next ? "dark" : "light"); } catch { /* private mode */ }
      setDark(next);
    };
    const root = document.documentElement;
    root.style.setProperty("--tx", `${e.clientX}px`);
    root.style.setProperty("--ty", `${e.clientY}px`);
    // the new theme spreads out from the button where the browser supports it
    if (document.startViewTransition) document.startViewTransition(apply); else apply();
  };

  // the sky shows what it is now: the sun in light, the moon in dark
  const label = dark ? "Switch to light theme" : "Switch to dark theme";
  return (
    <button onClick={flip} aria-label={label} title={dark ? "Sunrise, please" : "Night shift"} className="sky print:hidden">
      <svg viewBox="0 0 120 90" aria-hidden="true">
        <defs>
          <radialGradient id="sky-glow"><stop offset="0" stopColor="#ffd66b" stopOpacity=".95" /><stop offset=".35" stopColor="#ffc247" stopOpacity=".45" /><stop offset="1" stopColor="#ffb020" stopOpacity="0" /></radialGradient>
          <radialGradient id="sun-face" cx="42%" cy="40%" r="62%"><stop offset="0" stopColor="#fffef2" /><stop offset=".45" stopColor="#ffe680" /><stop offset=".82" stopColor="#ffbb2e" /><stop offset="1" stopColor="#f7941d" /></radialGradient>
          <radialGradient id="moon-halo"><stop offset=".3" stopColor="#cbd8ff" stopOpacity=".55" /><stop offset="1" stopColor="#7d93d6" stopOpacity="0" /></radialGradient>
          <radialGradient id="moon-face" cx="36%" cy="34%" r="72%"><stop offset="0" stopColor="#fbfbf7" /><stop offset=".55" stopColor="#d9dad8" /><stop offset=".9" stopColor="#a4a8b2" /><stop offset="1" stopColor="#7f8596" /></radialGradient>
          {/* cloud colours come from the theme and the weather, so every cloud changes together */}
          <linearGradient id="cloud" x1="0" y1="0" x2="0" y2="1"><stop offset=".15" style={{ stopColor: "var(--cloud-top)" }} /><stop offset="1" style={{ stopColor: "var(--cloud-base)" }} /></linearGradient>
          {/* ragged, soft edges for the clouds; grey patches for the moon's seas */}
          <filter id="fluff" x="-40%" y="-60%" width="180%" height="220%">
            <feTurbulence type="fractalNoise" baseFrequency=".055" numOctaves="4" seed="7" />
            <feDisplacementMap in="SourceGraphic" scale="14" />
            <feGaussianBlur stdDeviation="1.1" />
          </filter>
          <filter id="seas">
            <feTurbulence type="fractalNoise" baseFrequency=".09" numOctaves="4" seed="11" result="n" />
            <feColorMatrix in="n" values="0 0 0 0 .36  0 0 0 0 .38  0 0 0 0 .45  2.6 0 0 0 -1.15" />
            <feComposite operator="in" in2="SourceGraphic" />
          </filter>
        </defs>

        <g className="sky-sun">
          <circle cx="68" cy="38" r="40" fill="url(#sky-glow)" className="sun-pulse" />
          <circle cx="68" cy="38" r="18" fill="url(#sun-face)" />
        </g>

        <g className="sky-moon">
          <circle cx="68" cy="38" r="34" fill="url(#moon-halo)" />
          <circle cx="68" cy="38" r="19" fill="url(#moon-face)" />
          <circle cx="68" cy="38" r="19" fill="white" filter="url(#seas)" />
          {[[60, 31, 3.6], [74, 44, 4.6], [63, 47, 2.2], [76, 30, 1.8], [68, 37, 1.3]].map(([x, y, r]) => (
            <g key={`${x}${y}`}><circle cx={x} cy={y} r={r} fill="#8d92a1" opacity=".38" /><circle cx={x + r * .18} cy={y + r * .18} r={r * .72} fill="#eceee9" opacity=".35" /></g>
          ))}
        </g>

        <g className="sky-stars" fill="white">
          {[[20, 16, 1.2], [38, 8, .8], [103, 12, 1.1], [110, 44, .8], [27, 38, .7], [96, 66, .9]].map(([x, y, r], i) => <circle key={`${x}${y}`} cx={x} cy={y} r={r} style={{ animationDelay: `${i * .4}s` }} />)}
        </g>

        {/* rain under the cloud, only while the landing sky is raining */}
        <g className="sky-rain">
          {[34, 43, 52, 61, 70, 86, 95].map((x, i) => <line key={x} x1={x} y1="64" x2={x - 2.4} y2="74" style={{ animationDelay: `${-i * .17}s` }} />)}
        </g>

        <g className="cloud cloud-front" filter="url(#fluff)">
          <ellipse cx="50" cy="62" rx="27" ry="8.5" /><circle cx="43" cy="56" r="9" /><circle cx="57" cy="55" r="11" />
        </g>
        <g className="cloud cloud-back" filter="url(#fluff)">
          <ellipse cx="94" cy="55" rx="17" ry="5.5" /><circle cx="94" cy="51" r="7" />
        </g>
      </svg>
    </button>
  );
}

const QUIPS = [
  "Somewhere, a paneer is in a hurry.",
  "No dahi was left behind.",
  "Aisle 7, then aisle 1? Never again.",
  "Riders matched, not drafted.",
  "Your bread prefers the short way.",
  "Rain check: we actually check the rain.",
  "One bag, three doorbells.",
  "The nearest store is not always the clever one.",
];

const bengaluruTime = () => new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", hour: "numeric", minute: "2-digit", hour12: true }).format(new Date()).toUpperCase();

/** Live Bengaluru time and a one-liner that changes by itself, or when clicked. */
export function Quip() {
  const [n, setN] = useState(0);
  const [time, setTime] = useState(bengaluruTime);
  useEffect(() => {
    const t = setInterval(() => { setN((x) => x + 1); setTime(bengaluruTime()); }, 6000);
    return () => clearInterval(t);
  }, [n]);
  return (
    <button onClick={() => setN((x) => x + 1)} title="Another one" className="quip hidden min-w-0 items-center gap-2.5 rounded-full border border-line px-3.5 py-1.5 text-sm xl:flex">
      <span className="h-2 w-2 shrink-0 animate-pulse rounded-full bg-hs" />
      <span className="num shrink-0 text-muted">BLR {time}</span>
      <span key={n} className="tick truncate">{QUIPS[n % QUIPS.length]}</span>
    </button>
  );
}

/** A scooter along the bottom of the header: how far down the page you are. */
export function ScrollScooter() {
  const [p, setP] = useState(0);
  useEffect(() => {
    const on = () => {
      const max = document.documentElement.scrollHeight - innerHeight;
      const box = document.querySelector<HTMLElement>(".page-enter");
      const boxMax = box ? box.scrollHeight - box.clientHeight : 0;
      setP(max > 40 ? Math.min(1, scrollY / max) : boxMax > 40 ? Math.min(1, box!.scrollTop / boxMax) : 0);
    };
    on();
    addEventListener("scroll", on, { passive: true, capture: true });
    addEventListener("resize", on);
    return () => { removeEventListener("scroll", on, { capture: true }); removeEventListener("resize", on); };
  }, []);
  if (p < 0.01) return null;
  return (
    <span aria-hidden="true" className="scooter-track">
      <span className="scooter-line" style={{ width: `${p * 100}%` }} />
      <span className="scooter" style={{ left: `${p * 100}%` }}><Bike size={16} /></span>
    </span>
  );
}
