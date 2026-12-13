import L from "leaflet";
import { useEffect, type ReactNode } from "react";
import { MapContainer, TileLayer, useMap } from "react-leaflet";

// OpenStreetMap standard tiles (no key). The dark look is a CSS filter on the tile layer.
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

function Fit({ bounds }: { bounds?: [number, number][] }) {
  const map = useMap();
  const key = JSON.stringify(bounds);
  useEffect(() => {
    if (bounds && bounds.length > 1) map.fitBounds(L.latLngBounds(bounds), { padding: [28, 28], maxZoom: 15 });
    else if (bounds && bounds.length === 1) map.setView(bounds[0], 15);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return null;
}

/** Leaflet measures its box once; cards that grow, tabs and grids change it later, which leaves grey or
 *  half-drawn maps. Re-measure whenever the container resizes. */
function AutoSize() {
  const map = useMap();
  useEffect(() => {
    const el = map.getContainer();
    const ro = new ResizeObserver(() => map.invalidateSize({ animate: false }));
    ro.observe(el);
    const t = setTimeout(() => map.invalidateSize({ animate: false }), 150);
    return () => { ro.disconnect(); clearTimeout(t); };
  }, [map]);
  return null;
}

export default function MapBase({ children, theme = "dark", bounds, className = "", interactive = true, onClick }: {
  children?: ReactNode; theme?: "dark" | "light"; bounds?: [number, number][]; className?: string; interactive?: boolean;
  onClick?: (lat: number, lng: number) => void;
}) {
  return (
    <MapContainer center={[12.955, 77.615]} zoom={13} className={`${theme === "light" ? "light-map" : "dark-tiles"} ${className}`}
      zoomControl={interactive} scrollWheelZoom={interactive} dragging={interactive} doubleClickZoom={interactive}
      attributionControl={true} style={{ height: "100%", width: "100%" }}>
      <TileLayer url={TILE_URL} attribution={ATTRIBUTION} maxZoom={19} />
      <AutoSize />
      <Fit bounds={bounds} />
      {onClick && <ClickHandler onClick={onClick} />}
      {children}
    </MapContainer>
  );
}

function ClickHandler({ onClick }: { onClick: (lat: number, lng: number) => void }) {
  const map = useMap();
  useEffect(() => {
    const h = (e: L.LeafletMouseEvent) => onClick(e.latlng.lat, e.latlng.lng);
    map.on("click", h);
    return () => { map.off("click", h); };
  }, [map, onClick]);
  return null;
}
