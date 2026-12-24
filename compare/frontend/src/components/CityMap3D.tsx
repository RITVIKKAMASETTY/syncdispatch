import { useEffect, useRef, useState } from "react";
import maplibregl, { type GeoJSONSource, type Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { YOU } from "../theme";
import type { Map3DData } from "./map3d";

/**
 * Tilted 3D map of Bengaluru: OpenStreetMap buildings pushed up from OpenFreeMap vector tiles (free, no key),
 * recoloured to the Masala theme (warm cream). On top: store towers whose height is the number of orders inside, rider
 * routes with a glow, riders and waiting customers. Maps given the same `group` move their cameras together.
 */
const STYLE = "https://tiles.openfreemap.org/styles/dark";
const PITCH = 52, BEARING = -20, ZOOM = 12.55;  // city view: all three stores
const STREET = { zoom: 15.4, pitch: 62 };            // "your order" view: buildings come with zoom-14 tiles

const groups = new Map<string, Set<MLMap>>();

const fc = (features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({ type: "FeatureCollection", features });
const pt = (lng: number, lat: number, properties: Record<string, unknown>): GeoJSON.Feature =>
  ({ type: "Feature", geometry: { type: "Point", coordinates: [lng, lat] }, properties });
const SQ = 0.0015; // half a store tower's side, in degrees (about 165 m)

function toSources(d: Map3DData, accent: string) {
  return {
    towers: fc(d.stores.map((s) => ({
      type: "Feature", properties: { h: 450 + s.queue * 110, color: accent },
      geometry: { type: "Polygon", coordinates: [[[s.lng - SQ, s.lat - SQ], [s.lng + SQ, s.lat - SQ], [s.lng + SQ, s.lat + SQ], [s.lng - SQ, s.lat + SQ], [s.lng - SQ, s.lat - SQ]]] },
    }))),
    labels: fc(d.stores.map((s) => pt(s.lng, s.lat, { text: `${s.queue}`, tip: `${s.name}: ${s.queue} in store` }))),
    routes: fc(d.routes.map((r) => ({ type: "Feature", properties: { o: r.opacity },
      geometry: { type: "LineString", coordinates: r.coords.map(([la, ln]) => [ln, la]) } }))),
    orders: fc(d.orders.filter((o) => !o.judge).map((o) => pt(o.lng, o.lat, { color: o.color, tip: o.tip }))),
    riders: fc(d.riders.map((r) => pt(r.lng, r.lat, { fill: r.fill, stroke: r.stroke, r: r.r, tip: r.tip }))),
  };
}

function masalaTheme(map: MLMap) {
  const set = (id: string, prop: string, v: unknown) => { if (map.getLayer(id)) map.setPaintProperty(id, prop, v); };
  set("background", "background-color", "#f6dfbf");
  set("water", "fill-color", "#bcd9d6");
  set("waterway", "line-color", "#bcd9d6");
  set("landuse_park", "fill-color", "#e6dcb2");
  set("landcover_wood", "fill-color", "#e6dcb2");
  set("landuse_residential", "fill-color", "#f3d9b6");
  set("highway_minor", "line-color", "#fff3e2");
  set("highway_major_inner", "line-color", "#ffe9cc");
  set("highway_major_casing", "line-color", "rgba(181,66,15,.22)");
  set("highway_motorway_inner", "line-color", "#ffd9a8");
  set("highway_motorway_casing", "line-color", "rgba(181,66,15,.3)");
  for (const l of map.getStyle().layers) {
    if (l.type === "symbol" && l.id.startsWith("place")) { set(l.id, "text-color", "#6a3a40"); set(l.id, "text-halo-color", "#fbe3c4"); }
    if (l.type === "symbol" && l.id.startsWith("highway_name")) { set(l.id, "text-color", "#8a5a5e"); set(l.id, "text-halo-color", "#fff3e2"); }
  }
  if (map.getLayer("building")) map.setLayoutProperty("building", "visibility", "none");
  map.addLayer({
    id: "building-3d", type: "fill-extrusion", source: "openmaptiles", "source-layer": "building", minzoom: 13.6,
    filter: ["!=", ["get", "hide_3d"], true],
    paint: {
      "fill-extrusion-color": ["interpolate", ["linear"], ["coalesce", ["get", "render_height"], 8], 0, "#ecd2ae", 30, "#e2c199", 80, "#d6b084"],
      "fill-extrusion-height": ["coalesce", ["get", "render_height"], 8],
      "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0],
      "fill-extrusion-opacity": 0.88,
    },
  });
}

export default function CityMap3D({ data, accent, bbox, group, focus }: {
  data: Map3DData; accent: string; bbox: [number, number, number, number]; group?: string;
  focus?: { lat: number; lng: number };  // "Your order" flies here
}) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<MLMap | null>(null);
  const ready = useRef(false);
  const you = useRef<maplibregl.Marker | null>(null);
  const homeRef = useRef<[number, number]>([0, 0]);
  const [, loaded] = useState(0);   // re-render once the map is ready, so the effect below places the pin
  const latest = useRef({ data, accent });
  latest.current = { data, accent };

  useEffect(() => {
    // centre on the stores, where the action is (a little south: the tilt shows more of the far side)
    const st = latest.current.data.stores;
    const [la0, la1, lo0, lo1] = st.length ? [Math.min(...st.map((s) => s.lat)), Math.max(...st.map((s) => s.lat)),
      Math.min(...st.map((s) => s.lng)), Math.max(...st.map((s) => s.lng))] : bbox;
    const home: [number, number] = [(lo0 + lo1) / 2, (la0 + la1) / 2 - 0.004];
    homeRef.current = home;
    const m = new maplibregl.Map({
      container: box.current!, style: STYLE, center: home, zoom: ZOOM,
      pitch: PITCH, bearing: BEARING, maxPitch: 70,
      attributionControl: { compact: true }, canvasContextAttributes: { antialias: true, preserveDrawingBuffer: true },
    });
    map.current = m;
    m.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "bottom-right");
    m.on("load", () => {
      masalaTheme(m);
      const s = toSources(latest.current.data, latest.current.accent);
      for (const [id, d] of Object.entries(s)) m.addSource(id, { type: "geojson", data: d });
      m.addLayer({ id: "route-glow", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": accent, "line-width": 7, "line-blur": 3, "line-opacity": ["*", ["get", "o"], 0.25] } });
      m.addLayer({ id: "route", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": accent, "line-width": 2.6, "line-opacity": ["get", "o"] } });
      m.addLayer({ id: "orders", type: "circle", source: "orders",
        paint: { "circle-radius": 4, "circle-color": ["get", "color"], "circle-stroke-color": "#4a1420", "circle-stroke-width": 1 } });
      m.addLayer({ id: "towers", type: "fill-extrusion", source: "towers",
        paint: { "fill-extrusion-color": ["get", "color"], "fill-extrusion-height": ["get", "h"], "fill-extrusion-base": 0, "fill-extrusion-opacity": 0.95 } });
      m.addLayer({ id: "riders", type: "circle", source: "riders",
        paint: { "circle-radius": ["get", "r"], "circle-color": ["get", "fill"], "circle-stroke-color": ["get", "stroke"], "circle-stroke-width": 1.5,
          "circle-pitch-alignment": "map" } });
      m.addLayer({ id: "labels", type: "symbol", source: "labels",
        layout: { "text-field": ["get", "text"], "text-font": ["Noto Sans Bold"], "text-size": 13, "text-offset": [0, -3.2], "text-allow-overlap": true },
        paint: { "text-color": "#4a1420", "text-halo-color": "#fff7ec", "text-halo-width": 2 } });
      ready.current = true;
      loaded((n) => n + 1);
      // tooltips
      const pop = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: "map3d-tip" });
      for (const id of ["riders", "orders", "labels"]) {
        m.on("mousemove", id, (e) => { m.getCanvas().style.cursor = "pointer"; pop.setLngLat(e.lngLat).setText(String(e.features?.[0]?.properties?.tip ?? "")).addTo(m); });
        m.on("mouseleave", id, () => { m.getCanvas().style.cursor = ""; pop.remove(); });
      }
    });
    // keep the two maps' cameras together when someone drags one
    let set: Set<MLMap> | undefined;
    if (group) {
      set = groups.get(group) ?? new Set();
      groups.set(group, set);
      set.add(m);
      m.on("move", (e) => {
        if (!(e as { originalEvent?: unknown }).originalEvent) return;
        const cam = { center: m.getCenter(), zoom: m.getZoom(), bearing: m.getBearing(), pitch: m.getPitch() };
        for (const o of set!) if (o !== m) o.jumpTo(cam);
      });
    }
    const ro = new ResizeObserver(() => m.resize());
    ro.observe(box.current!);
    return () => { ready.current = false; ro.disconnect(); set?.delete(m); you.current?.remove(); you.current = null; map.current = null; m.remove(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bbox.join(","), group]);

  // new frame of the simulation: push the data
  useEffect(() => {
    const m = map.current;
    // the map can be mid-teardown (route change, remount) while frames still arrive: skip those frames
    if (!m || !ready.current || !(m as unknown as { style?: unknown }).style) return;
    const s = toSources(data, accent);
    try {
      for (const [id, d] of Object.entries(s)) (m.getSource(id) as GeoJSONSource | undefined)?.setData(d);
    } catch { return; }
    // your address: shown from the start, so "Your order" always has something to fly to
    if (focus && !you.current) {
      const el = document.createElement("div");
      el.innerHTML = `<svg width="30" height="30" viewBox="0 0 24 24" fill="${YOU}" stroke="#4a1420" stroke-width="1.2" style="filter:drop-shadow(0 2px 2px rgba(74,20,32,.35))"><path d="M12 22s7-6.2 7-12a7 7 0 10-14 0c0 5.8 7 12 7 12z"/><circle cx="12" cy="10" r="2.6" fill="#fbe3c4"/></svg>`;
      el.title = "You";
      you.current = new maplibregl.Marker({ element: el, anchor: "bottom" }).setLngLat([focus.lng, focus.lat]).addTo(m);
    }
  });

  const fly = (cam: maplibregl.JumpToOptions) => {
    const maps = group ? [...(groups.get(group) ?? [])] : map.current ? [map.current] : [];
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    for (const m of maps) if (reduce) m.jumpTo(cam); else m.flyTo({ ...cam, duration: 2200 });
  };
  return (
    <div className="relative h-full w-full">
      <div ref={box} className="h-full w-full" style={{ background: "#fbe3c4" }} aria-label="3D map of Bengaluru with stores, riders and orders" role="img" />
      <div className="absolute bottom-3 left-3 z-[2] flex gap-1 rounded-full border border-line bg-panel/90 p-0.5 text-xs backdrop-blur">
        <button onClick={() => fly({ center: homeRef.current, zoom: ZOOM, pitch: PITCH, bearing: BEARING })} className="rounded-full px-3 py-1.5 text-fg/80 hover:bg-fg/10 hover:text-fg">City</button>
        {focus && <button onClick={() => fly({ center: [focus.lng, focus.lat], ...STREET, bearing: BEARING - 15 })} className="rounded-full px-3 py-1.5 text-fg/80 hover:bg-fg/10 hover:text-fg">Your order</button>}
      </div>
    </div>
  );
}

