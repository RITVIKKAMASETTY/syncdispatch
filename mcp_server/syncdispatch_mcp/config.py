"""Settings from the environment, falling back to the repository-root .env (never committed).

MCP_CLIENT_TOKENS lists the clients allowed to call this server: comma-separated "name:sha256hex:scopes" entries,
scopes joined with "+", e.g. "claude:9f86d0...:dispatch:read+dispatch:assign". Only the SHA-256 of each token is
configured; generate a token and its hash with `python -m syncdispatch_mcp token <name>`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCOPE_READ = "dispatch:read"
SCOPE_ASSIGN = "dispatch:assign"
KNOWN_SCOPES = {SCOPE_READ, SCOPE_ASSIGN}


def _dotenv() -> dict[str, str]:
    p = Path(os.environ.get("SYNCDISPATCH_ENV_FILE", REPO_ROOT / ".env"))
    out: dict[str, str] = {}
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


@dataclass(frozen=True)
class ClientInfo:
    name: str
    scopes: tuple[str, ...]


@dataclass(frozen=True)
class Config:
    api_url: str
    service_token: str
    clients: dict[str, ClientInfo] = field(default_factory=dict)  # sha256(token) -> client
    host: str = "127.0.0.1"
    port: int = 8765
    public_url: str = "http://127.0.0.1:8765"
    timeout_s: float = 10.0
    route_plan_timeout_s: float = 30.0
    rate_limit_per_min: int = 60
    write_rate_limit_per_min: int = 10
    audit_log: Path = REPO_ROOT / "mcp_server" / "logs" / "audit.jsonl"
    allowed_origins: tuple[str, ...] = ()
    sim_api_url: str = "http://127.0.0.1:8100"   # the simulator (compare/backend): what-if tools
    sim_web_url: str = "http://127.0.0.1:5180"   # its web app, for links in answers
    sim_timeout_s: float = 60.0


def parse_clients(raw: str) -> dict[str, ClientInfo]:
    out: dict[str, ClientInfo] = {}
    for entry in filter(None, (e.strip() for e in raw.split(","))):
        parts = entry.split(":", 2)
        if len(parts) != 3:
            raise ValueError("MCP_CLIENT_TOKENS entries must be name:sha256:scopes")
        name, digest, scopes = parts
        digest = digest.strip().lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"MCP_CLIENT_TOKENS: the hash for {name!r} is not a SHA-256 hex digest")
        sc = tuple(s for s in scopes.split("+") if s)
        unknown = set(sc) - KNOWN_SCOPES
        if unknown:
            raise ValueError(f"MCP_CLIENT_TOKENS: unknown scope(s) {sorted(unknown)} for {name!r}")
        out[digest] = ClientInfo(name, sc)
    return out


def load_config(env: dict[str, str] | None = None) -> Config:
    e = {**_dotenv(), **os.environ} if env is None else env
    api_port = e.get("API_PORT", "8000")
    port = int(e.get("MCP_PORT", "8765"))
    host = e.get("MCP_HOST", "127.0.0.1")
    return Config(
        api_url=e.get("SYNCDISPATCH_API_URL", f"http://127.0.0.1:{api_port}").rstrip("/"),
        service_token=e.get("SYNCDISPATCH_SERVICE_TOKEN", ""),
        clients=parse_clients(e.get("MCP_CLIENT_TOKENS", "")),
        host=host,
        port=port,
        public_url=e.get("MCP_PUBLIC_URL", f"http://{host}:{port}").rstrip("/"),
        timeout_s=float(e.get("MCP_BACKEND_TIMEOUT_S", "10")),
        route_plan_timeout_s=float(e.get("MCP_ROUTE_PLAN_TIMEOUT_S", "30")),
        rate_limit_per_min=int(e.get("MCP_RATE_LIMIT_PER_MIN", "60")),
        write_rate_limit_per_min=int(e.get("MCP_WRITE_RATE_LIMIT_PER_MIN", "10")),
        audit_log=Path(e.get("MCP_AUDIT_LOG", str(REPO_ROOT / "mcp_server" / "logs" / "audit.jsonl"))),
        allowed_origins=tuple(o.strip() for o in e.get("MCP_ALLOWED_ORIGINS", "").split(",") if o.strip()),
        sim_api_url=e.get("SIM_API_URL", "http://127.0.0.1:8100").rstrip("/"),
        sim_web_url=e.get("SIM_WEB_URL", "http://127.0.0.1:5180").rstrip("/"),
        sim_timeout_s=float(e.get("SIM_TIMEOUT_S", "60")),
    )
