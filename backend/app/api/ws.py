"""Live updates over WebSocket.

Each API process tails the event streams with plain XREAD and ITS OWN cursor (not a consumer
group: a shared group would split messages between API processes). Events are filtered per
connection by the authenticated role and subject.

Protocol: client connects to /ws, sends {"type":"auth","token":...}; server replies
{"type":"ready"} and then pushes {"type":"event","event":{...}} and {"type":"status",...}.
Clients subscribe first, buffer, fetch a snapshot, then apply only newer entity versions.
"""
from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field

import orjson
import redis.asyncio as aioredis
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.auth import Principal, decode_token
from app.domain import events as E
from app.logging import get_logger

log = get_logger("ws")
router = APIRouter()


@dataclass(eq=False)
class Client:
    principal: Principal
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=1000))
    dropped: bool = False


def visible(p: Principal, ev: dict) -> bool:
    if p.role == "ops":
        return True
    if ev.get("entity_type") == "alert" and p.role != "rider":
        return False
    if p.role == "customer":
        return ev.get("customer_id") == p.subject and ev.get("entity_type") in ("order", "assignment")
    if p.role == "store":
        return ev.get("store_id") == p.subject
    if p.role == "rider":
        return ev.get("rider_id") == p.subject
    return False


def client_view(ev: dict) -> dict:
    keep = ("event_id", "type", "entity_type", "entity_id", "version", "occurred_at", "order_id", "rider_id",
            "store_id", "customer_id", "payload", "run_id")
    return {k: ev.get(k) for k in keep}


class LiveHub:
    def __init__(self, redis_url: str, streams=E.LIVE_STREAMS, run_id=None):
        self.redis_url = redis_url
        self.streams = streams
        self.run_id = run_id  # live replay: callable returning the current run id (None = no filter)
        self._last_run: str | None = None
        self.clients: set[Client] = set()
        self.redis_state = "connecting"
        self.delivered = 0
        self._task: asyncio.Task | None = None

    def start(self):
        self._task = asyncio.create_task(self._run(), name="live-hub")

    async def stop(self):
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    async def _broadcast_status(self):
        msg = {"type": "status", "redis": self.redis_state}
        if self.run_id is not None:
            msg["run_id"] = self._last_run
        for c in list(self.clients):
            self._offer(c, msg)

    async def _check_run(self) -> str | None:
        """Live replay: when the run changes, every client refetches its snapshot (no mixing of runs)."""
        if self.run_id is None:
            return None
        current = self.run_id()
        if current != self._last_run:
            self._last_run = current
            await self._broadcast_status()
        return current

    def _offer(self, c: Client, msg: dict):
        try:
            c.queue.put_nowait(msg)
        except asyncio.QueueFull:
            c.dropped = True  # slow client: it will be closed and must resync via snapshot

    async def _run(self):
        r = aioredis.Redis.from_url(self.redis_url, socket_connect_timeout=3)
        cursors: dict[str, str] | None = None
        delay = 0.5
        while True:
            try:
                if cursors is None:
                    cursors = {}
                    for s in self.streams:
                        last = await r.xrevrange(s, count=1)
                        cursors[s] = last[0][0].decode() if last else "0-0"
                resp = await r.xread(cursors, count=200, block=1000 if self.run_id is not None else 5000)
                run = await self._check_run()
                if self.redis_state != "up":
                    self.redis_state = "up"
                    await self._broadcast_status()
                delay = 0.5
                for stream, entries in resp or []:
                    s = stream.decode() if isinstance(stream, bytes) else stream
                    for mid, fields in entries:
                        cursors[s] = mid.decode() if isinstance(mid, bytes) else mid
                        raw = fields.get(b"event")
                        if not raw:
                            continue
                        ev = orjson.loads(raw)
                        if run is not None and ev.get("run_id") != run:
                            continue  # an event of another run is never shown
                        msg = {"type": "event", "stream": s, "event": client_view(ev)}
                        for c in list(self.clients):
                            if visible(c.principal, ev):
                                self._offer(c, msg)
                                self.delivered += 1
            except asyncio.CancelledError:
                await r.aclose()
                raise
            except Exception as exc:
                if self.redis_state != "down":
                    self.redis_state = "down"
                    log.warning("live_hub_redis_down", error=str(exc))
                    await self._broadcast_status()
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10)

    def info(self) -> dict:
        return {"ws_clients": len(self.clients), "live_redis": self.redis_state, "ws_delivered": self.delivered}


@router.websocket("/ws")
async def live(ws: WebSocket):
    await ws.accept()
    hub: LiveHub = ws.app.state.hub
    try:
        first = await asyncio.wait_for(ws.receive_json(), timeout=10)
        if first.get("type") != "auth":
            raise ValueError("expected auth")
        principal = decode_token(first.get("token", ""))
    except Exception:
        await ws.send_json({"type": "error", "code": "AUTH_FAILED", "message": "Sign in again."})
        await ws.close(code=4401)
        return
    client = Client(principal)
    hub.clients.add(client)
    await ws.send_json({"type": "ready", "role": principal.role, "subject": principal.subject,
                        "redis": hub.redis_state, "run_id": hub._last_run})

    async def sender():
        while True:
            msg = await client.queue.get()
            if client.dropped:
                await ws.close(code=4408)  # client must reconnect and resync
                return
            await ws.send_text(orjson.dumps(msg).decode())

    async def receiver():
        while True:
            m = await ws.receive_json()
            if m.get("type") == "ping":
                await ws.send_json({"type": "pong"})

    tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            with contextlib.suppress(WebSocketDisconnect, Exception):
                t.result()
    finally:
        hub.clients.discard(client)
