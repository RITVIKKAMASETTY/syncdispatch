"""Step 7 required test 3: an old dispatcher cannot write once the lease moved (test database only)."""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.adapters.db.session import get_engine
from app.services import fencing


def test_3_old_leader_is_fenced_out(sf, ctx):
    eng = get_engine()
    with eng.begin() as c:
        c.execute(text("INSERT INTO dispatcher_lease (id, token) VALUES (1, 0) ON CONFLICT (id) DO UPDATE SET holder = NULL, "
                       "expires_at = NULL"))
    t1 = fencing.acquire(eng, "A", 0.5)
    assert t1 is not None and fencing.acquire(eng, "B", 0.5) is None  # B is standby while A holds the lease
    ctx.dispatch_fence = ("A", t1)
    with sf() as s, s.begin():
        fencing.check(s, ctx)  # A may write
    with eng.begin() as c:
        c.execute(text("UPDATE dispatcher_lease SET expires_at = now() - interval '1 second' WHERE id = 1"))  # A paused
    t2 = fencing.acquire(eng, "B", 30)
    assert t2 is not None and t2 > t1  # the token always increases on a take-over
    with sf() as s, s.begin():
        with pytest.raises(fencing.FencedOut):
            fencing.check(s, ctx)  # A resumes: its write is rejected inside its own transaction
    assert not fencing.renew(eng, "A", t1, 30)
    ctx.dispatch_fence = None
