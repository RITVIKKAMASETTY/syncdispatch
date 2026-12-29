"""Shared test helpers.

Two kinds of tests, kept apart:
* test_unit.py / test_protocol.py: NO network. The backend is replaced by an httpx MockTransport (test-only fake
  responses) to check error mapping, validation and MCP protocol behaviour in isolation.
* test_live.py (marker `live`): the REAL stack - MCP server over Streamable HTTP on MCP_PORT, the backend API, PostgreSQL,
  Redis and OSRM. Skipped when the MCP server is not running.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "mcp_server"))


def pytest_configure(config):
    config.addinivalue_line("markers", "live: needs the running MCP server, backend, database and OSRM")


def client_tokens() -> dict[str, str]:
    """Raw client tokens written by local setup (.dev/mcp-client-tokens.txt, git-ignored)."""
    f = Path(os.environ.get("MCP_TOKENS_FILE", ROOT / ".dev" / "mcp-client-tokens.txt"))
    out = {}
    if f.exists():
        for line in f.read_text().splitlines():
            name, _, tok = line.partition(":")
            out[name.split()[0]] = tok.strip()
    return out


@pytest.fixture(scope="session")
def tokens():
    t = client_tokens()
    if not t:
        pytest.skip("no client tokens (.dev/mcp-client-tokens.txt)")
    return t


@pytest.fixture
def anyio_backend():
    return "asyncio"

