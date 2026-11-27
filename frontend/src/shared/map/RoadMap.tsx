// Road map (MapLibre GL JS) on a LOCAL road layer exported from the clipped OpenStreetMap zone.
// No tile server, no paid or public map service. React only talks to FastAPI.
// Rider markers are saved or last-known points - never live GPS. In live replay (Step 3) the ops screen may
// show SIMULATED positions along planned routes instead, labelled as such.
import { Component, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AttributionControl, LngLatBounds, Map as MlMap, Marker, NavigationControl, setWorkerUrl } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";
import type { FeatureCollection, GeoJSON } from "geojson";
import { api } from "../api/client";
import type { Role } from "../api/types";
import type { components } from "../api/schema";

setWorkerUrl(workerUrl);

export type RoadMapData = components["schemas"]["RoadMapOut"];
type Route = components["schemas"]["MapRouteOut"];
type Point = components["schemas"]["MapPointOut"];

export const OSM_ATTRIBUTION = "© OpenStreetMap contributors";

/** The ONLY place the frontend converts HyperSpeed [lat, lng] to MapLibre [lng, lat]. */
export const toLngLat = (lat: number, lng: number): [number, number] => [lng, lat];

let roadsPromise: Promise<FeatureCollection> | null = null;
function loadRoads(role: Role): Promise<FeatureCollection> {
  roadsPromise ??= api.get<FeatureCollection>("/map/roads", role).catch((e) => {
    roadsPromise = null;
    throw e;
  });
  return roadsPromise;
}

function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

const ROUTE_COLORS: Record<string, string> = { to_store: "#5b4cf0", to_customer: "#12a26a" };
const RIDER_COLORS: Record<string, string> = {
  IDLE: "#12a26a", BUSY: "#5b4cf0", ON_BREAK: "#c77700", OFF_DUTY: "#9aa0b8", RETURNING: "#2876d8",
};

function markerEl(p: Point): HTMLElement {
  const el = document.createElement("div");
  el.className = `hs-marker hs-marker-${p.kind}`;
  el.dataset.kind = p.kind;
  el.dataset.id = p.id;
  if (p.kind === "store") {
    el.textContent = p.id.length <= 3 ? p.id : "S";
  } else if (p.kind === "rider") {
    const st = p.status && RIDER_COLORS[p.status] ? p.status : "BUSY";
    el.style.background = RIDER_COLORS[st] ?? "#5b4cf0";
  }
  el.title =
    p.kind === "rider"
      ? `${p.name ?? p.id} · ${p.label}${p.status ? ` · ${p.status.replace("_", " ").toLowerCase()}` : ""}`
      : `${p.label}${p.status ? ` · ${p.status.replace("_", " ").toLowerCase()}` : ""}`;
  return el;
}

class MapBoundary extends Component<{ children: ReactNode; height: number; testId: string }, { error: string | null }> {
  state = { error: null as string | null };

  static getDerivedStateFromError(e: Error) {
    return { error: e.message };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="roadmap" data-testid={this.props.testId} data-ready="false" data-error="true" style={{ height: this.props.height }}>
          <div className="roadmap-overlay error"><b>Map unavailable</b><span className="small">{this.state.error}</span></div>
        </div>
      );
    }
    return this.props.children;
  }
}

/** Road map isolated by an error boundary: a map failure never takes down the rest of the screen. */
export function RoadMap(props: { role: Role; data: RoadMapData; height?: number; testId?: string }) {
  return (
    <MapBoundary height={props.height ?? 320} testId={props.testId ?? "road-map"}>
      <RoadMapInner {...props} />
    </MapBoundary>
  );
}

function RoadMapInner({ role, data, height = 320, testId = "road-map" }: {
  role: Role; data: RoadMapData; height?: number; testId?: string;
}) {
  const box = useRef<HTMLDivElement>(null);
  const map = useRef<MlMap | null>(null);
  const markers = useRef<Marker[]>([]);
  const [roads, setRoads] = useState<FeatureCollection | null>(null);
  const [roadsError, setRoadsError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [drawError, setDrawError] = useState<string | null>(null);
  const [glError, setGlError] = useState<string | null>(webglAvailable() ? null : "This browser cannot draw maps (WebGL unavailable).");
  const fitted = useRef(false);

  useEffect(() => {
    loadRoads(role).then(setRoads).catch((e) => setRoadsError((e as Error).message));
  }, [role]);

  // create the map once the road layer is here
  useEffect(() => {
    if (!box.current || !roads || glError || map.current) return;
    let m: MlMap;
    try {
      m = new MlMap({
        container: box.current,
        style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#eef0f6" } }] },
        attributionControl: false,
        center: [77.5946, 12.9716],
        zoom: 13,
        dragRotate: false,
        pitchWithRotate: false,
      });
    } catch (e) {
      setGlError((e as Error).message);
      return;
    }
    m.addControl(new AttributionControl({ customAttribution: OSM_ATTRIBUTION, compact: false }), "bottom-right");
    m.addControl(new NavigationControl({ showCompass: false }), "top-right");
    m.on("error", (e) => console.warn("map error", e.error?.message));
    m.on("load", () => {
      if (map.current !== m) return; // a newer map replaced this one (StrictMode remount, reconnect)
      m.addSource("roads", { type: "geojson", data: roads });
      m.addLayer({ id: "roads-minor", type: "line", source: "roads", filter: [">=", ["get", "r"], 3],
        paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.6, 16, 4] } });
      m.addLayer({ id: "roads-mid", type: "line", source: "roads", filter: ["==", ["get", "r"], 2],
        paint: { "line-color": "#fdf3d8", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 1.2, 16, 6] } });
      m.addLayer({ id: "roads-major", type: "line", source: "roads", filter: ["==", ["get", "r"], 1],
        paint: { "line-color": "#f8d98b", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 2, 16, 8] } });
      m.addSource("routes", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      m.addLayer({ id: "routes-casing", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": 7 } });
      m.addLayer({ id: "routes", type: "line", source: "routes", layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": ["get", "color"], "line-width": 4, "line-dasharray": ["case", ["==", ["get", "kind"], "to_store"], ["literal", [1.5, 1.2]], ["literal", [1, 0]]] } });
      setReady(true);
    });
    map.current = m;
    return () => {
      map.current = null;
      setReady(false);
      markers.current.forEach((mk) => mk.remove());
      markers.current = [];
      fitted.current = false;
      m.remove();
    };
  }, [roads, glError]);

  const available = useMemo(() => data.routes.filter((r) => r.available && r.points.length > 1), [data.routes]);
  const unavailable = data.routes.filter((r) => !r.available);

  // draw routes and markers whenever the data changes
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    const src = m.getSource("routes") as unknown as { setData: (d: GeoJSON) => void } | undefined;
    if (!src) return; // this map instance has not finished loading its layers yet
    try {
    const fc: FeatureCollection = {
      type: "FeatureCollection",
      features: available.map((r: Route) => ({
        type: "Feature",
        properties: { id: r.id, kind: r.kind, color: ROUTE_COLORS[r.kind] ?? "#5b4cf0" },
        geometry: { type: "LineString", coordinates: r.points.map(([lat, lng]) => toLngLat(lat, lng)) },
      })),
    };
    src.setData(fc);
    markers.current.forEach((mk) => mk.remove());
    markers.current = data.points.map((p) => new Marker({ element: markerEl(p) }).setLngLat(toLngLat(p.lat, p.lng)).addTo(m));
    if (!fitted.current && (data.points.length || available.length)) {
      const b = new LngLatBounds();
      data.points.forEach((p) => b.extend(toLngLat(p.lat, p.lng)));
      available.forEach((r) => r.points.forEach(([lat, lng]) => b.extend(toLngLat(lat, lng))));
      if (!b.isEmpty()) m.fitBounds(b, { padding: 48, maxZoom: 15.5, duration: 0 });
      fitted.current = true;
    }
    setDrawError(null);
    } catch (e) {
      // a map problem must never take down the rest of the screen (task buttons, timeline, ...)
      console.warn("map draw failed", e);
      setDrawError((e as Error).message);
    }
  }, [data, available, ready]);

  return (
    <div className="stack-sm">
      <div
        className="roadmap"
        data-testid={testId}
        data-ready={ready ? "true" : "false"}
        data-routes={available.length}
        data-unavailable={unavailable.length}
        data-sources={[...new Set(available.map((r) => r.source))].join(",")}
        style={{ height }}
      >
        <div ref={box} className="roadmap-canvas" />
        {!ready && !glError && !roadsError && <div className="roadmap-overlay"><span className="spin" /> Loading road map…</div>}
        {(glError || roadsError || drawError) && (
          <div className="roadmap-overlay error">
            <b>Map unavailable</b>
            <span className="small">{glError ?? (roadsError ? `Road layer could not load: ${roadsError}` : `Could not draw the map: ${drawError}`)}</span>
          </div>
        )}
      </div>
      {unavailable.length > 0 && (
        <div className="banner warn small" data-testid="route-unavailable">
          Route line unavailable for {unavailable.length} leg{unavailable.length > 1 ? "s" : ""} (no live or exact cached road route). Times may still come from saved road data.
        </div>
      )}
      <div className="row between wrap tiny muted">
        <span className="legend">
          <span><i style={{ background: "#5b4cf0" }} />to store (planned)</span>
          <span><i style={{ background: "#12a26a" }} />to customer (planned)</span>
          <span><i style={{ background: "#0f1222" }} />store</span>
          <span><i style={{ background: "#12a26a", borderRadius: 999 }} />rider saved / last-known point</span>
          <span><i style={{ background: "#2876d8", borderRadius: 999 }} />delivery point</span>
        </span>
        <span>
          {data.condition.toLowerCase()} conditions · {data.profile} road data
          {available.length ? ` · route source: ${[...new Set(available.map((r) => r.source))].join(", ")}` : ""}
        </span>
      </div>
      <p className="tiny muted">{data.note} Map data {OSM_ATTRIBUTION} (ODbL).</p>
    </div>
  );
}
