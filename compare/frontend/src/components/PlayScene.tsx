import { useEffect, useMemo, useRef, type MutableRefObject, type ReactNode } from "react";
import { Canvas, useFrame, useThree, type ThreeElements } from "@react-three/fiber";
import * as THREE from "three";

/**
 * Landing hero story, looping every 15 s: groceries drop into a box at the store, the box is
 * taped shut and slides to the pickup spot where a scooter is waiting; the scooter takes it,
 * rides to the customer's house, hands it over, and the house celebrates. Built from
 * primitives in code. `onStage` reports which of the 4 stages is playing (for the USP labels).
 */

const INK = "#2a3342";
/** Site palette: blue = SyncDispatch (stores' awnings, scooters); everything else stays quiet. */
const C = { brand: "#2f7ef7", slate: "#6b7c99", cream: "#f6f7f9", yellow: "#e8cd86", red: "#cf4a34", green: "#a7b99c", brown: "#cfa97d", crust: "#9a7f60", white: "#ffffff", road: "#6a717c", wall: "#eef0f3" };
const LOOP = 15;
const GROUND = -1.8;
/** Stage start times: packing · rider matched · on the way · delivered. */
const STAGE_AT = [0, 3.4, 6, 11];

/** A smooth light-to-shade ramp, so shapes read as soft models rather than cartoons. */
function useToonRamp() {
  return useMemo(() => {
    const n = 64, px = new Uint8Array(n * 4);
    for (let i = 0; i < n; i++) px.set([150 + (105 * i) / (n - 1), 154 + (101 * i) / (n - 1), 164 + (91 * i) / (n - 1), 255], i * 4);
    const t = new THREE.DataTexture(px, n, 1, THREE.RGBAFormat);
    t.minFilter = t.magFilter = THREE.LinearFilter;
    t.needsUpdate = true;
    return t;
  }, []);
}
const G = {
  box: new THREE.BoxGeometry(1, 1, 1),
  roof: new THREE.CylinderGeometry(0, 0.72, 0.5, 4, 1),
  sphere: new THREE.SphereGeometry(1, 28, 20),
  leaf: new THREE.ConeGeometry(0.12, 0.45, 5),
  banana: new THREE.TorusGeometry(1, 0.26, 14, 36, Math.PI * 0.8),
  wheel: new THREE.TorusGeometry(0.32, 0.13, 12, 28),
};
const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const seg = (t: number, a: number, b: number) => clamp01((t - a) / (b - a));
const ease = (v: number) => v * v * (3 - 2 * v);
const lerp = THREE.MathUtils.lerp;

/** One softly shaded shape. */
function Toon({ geo, color, ramp, ...props }: { geo: THREE.BufferGeometry; color: string; ramp: THREE.Texture } & ThreeElements["group"]) {
  return (
    <group {...props}>
      <mesh geometry={geo}><meshToonMaterial color={color} gradientMap={ramp} /></mesh>
    </group>
  );
}

/* ------------------------------------------------------------------ props */
type Ramp = { ramp: THREE.Texture };

function Milk({ ramp }: Ramp) {
  return (
    <group scale={0.5}>
      <Toon geo={G.box} color={C.white} ramp={ramp} scale={[1, 1.6, 1]} />
      <Toon geo={G.box} color={C.brand} ramp={ramp} scale={[1.02, 0.55, 1.02]} position={[0, -0.1, 0]} />
      <Toon geo={G.roof} color={C.white} ramp={ramp} position={[0, 1.05, 0]} rotation={[0, Math.PI / 4, 0]} />
    </group>
  );
}
function Tomato({ ramp }: Ramp) {
  return (
    <group scale={0.42}>
      <Toon geo={G.sphere} color={C.red} ramp={ramp} scale={[1, 0.85, 1]} />
      {[0, 1, 2, 3, 4].map((i) => (
        <Toon key={i} geo={G.leaf} color={C.green} ramp={ramp} position={[Math.cos(i * 1.256) * 0.22, 0.86, Math.sin(i * 1.256) * 0.22]} rotation={[Math.sin(i * 1.256) * 1.2, 0, -Math.cos(i * 1.256) * 1.2]} />
      ))}
    </group>
  );
}
function Banana({ ramp }: Ramp) {
  return <group scale={0.45} rotation={[0, 0, -0.9]}><Toon geo={G.banana} color={C.yellow} ramp={ramp} /></group>;
}

/** Scooter facing +x. `speed` (read every frame) drives wheel spin and speed lines. */
function Scooter({ ramp, speed }: Ramp & { speed: MutableRefObject<number> }) {
  const f = useRef<THREE.Group>(null), b = useRef<THREE.Group>(null), lines = useRef<THREE.Group>(null);
  useFrame((_, dt) => {
    const s = speed.current;
    if (f.current) f.current.rotation.z -= dt * (2 + s * 16);
    if (b.current) b.current.rotation.z -= dt * (2 + s * 16);
    if (lines.current) { lines.current.scale.x = Math.max(0.01, s); lines.current.visible = s > 0.05; }
  });
  return (
    <group scale={0.8}>
      <group ref={b} position={[-0.75, 0.32, 0]}><Toon geo={G.wheel} color={INK} ramp={ramp} /></group>
      <group ref={f} position={[0.8, 0.32, 0]}><Toon geo={G.wheel} color={INK} ramp={ramp} /></group>
      <Toon geo={G.box} color={C.brand} ramp={ramp} position={[-0.15, 0.62, 0]} scale={[1.4, 0.35, 0.5]} />
      <Toon geo={G.box} color={C.brand} ramp={ramp} position={[0.65, 1.0, 0]} scale={[0.22, 0.9, 0.45]} rotation={[0, 0, -0.25]} />
      <Toon geo={G.box} color={INK} ramp={ramp} position={[0.78, 1.5, 0]} scale={[0.12, 0.12, 0.9]} />
      <Toon geo={G.box} color={INK} ramp={ramp} position={[-0.3, 0.9, 0]} scale={[0.8, 0.14, 0.45]} />
      {/* rack the package rides on */}
      <Toon geo={G.box} color={INK} ramp={ramp} position={[-0.7, 0.95, 0]} scale={[0.9, 0.08, 0.7]} />
      {/* rider */}
      <Toon geo={G.box} color={C.slate} ramp={ramp} position={[0.05, 1.25, 0]} scale={[0.4, 0.7, 0.4]} />
      <Toon geo={G.sphere} color={C.slate} ramp={ramp} position={[0.05, 1.8, 0]} scale={0.32} />
      <Toon geo={G.box} color={INK} ramp={ramp} position={[0.3, 1.8, 0]} scale={[0.1, 0.18, 0.5]} />
      <group ref={lines} position={[-1.2, 0.9, 0]}>
        {[0, 1, 2].map((i) => (
          <mesh key={i} position={[-0.5 - i * 0.2, i * 0.4 - 0.4, (i - 1) * 0.3]} scale={[1.1 - i * 0.2, 0.05, 0.05]}>
            <boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color={INK} />
          </mesh>
        ))}
      </group>
    </group>
  );
}

function Store({ ramp, at = [-4.2, -0.6], s = 1 }: Ramp & { at?: [number, number]; s?: number }) {
  return (
    <group position={[at[0], GROUND, at[1]]} scale={s}>
      <Toon geo={G.box} color="#f7f5f0" ramp={ramp} position={[0, 1.2, 0]} scale={[2.4, 2.4, 1.9]} />
      <Toon geo={G.box} color={INK} ramp={ramp} position={[0, 1.1, 0.97]} scale={[1.4, 0.9, 0.05]} />
      {/* shelves seen through the window */}
      {[0.85, 1.25].map((y) => <Toon key={y} geo={G.box} color={C.yellow} ramp={ramp} position={[0, y, 1.0]} scale={[1.2, 0.08, 0.04]} />)}
      {/* striped awning */}
      {[-0.9, -0.45, 0, 0.45, 0.9].map((x, i) => (
        <Toon key={i} geo={G.box} color={i % 2 ? C.white : C.brand} ramp={ramp} position={[x, 1.85, 1.2]} rotation={[0.5, 0, 0]} scale={[0.45, 0.08, 0.6]} />
      ))}
      <Toon geo={G.box} color={INK} ramp={ramp} position={[0, 2.55, 0]} scale={[2.6, 0.3, 2.1]} />
      <Toon geo={G.box} color={C.brand} ramp={ramp} position={[0, 2.95, 0.3]} scale={[1.3, 0.45, 0.15]} />
    </group>
  );
}
function House({ ramp, refGroup, at = [4.1, -0.6], s = 1, roof = C.slate, wall = C.wall }: Ramp & { refGroup?: MutableRefObject<THREE.Group | null>; at?: [number, number]; s?: number; roof?: string; wall?: string }) {
  return (
    <group position={[at[0], GROUND, at[1]]} scale={s}>
      <group ref={refGroup}>
        <Toon geo={G.box} color={wall} ramp={ramp} position={[0, 0.9, 0]} scale={[2, 1.8, 1.7]} />
        <Toon geo={G.roof} color={roof} ramp={ramp} position={[0, 2.05, 0]} scale={[2.4, 1.2, 2.1]} rotation={[0, Math.PI / 4, 0]} />
        <Toon geo={G.box} color={C.crust} ramp={ramp} position={[-0.4, 0.55, 0.88]} scale={[0.55, 1.1, 0.06]} />
        <Toon geo={G.box} color={C.yellow} ramp={ramp} position={[0.5, 1.05, 0.88]} scale={[0.5, 0.5, 0.06]} />
      </group>
    </group>
  );
}
function Ground({ ramp }: Ramp) {
  return (
    <group>
      <Toon geo={G.box} color={C.green} ramp={ramp} position={[0, GROUND - 0.12, -0.7]} scale={[80, 0.2, 2.2]} />
      <Toon geo={G.box} color="#c5d6c4" ramp={ramp} position={[0, GROUND - 0.16, -4.2]} scale={[80, 0.2, 5]} />
      <Toon geo={G.box} color={C.road} ramp={ramp} position={[0, GROUND - 0.1, 1.15]} scale={[80, 0.2, 1.6]} />
      {Array.from({ length: 50 }, (_, i) => (
        <mesh key={i} position={[-31 + i * 1.25, GROUND + 0.005, 1.15]} scale={[0.6, 0.02, 0.07]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color={C.cream} /></mesh>
      ))}
    </group>
  );
}
function Conveyor({ ramp }: Ramp) {
  return (
    <group position={[-2.45, GROUND, 0.2]}>
      <Toon geo={G.box} color={INK} ramp={ramp} position={[0, 0.42, 0]} scale={[2.0, 0.14, 0.9]} />
      {[-0.85, 0.85].map((x) => <Toon key={x} geo={G.box} color={INK} ramp={ramp} position={[x, 0.17, 0]} scale={[0.12, 0.36, 0.7]} />)}
    </group>
  );
}

/* ------------------------------------------------------------------ the rest of the city */
const ROOFS = [C.slate, "#8594ad", "#a79c8d", "#4d5a70", "#7f8ca3"];
const WALLS = [C.wall, C.white, "#e6e2da", "#eceef1", "#f3efe6"];
/** [x, z, scale]: more dark stores and customer houses along both sides of the main story. */
const STORES: [number, number, number][] = [[-12.5, -0.6, 0.85], [11.5, -0.6, 0.8], [-1.5, -4.4, 0.7], [-19, -4.2, 0.75], [17.5, -4.4, 0.75]];
const HOUSES: [number, number, number][] = [
  [-7.6, -0.6, 0.8], [-9.6, -0.7, 0.65], [7.6, -0.6, 0.85], [9.3, -0.7, 0.65], [14.5, -0.6, 0.8], [-15.5, -0.6, 0.75], [-17.6, -0.7, 0.65], [17.2, -0.6, 0.7],
  [-6, -4.0, 0.7], [-3.6, -4.6, 0.6], [1.6, -4.2, 0.75], [4.2, -4.6, 0.6], [6.8, -4.0, 0.7], [-10, -4.3, 0.7], [-13.4, -4.0, 0.6], [9.8, -4.4, 0.65], [13.4, -4.0, 0.7], [-23, -4.2, 0.7], [21.5, -4.0, 0.65],
];
function Tree({ ramp, x, z }: Ramp & { x: number; z: number }) {
  return (
    <group position={[x, GROUND, z]}>
      <Toon geo={G.box} color={C.crust} ramp={ramp} position={[0, 0.3, 0]} scale={[0.15, 0.6, 0.15]} />
      <Toon geo={G.sphere} color={C.green} ramp={ramp} position={[0, 0.85, 0]} scale={0.45} />
    </group>
  );
}
function Neighbourhood({ ramp }: Ramp) {
  return (
    <>
      {STORES.map(([x, z, s], i) => <Store key={`s${i}`} ramp={ramp} at={[x, z]} s={s} />)}
      {HOUSES.map(([x, z, s], i) => <House key={`h${i}`} ramp={ramp} at={[x, z]} s={s} roof={ROOFS[i % ROOFS.length]} wall={WALLS[(i * 3) % WALLS.length]} />)}
      {[-11, -5.8, -2.3, 2.9, 6.2, 12.9, -20.5, 19.6].map((x, i) => <Tree key={i} ramp={ramp} x={x} z={i % 2 ? -1.5 : -2.6} />)}
    </>
  );
}
/** Other riders out on deliveries, looping along the far lane in both directions. */
function Traffic({ ramp }: Ramp) {
  const a = useRef<THREE.Group>(null), b = useRef<THREE.Group>(null);
  const fast = useRef(0.8);
  useFrame((s) => {
    const T = s.clock.elapsedTime;
    if (a.current) { a.current.position.set(((T * 2.2) % 52) - 26, GROUND + Math.abs(Math.sin(T * 14)) * 0.04, 0.6); }
    if (b.current) { b.current.position.set(26 - ((T * 1.7 + 20) % 52), GROUND + Math.abs(Math.sin(T * 13)) * 0.04, 0.6); b.current.rotation.y = Math.PI; }
  });
  return (
    <>
      <group ref={a} scale={0.7}><Scooter ramp={ramp} speed={fast} /></group>
      <group ref={b} scale={0.7}><Scooter ramp={ramp} speed={fast} /></group>
    </>
  );
}

/* ------------------------------------------------------------------ the loop */
const CONF = Array.from({ length: 18 }, (_, i) => ({ a: (i / 18) * Math.PI * 2, v: 1.4 + (i % 4) * 0.35, c: [C.brand, C.slate, C.yellow, C.white][i % 4] }));

function Story({ ramp, onStage }: Ramp & { onStage?: (n: number) => void }) {
  const speed = useRef(0);
  const scooter = useRef<THREE.Group>(null);
  const pack = useRef<THREE.Group>(null);
  const flapL = useRef<THREE.Group>(null), flapR = useRef<THREE.Group>(null), tape = useRef<THREE.Mesh>(null);
  const i0 = useRef<THREE.Group>(null), i1 = useRef<THREE.Group>(null), i2 = useRef<THREE.Group>(null);
  const items = [i0, i1, i2];
  const house = useRef<THREE.Group | null>(null);
  const conf = useRef<THREE.Group>(null);
  const stage = useRef(-1);
  const v = useMemo(() => ({ pos: new THREE.Vector3(), carrier: new THREE.Vector3(), door: new THREE.Vector3(3.2, GROUND + 0.28, 0.9) }), []);

  useFrame((s) => {
    const T = s.clock.elapsedTime, t = T % LOOP;
    const st = STAGE_AT.reduce((n, a, i) => (t >= a ? i : n), 0);
    if (st !== stage.current) { stage.current = st; onStage?.(st); }

    // ---- scooter: waits, rides to the house, turns round, rides back
    const WAIT = -0.8, STOP = 2.1;
    let sx = WAIT, face = 0, sp = 0;
    if (t >= 6 && t < 11) { const k = seg(t, 6, 11); sx = lerp(WAIT, STOP, ease(k)); sp = Math.sin(k * Math.PI) * 0.9 + 0.1; }
    else if (t >= 11 && t < 12.4) { sx = STOP; face = Math.PI * seg(t, 12.1, 12.4); }
    else if (t >= 12.4 && t < 14.6) { const k = seg(t, 12.4, 14.6); sx = lerp(STOP, WAIT, ease(k)); face = Math.PI; sp = Math.sin(k * Math.PI) + 0.1; }
    else if (t >= 14.6) face = Math.PI * (1 - seg(t, 14.6, 15));
    speed.current = sp;
    const sc = scooter.current;
    if (sc) {
      const idle = sp === 0 ? Math.abs(Math.sin(T * 24)) * 0.015 : Math.abs(Math.sin(T * 14)) * 0.05;
      const honk = t > 4.5 && t < 5.1 ? Math.sin(seg(t, 4.5, 5.1) * Math.PI) * 0.15 : 0;
      sc.position.set(sx, GROUND + idle + honk, 1.15);
      sc.rotation.y = face;
      sc.rotation.z = sp > 0 ? 0.05 * sp : 0;
    }

    // ---- package: packed, slides to pickup, hops onto the scooter, rides, hops to the door
    const p = pack.current;
    if (p) {
      const { pos, carrier, door } = v;
      carrier.set(sx + (face > Math.PI / 2 ? 0.56 : -0.56), GROUND + 0.98, 1.15);
      pos.set(-2.9, GROUND + 0.77, 0.2);
      let scale = t < 0.5 ? ease(seg(t, 0, 0.5)) : 1;
      if (t >= 3.4 && t < 5.0) pos.x = lerp(-2.9, -1.75, ease(seg(t, 3.4, 5.0)));
      else if (t >= 5.0 && t < 6.0) {
        const k = ease(seg(t, 5.0, 6.0));
        pos.set(lerp(-1.75, carrier.x, k), lerp(GROUND + 0.77, carrier.y, k) + Math.sin(k * Math.PI) * 0.9, lerp(0.2, carrier.z, k));
      } else if (t >= 6 && t < 11) pos.copy(carrier);
      else if (t >= 11 && t < 12.1) {
        const k = ease(seg(t, 11, 12.1));
        pos.set(lerp(carrier.x, door.x, k), lerp(carrier.y, door.y, k) + Math.sin(k * Math.PI) * 1.1, lerp(carrier.z, door.z, k));
      } else if (t >= 12.1) { pos.copy(door); scale = 1 - ease(seg(t, 14.2, 15)); }
      p.position.copy(pos);
      p.scale.setScalar(Math.max(0.001, scale * 0.75));
      p.rotation.y = t >= 11 && t < 12.1 ? ease(seg(t, 11, 12.1)) * Math.PI * 2 : 0;
      const open = 1.9 * (1 - ease(seg(t, 2.6, 3.2)));
      if (flapL.current) flapL.current.rotation.z = open;
      if (flapR.current) flapR.current.rotation.z = -open;
      if (tape.current) tape.current.visible = t > 3.2;
    }

    // ---- groceries hover over the box, then drop in one after another
    items.forEach((r, i) => {
      const g = r.current;
      if (!g) return;
      const t0 = 0.6 + i * 0.65, k = ease(seg(t, t0, t0 + 0.5));
      const bob = Math.sin(T * 3 + i * 2) * 0.08;
      g.position.set(lerp(-2.9 + (i - 1) * 0.6, -2.9, k), lerp(GROUND + 2.2, GROUND + 0.9, k) + (k < 1 ? bob * (1 - k) : 0), 0.2);
      g.rotation.y = T * 2 + i;
      g.scale.setScalar(t < 0.3 ? Math.max(0.001, ease(seg(t, 0, 0.3))) : k >= 1 ? 0.001 : 1 - k * 0.4);
    });

    // ---- the house jumps for joy, confetti bursts
    const hg = house.current;
    if (hg) {
      const k = seg(t, 12.1, 13.2);
      hg.position.y = Math.sin(k * Math.PI) * 0.35;
      hg.scale.set(1 + Math.sin(k * Math.PI * 2) * 0.05, 1 - Math.sin(k * Math.PI * 2) * 0.06, 1);
    }
    conf.current?.children.forEach((m, i) => {
      const c = CONF[i], tau = t - 12.2;
      m.visible = tau > 0 && tau < 1.8;
      if (m.visible) {
        m.position.set(3.9 + Math.cos(c.a) * c.v * tau * 0.8, GROUND + 2.2 + Math.sin(c.a) * c.v * tau * 0.6 + 1.6 * tau - 2.6 * tau * tau, -0.1 + Math.sin(c.a * 3) * 0.8);
        m.rotation.set(tau * 6 + i, tau * 5, 0);
      }
    });
  });

  return (
    <>
      <Ground ramp={ramp} />
      <Neighbourhood ramp={ramp} />
      <Traffic ramp={ramp} />
      <Store ramp={ramp} />
      <House ramp={ramp} refGroup={house} />
      <Conveyor ramp={ramp} />
      <group ref={i0}><Milk ramp={ramp} /></group>
      <group ref={i1}><Tomato ramp={ramp} /></group>
      <group ref={i2}><Banana ramp={ramp} /></group>

      <group ref={pack}>
        <Toon geo={G.box} color={C.brown} ramp={ramp} scale={[1, 0.7, 0.8]} />
        <group ref={flapL} position={[-0.5, 0.35, 0]}><Toon geo={G.box} color={C.crust} ramp={ramp} position={[0.25, 0, 0]} scale={[0.5, 0.05, 0.8]} /></group>
        <group ref={flapR} position={[0.5, 0.35, 0]}><Toon geo={G.box} color={C.crust} ramp={ramp} position={[-0.25, 0, 0]} scale={[0.5, 0.05, 0.8]} /></group>
        <mesh ref={tape} position={[0, 0.38, 0]} scale={[0.18, 0.03, 0.84]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color={C.brand} /></mesh>
        <mesh position={[0.2, 0, 0.405]} scale={[0.35, 0.25, 0.01]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color={C.cream} /></mesh>
      </group>

      <group ref={scooter}><Scooter ramp={ramp} speed={speed} /></group>

      <group ref={conf}>
        {CONF.map((c, i) => <mesh key={i} scale={[0.16, 0.16, 0.03]}><boxGeometry args={[1, 1, 1]} /><meshBasicMaterial color={c.c} /></mesh>)}
      </group>
    </>
  );
}

/** The diorama turns slightly toward the pointer, wherever it is on the page. */
function Lean({ children }: { children: ReactNode }) {
  const ref = useRef<THREE.Group>(null);
  const ptr = useRef({ x: 0, y: 0 });
  useEffect(() => {
    const move = (e: PointerEvent) => { ptr.current.x = (e.clientX / window.innerWidth) * 2 - 1; ptr.current.y = (e.clientY / window.innerHeight) * 2 - 1; };
    window.addEventListener("pointermove", move, { passive: true });
    return () => window.removeEventListener("pointermove", move);
  }, []);
  useFrame(() => {
    const g = ref.current;
    if (!g) return;
    g.rotation.y = lerp(g.rotation.y, -0.1 + ptr.current.x * 0.15, 0.05);
    g.rotation.x = lerp(g.rotation.x, 0.1 + ptr.current.y * 0.06, 0.05);
  });
  return <group ref={ref}>{children}</group>;
}

const CAM_Z = 13.5, FOV = 40;
/**
 * Places the diorama for the screen shape: on wide screens it sits right of the headline and
 * fills the lower part of the screen; on tall screens it sits centred at the bottom, under the text.
 */
function Fit({ children }: { children: ReactNode }) {
  const { size } = useThree();
  const aspect = size.width / Math.max(1, size.height);
  const halfH = Math.tan(THREE.MathUtils.degToRad(FOV / 2)) * CAM_Z, halfW = halfH * aspect;
  const W = 10; // store to house, in scene units
  let scale: number, x: number, y: number;
  if (aspect >= 1.15) {
    scale = Math.min(1.15, (halfW * 1.1) / W);
    x = halfW * 0.4;
    y = -halfH * 0.68 + 1.8 * scale;
  } else {
    scale = Math.min(1, (halfW * 1.9) / W);
    x = 0;
    y = -halfH + 1.9 + 1.8 * scale;
  }
  return <group position={[x, y, 0]} scale={scale}>{children}</group>;
}

/** Puffy clouds drifting across the whole sky; dim blue at night. */
const cloudMaterial = new THREE.MeshBasicMaterial({ color: "#fbfcfe", toneMapped: false });
function Clouds() {
  const ref = useRef<THREE.Group>(null);
  const clouds = useMemo(() => [[-14, 6.4, -10, 1.2, 0.25], [-4, 7.4, -12, 1.5, 0.18], [6, 6.2, -10, 1.0, 0.3], [14, 7.2, -12, 1.6, 0.15], [22, 6.0, -10, 1.0, 0.22]], []);
  useFrame((_, dt) => {
    cloudMaterial.color.set(document.documentElement.classList.contains("dark") ? "#414d78" : "#fbfcfe");
    ref.current?.children.forEach((c, i) => {
      c.position.x += dt * clouds[i][4];
      if (c.position.x > 26) c.position.x = -26;
    });
  });
  return (
    <group ref={ref}>
      {clouds.map(([x, y, z, s], i) => (
        <group key={i} position={[x, y, z]} scale={s}>
          <mesh geometry={G.sphere} material={cloudMaterial} scale={[1, 0.7, 0.7]} />
          <mesh geometry={G.sphere} material={cloudMaterial} position={[0.9, -0.15, 0]} scale={[0.75, 0.55, 0.6]} />
          <mesh geometry={G.sphere} material={cloudMaterial} position={[-0.85, -0.2, 0]} scale={[0.65, 0.45, 0.55]} />
        </group>
      ))}
    </group>
  );
}

export default function PlayScene({ paused = false, onStage }: { paused?: boolean; onStage?: (n: number) => void }) {
  const ramp = useToonRamp();
  return (
    <Canvas frameloop={paused ? "never" : "always"} dpr={[1, 2]} camera={{ position: [0, 0, CAM_Z], fov: FOV }} gl={{ alpha: true, antialias: true }}>
      <ambientLight intensity={0.6} />
      <directionalLight position={[-3, 7, 6]} intensity={3} />
      <Clouds />
      <Fit>
        <Lean><Story ramp={ramp} onStage={onStage} /></Lean>
      </Fit>
    </Canvas>
  );
}
