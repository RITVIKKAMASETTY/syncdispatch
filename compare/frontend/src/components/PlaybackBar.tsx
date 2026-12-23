import { MonitorSmartphone, Pause, Play, RotateCcw, SkipForward } from "lucide-react";
import type { Playback } from "../lib/playback";
import { clock } from "../lib/format";

export default function PlaybackBar({ pb, dark = true, onNext, speeds = [1, 5, 10, 30, 60] }: {
  pb: Playback; dark?: boolean; onNext?: () => void; speeds?: number[];
}) {
  const base = dark ? "bg-panel2 text-white border-line" : "bg-white text-neutral-900 border-neutral-200";
  const pct = ((pb.t - pb.start) / Math.max(1, pb.end - pb.start)) * 100;
  return (
    <div className={`flex flex-wrap items-center gap-x-3 gap-y-2 rounded-[22px] border px-3 py-2 sm:flex-nowrap sm:rounded-full ${base}`}>
      <button className="grid h-9 w-9 place-items-center rounded-full bg-hs text-black" onClick={() => {
        if (!pb.playing && pb.t >= pb.end) pb.seek(pb.start);
        pb.setPlaying(!pb.playing);
      }} title={pb.playing ? "Pause" : "Play"}>
        {pb.playing ? <Pause size={16} /> : <Play size={16} />}
      </button>
      {onNext && (
        <button className="flex items-center gap-1 rounded-full border border-current/20 px-3 py-1.5 text-xs font-semibold" onClick={onNext} title="Jump to the next stage">
          <SkipForward size={14} /> Next stage
        </button>
      )}
      <button className="grid h-8 w-8 place-items-center rounded-full opacity-70 hover:opacity-100" onClick={() => { pb.setPlaying(false); pb.seek(pb.start); }} title="Back to the start">
        <RotateCcw size={15} />
      </button>
      <span className="num w-[70px] text-sm font-semibold">{clock(pb.t)}</span>
      <input type="range" min={pb.start} max={pb.end} step={1} value={pb.t} onChange={(e) => pb.seek(+e.target.value)}
        className="h-1 min-w-[120px] flex-1 accent-[#3be0ff]" style={{ background: `linear-gradient(90deg,#3be0ff ${pct}%,#444 ${pct}%)` }} />
      {pb.toggleSync && (
        <button onClick={pb.toggleSync} title="Share one clock with every screen open on this run (WebSocket + Redis)"
          className={`flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold ${pb.sync ? "bg-hs text-black" : "border border-current/20 opacity-70 hover:opacity-100"}`}>
          <MonitorSmartphone size={14} /> {pb.sync ? `Synced · ${pb.viewers} screen${pb.viewers === 1 ? "" : "s"}` : "Sync screens"}
        </button>
      )}
      <div className="flex gap-1">
        {speeds.map((s) => (
          <button key={s} onClick={() => pb.setSpeed(s)}
            className={`rounded-full px-2.5 py-1 text-xs font-semibold ${pb.speed === s ? "bg-white text-black" : "opacity-60 hover:opacity-100"}`}>{s}x</button>
        ))}
      </div>
    </div>
  );
}
