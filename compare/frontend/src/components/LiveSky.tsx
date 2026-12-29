import { useEffect, useRef, useState, type RefObject } from "react";
import { CloudRain, Sun, SunMoon } from "lucide-react";
import { reducedMotion } from "../lib/motion";

/**
 * The landing page's sky. It runs behind the header and the sun/moon button, so both share one sky.
 * Two classes on <html> drive everything, including the button (see "live sky" in index.css):
 * `at-sky` while this sky is behind the header, `wet` while it rains.
 */
const root = () => document.documentElement;

/** [top px, width px, seconds to cross, seconds already travelled, only in rain] */
const CLOUDS: [number, number, number, number, boolean][] = [
  [18, 300, 150, 12, false], [70, 230, 190, 74, false], [6, 400, 210, 128, false], [120, 210, 230, 40, false], [40, 190, 260, 150, false],
  [0, 460, 170, 30, true], [30, 520, 200, 95, true], [92, 380, 180, 60, true], [10, 420, 220, 170, true], [56, 440, 240, 5, true],
];
const STARS = Array.from({ length: 46 }, (_, i) => ({ x: (i * 61.8) % 100, y: ((i * 37.7) % 100) * 0.55, r: 0.7 + (i % 4) * 0.35, d: (i % 9) * 0.4 }));

export default function LiveSky({ hero, visible }: { hero: RefObject<HTMLElement | null>; visible: boolean }) {
  const [wet, setWet] = useState(false);
  const [auto, setAuto] = useState(() => !reducedMotion());   // showers pass on their own until someone takes over

  useEffect(() => { root().classList.toggle("wet", wet && visible); return () => root().classList.remove("wet"); }, [wet, visible]);
  useEffect(() => {
    if (!auto || !visible) return;
    const id = setTimeout(() => setWet((w) => !w), wet ? 13000 : 11000);
    return () => clearTimeout(id);
  }, [auto, visible, wet]);

  // how far up the sky must reach to start at the very top of the page, and whether it is still behind the header
  // (an ordinary effect: the hero's ref is only filled in after this component's layout effects)
  useEffect(() => {
    const el = hero.current;
    if (!el) return;
    const on = () => {
      el.style.setProperty("--lift", `${el.getBoundingClientRect().top + window.scrollY}px`);
      root().classList.toggle("at-sky", el.getBoundingClientRect().bottom > 110);
    };
    on();
    window.addEventListener("scroll", on, { passive: true });
    window.addEventListener("resize", on);
    return () => { window.removeEventListener("scroll", on); window.removeEventListener("resize", on); root().classList.remove("at-sky"); };
  }, [hero]);

  return (
    <>
      <div className="live-sky" aria-hidden="true">
        <svg className="live-stars" width="100%" height="100%">
          {STARS.map((s, i) => <circle key={i} cx={`${s.x}%`} cy={`${s.y}%`} r={s.r} fill="#fff" style={{ animationDelay: `${s.d}s` }} />)}
        </svg>
        {CLOUDS.map(([top, width, secs, gone, rainOnly], i) => (
          <div key={i} className={`live-cloud ${rainOnly ? "rain-only" : ""}`} style={{ top, width, animationDuration: `${secs}s`, animationDelay: `${-gone}s` }}>
            {/* same shapes, edges and colours as the clouds in front of the sun */}
            <svg viewBox="0 0 120 56" width="100%"><g fill="url(#cloud)" filter="url(#fluff)">
              {i % 2
                ? <><ellipse cx="60" cy="36" rx="44" ry="9" /><circle cx="44" cy="28" r="12" /><circle cx="66" cy="25" r="15" /><circle cx="84" cy="31" r="8" /></>
                : <><ellipse cx="58" cy="36" rx="40" ry="8" /><circle cx="74" cy="27" r="13" /><circle cx="50" cy="29" r="11" /></>}
            </g></svg>
          </div>
        ))}
      </div>
      <Rain wet={wet} visible={visible} />
      <button onClick={() => { setAuto(false); setWet(!wet); }} aria-pressed={wet} aria-label={wet ? "Clear the sky" : "Make it rain"} className="pill weather-pill">
        {wet ? <><Sun size={15} className="day-only" /><SunMoon size={15} className="night-only" /></> : <CloudRain size={15} />}
        <span className="max-sm:hidden">{wet ? "Clear the sky" : "Make it rain"}</span>
      </button>
    </>
  );
}

/** Falling rain over the whole sky, header area included. Fades with the weather and stops drawing when dry. */
function Rain({ wet, visible }: { wet: boolean; visible: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const strength = useRef(0);
  useEffect(() => {
    const cv = ref.current, g = cv?.getContext("2d");
    if (!cv || !g || !visible) return;
    const still = reducedMotion();
    const size = () => { const k = Math.min(2, devicePixelRatio); cv.width = cv.clientWidth * k; cv.height = cv.clientHeight * k; g.setTransform(k, 0, 0, k, 0, 0); };
    size();
    const W = () => cv.clientWidth, H = () => cv.clientHeight;
    const drops = Array.from({ length: Math.min(260, Math.round(W() / 5)) }, () => ({ x: Math.random(), y: Math.random(), z: 0.5 + Math.random() * 0.5, land: 0.8 + Math.random() * 0.16 }));
    let raf = 0, last = performance.now();
    const draw = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000); last = now;
      strength.current += ((wet ? 1 : 0) - strength.current) * (still ? 1 : 1 - Math.exp(-dt * 1.8));
      const a = strength.current, w = W(), h = H(), dark = root().classList.contains("dark");
      g.clearRect(0, 0, w, h);
      if (a > 0.01) {
        const ink = dark ? "190,208,255" : "62,88,132";
        for (const d of drops) {
          const x = d.x * (w + 160), y = d.y * h, len = 20 * d.z;
          g.strokeStyle = `rgba(${ink},${(a * 0.5 * d.z).toFixed(3)})`; g.lineWidth = 1.3 * d.z;
          g.beginPath(); g.moveTo(x, y); g.lineTo(x - len * 0.22, y + len); g.stroke();
          if (still) continue;
          d.y += (dt * 900 * d.z) / h; d.x -= (dt * 198 * d.z) / (w + 160);
          if (d.y > d.land) {   // a small splash on the street, then start again at the top
            g.beginPath(); g.ellipse(x, d.land * h, 5 * d.z, 1.7 * d.z, 0, 0, Math.PI * 2); g.stroke();
            d.y = -0.04; d.x = Math.random();
          }
        }
      }
      if (!still && (wet || a > 0.01)) raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    window.addEventListener("resize", size);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", size); };
  }, [wet, visible]);
  return <canvas ref={ref} className="live-rain" aria-hidden="true" />;
}
