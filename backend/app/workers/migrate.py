"""migrate: run Alembic migrations and the idempotent seed once, then exit."""
from __future__ import annotations

import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.adapters.db.seed import seed
from app.adapters.db.session import get_sessionmaker
from app.config import get_settings
from app.logging import configure_logging, get_logger

BACKEND = Path(__file__).resolve().parents[2]


def alembic_config(url: str | None = None) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    if url:
        cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def run(url: str | None = None) -> dict:
    s = get_settings()
    command.upgrade(alembic_config(url or s.database_url), "head")
    with get_sessionmaker()() as session, session.begin():
        return seed(session, s)


def main():
    configure_logging("migrate")
    log = get_logger("migrate")
    try:
        counts = run()
    except Exception as exc:
        log.error("migrate_failed", error=str(exc))
        sys.exit(1)
    log.info("migrate_done", seed=counts)


if __name__ == "__main__":
    main()
