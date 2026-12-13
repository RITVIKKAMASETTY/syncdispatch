"""Shared playback sessions over WebSocket ("Sync screens").

Every screen watching a run can join its session: play, pause, seek and speed
changes from any screen reach all of them. Session state lives in Redis
(hash `hs:session:<run>`) and changes are broadcast on the pub/sub channel of the
same name, so several API processes stay in step. Without Redis it falls back to
one in-process session store.

Clients compute the clock locally from {t, wall, playing, speed}; the server only
sends a message when the state changes, not every tick.
"""
from __future__ import annotations

import asyncio
import json
import os
import time

from fastapi import WebSocket, WebSocketDisconnect

REDIS_URL = os.environ.get("HS_REDIS_URL", "redis://127.0.0.1:6391/0")

try:
    import redis.asyncio as aioredis
except ImportError:  # pragma: no cover
    aioredis = None


def _now() -> float:
    return time.time()


def current_t(st: dict) -> float:
    if st.get("playing"):
        return float(st["t"]) + (_now() - float(st["wall"])) * float(st["speed"])
    return float(st["t"])


def apply(st: dict, msg: dict) -> dict:
    """New session state after a control message."""
    t = current_t(st)
    st = dict(st)
    a = msg.get("action")
    if a == "play":
        st.update(t=t, wall=_now(), playing=True)
    elif a == "pause":
        st.update(t=t, wall=_now(), playing=False)
    elif a == "seek":
        st.update(t=float(msg["t"]), wall=_now())
    elif a == "speed":
        st.update(t=t, wall=_now(), speed=max(0.1, min(120.0, float(msg["speed"]))))
    return st


class Hub:
    def __init__(self):
        self.redis = None
        self.local: dict[str, dict] = {}
        self.sockets: dict[str, set[WebSocket]] = {}
        self.listeners: dict[str, asyncio.Task] = {}

    async def connect_redis(self):
        if aioredis is None or not REDIS_URL:
            return
        try:
            r = aioredis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=1)
            await r.ping()
            self.redis = r
        except Exception:
            self.redis = None

    @property
    def backend(self) -> str:
        return "redis" if self.redis else "memory"

    async def get(self, run_id: str) -> dict:
        default = {"t": 0.0, "wall": _now(), "playing": False, "speed": 10.0}
        if self.redis:
            raw = await self.redis.get(f"hs:session:{run_id}")
            return json.loads(raw) if raw else default
        return self.local.get(run_id, default)

    async def put(self, run_id: str, st: dict):
        if self.redis:
            await self.redis.set(f"hs:session:{run_id}", json.dumps(st), ex=24 * 3600)
            await self.redis.publish(f"hs:session:{run_id}", json.dumps({"type": "state", **st, "now": _now()}))
        else:
            self.local[run_id] = st
            await self._fanout(run_id, {"type": "state", **st, "now": _now()})

    async def viewers(self, run_id: str, delta: int) -> int:
        if self.redis:
            n = await self.redis.hincrby("hs:viewers", run_id, delta)
            await self.redis.publish(f"hs:session:{run_id}", json.dumps({"type": "viewers", "n": n}))
            return n
        n = len(self.sockets.get(run_id, ()))
        await self._fanout(run_id, {"type": "viewers", "n": n})
        return n

    async def _fanout(self, run_id: str, msg: dict):
        dead = []
        for ws in list(self.sockets.get(run_id, ())):
            try:
                await ws.send_json(msg)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets[run_id].discard(ws)

    async def _listen(self, run_id: str):
        """One Redis subscription per run per process, fanned out to local sockets."""
        ps = self.redis.pubsub()
        await ps.subscribe(f"hs:session:{run_id}")
        try:
            async for m in ps.listen():
                if m.get("type") == "message":
                    await self._fanout(run_id, json.loads(m["data"]))
        finally:
            await ps.unsubscribe()

    async def serve(self, ws: WebSocket, run_id: str):
        await ws.accept()
        self.sockets.setdefault(run_id, set()).add(ws)
        if self.redis and run_id not in self.listeners:
            self.listeners[run_id] = asyncio.create_task(self._listen(run_id))
        await ws.send_json({"type": "state", **(await self.get(run_id)), "now": _now(), "backend": self.backend})
        await self.viewers(run_id, +1)
        try:
            while True:
                msg = await ws.receive_json()
                await self.put(run_id, apply(await self.get(run_id), msg))
        except (WebSocketDisconnect, RuntimeError, ValueError):
            pass
        finally:
            self.sockets[run_id].discard(ws)
            await self.viewers(run_id, -1)
            if not self.sockets[run_id] and run_id in self.listeners:
                self.listeners.pop(run_id).cancel()


hub = Hub()
