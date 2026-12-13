import { useEffect, useState } from "react";
import { loadRun } from "../api";
import type { Run } from "../types";

export function useRun(id: string | undefined) {
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!id) return;
    setRun(null); setError(null);
    loadRun(id).then(setRun).catch((e) => setError(String(e.message ?? e)));
  }, [id]);
  return { run, error };
}
