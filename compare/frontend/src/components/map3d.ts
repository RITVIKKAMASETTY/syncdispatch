/** Types and the WebGL check for the 3D map, kept apart so pages can use them without loading MapLibre. */
export interface Map3DStore { id: string; name: string; lat: number; lng: number; queue: number }
export interface Map3DOrder { id: string; lat: number; lng: number; color: string; tip: string; judge?: boolean }
export interface Map3DRoute { coords: [number, number][]; opacity: number }
export interface Map3DRider { id: string; lat: number; lng: number; fill: string; stroke: string; r: number; tip: string }
export interface Map3DData { stores: Map3DStore[]; orders: Map3DOrder[]; routes: Map3DRoute[]; riders: Map3DRider[] }

// Checked once: every probe opens a WebGL context, and browsers drop the oldest (the live maps) past about 16.
let webgl: boolean | undefined;
export function webglOk(): boolean {
  if (webgl === undefined) {
    try {
      const gl = document.createElement("canvas").getContext("webgl2");
      webgl = !!gl;
      gl?.getExtension("WEBGL_lose_context")?.loseContext();  // free the probe right away
    } catch { webgl = false; }
  }
  return webgl;
}
