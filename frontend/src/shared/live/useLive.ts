// Live connection hook: WebSocket with reconnect (capped backoff + jitter), auth message,
// and the subscribe -> buffer -> snapshot -> apply-newer protocol from merge.ts.
import { useEffect, useRef, useState } from "react";
import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import type { Role } from "../api/types";
import { getSession, refreshIfNeeded } from "../auth/session";
import { LiveMerger, type EntityVersion, type LiveEvent } from "./merge";

export type LiveStatus = "connecting" | "live" | "reconnecting" | "offline";

export interface UseLiveOptions {
  role: Role;
  enabled: boolean;
  /** Queries that form this screen's snapshot. They are refetched after (re)connecting. */
  snapshotKeys: QueryKey[];
  /** Pull entity versions out of the freshly fetched snapshot data. */
  versionsFrom: (get: (key: QueryKey) => unknown) => EntityVersion[];
  /** Which queries an applied event should refresh. Defaults to all snapshot keys. */
  invalidate?: (ev: LiveEvent) => QueryKey[];
  onEvent?: (ev: LiveEvent) => void;
}

export function useLive(opts: UseLiveOptions): { status: LiveStatus; redis: string } {
  const qc = useQueryClient();
  const [status, setStatus] = useState<LiveStatus>("connecting");
  const [redis, setRedis] = useState("unknown");
  const optsRef = useRef(opts);
  optsRef.current = opts;

  useEffect(() => {
    if (!opts.enabled) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;
    let flushTimer: ReturnType<typeof setTimeout> | undefined;
    const pending = new Map<string, QueryKey>();
    const merger = new LiveMerger();
    let runId: string | null | undefined; // live replay: never mix two runs on one screen

    const flush = () => {
      flushTimer = undefined;
      for (const k of pending.values()) qc.invalidateQueries({ queryKey: k });
      pending.clear();
    };
    const apply = (ev: LiveEvent) => {
      const o = optsRef.current;
      for (const k of o.invalidate ? o.invalidate(ev) : o.snapshotKeys) pending.set(JSON.stringify(k), k);
      if (!flushTimer) flushTimer = setTimeout(flush, 120);
      o.onEvent?.(ev);
    };

    const snapshot = async () => {
      const o = optsRef.current;
      await Promise.all(o.snapshotKeys.map((k) => qc.refetchQueries({ queryKey: k, exact: true })));
      const versions = o.versionsFrom((k) => qc.getQueryData(k));
      for (const ev of merger.applySnapshot(versions)) apply(ev);
    };

    const connect = async () => {
      if (closed) return;
      await refreshIfNeeded(optsRef.current.role);
      const s = getSession(optsRef.current.role);
      if (!s) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      merger.startBuffering(); // subscribe first, buffer until the snapshot is applied
      ws.onopen = () => ws?.send(JSON.stringify({ type: "auth", token: s.token }));
      ws.onmessage = (m) => {
        let msg: { type: string; event?: LiveEvent; redis?: string; run_id?: string | null };
        try {
          msg = JSON.parse(m.data);
        } catch {
          return;
        }
        if ((msg.type === "ready" || msg.type === "status") && msg.run_id !== undefined && msg.run_id !== runId) {
          const changed = runId !== undefined;
          runId = msg.run_id;
          if (changed) {
            merger.startBuffering(); // a new run: drop every cached view and take a fresh snapshot
            qc.invalidateQueries();
            snapshot().catch(() => undefined);
          }
        }
        if (msg.type === "ready") {
          attempt = 0;
          setRedis(msg.redis ?? "unknown");
          snapshot()
            .then(() => setStatus("live"))
            .catch(() => setStatus("reconnecting"));
        } else if (msg.type === "event" && msg.event) {
          const ev = merger.push(msg.event);
          if (ev) apply(ev);
        } else if (msg.type === "status") {
          setRedis(msg.redis ?? "unknown");
          if (msg.redis === "up") snapshot().catch(() => undefined); // events may have been missed
        }
      };
      ws.onclose = () => {
        clearInterval(ping);
        if (closed) return;
        setStatus(attempt > 4 ? "offline" : "reconnecting");
        const delay = Math.min(15_000, 500 * 2 ** attempt++) * (0.5 + Math.random() / 2);
        timer = setTimeout(connect, delay);
      };
      ws.onerror = () => ws?.close();
      ping = setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send('{"type":"ping"}'), 20_000);
    };

    setStatus("connecting");
    connect();
    return () => {
      closed = true;
      clearTimeout(timer);
      clearTimeout(flushTimer);
      clearInterval(ping);
      ws?.close();
    };
  }, [opts.enabled, opts.role, qc]);

  return { status, redis };
}
