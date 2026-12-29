import { Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type RefObject } from "react";
import { Canvas, useFrame, useLoader, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { AISLE_COLOR, FLOOR, nameOf, SKUS, placeOf, shelfOf, type P, type Walk } from "../lib/lab";

/**
 * A dark store in 3D: 6 aisles of 8 shelves, exactly as the engine lays them out (1 unit = 1 metre).
 * Pickers walk their routes at the same speed; `metres` is how far everyone has walked so far.
 */
export interface Walker { id: string; color: string; walk: Walk }

const dummy = new THREE.Object3D(), tint = new THREE.Color();
const RACK = 0.98;              // distance from the middle of the aisle to a rack
const W = FLOOR.aisles * FLOOR.gap;
const box = new THREE.BoxGeometry(1, 1, 1), ball = new THREE.SphereGeometry(1, 20, 14), tube = new THREE.CylinderGeometry(1, 1, 1, 18);

/** Follows the site's theme, which is a class on <html>. */
export function useDark() {
  const [dark, set] = useState(() => document.documentElement.classList.contains("dark"));
  useEffect(() => {
    const o = new MutationObserver(() => set(document.documentElement.classList.contains("dark")));
    o.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => o.disconnect();
  }, []);
  return dark;
}

function at(w: Walk, m: number): { x: number; y: number; dx: number; dy: number; i: number } {
  const d = Math.max(0, Math.min(w.total, m));
  let i = 0;
  while (i < w.pts.length - 2 && w.cum[i + 1] <= d) i++;
  const [ax, ay] = w.pts[i], [bx, by] = w.pts[i + 1] ?? w.pts[i], L = Math.max(1e-6, w.cum[i + 1] - w.cum[i]), f = Math.min(1, (d - w.cum[i]) / L);
  return { x: ax + (bx - ax) * f, y: ay + (by - ay) * f, dx: (bx - ax) / L, dy: (by - ay) / L, i };
}

function Racks({ basket, picked, dark }: { basket: string[]; picked: string[]; dark: boolean }) {
  const frame = useRef<THREE.InstancedMesh>(null), goods = useRef<THREE.InstancedMesh>(null);
  const G = FLOOR.aisles * FLOOR.bays * 2;
  useLayoutEffect(() => {
    let f = 0, g = 0, seed = 7;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
    const put = (m: THREE.InstancedMesh, n: number, x: number, y: number, z: number, sx: number, sy: number, sz: number, c: string, shade = 1) => {
      dummy.position.set(x, y, z); dummy.rotation.set(0, 0, 0); dummy.scale.set(sx, sy, sz); dummy.updateMatrix(); m.setMatrixAt(n, dummy.matrix); m.setColorAt(n, tint.set(c).multiplyScalar(shade));
    };
    SKUS.forEach((sku) => {
      const [x, y] = shelfOf(sku), color = AISLE_COLOR[placeOf(sku)[0] - 1], wanted = basket.includes(sku);
      for (const side of [-1, 1]) {
        for (let s = 0; s < 3; s++) {
          put(frame.current!, f++, x + side * RACK, 0.12 + s * 0.52, -y, 0.6, 0.05, FLOOR.bay - 0.08, dark ? "#3a4254" : "#c6ccd6");
          for (let k = 0; k < 4; k++) put(goods.current!, g++, x + side * RACK, 0.31 + s * 0.52, -y + (k - 1.5) * 0.4, 0.42, 0.26 + rnd() * 0.1, 0.32, wanted && !picked.includes(sku) ? "#ffc53d" : color, 0.82 + rnd() * 0.3);
        }
      }
    });
    for (const m of [frame.current!, goods.current!]) { m.instanceMatrix.needsUpdate = true; if (m.instanceColor) m.instanceColor.needsUpdate = true; }
  }, [basket, picked, dark]);
  return (
    <>
      <instancedMesh ref={frame} args={[box, undefined, G * 3]} castShadow receiveShadow frustumCulled={false}><meshStandardMaterial roughness={0.7} /></instancedMesh>
      <instancedMesh ref={goods} args={[box, undefined, G * 12]} castShadow frustumCulled={false}><meshStandardMaterial roughness={0.65} /></instancedMesh>
    </>
  );
}

/** Photo card floating over a wanted item; tap it, or its shelf, to pick it. */
function Card({ sku, n, onPick, phase }: { sku: string; n: number | null; onPick?: (sku: string) => void; phase: number }) {
  const [x, y] = shelfOf(sku), group = useRef<THREE.Group>(null);
  const map = useLoader(THREE.TextureLoader, `/products/${sku}.jpg`);
  const badge = useMemo(() => {
    const c = document.createElement("canvas"); c.width = c.height = 96;
    const g = c.getContext("2d")!;
    g.beginPath(); g.arc(48, 48, 46, 0, 7); g.fillStyle = n ? "#7c4dff" : "#ffc53d"; g.fill();
    g.fillStyle = n ? "#fff" : "#17191e"; g.font = "700 56px Urbanist, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(n ? String(n) : "?", 48, 52);
    const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  }, [n]);
  useEffect(() => () => badge.dispose(), [badge]);
  const photo = useMemo(() => { const t = map.clone(); t.colorSpace = THREE.SRGBColorSpace; t.needsUpdate = true; return t; }, [map]);
  useEffect(() => () => photo.dispose(), [photo]);
  useFrame(({ clock, camera }) => {
    const g = group.current; if (!g) return;
    g.position.y = 2.75 + Math.sin(clock.elapsedTime * 2 + phase) * 0.1; g.quaternion.copy(camera.quaternion);
  });
  const click = onPick && ((e: { stopPropagation: () => void; delta: number }) => { e.stopPropagation(); if (e.delta < 8) onPick(sku); });
  const cursor = (c: string) => () => { document.body.style.cursor = onPick ? c : ""; };
  return (
    <>
      <mesh position={[x, 1.1, -y]} scale={[0.03, 2.2, 0.03]} geometry={tube}><meshBasicMaterial color={n ? "#7c4dff" : "#ffc53d"} transparent opacity={0.7} /></mesh>
      <mesh position={[x, 0.7, -y]} scale={[2.7, 1.5, FLOOR.bay]} geometry={box} onClick={click} onPointerOver={cursor("pointer")} onPointerOut={cursor("")}><meshBasicMaterial transparent opacity={0} depthWrite={false} /></mesh>
      <group ref={group} position={[x, 2.75, -y]} onClick={click} onPointerOver={cursor("pointer")} onPointerOut={cursor("")}>
        <mesh><planeGeometry args={[1.56, 1.56]} /><meshBasicMaterial color={n ? "#7c4dff" : "#ffffff"} toneMapped={false} /></mesh>
        <mesh position={[0, 0, 0.01]}><planeGeometry args={[1.42, 1.42]} /><meshBasicMaterial map={photo} toneMapped={false} /></mesh>
        <mesh position={[0.72, 0.72, 0.02]}><circleGeometry args={[0.38, 28]} /><meshBasicMaterial map={badge} transparent toneMapped={false} /></mesh>
      </group>
    </>
  );
}

/** A picker with a trolley, and the line they have walked so far. */
function Picker({ w, lane, metres }: { w: Walker; lane: number; metres: RefObject<number> }) {
  const body = useRef<THREE.Group>(null), legs = useRef<THREE.Group>(null), trail = useRef<THREE.InstancedMesh>(null), load = useRef<THREE.Group>(null), turn = useRef(0);
  const off = lane * 0.3;
  useFrame((_, dt) => {
    const m = metres.current, p = at(w.walk, m), moving = m > 0 && m < w.walk.total;
    const g = body.current; if (!g) return;
    g.position.set(p.x + off, moving ? Math.abs(Math.sin(m * 3.2)) * 0.05 : 0, -p.y + off);
    const want = Math.atan2(p.dy, p.dx), d = Math.atan2(Math.sin(want - turn.current), Math.cos(want - turn.current));
    turn.current += d * Math.min(1, dt * 12); g.rotation.y = turn.current;
    if (legs.current) legs.current.children.forEach((l, i) => { l.rotation.z = moving ? Math.sin(m * 3.2 + i * Math.PI) * 0.6 : 0; });
    load.current?.children.forEach((c, i) => { c.visible = i < w.walk.stops.filter((s) => s <= m).length; });
    const t = trail.current; if (!t) return;
    let n = 0;
    for (let i = 0; i <= p.i && i < w.walk.pts.length - 1; i++) {
      const [ax, ay] = w.walk.pts[i], [bx, by] = i === p.i ? [p.x, p.y] : w.walk.pts[i + 1];
      const L = Math.abs(bx - ax) + Math.abs(by - ay); if (L < 0.01) continue;
      dummy.position.set((ax + bx) / 2 + off, 0.03 + lane * 0.012, -(ay + by) / 2 + off); dummy.rotation.set(0, 0, 0);
      dummy.scale.set(Math.abs(bx - ax) + 0.2, 0.03, Math.abs(by - ay) + 0.2); dummy.updateMatrix(); t.setMatrixAt(n++, dummy.matrix);
    }
    t.count = n; t.instanceMatrix.needsUpdate = true;
  });
  return (
    <>
      <instancedMesh ref={trail} args={[box, undefined, 60]} frustumCulled={false}><meshBasicMaterial color={w.color} toneMapped={false} /></instancedMesh>
      <group ref={body} scale={1.15}>
        <mesh geometry={ball} position={[0, 1.42, 0]} scale={0.2} castShadow><meshStandardMaterial color="#e7b58f" /></mesh>
        <mesh geometry={tube} position={[0, 1.6, 0]} scale={[0.21, 0.1, 0.21]}><meshStandardMaterial color={w.color} /></mesh>
        <mesh geometry={box} position={[0, 0.93, 0]} scale={[0.32, 0.62, 0.46]} castShadow><meshStandardMaterial color={w.color} /></mesh>
        <group ref={legs}>{[-0.12, 0.12].map((z) => <group key={z} position={[0, 0.62, z]}><mesh geometry={box} position={[0, -0.3, 0]} scale={[0.16, 0.6, 0.16]}><meshStandardMaterial color="#2a3342" /></mesh></group>)}</group>
        <group position={[0.85, 0, 0]}>
          <mesh geometry={box} position={[0, 0.52, 0]} scale={[0.8, 0.36, 0.56]} castShadow><meshStandardMaterial color="#eef1f5" metalness={0.3} roughness={0.4} /></mesh>
          <mesh geometry={box} position={[-0.46, 0.92, 0]} scale={[0.06, 0.06, 0.56]}><meshStandardMaterial color="#2a3342" /></mesh>
          {[[-0.3, 0.22], [-0.3, -0.22], [0.3, 0.22], [0.3, -0.22]].map(([x, z]) => <mesh key={`${x}${z}`} geometry={ball} position={[x, 0.12, z]} scale={0.12}><meshStandardMaterial color="#2a3342" /></mesh>)}
          <group ref={load}>{w.walk.stops.map((_, i) => <mesh key={i} geometry={box} position={[-0.24 + (i % 3) * 0.24, 0.8 + Math.floor(i / 3) * 0.23, i % 2 ? 0.12 : -0.12]} scale={0.22}><meshStandardMaterial color={["#d9a066", "#e0607a", "#3aa675", "#ffc53d"][i % 4]} /></mesh>)}</group>
        </group>
      </group>
    </>
  );
}

/** Fits the whole store in view for any shape of screen, leaning a little toward the pointer. */
function View() {
  const { camera, size } = useThree(), ptr = useRef<P>([0, 0]);
  useEffect(() => {
    const on = (e: PointerEvent) => { ptr.current = [(e.clientX / innerWidth) * 2 - 1, (e.clientY / innerHeight) * 2 - 1]; };
    addEventListener("pointermove", on, { passive: true }); return () => removeEventListener("pointermove", on);
  }, []);
  const lean = useRef<P>([0, 0]);
  useFrame(() => {
    const a = size.width / size.height, far = Math.max(1, 1.5 / a);
    lean.current = [0, 1].map((i) => lean.current[i] + (ptr.current[i as 0 | 1] - lean.current[i as 0 | 1]) * 0.05) as P;
    camera.position.set(W / 2 + 0.4 + lean.current[0] * 2.4, (21.5 - lean.current[1] * 1.4) * far, 10.5 * far);
    camera.lookAt(W / 2 + 0.4, 0, -6.6);
  });
  return null;
}

function Pace({ playing, speed, metres, until, onDone }: { playing: boolean; speed: number; metres: RefObject<number>; until: number; onDone?: () => void }) {
  const told = useRef(false);
  useEffect(() => { told.current = false; }, [playing, until]);
  useFrame((_, dt) => {
    if (!playing || told.current) return;
    metres.current = Math.min(until, metres.current + Math.min(dt, 0.1) * speed);
    if (metres.current >= until) { told.current = true; onDone?.(); }
  });
  return null;
}

export default function Store3D({ basket, picked = [], walkers, metres, playing, speed = 9, paused = false, onPick, onDone }: {
  basket: string[]; picked?: string[]; walkers: Walker[]; metres: RefObject<number>; playing: boolean; speed?: number; paused?: boolean; onPick?: (sku: string) => void; onDone?: () => void;
}) {
  const dark = useDark();
  useEffect(() => () => { document.body.style.cursor = ""; }, []);
  return (
    <Canvas shadows dpr={[1, 1.75]} frameloop={paused ? "never" : "always"} camera={{ fov: 40, near: 0.5, far: 160, position: [11, 20, 9] }} style={{ touchAction: "pan-y" }}
      aria-label={`3D store with ${basket.length} items to collect: ${basket.map(nameOf).join(", ")}`} role="img">
      <hemisphereLight args={["#ffffff", dark ? "#39435f" : "#c4cad4", dark ? 1.0 : 1.9]} />
      <directionalLight position={[2, 22, 10]} intensity={dark ? 1.3 : 2.2} castShadow shadow-mapSize={[2048, 2048]} shadow-bias={-0.0006} shadow-normalBias={0.04}>
        <orthographicCamera attach="shadow-camera" args={[-16, 16, 16, -16, 1, 60]} />
      </directionalLight>
      <mesh position={[W / 2 + 1, -0.15, -FLOOR.length / 2]} scale={[W + 5.5, 0.28, FLOOR.length + 4]} geometry={box} receiveShadow><meshStandardMaterial color={dark ? "#242a38" : "#f1f3f6"} roughness={0.9} /></mesh>
      {/* each aisle's floor carries its colour */}
      {AISLE_COLOR.map((c, i) => <mesh key={c} position={[(i + 1) * FLOOR.gap, 0.001, -FLOOR.length / 2]} rotation={[-Math.PI / 2, 0, 0]}><planeGeometry args={[1.25, FLOOR.length - 2.2]} /><meshBasicMaterial color={c} transparent opacity={dark ? 0.2 : 0.14} /></mesh>)}
      {/* packing desk */}
      <group position={[-1.25, 0, 0.9]}>
        <mesh geometry={box} position={[0, 0.5, 0]} scale={[1.3, 1, 1.5]} castShadow receiveShadow><meshStandardMaterial color="#2468e8" /></mesh>
        {[[0, 1.25, -0.3, 0.5], [0.1, 1.2, 0.35, 0.4]].map(([x, y, z, s]) => <mesh key={z} geometry={box} position={[x, y, z]} scale={s} castShadow><meshStandardMaterial color="#d9a066" /></mesh>)}
      </group>
      <Racks basket={basket} picked={picked} dark={dark} />
      {basket.map((sku, i) => <Suspense key={sku} fallback={null}><Card sku={sku} phase={i} n={picked.includes(sku) ? picked.indexOf(sku) + 1 : null} onPick={onPick} /></Suspense>)}
      {walkers.map((w, i) => <Picker key={w.id} w={w} lane={i - (walkers.length - 1) / 2} metres={metres} />)}
      <Pace playing={playing} speed={speed} metres={metres} until={Math.max(0, ...walkers.map((w) => w.walk.total))} onDone={onDone} />
      <View />
    </Canvas>
  );
}
