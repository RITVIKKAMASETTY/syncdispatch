import { useMemo, useRef } from "react";
import { Link } from "react-router";
import { Canvas, useFrame } from "@react-three/fiber";
import type * as THREE from "three";
import DarkNav from "../components/DarkNav";
import Safe3D from "../components/Safe3D";
import { SHAPE } from "../components/City3D";
import { useDark } from "../components/Store3D";
import { reducedMotion } from "../lib/motion";
import { HS } from "../theme";

/** A rider going round and round a block that isn't there. */
function Lost() {
  const rider = useRef<THREE.Group>(null), dark = useDark(), still = useMemo(reducedMotion, []);
  useFrame(({ clock, camera }) => {
    camera.lookAt(0, 0.4, 0);
    const a = still ? 0.6 : clock.elapsedTime * 0.8;
    rider.current?.position.set(Math.cos(a) * 3.4, 0.05, Math.sin(a) * 3.4); if (rider.current) rider.current.rotation.y = -a - Math.PI / 2;
  });
  const tower = dark ? "#3a4560" : "#dfe4ec";
  return (
    <>
      <hemisphereLight args={["#fff", dark ? "#39435f" : "#c4cad4", dark ? 1.1 : 2]} /><directionalLight position={[4, 9, 5]} intensity={2} castShadow />
      <mesh position={[0, -0.2, 0]} receiveShadow><cylinderGeometry args={[4.9, 4.9, 0.4, 64]} /><meshStandardMaterial color={dark ? "#242a38" : "#f1f3f6"} /></mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.02, 0]}><ringGeometry args={[2.75, 4.05, 64]} /><meshStandardMaterial color={dark ? "#4a5470" : "#b9c1ce"} /></mesh>
      {[[-1, 0, 1.6], [0.2, -0.9, 2.5], [1, 0.4, 1.2], [-0.2, 0.9, 0.9]].map(([x, z, h]) => <mesh key={h} position={[x, h / 2, z]} castShadow><boxGeometry args={[0.95, h, 0.95]} /><meshStandardMaterial color={tower} /></mesh>)}
      <group ref={rider} scale={0.95}>
        <mesh geometry={SHAPE.scooter} castShadow><meshStandardMaterial color={HS} /></mesh><mesh geometry={SHAPE.scooterDark} castShadow><meshStandardMaterial color="#222a38" /></mesh>
      </group>
    </>
  );
}

function Page({ title, text }: { title: string; text: string }) {
  return (
    <div className="dark-app min-h-full pb-12">
      <DarkNav />
      <main className="mx-auto flex max-w-2xl flex-col items-center px-5 text-center">
        <Safe3D className="h-[320px] w-full sm:h-[400px]"><Canvas shadows dpr={[1, 1.75]} camera={{ fov: 34, position: [0, 9, 12] }} aria-hidden="true"><Lost /></Canvas></Safe3D>
        <h1 className="mt-4 text-4xl font-semibold">{title}</h1>
        <p className="mt-3 text-fg/60">{text}</p>
        <div className="mt-6 flex flex-wrap justify-center gap-2">
          <Link to="/" className="btn-soft !border-hs !bg-hs !text-white hover:!bg-hs-dim">Back to base</Link>
        </div>
      </main>
    </div>
  );
}
export default function NotFound() { return <Page title="Our rider can't find this address." text="Even the best route needs somewhere to go. This page doesn't exist, or it has moved." />; }
