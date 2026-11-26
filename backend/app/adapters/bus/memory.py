"""In-memory EventBus with consumer-group semantics (for tests and the later benchmark)."""
from __future__ import annotations

import itertools
import threading
import time
from collections import defaultdict
from typing import Sequence

from app.ports import EventEnvelope, StreamMessage


class InMemoryEventBus:
    def __init__(self):
        self._lock = threading.Lock()
        self._streams: dict[str, list[tuple[str, EventEnvelope]]] = defaultdict(list)
        self._seq = itertools.count(1)
        # (stream, group) -> {"cursor": int, "pending": {mid: [consumer, delivered_at, deliveries]}}
        self._groups: dict[tuple[str, str], dict] = {}
        self.dlq: dict[str, list[dict]] = defaultdict(list)

    def publish(self, stream: str, event: EventEnvelope) -> str:
        with self._lock:
            mid = f"{next(self._seq)}-0"
            self._streams[stream].append((mid, event))
            return mid

    def publish_raw(self, stream: str, fields: dict) -> str:
        with self._lock:
            mid = f"{next(self._seq)}-0"
            self.dlq[stream].append(fields)
            return mid

    def ensure_group(self, stream: str, group: str) -> None:
        with self._lock:
            self._groups.setdefault((stream, group), {"cursor": 0, "pending": {}})

    def read_group(self, streams: Sequence[str], group: str, consumer: str, count: int, block_ms: int):
        out = []
        with self._lock:
            for s in streams:
                g = self._groups.setdefault((s, group), {"cursor": 0, "pending": {}})
                entries = self._streams[s][g["cursor"]: g["cursor"] + count]
                g["cursor"] += len(entries)
                for mid, ev in entries:
                    g["pending"][mid] = [consumer, time.monotonic(), 1]
                    out.append(StreamMessage(s, mid, ev, 1))
        return out

    def claim_idle(self, stream: str, group: str, consumer: str, min_idle_ms: int, count: int):
        out = []
        now = time.monotonic()
        with self._lock:
            g = self._groups.get((stream, group))
            if not g:
                return out
            by_id = dict(self._streams[stream])
            for mid, rec in list(g["pending"].items()):
                if len(out) >= count:
                    break
                if (now - rec[1]) * 1000 >= min_idle_ms:
                    rec[0], rec[1], rec[2] = consumer, now, rec[2] + 1
                    out.append(StreamMessage(stream, mid, by_id[mid], rec[2]))
        return out

    def ack(self, stream: str, group: str, message_id: str) -> None:
        with self._lock:
            g = self._groups.get((stream, group))
            if g:
                g["pending"].pop(message_id, None)

    # helpers for tests
    def pending_count(self, stream: str, group: str) -> int:
        g = self._groups.get((stream, group))
        return len(g["pending"]) if g else 0

    def length(self, stream: str) -> int:
        return len(self._streams[stream])
