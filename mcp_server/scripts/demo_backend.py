"""Start the SyncDispatch backend for an MCP demo: API, website and every worker EXCEPT the
automatic dispatcher, so orders wait for a rider and dispatch is done through the MCP server
(recommend -> preview -> human confirms -> assign).

    python3 mcp_server/scripts/demo_backend.py          # Ctrl+C to stop
    python3 scripts/dev.py up                            # normal mode (auto-dispatch on)

Uses the project's own process list and supervisor from scripts/dev.py; nothing else changes.
"""
import signal
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import dev  # noqa: E402

SKIP = {"dispatch-worker"}


def main() -> None:
    env = dev.read_env()
    dev.data_services_up()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    procs = [p for p in dev.build_procs(dev.child_env(), env["API_PORT"], env["WEB_PORT"], reload=False)
             if p.name not in SKIP]
    print("demo mode: auto-dispatch OFF; running:", ", ".join(p.name for p in procs), flush=True)
    dev.supervise(procs, stop, "pids-demo.json")


if __name__ == "__main__":
    main()
