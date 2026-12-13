#!/usr/bin/env bash
# Local dev: starts OSRM + Redis in Docker (if Docker is running), then API :8100 and web :5180.
# Usage: ./dev.sh   (Ctrl-C stops the API and web; the containers keep running: `docker compose down` stops them)
set -euo pipefail
cd "$(dirname "$0")"
if docker info >/dev/null 2>&1; then
  if docker volume inspect hyperspeed-compare_osrm-dry >/dev/null 2>&1; then
    docker compose up -d osrm osrm-rain redis
  elif [ -d ../data/osrm/dry ] && [ -d ../data/osrm/rain ]; then
    ./load-osrm.sh
    docker compose up -d osrm osrm-rain redis
  else
    echo "No road data in ../data/osrm: using straight-line travel (see the main README, 'Real road times')."
    docker compose up -d redis || echo "Redis did not start: using in-memory screen sync."
  fi
else
  echo "Docker is not running: using straight-line travel and in-memory screen sync."
fi
PY="${PYTHON:-$(cd .. && pwd)/.venv/bin/python}"
[ -x "$PY" ] || PY=python3
(cd backend && "$PY" -m uvicorn hs.api:app --port 8100 --reload) &
API=$!
trap 'kill $API 2>/dev/null' EXIT
cd frontend && { [ -d node_modules ] || npm install; }
npx vite --port 5180
