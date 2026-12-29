"""python -m syncdispatch_mcp [http|stdio|token <client-name>]"""
from __future__ import annotations

import logging
import sys

from .config import load_config
from .security import new_token


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "http"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", stream=sys.stderr)
    if cmd == "token":
        name = sys.argv[2] if len(sys.argv) > 2 else "client"
        tok, digest = new_token()
        print(f"token (give to the client, keep secret): {tok}")
        print(f"add to MCP_CLIENT_TOKENS:                {name}:{digest}:dispatch:read+dispatch:assign")
        print("(use only dispatch:read for a read-only client)")
        return
    if cmd == "service-token":
        import hashlib
        import secrets
        tok = "hss_" + secrets.token_urlsafe(32)
        print(f"SYNCDISPATCH_SERVICE_TOKEN={tok}")
        print(f"SERVICE_TOKENS=mcp:{hashlib.sha256(tok.encode()).hexdigest()}")
        return
    cfg = load_config()
    if cmd == "stdio":
        from .server import build_server
        build_server(cfg, http_auth=False).run("stdio")
        return
    if cmd == "http":
        import uvicorn

        from .server import http_app
        logging.getLogger("syncdispatch_mcp").info("SyncDispatch MCP on http://%s:%s/mcp -> backend %s",
                                                   cfg.host, cfg.port, cfg.api_url)
        uvicorn.run(http_app(cfg), host=cfg.host, port=cfg.port, log_level="info")
        return
    sys.exit(f"unknown command {cmd!r}; use http, stdio, token <name> or service-token")


if __name__ == "__main__":
    main()
