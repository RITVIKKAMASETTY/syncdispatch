import { useEffect, useRef, useState } from "react";

/**
 * Where the shared-clock WebSocket lives. Hosted on Vercel, /api/* is forwarded to the laptop's
 * tunnel but WebSockets cannot be, so /api/_backend names the tunnel to connect to directly.
 * Locally that route does not exist and the page's own host is used.
 */
let wsBasePromise: Promise<string> | null = null;
function wsBase(): Promise<string> {
  const here = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}`;
  wsBasePromise ??= fetch("/api/_backend")
    .then((r) => (r.ok ? r.json() : null))
    .then((d: { url?: string } | null) => (d?.url ? d.url.replace(/^http/, "ws") : here))
    .catch(() => here);
  return wsBasePromise;
}

interface Shared { t: number; wall: number; playing: boolean; speed: number; skew: number }

/**
 * Simulation clock: advances sim-seconds at `speed` x real time, ~12 UI updates/s.
 * With `syncRunId` and sync on, the clock is shared with every other screen on the
 * same run through the backend WebSocket (Redis pub/sub behind it).
 */
export function usePlayback(start: number, end: number, initialSpeed = 10, syncRunId?: string) {
  const [t, setT] = useState(start);
  const [playing, setPlayingLocal] = useState(false);
  const [speed, setSpeedLocal] = useState(initialSpeed);
  const [sync, setSync] = useState(false);
  const [viewers, setViewers] = useState(0);
  const [syncBackend, setSyncBackend] = useState<string | null>(null);
  const [version, setVersion] = useState(0);   // bumps on every shared-state message
  const ref = useRef({ t: start, last: 0, emitted: 0 });
  const shared = useRef<Shared | null>(null);
  const ws = useRef<WebSocket | null>(null);
  const startRef = useRef(start), endRef = useRef(end);
  startRef.current = start; endRef.current = end;

  useEffect(() => { ref.current.t = start; setT(start); }, [start]);

  function sharedT() {
    const s = shared.current!;
    const serverNow = Date.now() / 1000 + s.skew;
    return s.playing ? s.t + (serverNow - s.wall) * s.speed : s.t;
  }

  // shared session
  useEffect(() => {
    if (!sync || !syncRunId) return;
    let sock: WebSocket | null = null, cancelled = false;
    wsBase().then((base) => {
      if (cancelled) return;
      const s = new WebSocket(`${base}/api/ws/runs/${syncRunId}`);
      sock = s;
      ws.current = s;
      s.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.type === "viewers") setViewers(m.n);
        if (m.type === "state") {
          if (m.backend) setSyncBackend(m.backend);
          shared.current = { t: m.t, wall: m.wall, playing: m.playing, speed: m.speed, skew: m.now - Date.now() / 1000 };
          const c = Math.max(startRef.current, Math.min(endRef.current, sharedT()));
          ref.current.t = c;
          setT(c);
          setPlayingLocal(m.playing);
          setSpeedLocal(m.speed);
          setVersion((v) => v + 1);
        }
      };
      s.onclose = () => { if (ws.current === s) { ws.current = null; } };
    });
    return () => { cancelled = true; sock?.close(); ws.current = null; shared.current = null; setViewers(0); };
  }, [sync, syncRunId]);


  useEffect(() => {
    if (sync ? !shared.current?.playing : !playing) return;
    let raf = 0;
    ref.current.last = performance.now();
    const loop = (now: number) => {
      if (sync && shared.current) {
        ref.current.t = Math.max(start, Math.min(end, sharedT()));
      } else {
        const dt = (now - ref.current.last) / 1000;
        ref.current.t = Math.min(end, ref.current.t + dt * speed);
      }
      ref.current.last = now;
      if (now - ref.current.emitted > 80) { ref.current.emitted = now; setT(ref.current.t); }
      if (!sync && ref.current.t >= end) { setT(end); setPlayingLocal(false); return; }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playing, speed, end, start, sync, version]);

  const send = (msg: object) => { if (ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify(msg)); };

  const setPlaying = (v: boolean) => {
    if (sync) send({ action: v ? "play" : "pause" });
    else setPlayingLocal(v);
  };
  const setSpeed = (v: number) => {
    if (sync) send({ action: "speed", speed: v });
    else setSpeedLocal(v);
  };
  const seek = (v: number) => {
    const c = Math.max(start, Math.min(end, v));
    if (sync) send({ action: "seek", t: c });
    ref.current.t = c;
    setT(c);
  };
  const toggleSync = syncRunId ? () => {
    if (!sync) {
      // the first screen to join hands its current position to the session if the session is fresh
      setSync(true);
    } else {
      setSync(false);
      setPlayingLocal(false);
    }
  } : undefined;

  return { t, playing, setPlaying, speed, setSpeed, seek, start, end, sync, toggleSync, viewers, syncBackend };
}
export type Playback = ReturnType<typeof usePlayback>;
