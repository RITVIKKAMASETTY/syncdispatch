import L from "leaflet";
import { Marker, Tooltip } from "react-leaflet";
import type { Policy } from "../types";

export const COLOR: Record<Policy, string> = { TRADITIONAL: "#6b4e8a", HYPERSPEED: "#d9531e" };
export const SOFT: Record<Policy, string> = { TRADITIONAL: "#a58fc2", HYPERSPEED: "#f6c9a8" };

const boxSvg = (fg: string) =>
  `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="${fg}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 8l-9-5-9 5 9 5 9-5z"/><path d="M3 8v8l9 5 9-5V8"/><path d="M12 13v8"/></svg>`;

export function storeIcon(color: string, active = false, label = "") {
  const ring = active ? `box-shadow:0 0 0 4px ${color}55, 0 0 22px ${color};` : "";
  return L.divIcon({
    className: "",
    iconSize: [40, 40], iconAnchor: [20, 20],
    html: `<div style="position:relative;width:40px;height:40px;border-radius:9999px;background:${color};display:flex;align-items:center;justify-content:center;${ring}">${boxSvg(color === "#d9531e" ? "#4a1420" : "#fff")}${label ? `<span style="position:absolute;top:-8px;right:-10px;background:#4a1420;color:#fff;border:1px solid #7a4a4f;border-radius:8px;font:600 10px 'Mukta';padding:1px 5px">${label}</span>` : ""}</div>`,
  });
}

export function riderIcon(color: string, opts: { big?: boolean; dim?: boolean; label?: string } = {}) {
  const s = opts.big ? 22 : 12;
  return L.divIcon({
    className: "",
    iconSize: [s, s], iconAnchor: [s / 2, s / 2],
    html: `<div style="position:relative;width:${s}px;height:${s}px;border-radius:9999px;background:${color};opacity:${opts.dim ? 0.35 : 1};border:2px solid #4a1420;${opts.big ? `box-shadow:0 0 0 4px ${color}55;` : ""}">${opts.label ? `<span style="position:absolute;left:${s + 3}px;top:-3px;white-space:nowrap;font:600 10px 'Mukta';color:#fff;background:#111c;border-radius:6px;padding:1px 4px">${opts.label}</span>` : ""}</div>`,
  });
}

export function homeIcon(color = "#d6246e", label = "", drop = false) {
  return L.divIcon({
    className: "",
    iconSize: [30, 30], iconAnchor: [15, 28],
    html: `<div class="${drop ? "pin-drop" : ""}" style="position:relative;width:30px;height:30px"><svg width="30" height="30" viewBox="0 0 24 24" fill="${color}" stroke="#4a1420" stroke-width="1.2"><path d="M12 22s7-6.2 7-12a7 7 0 10-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="10" r="2.6" fill="#4a1420"/></svg>${label ? `<span style="position:absolute;left:24px;top:-4px;white-space:nowrap;font:700 10px 'Mukta';color:#4a1420;background:${color};border-radius:6px;padding:1px 5px">${label}</span>` : ""}</div>`,
  });
}

export function stopIcon(n: number, color: string, you = false) {
  return L.divIcon({
    className: "",
    iconSize: [22, 22], iconAnchor: [11, 11],
    html: `<div style="width:22px;height:22px;border-radius:9999px;background:${you ? "#d6246e" : "#4a1420"};border:2px solid ${color};color:${you ? "#4a1420" : "#fff"};font:700 11px 'Mukta';display:flex;align-items:center;justify-content:center">${n}</div>`,
  });
}

export function StoreMarker({ lat, lng, name, color, active, label }: { lat: number; lng: number; name: string; color: string; active?: boolean; label?: string }) {
  return (
    <Marker position={[lat, lng]} icon={storeIcon(color, active, label)}>
      <Tooltip direction="top" offset={[0, -18]}>{name}</Tooltip>
    </Marker>
  );
}
