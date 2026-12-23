/** Types and the WebGL check for the 3D map, kept apart so pages can use them without loading MapLibre. */
export interface Map3DStore { id: string; name: string; lat: number; lng: number; queue: number }
export interface Map3DOrder { id: string; lat: number; lng: number; color: string; tip: string; judge?: boolean }
export interface Map3DRoute { coords: [number, number][]; opacity: number }
export interface Map3DRider { id: string; lat: number; lng: number; fill: string; stroke: string; r: number; tip: string }
export interface Map3DData { stores: Map3DStore[]; orders: Map3DOrder[]; routes: Map3DRoute[]; riders: Map3DRider[] }

export function webglOk(): boolean {
  try { return !!document.createElement("canvas").getContext("webgl2"); } catch { return false; }
}
