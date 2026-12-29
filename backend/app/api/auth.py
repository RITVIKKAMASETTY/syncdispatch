"""DEMO LOGIN ONLY - not production authentication.

Signed short-lived JWTs bound to one role and one subject (customer, store or rider id).
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException, Query

from app.config import get_settings

ROLES = ("customer", "store", "rider", "ops")


@dataclass(frozen=True)
class Principal:
    role: str
    subject: str

    @property
    def key(self) -> str:
        return f"{self.role}:{self.subject}"


def issue_token(role: str, subject: str, now: datetime | None = None) -> tuple[str, datetime]:
    s = get_settings()
    now = now or datetime.now(timezone.utc)
    exp = now + timedelta(seconds=s.token_ttl_seconds)
    tok = jwt.encode({"role": role, "sub": subject, "iat": int(now.timestamp()), "exp": int(exp.timestamp()),
                      "demo": True}, s.jwt_secret, algorithm="HS256")
    return tok, exp


def decode_token(token: str) -> Principal:
    try:
        claims = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, detail={"code": "TOKEN_EXPIRED", "message": "Session expired. Sign in again."})
    except jwt.PyJWTError:
        raise HTTPException(401, detail={"code": "BAD_TOKEN", "message": "Invalid session token."})
    if claims.get("role") not in ROLES:
        raise HTTPException(401, detail={"code": "BAD_TOKEN", "message": "Invalid role."})
    return Principal(claims["role"], claims["sub"])


SERVICE_PREFIX = "hss_"  # service-account tokens (see Settings.service_tokens); JWTs never start with this


def service_principal(token: str) -> Principal:
    """A service-account token: its SHA-256 must match one configured hash. Acts with the ops role."""
    digest = hashlib.sha256(token.encode()).hexdigest()
    for entry in get_settings().service_tokens.split(","):
        name, _, want = entry.strip().partition(":")
        if name and want and hmac.compare_digest(digest, want.strip().lower()):
            return Principal("ops", f"svc-{name}")
    raise HTTPException(401, detail={"code": "BAD_TOKEN", "message": "Invalid service token."})


def current_principal(authorization: str | None = Header(default=None)) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, detail={"code": "NOT_SIGNED_IN", "message": "Sign in first (demo login)."})
    token = authorization.split(" ", 1)[1].strip()
    if token.startswith(SERVICE_PREFIX):
        return service_principal(token)
    return decode_token(token)


def require(role: str):
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if p.role != role:
            raise HTTPException(403, detail={"code": "FORBIDDEN", "message": f"This needs the {role} role."})
        return p
    return dep
