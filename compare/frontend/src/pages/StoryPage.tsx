import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ArrowLeft } from "lucide-react";
import { api, type Condition, type ConditionCase } from "../api";
import Loading from "../components/Loading";
import StoryPlayer, { buildStory, SceneFrame } from "../components/Story";

const CASES: ConditionCase[] = ["rush", "rain", "riders", "stockout"];
const NAMES: Record<string, string> = { rush: "Rush hour", rain: "Heavy rain", riders: "Rider shortage", stockout: "Stock-out" };

/**
 * Full-screen story for presenting, and the source of the exported images and videos:
 *   /story/riders            plays with controls
 *   /story/riders?rec=1      plays once, no controls (video recording)
 *   /story/riders?strip=1    the 4 scenes as stills in a 2 x 2 grid (comic-strip image)
 */
export default function StoryPage() {
  const { kase = "riders" } = useParams();
  const [q] = useSearchParams();
  const seed = Number(q.get("seed") ?? 42);
  const [c, setC] = useState<Condition | null>(null);
  const [error, setError] = useState<string | null>(null);
  const valid = CASES.includes(kase as ConditionCase);
  useEffect(() => {
    if (!valid) return;
    setC(null);
    api.condition(kase as ConditionCase, seed).then(setC).catch((e) => setError(String(e.message ?? e)));
  }, [kase, seed, valid]);
  if (!valid) return <Loading error={`No story for "${kase}". Try ${CASES.join(", ")}.`} />;
  if (!c) return <Loading error={error} />;
  const rec = q.has("rec"), strip = q.has("strip");

  if (strip) {
    const scenes = buildStory(c)!;
    return (
      <div id="story-strip" className="story-page dark-app min-h-full bg-ink p-6">
        <p className="mb-4 text-2xl font-semibold">{NAMES[kase]}: Traditional vs SyncDispatch</p>
        <div className="grid grid-cols-2 gap-5">
          {scenes.map((s, i) => <div key={i} className="card p-4"><SceneFrame scene={s} t={s.dur * (s.still ?? (s.tag === "Result" ? 0.95 : 0.82))} compact /></div>)}
        </div>
        <p className="mt-3 text-xs text-fg/50">Illustration of each system's rules; the numbers are from one simulated day (seed {c.seed}) on real Bengaluru roads, the same orders for both systems.</p>
      </div>
    );
  }

  return (
    <div className="story-page dark-app flex min-h-full flex-col bg-ink">
      {!rec && (
        <div className="flex flex-wrap items-center gap-2 px-6 pt-4">
          <Link to="/conditions" className="flex items-center gap-1 text-sm text-fg/60 hover:text-fg"><ArrowLeft size={15} />Back</Link>
          <div className="ml-auto flex gap-1 rounded-full border border-line p-1 text-sm">
            {CASES.map((k) => <Link key={k} to={`/story/${k}`} className={`rounded-full px-3 py-1 ${k === kase ? "bg-fg text-panel" : "text-fg/70 hover:text-fg"}`}>{NAMES[k]}</Link>)}
          </div>
        </div>
      )}
      <div className="mx-auto w-full max-w-[1280px] flex-1 px-6 py-4">
        <StoryPlayer c={c} bare={rec} onDone={() => { (window as unknown as { storyDone?: boolean }).storyDone = true; }} />
        <p className="mt-3 text-xs text-fg/45">Illustration of each system's rules; the numbers are from one simulated day on real Bengaluru roads, the same orders for both systems.</p>
      </div>
    </div>
  );
}
