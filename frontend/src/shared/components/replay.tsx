// Step 7: side-by-side RECORDED SIMULATION REPLAY (operations). Baseline and final method from the same tape on one
// shared clock. KPIs show only values up to the current replay time (frames are cumulative from the event log).
import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import * as I from "./icons";
import { Button, Card, Chip, Empty, ErrorState, Loading } from "./ui";

type Frame = { t: number; attempts: number; delivered: number; on_time: number; late: number; refused: number;
  on_time_share: number | null; active_orders: number; riders_busy: number; store_queue: Record<string, number>;
  rain: string; shortage: string; rider_points: string[] };
type Side = { run: string; policy: string; scenario: string; seed: number; tape_sha256: string; frames: Frame[] };
type Pair = { label: string; tape_sha256: string; a: Side; b: Side; points: Record<string, [number, number]> };

const hhmm = (t: number) => `${String(Math.floor(t / 3600) % 24).padStart(2, "0")}:${String(Math.floor(t / 60) % 60).padStart(2, "0")}`;

export function ReplayTab() {
  const list = useQuery({ queryKey: ["ops", "replay", "pairs"], queryFn: () => api.get<any>("/ops/replay/pairs", "ops") });
  const [sel, setSel] = useState<number>(0);
  const p = list.data?.pairs?.[sel];
  const q = useQuery({ queryKey: ["ops", "replay", p?.a, p?.b], enabled: !!p,
    queryFn: () => api.get<Pair>(`/ops/replay?a=${encodeURIComponent(p.a)}&b=${encodeURIComponent(p.b)}`, "ops") });
  const [i, setI] = useState(0);
  const [play, setPlay] = useState(false);
  const [speed, setSpeed] = useState(4);
  const n = Math.min(q.data?.a.frames.length ?? 0, q.data?.b.frames.length ?? 0);
  useEffect(() => { setI(Math.max(0, Math.min(n - 1, 18 * 60))); setPlay(false); }, [q.data?.tape_sha256, n]);
  useEffect(() => {
    if (!play) return;
    const id = setInterval(() => setI((x) => (x + 1 >= n ? x : x + 1)), 1000 / speed);
    return () => clearInterval(id);
  }, [play, speed, n]);
  if (list.isPending) return <Loading label="Loading saved runs" />;
  if (list.isError) return <ErrorState error={list.error} onRetry={() => list.refetch()} />;
  if (!list.data.pairs.length) return <Empty title="No saved run pairs" icon={<I.Clock size={24} />}>Run a pair first: python3 scripts/judge.py --quick</Empty>;
  return (
    <div className="stack" data-testid="replay-tab">
      <div className="banner info small"><I.Clock size={16} /> <b>Recorded simulation replay</b> — not live. Both sides use the same recorded tape{q.data ? ` (${q.data.tape_sha256.slice(0, 12)})` : ""}.</div>
      <div className="row wrap" style={{ gap: 8 }}>
        <select className="select" value={sel} onChange={(e) => setSel(Number(e.target.value))} style={{ maxWidth: 360 }}>
          {list.data.pairs.map((x: any, k: number) => <option key={k} value={k}>{x.scenario} seed {x.seed}: baseline vs {x.policy_b}</option>)}
        </select>
        <Button size="sm" onClick={() => setPlay(!play)} data-testid="replay-play">{play ? "Pause" : "Play"}</Button>
        <select className="select" value={speed} onChange={(e) => setSpeed(Number(e.target.value))} style={{ width: 110 }}>
          {[1, 4, 10, 30].map((s) => <option key={s} value={s}>{s} min / s</option>)}
        </select>
        <input type="range" min={0} max={Math.max(0, n - 1)} value={i} onChange={(e) => setI(Number(e.target.value))} style={{ flex: 1, minWidth: 200 }} />
        <b className="mono">{n ? hhmm(q.data!.a.frames[i].t) : "--:--"}</b>
      </div>
      {q.isPending && <Loading label="Building replay frames" />}
      {q.isError && <ErrorState error={q.error} />}
      {q.data && n > 0 && (
        <div className="ops-grid">
          <SideView side={q.data.a} f={q.data.a.frames[i]} pts={q.data.points} title="Baseline" />
          <SideView side={q.data.b} f={q.data.b.frames[i]} pts={q.data.points} title={`Final method (${q.data.b.policy})`} />
        </div>
      )}
    </div>
  );
}

function SideView({ side, f, pts, title }: { side: Side; f: Frame; pts: Pair["points"]; title: string }) {
  const box = useMemo(() => {
    const v = Object.values(pts);
    const lat = v.map((x) => x[0]), lng = v.map((x) => x[1]);
    return { a: Math.min(...lat), b: Math.max(...lat), c: Math.min(...lng), d: Math.max(...lng) };
  }, [pts]);
  const xy = (p: [number, number]) => [((p[1] - box.c) / (box.d - box.c || 1)) * 300 + 10, (1 - (p[0] - box.a) / (box.b - box.a || 1)) * 220 + 10];
  return (
    <Card title={title} icon={<I.Map size={18} />} actions={<span className="tiny muted">{side.scenario} seed {side.seed}</span>}>
      <div className="row wrap" style={{ gap: 6 }}>
        <Chip>rain {f.rain.toLowerCase()}</Chip><Chip>riders {f.shortage.toLowerCase()}</Chip>
        <Chip tone="ok">on time {f.on_time_share === null ? "—" : `${(f.on_time_share * 100).toFixed(1)}%`}</Chip>
        <Chip>delivered {f.delivered}</Chip><Chip tone={f.late ? "warn" : ""}>late {f.late}</Chip>
        <Chip>active {f.active_orders}</Chip><Chip>riders busy {f.riders_busy}</Chip><Chip>refused {f.refused}</Chip>
      </div>
      <svg viewBox="0 0 320 240" style={{ width: "100%", background: "#f6f7fb", borderRadius: 8, marginTop: 8 }} aria-label="rider stops">
        {f.rider_points.map((p) => pts[p] ? (() => { const [x, y] = xy(pts[p]); return <circle key={p} cx={x} cy={y} r={2.2} fill="#5b5bd6" />; })() : null)}
      </svg>
      <p className="tiny muted">Store queue: {Object.entries(f.store_queue).map(([s, k]) => `${s} ${k}`).join(" · ") || "—"}. Dots: riders' current or next stop (no invented mid-road positions). Values up to {hhmm(f.t)} only.</p>
    </Card>
  );
}
