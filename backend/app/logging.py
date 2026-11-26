"""Structured logging. Every line carries process, trace_id and order_id when bound."""
from __future__ import annotations

import logging
import sys

import structlog

from app.config import get_settings


def configure_logging(process_name: str) -> None:
    s = get_settings()
    level = getattr(logging, s.log_level.upper(), logging.INFO)
    renderer = (
        structlog.processors.JSONRenderer()
        if s.log_format == "json"
        else structlog.dev.ConsoleRenderer(colors=sys.stderr.isatty())
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(process=process_name)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)


def get_logger(name: str = "hyperspeed"):
    return structlog.get_logger(name)
