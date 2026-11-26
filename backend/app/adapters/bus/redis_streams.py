"""Redis Streams EventBus."""
from __future__ import annotations

from typing import Sequence

import orjson
import redis

from app.ports import EventEnvelope, StreamMessage


def _decode(stream: str, mid, fields: dict, deliveries: int = 1) -> StreamMessage:
    raw = fields.get(b"event") or fields.get("event")
    ev = EventEnvelope.from_dict(orjson.loads(raw))
    return StreamMessage(stream=stream, message_id=mid.decode() if isinstance(mid, bytes) else mid,
                         event=ev, deliveries=deliveries)


def make_redis(url: str) -> redis.Redis:
    return redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=10, health_check_interval=15)


class RedisEventBus:
    def __init__(self, client: redis.Redis, maxlen: int = 100_000):
        self.r = client
        self.maxlen = maxlen

    def publish(self, stream: str, event: EventEnvelope) -> str:
        mid = self.r.xadd(
            stream, {"type": event.type, "event": orjson.dumps(event.to_dict())},
            maxlen=self.maxlen, approximate=True,
        )
        return mid.decode() if isinstance(mid, bytes) else mid

    def ensure_group(self, stream: str, group: str) -> None:
        try:
            self.r.xgroup_create(stream, group, id="0", mkstream=True)
        except redis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    def read_group(self, streams: Sequence[str], group: str, consumer: str, count: int, block_ms: int):
        resp = self.r.xreadgroup(group, consumer, {s: ">" for s in streams}, count=count, block=block_ms)
        out: list[StreamMessage] = []
        for stream, entries in resp or []:
            s = stream.decode() if isinstance(stream, bytes) else stream
            for mid, fields in entries:
                if fields:
                    out.append(_decode(s, mid, fields))
        return out

    def claim_idle(self, stream: str, group: str, consumer: str, min_idle_ms: int, count: int):
        res = self.r.xautoclaim(stream, group, consumer, min_idle_time=min_idle_ms, start_id="0-0", count=count)
        entries = res[1] if res else []
        out: list[StreamMessage] = []
        for mid, fields in entries:
            if not fields:
                continue
            pend = self.r.xpending_range(stream, group, min=mid, max=mid, count=1)
            deliveries = int(pend[0]["times_delivered"]) if pend else 1
            out.append(_decode(stream, mid, fields, deliveries))
        return out

    def ack(self, stream: str, group: str, message_id: str) -> None:
        self.r.xack(stream, group, message_id)

    def publish_raw(self, stream: str, fields: dict) -> str:
        mid = self.r.xadd(stream, fields, maxlen=self.maxlen, approximate=True)
        return mid.decode() if isinstance(mid, bytes) else mid
