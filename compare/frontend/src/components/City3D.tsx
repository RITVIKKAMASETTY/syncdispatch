import { useEffect, useLayoutEffect, useMemo, useRef, type RefObject } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { mergeGeometries } from "three/examples/jsm/utils/BufferGeometryUtils.js";
import { activeAt, offlineAt, raining } from "./Disruptions";
import { blockCentre, HALF, makePaths, onPath, PITCH, projector, streetPath, type P2 } from "../lib/cityGrid";
import { stageAt } from "../lib/sim";
import { HS, TR, YOU } from "../theme";
import type { Leg, Policy, Run } from "../types";

export const LENT = "#0d9f8f";
export type View = { mode: "city" } | { mode: "ride" } | { mode: "spot"; lat: number; lng: number };
export interface Clock { t: number; playing: boolean; speed: number }

const MAX = { riders: 80, orders: 700, vans: 60, bags: 240, road: 900 };
const dummy = new THREE.Object3D();
const tint = new THREE.Color();
const lerp = THREE.MathUtils.lerp;
const isNight = () => document.documentElement.classList.contains("dark");

/** Same "random" city every time. */
function dice(seed: number) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
}

/** Writes instances from zero each frame; whatever is not written is not drawn. */
function pen(mesh: THREE.InstancedMesh | null) {
  let n = 0;
  const cap = mesh?.instanceMatrix.count ?? 0;
  return {
    put(x: number, y: number, z: number, angle: number, sx: number, sy: number, sz: number, color?: string) {
      if (!mesh || n >= cap) return;
      dummy.position.set(x, y, z); dummy.rotation.set(0, angle, 0); dummy.scale.set(sx, sy, sz); dummy.updateMatrix();
      mesh.setMatrixAt(n, dummy.matrix);
      if (color) mesh.setColorAt(n, tint.set(color));
      n++;
    },
    done() {
      if (!mesh) return;
      mesh.count = n;
      mesh.instanceMatrix.needsUpdate = true;
      if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    },
  };
}

const box = (w: number, h: number, d: number, x = 0, y = 0, z = 0) => new THREE.BoxGeometry(w, h, d).translate(x, y, z);
const wheel = (x: number, r: number, z = 0) => new THREE.CylinderGeometry(r, r, 0.14, 14).rotateX(Math.PI / 2).translate(x, r, z);
export const SHAPE = {
  scooter: mergeGeometries([box(1.0, 0.2, 0.36, -0.05, 0.42), box(0.16, 0.62, 0.32, 0.5, 0.66), box(0.34, 0.62, 0.34, -0.08, 0.98)])!,
  scooterDark: mergeGeometries([wheel(-0.48, 0.24), wheel(0.56, 0.24), box(0.1, 0.09, 0.66, 0.52, 1.0), new THREE.SphereGeometry(0.21, 14, 10).translate(-0.08, 1.45, 0)])!,
  van: mergeGeometries([box(1.5, 0.95, 0.8, -0.15, 0.78), box(0.5, 0.62, 0.78, 0.82, 0.6)])!,
  vanDark: mergeGeometries([wheel(-0.6, 0.24, 0.36), wheel(-0.6, 0.24, -0.36), wheel(0.72, 0.24, 0.36), wheel(0.72, 0.24, -0.36), box(0.08, 0.28, 0.66, 1.06, 0.74)])!,
  unit: new THREE.BoxGeometry(1, 1, 1),
  post: new THREE.CylinderGeometry(0.11, 0.11, 1, 10).translate(0, 0.5, 0),
  ball: new THREE.SphereGeometry(1, 16, 12),
  disc: new THREE.CylinderGeometry(1, 1, 0.006, 20),
};

/** 0 = dry and 1 = raining, moving smoothly between the two. */
type Mood = RefObject<{ rain: number; night: number }>;

/* ------------------------------------------------------------------ the city itself */

const LANDMARKS = [
  { kind: "lake", lat: 12.9825, lng: 77.619, w: 1, h: 2 },     // Ulsoor lake
  { kind: "park", lat: 12.9763, lng: 77.5929, w: 2, h: 3 },    // Cubbon Park
  { kind: "park", lat: 12.9507, lng: 77.5848, w: 2, h: 1 },    // Lalbagh
];

function windowsTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d")!, r = dice(5);
  g.fillStyle = "#000"; g.fillRect(0, 0, 64, 64);
  for (let y = 0; y < 4; y++) for (let x = 0; x < 4; x++) if (r() > 0.42) { g.fillStyle = r() > 0.3 ? "#ffd98a" : "#cfe2ff"; g.fillRect(4 + x * 15, 5 + y * 15, 9, 8); }
  return new THREE.CanvasTexture(c);
}

function Buildings({ run, mood }: { run: Run; mood: Mood }) {
  const walls = useRef<THREE.InstancedMesh>(null), trunks = useRef<THREE.InstancedMesh>(null), leaves = useRef<THREE.InstancedMesh>(null);
  const { homes, trees, flats } = useMemo(() => {
    const at = projector(run), r = dice(11), taken = new Map<string, string>();
    const key = (x: number, z: number) => `${blockCentre(x)},${blockCentre(z)}`;
    for (const l of LANDMARKS) {
      const [x, z] = at(l.lat, l.lng);
      for (let i = 0; i < l.w; i++) for (let j = 0; j < l.h; j++) taken.set(key(x + i * PITCH, z + j * PITCH), l.kind);
    }
    for (const s of run.world.stores) taken.set(key(...at(s.lat, s.lng)), "store");
    const homes: { x: number; z: number; w: number; d: number; h: number; c: string }[] = [], trees: P2[] = [], flats: { x: number; z: number; kind: string }[] = [];
    const WALLS = ["#f4f1ea", "#e9e4da", "#dfe4ea", "#f1e6d8", "#e3e7e4", "#d8dee6"];
    for (let bx = -HALF + PITCH / 2; bx < HALF; bx += PITCH) for (let bz = -HALF + PITCH / 2; bz < HALF; bz += PITCH) {
      const kind = taken.get(`${bx},${bz}`) ?? (r() < 0.05 ? "park" : "homes");
      if (kind !== "homes") flats.push({ x: bx, z: bz, kind });
      if (kind === "park") for (let i = 0; i < 6; i++) trees.push([bx + (r() - 0.5) * 2.4, bz + (r() - 0.5) * 2.4]);
      if (kind !== "homes") continue;
      const centre = Math.max(0, 1 - Math.hypot(bx, bz) / 46);
      for (const ox of [-0.7, 0.7]) for (const oz of [-0.7, 0.7]) {
        if (r() < 0.1) { trees.push([bx + ox, bz + oz]); continue; }
        homes.push({ x: bx + ox, z: bz + oz, w: 0.95 + r() * 0.3, d: 0.95 + r() * 0.3, h: 0.7 + r() * 1.1 + centre * (r() < 0.16 ? 3.4 : 0.9) * r(), c: WALLS[Math.floor(r() * WALLS.length)] });
      }
    }
    return { homes, trees, flats };
  }, [run]);
  const lit = useMemo(windowsTexture, []);
  const wallMat = useMemo(() => new THREE.MeshStandardMaterial({ roughness: 0.85, emissive: "#ffffff", emissiveMap: lit, emissiveIntensity: 0 }), [lit]);
  const roofMat = useMemo(() => new THREE.MeshStandardMaterial({ roughness: 0.8 }), []);

  useLayoutEffect(() => {
    const w = pen(walls.current), t = pen(trunks.current), l = pen(leaves.current);
    for (const b of homes) w.put(b.x, b.h / 2, b.z, 0, b.w, b.h, b.d, b.c);
    trees.forEach(([x, z], i) => { const s = 0.36 + (i % 4) * 0.06; t.put(x, 0, z, 0, 0.6, 0.5, 0.6); l.put(x, 0.5 + s * 0.8, z, 0, s, s * 1.2, s, i % 3 ? "#8fb08a" : "#7aa27c"); });
    w.done(); t.done(); l.done();
  }, [homes, trees]);
  useFrame(() => {
    const { rain, night } = mood.current;
    wallMat.emissiveIntensity = night * 0.8 + rain * (1 - night) * 0.3;
    wallMat.color.set("#ffffff").lerp(tint.set("#3c4664"), night); roofMat.color.copy(wallMat.color);
  });

  return (
    <>
      <instancedMesh ref={walls} args={[SHAPE.unit, undefined, homes.length]} material={[wallMat, wallMat, roofMat, roofMat, wallMat, wallMat]} castShadow receiveShadow frustumCulled={false} />
      <instancedMesh ref={trunks} args={[SHAPE.post, undefined, trees.length]} frustumCulled={false}><meshStandardMaterial color="#8a6f55" /></instancedMesh>
      <instancedMesh ref={leaves} args={[SHAPE.ball, undefined, trees.length]} castShadow frustumCulled={false}><meshStandardMaterial roughness={0.9} /></instancedMesh>
      {flats.filter((f) => f.kind !== "store").map((f) => (
        <mesh key={`${f.x}${f.z}`} position={[f.x, 0.075, f.z]} receiveShadow>
          <boxGeometry args={[f.kind === "lake" ? PITCH : PITCH - 0.95, 0.08, f.kind === "lake" ? PITCH : PITCH - 0.95]} />
          <meshStandardMaterial color={f.kind === "lake" ? "#7fb2dc" : "#b9cfae"} roughness={f.kind === "lake" ? 0.15 : 0.95} metalness={f.kind === "lake" ? 0.25 : 0} />
        </mesh>
      ))}
    </>
  );
}

/** Roads, pavements and lane marks. Rain darkens the road, makes it shine and leaves puddles. */
function Ground({ mood }: { mood: Mood }) {
  const road = useRef<THREE.MeshStandardMaterial>(null), water = useRef<THREE.MeshStandardMaterial>(null);
  const pads = useRef<THREE.InstancedMesh>(null), marks = useRef<THREE.InstancedMesh>(null), puddles = useRef<THREE.InstancedMesh>(null);
  const n = (2 * HALF) / PITCH;
  useLayoutEffect(() => {
    const p = pen(pads.current), m = pen(marks.current), w = pen(puddles.current), r = dice(23);
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
      const x = -HALF + (i + 0.5) * PITCH, z = -HALF + (j + 0.5) * PITCH;
      p.put(x, 0.03, z, 0, PITCH - 0.95, 0.06, PITCH - 0.95);
      m.put(x, 0.012, z - PITCH / 2, 0, 0.8, 0.01, 0.04);
      m.put(x - PITCH / 2, 0.012, z, 0, 0.04, 0.01, 0.8);
      if (r() < 0.55) w.put(x + (r() - 0.5) * 2.4, 0.016, z - PITCH / 2 + (r() - 0.5) * 0.4, r() * 3, 0.35 + r() * 0.35, 1, 0.16 + r() * 0.14);
    }
    p.done(); m.done(); w.done();
  }, [n]);
  useFrame(() => {
    const { rain, night } = mood.current;
    if (road.current) {
      road.current.color.set("#9aa1ab").lerp(tint.set("#4b5361"), Math.min(1, rain * 0.75 + night * 0.6));
      road.current.roughness = lerp(0.95, 0.22, rain); road.current.metalness = rain * 0.35;
    }
    if (water.current) water.current.opacity = rain * 0.75;
  });
  return (
    <>
      <mesh rotation={[-Math.PI / 2, 0, 0]} receiveShadow><planeGeometry args={[2 * HALF + 2, 2 * HALF + 2]} /><meshStandardMaterial ref={road} /></mesh>
      <mesh position={[0, -0.7, 0]}><boxGeometry args={[2 * HALF + 2, 1.38, 2 * HALF + 2]} /><meshStandardMaterial color="#c9ced6" /></mesh>
      <instancedMesh ref={pads} args={[SHAPE.unit, undefined, n * n]} receiveShadow frustumCulled={false}><meshStandardMaterial color="#dcdfe3" roughness={0.95} /></instancedMesh>
      <instancedMesh ref={marks} args={[SHAPE.unit, undefined, 2 * n * n]} frustumCulled={false}><meshBasicMaterial color="#e9ecf0" /></instancedMesh>
      <instancedMesh ref={puddles} args={[SHAPE.disc, undefined, n * n]} frustumCulled={false}>
        <meshStandardMaterial ref={water} color="#a9c6e4" transparent opacity={0} roughness={0.05} metalness={0.4} />
      </instancedMesh>
    </>
  );
}

/* ------------------------------------------------------------------ sky and weather */

const RAIN_TOP = 34;
function Weather({ run, clock, mood }: { run: Run; clock: RefObject<Clock>; mood: Mood }) {
  const { scene } = useThree();
  const sun = useRef<THREE.DirectionalLight>(null), sky = useRef<THREE.HemisphereLight>(null);
  const drops = useRef<THREE.Group>(null), near = useRef<THREE.Group>(null), dropMat = useRef<THREE.LineBasicMaterial>(null), clouds = useRef<THREE.Group>(null);
  const nearMat = useMemo(() => new THREE.LineBasicMaterial({ color: "#dbe8f8", transparent: true, opacity: 0.55, depthWrite: false }), []);
  const cloudMat = useMemo(() => new THREE.MeshStandardMaterial({ color: "#ffffff", roughness: 1 }), []);
  const streaks = useMemo(() => {
    const r = dice(41), pts: number[] = [];
    for (let i = 0; i < 1500; i++) {
      const x = (r() - 0.5) * 2 * HALF, y = r() * RAIN_TOP, z = (r() - 0.5) * 2 * HALF;
      pts.push(x, y, z, x + 0.18, y + 1.3, z);
    }
    return new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
  }, []);
  const puffs = useMemo(() => {
    const r = dice(61);
    return Array.from({ length: 30 }, (_, i) => {
      const a = (i / 16) * Math.PI * 2;
      return { x: Math.cos(a) * (HALF + 7 + r() * 8), z: Math.sin(a) * (HALF + 5 + r() * 7), y: 6 + r() * 5, s: 2.3 + r() * 1.8, wet: i % 2 === 1 };
    }).filter((p) => p.z < 12);   // none between the usual camera and the city
  }, []);
  useEffect(() => { scene.background = new THREE.Color("#dfe9f8"); scene.fog = new THREE.Fog("#dfe9f8", 90, 220); return () => { scene.background = null; scene.fog = null; }; }, [scene]);

  useFrame(({ camera }, dt) => {
    const m = mood.current, ease = 1 - Math.exp(-dt * 1.6);
    m.rain = lerp(m.rain, raining(run, clock.current.t) ? 1 : 0, ease);
    m.night = lerp(m.night, isNight() ? 1 : 0, ease);
    const bg = scene.background as THREE.Color | null, fog = scene.fog as THREE.Fog | null;
    if (bg && fog) {
      bg.set("#dfe9f8").lerp(tint.set("#98a5b7"), m.rain).lerp(tint.set(m.rain > 0.5 ? "#141a28" : "#121a33"), m.night);
      fog.color.copy(bg);
      // the fog starts from wherever the camera is, so zooming out never hides the city
      const d = camera.position.length();
      fog.near = d + lerp(60, 4, m.rain); fog.far = d + lerp(220, 105, m.rain);
    }
    if (sun.current) { sun.current.intensity = lerp(lerp(2.5, 0.7, m.rain), 0.35, m.night); sun.current.color.set("#fff4e0").lerp(tint.set("#9db4ee"), m.night); }
    if (sky.current) sky.current.intensity = lerp(lerp(1.7, 1.45, m.rain), 0.75, m.night);
    if (drops.current && dropMat.current) {
      drops.current.visible = m.rain > 0.02;
      drops.current.position.y = drops.current.position.y <= -RAIN_TOP ? 0 : drops.current.position.y - dt * 42;
      dropMat.current.opacity = m.rain * lerp(0.62, 0.45, m.night);
      if (near.current) {   // a denser shower that stays around a close-up camera
        near.current.visible = m.rain > 0.02 && camera.position.y < 30;
        near.current.position.set(camera.position.x, near.current.position.y <= -RAIN_TOP * 0.35 ? 0 : near.current.position.y - dt * 26, camera.position.z);
      }
    }
    cloudMat.color.set("#ffffff").lerp(tint.set("#6f7b8d"), m.rain).lerp(tint.set("#39435f"), m.night * 0.85);
    clouds.current?.children.forEach((c, i) => {
      c.position.x = puffs[i].x + Math.sin(performance.now() / 9000 + i) * 2;
      c.scale.setScalar(puffs[i].s * (puffs[i].wet ? Math.max(0.001, m.rain) : 0.75 + 0.5 * m.rain));
    });
  });

  return (
    <>
      <hemisphereLight ref={sky} args={["#ffffff", "#b9c0ca", 1.7]} />
      <directionalLight ref={sun} position={[34, 52, 22]} intensity={2.5} castShadow shadow-mapSize={[2048, 2048]} shadow-bias={-0.0006} shadow-normalBias={0.05}>
        <orthographicCamera attach="shadow-camera" args={[-58, 58, 58, -58, 1, 150]} />
      </directionalLight>
      <group ref={drops}>
        {[0, RAIN_TOP].map((y) => (
          <lineSegments key={y} geometry={streaks} position={[0, y, 0]} frustumCulled={false}>
            <lineBasicMaterial ref={y ? undefined : dropMat} color="#cfe0f5" transparent opacity={0} depthWrite={false} />
          </lineSegments>
        ))}
      </group>
      <group ref={near} visible={false} scale={0.35}>
        {[0, RAIN_TOP].map((y) => <lineSegments key={y} geometry={streaks} material={nearMat} position={[0, y, 0]} frustumCulled={false} />)}
      </group>
      <group ref={clouds}>
        {puffs.map((p, i) => (
          <group key={i} position={[p.x, p.y, p.z]}>
            {[[0, 0, 0, 1.3], [1.2, -0.15, 0.2, 0.95], [-1.2, -0.2, -0.1, 0.9], [0.4, 0.35, -0.5, 0.9]].map(([x, y, z, s], k) => (
              <mesh key={k} geometry={SHAPE.ball} material={cloudMat} position={[x, y, z]} scale={[s, s * 0.62, s * 0.85]} />
            ))}
          </group>
        ))}
      </group>
    </>
  );
}

/* ------------------------------------------------------------------ stores */

function StoreBuilding({ at, color }: { at: P2; color: string }) {
  return (
    <group position={[at[0], 0.06, at[1]]}>
      <mesh position={[0, 0.8, -0.35]} castShadow receiveShadow><boxGeometry args={[2.9, 1.6, 1.9]} /><meshStandardMaterial color="#fbfaf7" /></mesh>
      <mesh position={[0, 1.66, -0.35]} castShadow><boxGeometry args={[3.05, 0.14, 2.05]} /><meshStandardMaterial color="#2a3342" /></mesh>
      <mesh position={[0, 0.62, 0.62]}><boxGeometry args={[1.9, 0.85, 0.04]} /><meshStandardMaterial color="#2a3342" emissive="#ffd98a" emissiveIntensity={0.35} /></mesh>
      {[-1, -0.5, 0, 0.5, 1].map((x, i) => (
        <mesh key={x} position={[x * 1.16, 1.24, 0.86]} rotation={[0.5, 0, 0]}><boxGeometry args={[0.58, 0.06, 0.6]} /><meshStandardMaterial color={i % 2 ? "#ffffff" : color} /></mesh>
      ))}
    </group>
  );
}

/* ------------------------------------------------------------------ everything that moves */

const minutesIn = (text: string, fallback: number) => Number(/(?:arrives )?in (\d+) min/.exec(text.split("Transfer").pop() ?? "")?.[1] ?? fallback);

function Action({ run, policy, pb, clock, view, labels, onRide }: {
  run: Run; policy: Policy; pb: Clock; clock: RefObject<Clock>; view: View; labels: RefObject<Map<string, HTMLElement>>; onRide: (text: string | null) => void;
}) {
  const { camera, size } = useThree();
  const ref = {
    scooter: useRef<THREE.InstancedMesh>(null), dark: useRef<THREE.InstancedMesh>(null), bags: useRef<THREE.InstancedMesh>(null),
    van: useRef<THREE.InstancedMesh>(null), vanDark: useRef<THREE.InstancedMesh>(null), road: useRef<THREE.InstancedMesh>(null),
    post: useRef<THREE.InstancedMesh>(null), head: useRef<THREE.InstancedMesh>(null), ring: useRef<THREE.InstancedMesh>(null),
  };
  const model = useMemo(() => {
    const at = projector(run), paths = makePaths(run, at), res = run.policies[policy];
    const legs = new Map<string, Leg[]>();
    for (const l of res.legs) legs.set(l.rider, [...(legs.get(l.rider) ?? []), l]);
    const orders = run.orders.map((o) => {
      const home = at(o.lat, o.lng), street = paths.point(o.lat, o.lng);
      const dx = home[0] - street[0], dz = home[1] - street[1], d = Math.hypot(dx, dz) || 1;
      return { o, rec: res.orders[o.id], x: street[0] + (dx / d) * 0.62, z: street[1] + (dz / d) * 0.62 };
    });
    // restocking: stock moved between stores has a known origin, supplier trucks drive in from the edge of town
    const vans = res.events.filter((e) => e.type === "TRANSFER_PLANNED" || e.type === "RESTOCK_PLANNED").flatMap((e, i) => {
      const to = paths.doors.find((d) => d.id === e.meta?.store);
      if (!to) return [];
      const from = paths.doors.find((d) => e.text.includes(`sent from ${d.name}`));
      const edge: P2 = [i % 2 ? HALF : -HALF, Math.round(to.door[1] / PITCH + ((i * 7) % 9) - 4) * PITCH];
      return [{ t0: e.t, t1: e.t + minutesIn(e.text, policy === "HYPERSPEED" ? 15 : 40) * 60, moved: !!from, path: makeVanPath(from?.door ?? edge, to.door, i) }];
    });
    return { at, paths, legs, orders, vans };
  }, [run, policy]);
  const angles = useRef(new Map<string, number>());
  const ride = useRef<{ id: string | null; x: number; z: number; text: string }>({ id: null, x: 0, z: 0, text: "" });
  const brand = policy === "HYPERSPEED" ? HS : TR;

  // camera
  const { gl } = useThree();
  const controls = useMemo(() => {
    const c = new OrbitControls(camera, gl.domElement);
    c.enableDamping = true; c.minDistance = 7; c.maxDistance = 150; c.maxPolarAngle = 1.38; c.enablePan = true; c.enableZoom = false;
    return c;
  }, [camera, gl]);
  useEffect(() => () => controls.dispose(), [controls]);
  const flight = useRef<{ k: number; from: THREE.Vector3; fromT: THREE.Vector3; to: THREE.Vector3; toT: THREE.Vector3 } | null>(null);
  const fly = (target: THREE.Vector3, offset: THREE.Vector3) => { flight.current = { k: 0, from: camera.position.clone(), fromT: controls.target.clone(), to: target.clone().add(offset), toT: target.clone() }; };
  useEffect(() => {
    ride.current.id = null; onRide(null);
    if (view.mode === "city") fly(new THREE.Vector3(0, 0, 3), size.width < 640 ? new THREE.Vector3(0, 100, 84) : new THREE.Vector3(0, 46, 52));
    if (view.mode === "spot") { const [x, z] = model.paths.point(view.lat, view.lng); fly(new THREE.Vector3(x, 0.5, z), new THREE.Vector3(5, 10, 13)); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, policy]);
  useEffect(() => {   // zoom with Ctrl + wheel or pinch, so the page itself still scrolls
    const el = gl.domElement;
    const on = (e: WheelEvent) => { controls.enableZoom = e.ctrlKey || e.metaKey; };
    el.addEventListener("wheel", on, { capture: true, passive: true });
    return () => el.removeEventListener("wheel", on, { capture: true });
  }, [gl, controls]);

  useFrame((_, dt) => {
    // our own clock runs every frame and is pulled back to the page's clock if they drift apart
    const c = clock.current;
    c.t = pb.playing ? c.t + dt * pb.speed : pb.t;
    if (Math.abs(c.t - pb.t) > pb.speed * 0.4 + 1) c.t = pb.t;
    const t = c.t;

    const offline = offlineAt(run, t);
    const P = { scooter: pen(ref.scooter.current), dark: pen(ref.dark.current), bags: pen(ref.bags.current), van: pen(ref.van.current), vanDark: pen(ref.vanDark.current),
      road: pen(ref.road.current), post: pen(ref.post.current), head: pen(ref.head.current), ring: pen(ref.ring.current) };
    const parked = new Map<string, number>();
    const big = THREE.MathUtils.clamp(camera.position.distanceTo(controls.target) / 38, 1, 1.7);   // far away, vehicles are drawn larger to stay visible
    const strip = (a: P2, b: P2, color: string, w: number) => {
      const d = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (d > 0.02) P.road.put((a[0] + b[0]) / 2, 0.07, (a[1] + b[1]) / 2, Math.atan2(-(b[1] - a[1]), b[0] - a[0]), d + w, 0.03, w, color);
    };

    /* riders and the road ahead of them */
    let best: { id: string; n: number; x: number; z: number; text: string } | null = null;
    for (const r of run.world.riders) {
      const legs = model.legs.get(r.id) ?? [];
      let i = -1;
      while (i + 1 < legs.length && legs[i + 1].t0 <= t) i++;
      const leg = i >= 0 ? legs[i] : null, moving = !!leg && t <= leg.t1;
      if (leg && moving) {
        const path = model.paths.path(leg), at = onPath(path, (t - leg.t0) / Math.max(1, leg.t1 - leg.t0));
        const deliver = leg.kind === "deliver", rec = run.policies[policy].orders[leg.orders[0]];
        const lent = !!rec?.stages.RIDER_ASSIGNED?.crossStore || (leg.kind === "reposition" && nearStore(model.paths.doors, leg.to) !== r.home && !!nearStore(model.paths.doors, leg.to));
        const color = lent ? LENT : brand;
        const prev = angles.current.get(r.id) ?? at.angle;
        const turn = Math.atan2(Math.sin(at.angle - prev), Math.cos(at.angle - prev));
        const a = prev + turn * Math.min(1, dt * 14);
        angles.current.set(r.id, a);
        const x = at.x + Math.sin(-a) * -0.2, z = at.z - Math.cos(a) * 0.2;   // keep left
        P.scooter.put(x, 0.06, z, a, big, big, big, color); P.dark.put(x, 0.06, z, a, big, big, big);
        const load = deliver ? leg.orders.length : 0;
        for (let b = 0; b < Math.min(3, load); b++) P.bags.put(x - Math.cos(a) * 0.44 * big, 0.06 + (0.8 + b * 0.4) * big, z + Math.sin(a) * 0.44 * big, a, 0.42 * big, 0.36 * big, 0.42 * big, "#d9a066");
        if (leg.kind !== "return" && !(leg.kind === "reposition" && !lent)) {
          const w = deliver ? 0.26 : 0.16;
          strip([at.x, at.z], path.pts[at.i + 1] ?? path.pts[at.i], color, w);
          for (let k = at.i + 1; k < path.pts.length - 1; k++) strip(path.pts[k], path.pts[k + 1], color, w);
          for (let k = i + 1; deliver && k < legs.length && legs[k].kind === "deliver"; k++) {   // the rest of a shared trip
            const p2 = model.paths.path(legs[k]).pts;
            for (let q = 0; q < p2.length - 1; q++) strip(p2[q], p2[q + 1], color, 0.12);
          }
        }
        const me = { id: r.id, n: load, x, z, text: load ? `${r.id} · ${load} bag${load > 1 ? "s" : ""}${lent ? " · lent by another store" : ""}` : `${r.id} · ${leg.kind === "return" ? "riding back empty" : "riding to a store"}` };
        if (view.mode === "ride" && (ride.current.id === r.id || (!ride.current.id && load && load > (best?.n ?? 0)))) best = me;
      } else {
        const [px, pz] = leg ? model.paths.point(...leg.to) : model.paths.point(r.lat, r.lng);
        const k = `${px.toFixed(1)},${pz.toFixed(1)}`, n = parked.get(k) ?? 0;
        parked.set(k, n + 1);
        const off = offline.has(r.id);
        const x = px + ((n % 7) - 3) * 0.56, z = pz - 0.32 + Math.floor(n / 7) * 0.75;
        if (off) continue;   // logged off: gone from the street
        P.scooter.put(x, 0.06, z, Math.PI / 2, 0.85, 0.85, 0.85, "#aab2bf"); P.dark.put(x, 0.06, z, Math.PI / 2, 0.85, 0.85, 0.85);
        if (ride.current.id === r.id && view.mode === "ride" && leg && t - leg.t1 < 50) best = { id: r.id, n: 0, x: px, z: pz, text: `${r.id} · at the door` };
      }
    }

    /* customers: the post grows with the wait, and turns red once the order is late */
    const inside = new Map<string, { q: number; packed: number }>();
    for (const { o, rec, x, z } of model.orders) {
      if (o.created_t > t || !rec) continue;
      const s = stageAt(rec, t);
      if (s === "CANCELLED") continue;
      if (rec.store_id && (s === "STORE_ASSIGNED" || s === "PICKING" || s === "PACKED" || s === "RIDER_ASSIGNED")) {
        const v = inside.get(rec.store_id) ?? { q: 0, packed: 0 };
        if (s === "STORE_ASSIGNED" || s === "PICKING") v.q++; else v.packed++;
        inside.set(rec.store_id, v);
      }
      if (s === "DELIVERED") {
        const since = t - rec.delivered_t!, k = since / 45;
        if (k < 1) { P.ring.put(x, 0.12, z, 0, 0.4 + k * 1.6, 1, 0.4 + k * 1.6, "#1fa35b"); P.head.put(x, 1.2 + k * 1.6, z, 0, 0.42 * (1 - k * k), 0.42 * (1 - k * k), 0.42 * (1 - k * k), "#1fa35b"); }
        continue;
      }
      const wait = (t - o.created_t) / 60, late = t > o.promised_t, h = 0.9 + Math.min(4, wait * 0.13);
      const color = late ? "#dc3d3d" : s === "OUT_FOR_DELIVERY" ? brand : YOU;
      P.post.put(x, 0.06, z, 0, 1, h, 1, color); P.head.put(x, h + 0.2, z, 0, 0.3, 0.3, 0.3, color);
      if (t - o.created_t < 30) { const k = (t - o.created_t) / 30; P.ring.put(x, 0.12, z, 0, 0.3 + k * 1.3, 1, 0.3 + k * 1.3, YOU); }
    }

    /* stores: every order inside is a crate on the roof, dark while waiting or being picked, brown once packed */
    const empty = activeAt(run, t).filter((d) => d.type === "stockout").map((d) => d.store);
    for (const d of model.paths.doors) {
      const v = inside.get(d.id) ?? { q: 0, packed: 0 }, all = v.q + v.packed;
      for (let i = 0; i < all; i++) {
        const row = i % 15;
        P.bags.put(d.centre[0] - 1.1 + (row % 5) * 0.55, 2.02 + Math.floor(i / 15) * 0.44, d.centre[1] - 0.9 + Math.floor(row / 5) * 0.55, 0, 0.42, 0.38, 0.42, i < v.packed ? "#d9a066" : "#5d6b82");
      }
      const el = labels.current.get(d.id);
      if (el) {
        const idle = parked.get(`${d.door[0].toFixed(1)},${d.door[1].toFixed(1)}`) ?? 0;
        const off = run.world.riders.filter((r) => offline.has(r.id) && r.home === d.id).length;
        const text = `${v.q} picking · ${v.packed} packed · ${Math.max(0, idle - off)} riders free`;
        const sub = el.lastElementChild as HTMLElement;
        const full = text + (empty.includes(d.id) ? " · shelves empty" : "") + (off ? ` · ${off} riders off` : "");
        if (sub.textContent !== full) sub.textContent = full;
        dummy.position.set(d.centre[0], 3.6, d.centre[1]).project(camera);
        const show = dummy.position.z < 1 && Math.abs(dummy.position.x) < 1.05 && Math.abs(dummy.position.y) < 1.05;
        el.style.opacity = show ? "1" : "0";
        el.style.transform = `translate(-50%, -100%) translate(${((dummy.position.x + 1) / 2) * size.width}px, ${((1 - dummy.position.y) / 2) * size.height}px)`;
      }
    }

    /* restocking vans */
    for (const v of model.vans) {
      if (t < v.t0 || t > v.t1) continue;
      const at = onPath(v.path, (t - v.t0) / (v.t1 - v.t0)), x = at.x - Math.sin(at.angle) * -0.22, z = at.z + Math.cos(at.angle) * -0.22;
      P.van.put(x, 0.06, z, at.angle, big, big, big, v.moved ? "#f2c14e" : "#ffffff"); P.vanDark.put(x, 0.06, z, at.angle, big, big, big);
    }
    Object.values(P).forEach((p) => p.done());

    /* camera */
    if (view.mode === "ride") {
      if (best) {
        const v = ride.current;
        if (v.id !== best.id) { v.id = best.id; v.x = best.x; v.z = best.z; fly(new THREE.Vector3(best.x, 0.8, best.z), new THREE.Vector3(6, 8, 9)); }
        const dx = best.x - v.x, dz = best.z - v.z;
        v.x = best.x; v.z = best.z;
        if (flight.current) { flight.current.to.x += dx; flight.current.to.z += dz; flight.current.toT.x += dx; flight.current.toT.z += dz; }
        else { camera.position.x += dx; camera.position.z += dz; controls.target.x += dx; controls.target.z += dz; }
        if (v.text !== best.text) { v.text = best.text; onRide(best.text); }
      } else if (ride.current.id || !ride.current.text) { ride.current = { id: null, x: 0, z: 0, text: "Waiting for the next delivery" }; onRide(ride.current.text); }
    }
    const f = flight.current;
    if (f) {
      f.k = Math.min(1, f.k + dt / 1.3);
      const e = f.k * f.k * (3 - 2 * f.k);
      camera.position.lerpVectors(f.from, f.to, e); controls.target.lerpVectors(f.fromT, f.toT, e);
      if (f.k >= 1) flight.current = null;
    }
    controls.update();
  });

  return (
    <>
      {model.paths.doors.map((d) => <StoreBuilding key={d.id} at={d.centre} color={brand} />)}
      <instancedMesh ref={ref.road} args={[SHAPE.unit, undefined, MAX.road]} frustumCulled={false}><meshBasicMaterial transparent opacity={0.8} /></instancedMesh>
      <instancedMesh ref={ref.scooter} args={[SHAPE.scooter, undefined, MAX.riders]} frustumCulled={false}><meshStandardMaterial roughness={0.5} /></instancedMesh>
      <instancedMesh ref={ref.dark} args={[SHAPE.scooterDark, undefined, MAX.riders]} frustumCulled={false}><meshStandardMaterial color="#222a38" /></instancedMesh>
      <instancedMesh ref={ref.bags} args={[SHAPE.unit, undefined, MAX.bags]} frustumCulled={false}><meshStandardMaterial roughness={0.8} /></instancedMesh>
      <instancedMesh ref={ref.van} args={[SHAPE.van, undefined, MAX.vans]} frustumCulled={false}><meshStandardMaterial roughness={0.5} /></instancedMesh>
      <instancedMesh ref={ref.vanDark} args={[SHAPE.vanDark, undefined, MAX.vans]} frustumCulled={false}><meshStandardMaterial color="#222a38" /></instancedMesh>
      <instancedMesh ref={ref.post} args={[SHAPE.post, undefined, MAX.orders]} frustumCulled={false}><meshStandardMaterial roughness={0.6} /></instancedMesh>
      <instancedMesh ref={ref.head} args={[SHAPE.ball, undefined, MAX.orders]} frustumCulled={false}><meshStandardMaterial roughness={0.4} /></instancedMesh>
      <instancedMesh ref={ref.ring} args={[RING, undefined, MAX.orders]} frustumCulled={false}><meshBasicMaterial transparent opacity={0.7} /></instancedMesh>
    </>
  );
}
const RING = new THREE.TorusGeometry(1, 0.07, 6, 32).rotateX(Math.PI / 2);
const makeVanPath = (from: P2, to: P2, i: number) => streetPath(from, to, i % 2 === 0);
function nearStore(doors: { id: string; lat: number; lng: number }[], [lat, lng]: [number, number]) {
  return doors.find((d) => Math.abs(d.lat - lat) < 0.0006 && Math.abs(d.lng - lng) < 0.0006)?.id;
}

export default function City3D({ run, policy, pb, view, onRide }: { run: Run; policy: Policy; pb: Clock; view: View; onRide: (text: string | null) => void }) {
  const clock = useRef<Clock>({ t: pb.t, playing: false, speed: 1 });
  const mood = useRef({ rain: raining(run, pb.t) ? 1 : 0, night: isNight() ? 1 : 0 });
  const labels = useRef(new Map<string, HTMLElement>());
  return (
    <div className="absolute inset-0 overflow-hidden" role="img" aria-label="3D model city with stores, riders, customers and the weather">
      <Canvas shadows dpr={[1, 1.75]} camera={{ position: [0, 60, 66], fov: 38, near: 0.5, far: 420 }} style={{ touchAction: "pan-y" }}
        onCreated={({ gl }) => { gl.shadowMap.autoUpdate = false; gl.shadowMap.needsUpdate = true; setTimeout(() => { gl.shadowMap.needsUpdate = true; }, 400); }}>
        <Weather run={run} clock={clock} mood={mood} />
        <Ground mood={mood} />
        <Buildings run={run} mood={mood} />
        <Action run={run} policy={policy} pb={pb} clock={clock} view={view} labels={labels} onRide={onRide} />
      </Canvas>
      {run.world.stores.map((s) => (
        <div key={s.id} ref={(el) => { if (el) labels.current.set(s.id, el); else labels.current.delete(s.id); }}
          className="city-label"><b>{s.name}</b><span /></div>
      ))}
    </div>
  );
}
