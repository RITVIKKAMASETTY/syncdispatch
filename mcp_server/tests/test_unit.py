"""Unit tests: configuration, authentication, rate limiting, redaction, backend error mapping (no network)."""
from __future__ import annotations

import hashlib
import json

import httpx
import pytest

from syncdispatch_mcp.backend import Backend, BackendError
from syncdispatch_mcp.config import load_config, parse_clients
from syncdispatch_mcp.security import AuditLog, RateLimiter, StaticTokenVerifier, new_token, redact

pytestmark = pytest.mark.anyio  # async tests run on asyncio (AnyIO plugin, installed with the SDK)

H = hashlib.sha256(b"tok").hexdigest()


def test_parse_clients_and_rejects_bad_entries():
    c = parse_clients(f"a:{H}:dispatch:read+dispatch:assign, b:{H.upper()}:dispatch:read")
    assert c[H].name == "b" and c[H].scopes == ("dispatch:read",)  # same hash: last wins
    for bad in ("nohash", f"a:short:dispatch:read", f"a:{H}:admin", f"a:{'z' * 64}:dispatch:read"):
        with pytest.raises(ValueError):
            parse_clients(bad)


def test_load_config_from_env_only():
    cfg = load_config({"API_PORT": "9000", "SYNCDISPATCH_SERVICE_TOKEN": "hss_x", "MCP_PORT": "9999",
                       "MCP_CLIENT_TOKENS": f"a:{H}:dispatch:read"})
    assert cfg.api_url == "http://127.0.0.1:9000" and cfg.port == 9999 and cfg.public_url == "http://127.0.0.1:9999"


async def test_token_verifier():
    tok, digest = new_token()
    v = StaticTokenVerifier(parse_clients(f"claude:{digest}:dispatch:read"))
    at = await v.verify_token(tok)
    assert at.client_id == "claude" and at.scopes == ["dispatch:read"]
    assert await v.verify_token(tok + "x") is None
    assert await v.verify_token("") is None


def test_rate_limiter_per_client_and_kind():
    rl = RateLimiter(per_min=2, write_per_min=1)
    assert rl.allow("a", "read")[0] and rl.allow("a", "read")[0]
    ok, retry = rl.allow("a", "read")
    assert not ok and 0 < retry <= 60
    assert rl.allow("b", "read")[0]  # other client unaffected
    assert rl.allow("a", "write")[0] and not rl.allow("a", "write")[0]


def test_redaction_and_audit_log_never_store_tokens(tmp_path):
    args = redact({"order_id": "x", "confirm_token": "secret-value"})
    assert args == {"order_id": "x", "confirm_token": "[redacted]"}
    log = AuditLog(tmp_path / "a.jsonl")
    log.write(client="c", tool="t", args=args, outcome="ok")
    rec = json.loads((tmp_path / "a.jsonl").read_text())
    assert rec["tool"] == "t" and "secret-value" not in json.dumps(rec)


# ---------------------------------------------------------------- backend client (MockTransport = test-only fakes)

def _backend(handler) -> Backend:
    return Backend("http://backend.test", "hss_service", 2.0, transport=httpx.MockTransport(handler))


async def test_backend_sends_service_token_and_maps_success():
    seen = {}

    def h(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["path"] = req.url.path
        seen["params"] = dict(req.url.params)
        return httpx.Response(200, json={"ok": 1})
    b = _backend(h)
    assert await b.orders("pending", None, 5) == {"ok": 1}
    assert seen == {"auth": "Bearer hss_service", "path": "/api/v1/ops/dispatch/orders",
                    "params": {"scope": "pending", "limit": "5"}}  # None filters are not sent


@pytest.mark.parametrize("status,body,code,text", [
    (409, {"error": {"code": "ORDER_ALREADY_ASSIGNED", "message": "Order x already has an active assignment."}},
     "ORDER_ALREADY_ASSIGNED", "already has"),
    (404, {"error": {"code": "ORDER_NOT_FOUND", "message": "Order x not found."}}, "ORDER_NOT_FOUND", "not found"),
    (401, {"error": {"code": "BAD_TOKEN", "message": "Invalid service token."}}, "BACKEND_AUTH_FAILED", "rejected"),
    (500, {"error": {"code": "ERROR", "message": "stack trace with secrets"}}, "ERROR", "failed to handle"),
    (503, {"error": {"code": "ROUTING_UNAVAILABLE", "message": "Travel times are unavailable right now."}},
     "ROUTING_UNAVAILABLE", "Travel times"),
    (502, "not json", "BACKEND_ERROR", "failed to handle"),
])
async def test_backend_error_mapping(status, body, code, text):
    b = _backend(lambda req: httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body))
    with pytest.raises(BackendError) as e:
        await b.order("x")
    assert e.value.code == code and text in e.value.message
    assert "secrets" not in e.value.message and "hss_service" not in e.value.message


async def test_backend_timeout_and_unreachable():
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)
    with pytest.raises(BackendError) as e:
        await _backend(slow).config()
    assert e.value.code == "BACKEND_TIMEOUT"

    def down(req):
        raise httpx.ConnectError("refused", request=req)
    with pytest.raises(BackendError) as e:
        await _backend(down).config()
    assert e.value.code == "BACKEND_UNREACHABLE"


async def test_assign_uses_a_stable_idempotency_key():
    keys = []

    def h(req):
        keys.append((req.headers["idempotency-key"], req.headers["x-on-behalf-of"]))
        return httpx.Response(200, json={"assigned": True})
    b = _backend(h)
    await b.assign("o", "R01", "token-abc" * 3, "mcp:claude")
    await b.assign("o", "R01", "token-abc" * 3, "mcp:claude")
    await b.assign("o", "R01", "token-xyz" * 3, "mcp:claude")
    assert keys[0] == keys[1] and keys[0][0] != keys[2][0] and keys[0][1] == "mcp:claude"


def test_backend_requires_a_service_token():
    with pytest.raises(ValueError):
        Backend("http://x", "", 1.0)
