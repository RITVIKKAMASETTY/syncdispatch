"""Worker health check from heartbeats: python -m app.workers.health <name> [max_age_s].

Exit 0 if a process with that name sent a heartbeat recently, else 1.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.adapters.db.models import ProcessHeartbeat
from app.adapters.db.session import get_sessionmaker


def main():
    name = sys.argv[1]
    max_age = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
    with get_sessionmaker()() as s:
        last = s.execute(select(func.max(ProcessHeartbeat.last_beat_at)).where(ProcessHeartbeat.name == name)).scalar()
    ok = last is not None and datetime.now(timezone.utc) - last < timedelta(seconds=max_age)
    print(f"{name}: {'healthy' if ok else 'unhealthy'} (last heartbeat {last})")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
