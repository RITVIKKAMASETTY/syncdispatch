"""Step 7 dispatcher lease and fencing (active / standby dispatch workers).

* acquire(): take the lease when it is free or expired; the token is ALWAYS incremented on a takeover.
* renew(): extend only while holder AND token still match; a lost lease stops the old leader's work loop.
* check(): called INSIDE every dispatcher write transaction (baseline dispatch, smart commit). It locks the lease row
  (FOR SHARE) and refuses unless holder, token and expiry still match - a leadership check made earlier is never
  trusted, so a paused-then-resumed old leader's writes are rejected.
The lease uses the database clock (now()), not the simulated run clock: it is infrastructure, like heartbeats.
"""
from __future__ import annotations

import os
import socket

from sqlalchemy import text


class FencedOut(Exception):
    """This dispatcher is no longer the lease holder: nothing it planned may be written."""


def holder_id(name: str = "dispatch-worker") -> str:
    return f"{name}@{socket.gethostname()}:{os.getpid()}"


def acquire(engine, holder: str, ttl_s: float) -> int | None:
    with engine.begin() as c:
        row = c.execute(text(
            "UPDATE dispatcher_lease SET holder = :h, token = token + 1, expires_at = now() + make_interval(secs => :ttl), "
            "renewed_at = now() WHERE id = 1 AND (holder IS NULL OR expires_at IS NULL OR expires_at < now()) "
            "RETURNING token"), {"h": holder, "ttl": ttl_s}).first()
        return int(row[0]) if row else None


def renew(engine, holder: str, token: int, ttl_s: float) -> bool:
    with engine.begin() as c:
        n = c.execute(text(
            "UPDATE dispatcher_lease SET expires_at = now() + make_interval(secs => :ttl), renewed_at = now() "
            "WHERE id = 1 AND holder = :h AND token = :t AND expires_at > now()"),
            {"h": holder, "t": token, "ttl": ttl_s}).rowcount
        return n == 1


def release(engine, holder: str, token: int) -> None:
    with engine.begin() as c:
        c.execute(text("UPDATE dispatcher_lease SET expires_at = now() WHERE id = 1 AND holder = :h AND token = :t"),
                  {"h": holder, "t": token})


def check(session, ctx) -> None:
    """Inside the caller's transaction. No fence configured (tests, single copy without lease) = no check."""
    fence = getattr(ctx, "dispatch_fence", None)
    if not fence:
        return
    holder, token = fence
    ok = session.execute(text(
        "SELECT 1 FROM dispatcher_lease WHERE id = 1 AND holder = :h AND token = :t AND expires_at > now() FOR SHARE"),
        {"h": holder, "t": token}).first()
    if ok is None:
        raise FencedOut(f"lease token {token} is no longer valid for {holder}")
