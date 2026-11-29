# Data, library and service licences

## Data
* **OpenStreetMap** road data © OpenStreetMap contributors, **ODbL 1.0** (https://www.openstreetmap.org/copyright),
  obtained from the Geofabrik India Southern Zone extract. Derived files (clipped map, OSRM datasets, matrices,
  closure matrices, road layer) are covered by the ODbL; attribution is shown on every map screen. The exact source
  file, clip and builds are recorded with SHA-256 checksums in `map/manifest.json`; rebuild them with
  `python3 scripts/map.py fetch / clip / build / points / matrix` and check with `verify`. Nothing is uploaded or
  published by this project; ask before sharing derived files.
* Demand, stock, riders, customers and weather are **synthetic** (seeded generators in this repository).

## Paid APIs and services
**None.** Checked: the backend, frontend and scripts only call `127.0.0.1` / `localhost` (the project's own API,
OSRM, PostgreSQL and Redis). The only download is the one-off OpenStreetMap extract (free).

## Main libraries (from the lock files)
| Library | Licence |
| --- | --- |
| FastAPI, Pydantic, SQLAlchemy, Alembic, SimPy, LightGBM, redis-py, PyJWT, structlog, uvloop, PyYAML, narwhals | MIT (structlog MIT or Apache-2.0) |
| NumPy, SciPy, Starlette, Uvicorn, websockets | BSD |
| psycopg | LGPL-3.0 |
| orjson | MPL-2.0 and (Apache-2.0 or MIT) |
| React, React Router, TanStack Query, Vite, TypeScript, Vitest, Playwright | MIT / Apache-2.0 |
| MapLibre GL JS | BSD-3-Clause |
| OSRM backend (Docker image) | BSD-2-Clause |
| PostgreSQL | PostgreSQL Licence |
| Redis 8 (Docker image) | tri-licence AGPLv3 / RSALv2 / SSPLv1 (used unmodified, locally) |
