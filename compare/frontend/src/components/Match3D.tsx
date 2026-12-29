import { useEffect, useMemo, useRef, useState } from "react";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { SHAPE } from "./City3D";
import { useDark } from "./Store3D";
import { BOARD, type Board, type P } from "../lib/lab";
import { HS, TR, YOU } from "../theme";

const box = new THREE.BoxGeometry(1, 1, 1);
export type Show = "one" | "all" | "both";

/** A glowing arc from a rider to an order, with a bead travelling along it. */
function Arc({ from, to, color, high, i }: { from: P; to: P; color: string; high: number; i: number }) {
  const bead = useRef<THREE.Mesh>(null);
  const curve = useMemo(() => {
    const d = Math.hypot(from[0] - to[0], from[1] - to[1]);
    return new THREE.QuadraticBezierCurve3(new THREE.Vector3(from[0], 1.1, from[1]), new THREE.Vector3((from[0] + to[0]) / 2, 1.2 + d * high, (from[1] + to[1]) / 2), new THREE.Vector3(to[0], 1.0, to[1]));
  }, [from, to, high]);
  const geo = useMemo(() => new THREE.TubeGeometry(curve, 28, 0.07, 8), [curve]);
  useEffect(() => () => geo.dispose(), [geo]);
  useFrame(({ clock }) => { bead.current?.position.copy(curve.getPoint((clock.elapsedTime * 0.5 + i * 0.17) % 1)); });
  return (
    <>
      <mesh geometry={geo}><meshBasicMaterial color={color} toneMapped={false} transparent opacity={0.9} /></mesh>
      <mesh ref={bead}><sphereGeometry args={[0.17, 12, 10]} /><meshBasicMaterial color={color} toneMapped={false} /></mesh>
    </>
  );
}

function Blocks({ board, dark }: { board: Board; dark: boolean }) {
  const ref = useRef<THREE.InstancedMesh>(null);
  const spots = useMemo(() => { let s = 3; const r = () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646, o: [number, number, number][] = []; for (let x = -10; x <= 10; x += 2) for (let z = -6; z <= 6; z += 2) if (r() < 0.62) o.push([x + (r() - 0.5) * 0.4, z + (r() - 0.5) * 0.4, 0.35 + r() * 0.9]); return o; }, []);
  useFrame(() => {   // houses sink out of the way of riders and orders
    const m = ref.current; if (!m) return;
    spots.forEach(([x, z, h], i) => {
      const near = [...board.riders, ...board.orders].some((p) => Math.hypot(p[0] - x, p[1] - z) < 1.35), k = near ? 0.05 : h;
      dummy.position.set(x, k / 2, z); dummy.scale.set(1.05, k, 1.05); dummy.updateMatrix(); m.setMatrixAt(i, dummy.matrix);
    });
    m.instanceMatrix.needsUpdate = true;
  });
  return <instancedMesh ref={ref} args={[box, undefined, spots.length]} castShadow receiveShadow frustumCulled={false}><meshStandardMaterial color={dark ? "#333c52" : "#e6e9ee"} roughness={0.9} /></instancedMesh>;
}
const dummy = new THREE.Object3D();

type Drag = { kind: "riders" | "orders"; i: number };
function Scene({ board, one, all, show, onMove }: { board: Board; one: number[]; all: number[]; show: Show; onMove: (kind: Drag["kind"], i: number, p: P) => void }) {
  const dark = useDark(), [drag, setDrag] = useState<Drag | null>(null);
  const { camera, size, gl } = useThree();
  useFrame(() => { const far = Math.max(1, 1.5 / (size.width / size.height)); camera.position.set(0, 15.5 * far, 14 * far); camera.lookAt(0, 0, 0.6); });
  useEffect(() => { const up = () => { setDrag(null); gl.domElement.style.cursor = ""; }; addEventListener("pointerup", up); addEventListener("pointercancel", up); return () => { removeEventListener("pointerup", up); removeEventListener("pointercancel", up); }; }, [gl]);
  const grab = (d: Drag) => ({
    onPointerDown: (e: { stopPropagation: () => void }) => { e.stopPropagation(); setDrag(d); gl.domElement.style.cursor = "grabbing"; },
    onPointerOver: () => { if (!drag) gl.domElement.style.cursor = "grab"; }, onPointerOut: () => { if (!drag) gl.domElement.style.cursor = ""; },
  });
  const lim = (v: number, m: number) => Math.max(-m, Math.min(m, v));
  return (
    <>
      <hemisphereLight args={["#ffffff", dark ? "#39435f" : "#c4cad4", dark ? 1 : 1.9]} />
      <directionalLight position={[-8, 18, 8]} intensity={dark ? 1.3 : 2.2} castShadow shadow-mapSize={[1024, 1024]} shadow-normalBias={0.04}><orthographicCamera attach="shadow-camera" args={[-14, 14, 14, -14, 1, 50]} /></directionalLight>
      <mesh position={[0, -0.2, 0]} scale={[BOARD.w + 2, 0.4, BOARD.d + 2]} geometry={box} receiveShadow><meshStandardMaterial color={dark ? "#1f2534" : "#f3f5f8"} /></mesh>
      <gridHelper args={[24, 12, dark ? "#3a4358" : "#d3d8e0", dark ? "#2c3446" : "#dfe3e9"]} position={[0, 0.012, 0]} scale={[1, 1, 16 / 24]} />
      {/* catches the pointer while a piece is being dragged */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} visible={false} onPointerMove={(e) => { if (drag) onMove(drag.kind, drag.i, [lim(e.point.x, BOARD.w / 2 - 0.6), lim(e.point.z, BOARD.d / 2 - 0.6)]); }}><planeGeometry args={[90, 90]} /></mesh>
      <Blocks board={board} dark={dark} />
      {board.riders.map(([x, z], i) => (
        <group key={i} position={[x, 0.02, z]} rotation={[0, i * 0.9, 0]} scale={1.15} {...grab({ kind: "riders", i })}>
          <mesh geometry={SHAPE.scooter} castShadow><meshStandardMaterial color={HS} roughness={0.5} /></mesh>
          <mesh geometry={SHAPE.scooterDark} castShadow><meshStandardMaterial color="#222a38" /></mesh>
          <mesh position={[0, 0.8, 0]}><sphereGeometry args={[1.15, 10, 8]} /><meshBasicMaterial transparent opacity={0} depthWrite={false} /></mesh>
        </group>
      ))}
      {board.orders.map(([x, z], i) => (
        <group key={i} position={[x, 0, z]} {...grab({ kind: "orders", i })}>
          <mesh geometry={box} position={[0, 0.42, 0]} scale={[0.85, 0.84, 0.6]} castShadow><meshStandardMaterial color={YOU} /></mesh>
          <mesh position={[0, 0.9, 0]}><torusGeometry args={[0.2, 0.045, 8, 20, Math.PI]} /><meshStandardMaterial color={YOU} /></mesh>
          <mesh position={[0, 0.6, 0]}><sphereGeometry args={[1.05, 10, 8]} /><meshBasicMaterial transparent opacity={0} depthWrite={false} /></mesh>
        </group>
      ))}
      {show !== "all" && one.map((r, i) => <Arc key={`o${i}`} i={i} from={board.riders[r]} to={board.orders[i]} color={TR} high={show === "both" ? 0.55 : 0.3} />)}
      {show !== "one" && all.map((r, i) => <Arc key={`a${i}`} i={i} from={board.riders[r]} to={board.orders[i]} color={HS} high={0.25} />)}
    </>
  );
}

export default function Match3D(props: Parameters<typeof Scene>[0]) {
  return (
    <Canvas shadows dpr={[1, 1.75]} camera={{ fov: 40, near: 0.5, far: 120, position: [0, 15, 14] }} style={{ touchAction: "none" }} role="img" aria-label="3D board: scooters are free riders, violet bags are waiting orders, arcs show who takes which">
      <Scene {...props} />
    </Canvas>
  );
}
