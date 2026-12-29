"""Client authentication (static bearer tokens, hashed), per-client rate limits and the audit log."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from mcp.server.auth.provider import AccessToken, TokenVerifier

from .config import ClientInfo

SENSITIVE_KEYS = {"confirm_token", "token", "authorization", "password", "secret"}


def new_token() -> tuple[str, str]:
    """A fresh client token and its SHA-256 (configure only the hash)."""
    tok = "sdm_" + secrets.token_urlsafe(32)
    return tok, hashlib.sha256(tok.encode()).hexdigest()


class StaticTokenVerifier(TokenVerifier):
    """Accepts a bearer token whose SHA-256 is configured in MCP_CLIENT_TOKENS (constant-time compare)."""

    def __init__(self, clients: dict[str, ClientInfo]):
        self.clients = clients

    async def verify_token(self, token: str) -> AccessToken | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        for want, info in self.clients.items():
            if hmac.compare_digest(digest, want):
                return AccessToken(token=token, client_id=info.name, scopes=list(info.scopes))
        return None


class RateLimiter:
    """Sliding one-minute window per (client, kind). In-process: one MCP server process (local deployment)."""

    def __init__(self, per_min: int, write_per_min: int):
        self.limits = {"read": per_min, "write": write_per_min}
        self.hits: dict[tuple[str, str], deque] = {}
        self.lock = threading.Lock()

    def allow(self, client: str, kind: str) -> tuple[bool, float]:
        now = time.monotonic()
        with self.lock:
            q = self.hits.setdefault((client, kind), deque())
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.limits[kind]:
                return False, 60 - (now - q[0])
            q.append(now)
            return True, 0.0


def redact(args: dict[str, Any]) -> dict[str, Any]:
    return {k: ("[redacted]" if k.lower() in SENSITIVE_KEYS else v) for k, v in args.items()}


class AuditLog:
    """One JSON line per tool call: time, client, tool, redacted arguments, outcome, duration. Never tokens."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, **rec: Any) -> None:
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **rec}
        line = json.dumps(rec, default=str, separators=(",", ":"))
        with self.lock, self.path.open("a") as f:
            f.write(line + "\n")
