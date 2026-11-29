"""Worker framework: heartbeats, dev-control refresh, singleton lock, consumer loop with
idempotency, XAUTOCLAIM recovery, dead letters and bounded retries with jitter."""
from __future__ import annotations

import os
import random
import signal
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

import orjson
import redis
import structlog

from app.services.fencing import FencedOut
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.adapters.clock import wall_now
from app.adapters.db.models import DeadLetter, DevControl, ProcessHeartbeat, ProcessedEvent
from app.domain import events as E
from app.logging import get_logger
from app.ports import EventBus, StreamMessage
from app.services.common import Deferred, raise_alert

log = get_logger("worker")

TRANSIENT = (OperationalError, IntegrityError)


def backoff_delays(attempts: int, base: float = 0.1, cap: float = 5.0):
    """Limited exponential backoff with full random jitter."""
    for i in range(attempts):
        yield random.uniform(0, min(cap, base * (2 ** i)))


def retry_transient(fn: Callable, attempts: int = 4):
    """Retry only actions that are safe to repeat (whole idempotent transactions)."""
    last = None
    for delay in [0.0, *backoff_delays(attempts - 1)]:
        if delay:
            time.sleep(delay)
        try:
            return fn()
        except TRANSIENT as exc:
            last = exc
            log.warning("transient_db_error_retrying", error=str(exc).splitlines()[0])
        except DBAPIError as exc:
            if getattr(exc, "connection_invalidated", False):
                last = exc
                continue
            raise
    raise last


class StopFlag:
    def __init__(self):
        self.event = threading.Event()

    def install(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, lambda *_: self.event.set())
            except ValueError:
                pass
        return self

    @property
    def stopped(self) -> bool:
        return self.event.is_set()

    def wait(self, seconds: float) -> bool:
        return self.event.wait(seconds)


class Heartbeat:
    """Writes a heartbeat row every few seconds and refreshes dev controls every second."""

    def __init__(self, ctx, name: str, info: Callable[[], dict]):
        self.ctx = ctx
        self.name = name
        self.info = info
        self.process_id = f"{name}@{socket.gethostname()}:{os.getpid()}"
        self.started_at = wall_now()  # real time (infrastructure), never the run clock
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"heartbeat-{name}", daemon=True)

    def start(self):
        self.beat()
        self._thread.start()
        return self

    def stop(self):
        """Clean shutdown: remove our heartbeat so ops does not report a crash."""
        self._stop.set()
        try:
            with self.ctx.session_factory() as s, s.begin():
                s.query(ProcessHeartbeat).filter(ProcessHeartbeat.process_id == self.process_id).delete()
        except Exception as exc:
            log.warning("heartbeat_cleanup_failed", error=str(exc).splitlines()[0])

    def refresh_controls(self):
        try:
            with self.ctx.session_factory() as s:
                row = s.get(DevControl, "routing_fault")
                self.ctx.faults.set_routing_mode(row.value if row else "none")
        except Exception as exc:
            log.debug("dev_controls_refresh_failed", error=str(exc))

    def beat(self):
        try:
            info = self.info() or {}
            now = wall_now()
            with self.ctx.session_factory() as s, s.begin():
                s.execute(insert(ProcessHeartbeat).values(
                    process_id=self.process_id, name=self.name, pid=os.getpid(), started_at=self.started_at,
                    last_beat_at=now, info=orjson.loads(orjson.dumps(info, default=str)),
                ).on_conflict_do_update(index_elements=["process_id"],
                                        set_={"last_beat_at": now, "info": orjson.loads(orjson.dumps(info, default=str))}))
        except Exception as exc:
            log.warning("heartbeat_failed", error=str(exc).splitlines()[0])

    def _run(self):
        tick = 0
        while not self._stop.wait(1.0):
            self.refresh_controls()
            tick += 1
            if tick >= self.ctx.settings.heartbeat_seconds:
                tick = 0
                self.beat()


class SingletonLock:
    """PostgreSQL advisory lock so that only one copy of relay/dispatch/scheduler runs."""

    def __init__(self, engine, name: str):
        self.engine = engine
        self.key = int.from_bytes(uuid.uuid5(uuid.NAMESPACE_DNS, f"hyperspeed:{name}").bytes[:8], "big", signed=True)
        self.conn = None

    def acquire(self, stop: StopFlag) -> bool:
        warned = False
        while not stop.stopped:
            try:
                if self.conn is None:
                    self.conn = self.engine.connect()
                got = self.conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": self.key}).scalar()
                self.conn.commit()
                if got:
                    return True
                if not warned:
                    log.warning("another_copy_running_waiting_for_lock")
                    warned = True
            except Exception as exc:
                log.warning("singleton_lock_error", error=str(exc).splitlines()[0])
                self.conn = None
            stop.wait(3.0)
        return False


Handler = Callable[..., object]  # (session, ctx, event[, prep]) -> result
Prepare = Callable[[object, object], object]  # (ctx, event) -> prep; runs OUTSIDE any transaction (network allowed)


class ConsumerWorker:
    def __init__(self, ctx, bus: EventBus, *, name: str, group: str, streams: tuple[str, ...], handler: Handler,
                 stop: StopFlag | None = None, claim_every_s: float = 5.0, prepare: Prepare | None = None,
                 stale: tuple[type[BaseException], ...] = (), stale_attempts: int = 3):
        self.ctx = ctx
        self.bus = bus
        self.name = name
        self.group = group
        self.streams = streams
        self.handler = handler
        self.prepare = prepare
        self.stale = stale
        self.stale_attempts = stale_attempts
        self.stop = stop or StopFlag()
        self.consumer = f"{name}-{socket.gethostname()}-{os.getpid()}"
        self.claim_every_s = claim_every_s
        self.stats = {"processed": 0, "duplicates": 0, "deferred": 0, "failed": 0, "dead_lettered": 0,
                      "stale_run": 0, "redis": "unknown", "last_loop_at": None}
        self._last_claim = 0.0
        self.report_breaker = True  # only processes that make routing calls report a breaker

    # -- groups --
    def ensure_groups(self):
        for s in self.streams:
            self.bus.ensure_group(s, self.group)

    # -- one message --
    def process(self, m: StreamMessage) -> str:
        ev = m.event
        structlog.contextvars.bind_contextvars(trace_id=ev.trace_id, order_id=ev.order_id, event_id=ev.event_id)
        try:
            if m.deliveries > self.ctx.settings.max_deliveries:
                self.dead_letter(m, f"exceeded {self.ctx.settings.max_deliveries} deliveries")
                self.bus.ack(m.stream, self.group, m.message_id)
                return "dead_lettered"
            ctx = self.ctx.with_trace(ev.trace_id)
            if ctx.settings.sim_live and ev.run_id != ctx.run_id:
                # live replay: an event left over from an earlier run is never applied to this one
                self.bus.ack(m.stream, self.group, m.message_id)
                self.stats["stale_run"] += 1
                log.info("stale_run_event_ignored", event_run=ev.run_id, current_run=ctx.run_id, type=ev.type)
                return "stale_run"

            def already_done() -> bool:
                with ctx.session_factory() as s:
                    return s.get(ProcessedEvent, (self.group, uuid.UUID(ev.event_id))) is not None

            def tx(prep):
                with ctx.session_factory() as s, s.begin():
                    inserted = s.execute(insert(ProcessedEvent).values(
                        consumer_group=self.group, event_id=uuid.UUID(ev.event_id), processed_at=ctx.clock.now()
                    ).on_conflict_do_nothing().returning(ProcessedEvent.event_id)).scalar()
                    if inserted is None:
                        return "duplicate"
                    if self.prepare is None:
                        return self.handler(s, ctx, ev) or "ok"
                    return self.handler(s, ctx, ev, prep) or "ok"

            def run_once_with_prepare():
                last = None
                for _ in range(self.stale_attempts):
                    # network step first, outside any transaction; never for an already-processed event
                    prep = self.prepare(ctx, ev) if self.prepare is not None else None
                    try:
                        return retry_transient(lambda: tx(prep))
                    except self.stale as e:  # state changed after routing: plan again with fresh data
                        last = e
                        log.info("stale_snapshot_replanning", reason=str(e))
                raise last

            try:
                result = "duplicate" if self.prepare is not None and already_done() else run_once_with_prepare()
            except FencedOut as f:  # Step 7: no longer the lease holder - nothing was written; stop consuming
                self.stats["fenced"] = self.stats.get("fenced", 0) + 1
                self.fenced = True
                log.error("dispatcher_fenced_out", reason=str(f))
                return "fenced"
            except Deferred as d:
                self.stats["deferred"] += 1
                log.info("event_deferred", reason=str(d), deliveries=m.deliveries)
                return "deferred"
            except Exception as exc:
                self.stats["failed"] += 1
                log.error("event_failed", error=f"{type(exc).__name__}: {exc}", deliveries=m.deliveries,
                          type=ev.type)
                return "failed"
            # committed. Test-only fault point: crash before XACK.
            if self.ctx.settings.hs_fault_crash_after_commit == self.group:
                log.error("fault_injection_crash_after_commit_before_ack")
                os._exit(17)
            self.bus.ack(m.stream, self.group, m.message_id)
            self.stats["duplicates" if result == "duplicate" else "processed"] += 1
            log.info("event_handled", type=ev.type, result=result)
            return result
        finally:
            structlog.contextvars.unbind_contextvars("trace_id", "order_id", "event_id")

    def dead_letter(self, m: StreamMessage, error: str):
        """Save to dead_letters (deduplicated), publish to <stream>.dlq, alert. Duplicates are harmless."""
        ev = m.event
        with self.ctx.session_factory() as s, s.begin():
            new = s.execute(insert(DeadLetter).values(
                stream=m.stream, consumer_group=self.group, event_id=ev.event_id, message_id=m.message_id,
                deliveries=m.deliveries, event=ev.to_dict(), error=error, created_at=self.ctx.clock.now(),
            ).on_conflict_do_nothing().returning(DeadLetter.id)).scalar()
            if new is not None:
                raise_alert(s, self.ctx, "dead_letter",
                            f"{ev.type} for {ev.entity_type} {ev.entity_id[:8]} moved to {E.dlq(m.stream)} "
                            f"after {m.deliveries - 1} failed deliveries.", severity="critical",
                            entity_type=ev.entity_type, entity_id=ev.entity_id,
                            dedupe_key=f"dlq:{m.stream}:{self.group}:{ev.event_id}")
        if new is not None:
            self.bus.publish_raw(E.dlq(m.stream), {
                "event": orjson.dumps(ev.to_dict()), "group": self.group, "error": error,
                "original_id": m.message_id, "deliveries": str(m.deliveries)})
        self.stats["dead_lettered"] += 1
        log.error("dead_lettered", stream=m.stream, error=error)

    # -- loop --
    def run_once(self, block_ms: int = 2000) -> int:
        n = 0
        now = time.monotonic()
        if now - self._last_claim >= self.claim_every_s:
            self._last_claim = now
            for s in self.streams:
                for m in self.bus.claim_idle(s, self.group, self.consumer, self.ctx.settings.claim_idle_ms, 50):
                    self.process(m)
                    n += 1
        for m in self.bus.read_group(self.streams, self.group, self.consumer, 20, block_ms):
            self.process(m)
            n += 1
        self.stats["last_loop_at"] = datetime.now(timezone.utc).isoformat()
        return n

    def run(self):
        delays = None
        groups_ok = False
        while not self.stop.stopped and not getattr(self, "fenced", False):
            try:
                if not groups_ok:
                    self.ensure_groups()
                    groups_ok = True
                self.run_once()
                self.stats["redis"] = "up"
                delays = None
            except redis.ResponseError as exc:
                if "NOGROUP" in str(exc):
                    log.warning("consumer_group_missing_recreating")
                    groups_ok = False
                    continue
                raise
            except (redis.ConnectionError, redis.TimeoutError) as exc:
                self.stats["redis"] = "down"
                groups_ok = False
                delays = delays or backoff_delays(1000, base=0.5, cap=10)
                d = next(delays)
                log.warning("redis_unavailable_retrying", error=str(exc), retry_in_s=round(d, 2))
                self.stop.wait(d)

    def info(self) -> dict:
        snap = {"group": self.group, "streams": list(self.streams), **self.stats}
        if self.report_breaker and self.ctx.routing is not None:
            snap["routing"] = self.ctx.routing.snapshot()
        return snap
