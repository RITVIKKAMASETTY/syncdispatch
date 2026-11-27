# HyperSpeed — Steps 1 and 2

A quick-commerce delivery system that runs as a **simulation** with **synthetic data only**.

* **Step 1** built the architecture: one complete order flow across four live screens (customer, store, rider,
  operations), with reliable events, a baseline dispatcher and a Safety Guard.
* **Step 2** replaced the temporary straight-line travel estimates with **real road routes** (self-hosted OSRM on an
  OpenStreetMap extract of central Bengaluru), two-wheeler dry/rain profiles, precomputed travel-time matrices,
  travel conditions, and **maps on all four screens**.

> **Important limits.** One laptop runs everything, so it is a **single point of failure**. Nothing here proves
> faster or safer delivery: there is no simulator or benchmark yet (Step 3). Map data **may be incomplete or out of
> date**; travel factors are **assumptions**; there is **no live traffic**; speed checks cover **planned** travel, not
> real rider behaviour. Demo login is **not** production authentication. Safety limits are **assumed project limits**,
> not verified legal limits. Map data © OpenStreetMap contributors (ODbL).

---

## 1. What you need

| Tool | Version used | Notes |
| --- | --- | --- |
| Python | 3.12+ (tested 3.13.3) | macOS/Linux `python3`, Windows `py` |
| Node.js / npm | 22.12+ (tested 22.19.0 / 10.9.3) | |
| Docker + Compose | Docker Desktop (tested engine 29.9.1, Compose v5.6.0) | must be running |
| Disk / memory | ≈ 1.5 GB free for map data and images; 8 GB RAM is enough | |

Everything else is installed inside the project (`.venv/`, `frontend/node_modules/`) or runs in Docker:
Redis, PostgreSQL (`POSTGRES_MODE=docker`; the laptop's local PostgreSQL 14 is end-of-life, see §11), OSRM, and a
tool-only `osmium` image. React, FastAPI and the workers run natively.

## 2. Setup and run

```bash
python3 scripts/check.py                 # read-only system check (Windows: py scripts\check.py)
python3 scripts/dev.py setup             # .env, .venv (hashed lock), npm ci, Playwright Chromium

# map data - once (≈ 4 minutes download + ≈ 2 minutes build). See §5 for each step and its checks.
python3 scripts/map.py fetch             # asks first; downloads Geofabrik India Southern Zone (~535 MB), checks MD5
python3 scripts/map.py clip              # clips to the zone, records SHA-256
python3 scripts/map.py build             # dry + rain OSRM datasets (MLD) and the road base layer
python3 scripts/map.py points            # starts OSRM, snaps 53 demo points + 2,000 delivery points
python3 scripts/map.py matrix            # all-to-all travel-time matrices for both profiles
python3 scripts/map.py verify            # 23 checks: versions, checksums, speed caps, points, matrices

python3 scripts/dev.py up                # Docker services (Redis, Postgres, OSRM dry+rain), migrate + seed, all processes
```

Open **http://localhost:5173**. Ctrl+C stops every native process `dev.py` started. Maps are never rebuilt on start.

| Command | What it does |
| --- | --- |
| `python3 scripts/dev.py test` | backend (pytest), frontend (tsc + Vitest), end-to-end (Playwright, twice: live OSRM and matrix fallback). Test DB, test Redis and test OSRM only |
| `python3 scripts/dev.py test backend -k routing` | backend tests with pytest arguments |
| `python3 scripts/dev.py down` | stops only this project's processes and containers (never a local PostgreSQL) |
| `python3 scripts/dev.py reset` | destroys **only** HyperSpeed demo data after you type `reset` |
| `python3 scripts/dev.py gen-api` | regenerates the TypeScript API types from OpenAPI |
| `cd backend && ../.venv/bin/python ../scripts/bench_routing.py` | routing latency at load levels (§8) |

| Screen | URL | Best on | Map shows |
| --- | --- | --- | --- |
| Customer | http://localhost:5173/customer | phone | own store, delivery point, planned delivery route, ETA |
| Store | http://localhost:5173/store → *Map* | laptop | own store, assigned riders' saved / last-known points, active routes |
| Rider | http://localhost:5173/rider | phone | own offer / task: route to store, then to customer |
| Operations | http://localhost:5173/ops → *Location view* | laptop | everything + routing source, data/matrix versions, condition, latency, breakers, alerts |
| API docs | http://localhost:8000/docs | | |

## 3. Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser — one React app, four routes, MapLibre maps"]
    C[/customer/]:::ui
    S[/store/]:::ui
    R[/rider/]:::ui
    O[/ops/]:::ui
  end
  V["web — Vite<br/>proxies /api, /ws"]
  subgraph Native["Native processes (.venv)"]
    API["api — FastAPI<br/>REST · WebSocket · road layer · role-scoped maps"]
    RELAY["outbox-relay"]
    SW["store-worker"]
    DW["dispatch-worker<br/>dispatch.requests + world.events"]
    SCH["scheduler"]
  end
  subgraph Docker["Docker (127.0.0.1 only)"]
    PG[("PostgreSQL")]
    RD[("Redis Streams")]
    OD["osrm-dry<br/>≤ 30 km/h"]
    ORN["osrm-rain<br/>≤ 20 km/h"]
  end
  subgraph Files["data/ (git-ignored, checksummed in map/manifest.json)"]
    MX[("matrices dry/rain<br/>2,053 × 2,053")]
    RL[("roads.geojson")]
    PT[("points.json")]
  end
  C & S & R & O --> V --> API
  API -- "routing before tx<br/>(own breaker per OSRM)" --> OD & ORN
  DW -- "one batched table call<br/>per profile" --> OD & ORN
  API & DW -. "fallback: matching matrix<br/>then matching cache" .-> MX
  API --> RL
  API & DW & SW & SCH --> PG
  RELAY --> RD
  RD --> SW & DW & API
  classDef ui fill:#eeebff,stroke:#5b4cf0
```

```text
backend/app/
  domain/     pure rules: states, Safety Guard, work ledger, ETA, travel conditions (travel.py), stock, policy
  services/   checkout, store_ops, dispatch, rider_ops, cancellation, maintenance, travel (planner + condition),
              travel_effects (condition change), map_views (role-scoped maps), queries
  adapters/   db, bus, routing/{osrm, matrix, points, service, breaker, fake(test only)}, clock
  api/        FastAPI app, auth, idempotent commands, schemas, routes, WebSocket hub
  workers/    relay, store, dispatch, scheduler, migrate, health
map/          zone.json, tools.json (pinned images), manifest.json, profiles/ (two-wheeler + upstream car.lua)
scripts/      check.py, dev.py, map.py, bench_routing.py
tools/osmium/ tool-only image (Debian slim pinned by digest + osmium-tool=1.18.0-1)
```

**Interfaces** (`backend/app/ports.py`): `RoutingProvider` (`OsrmRouting` live; `MatrixRouting` offline, no network;
`FakeRouting` unit tests only), `Clock`, `EventBus`, `DispatchPolicy` (longest idle), `EtaEstimator` (baseline).
`ROUTING_MODE=live` (default) or `benchmark` (matrices only, no network; for Step 3).

## 4. How routing is used

* **Fallback for travel time:** live OSRM → matching matrix → matching cached result → unavailable. *Matching* = same
  map checksum, profile hash, OSRM version and image digest, ordered points and `closure_version` (fixed at 0).
  **Dry data is never used for heavy rain.** All travel times come from OSRM's `table` service (live or the matrix
  built from it), so live answers and fallback always agree; `route` is used only to draw lines.
* **Circuit breaker per OSRM instance per process** (300 ms timeout, last 20 calls, ≥ 10, opens at ≥ 50 %, 10 s wait,
  3 half-open trials). Timeouts, connection errors, 5xx and wrong data versions count as failures; a valid
  "no route" or a bad request does not (logged).
* **Unavailable:** "ETA unavailable", no new assignment and an ops alert; existing orders are kept. If the store
  choice itself cannot be calculated, checkout reserves nothing and asks the customer to retry (HTTP 503).
* **Route lines:** live OSRM or an exact matching cached shape; otherwise "Route line unavailable" (never a straight line).
* **No locks during network calls.** Checkout and dispatch fetch road data first, then lock and recheck (order and
  rider versions, travel condition, stock). Orders and offers store **base** road values for both profiles, so
  acceptance, ETA updates and condition changes re-plan without any network call.

**Store choice:** among stores that can reserve every item, lowest planned road time to the customer; ties by
distance, then store ID. If stock changed during routing, the next ranked store is tried (no overselling).

**Rider choice:** longest-idle eligible rider, one order per trip; candidates scored in one batched `table` call.

**Safety Guard:** cautious time = (max(rider→store, remaining picking) + store→customer + handover) × 1.25; planning
cap 30 km/h (dry, light) or 20 km/h (heavy); rechecked on acceptance with the current condition; missing data → no
assignment. Step 1 rules (4 h continuous work, 30 min break, 9 h shift, …) unchanged.

**ETA:** max(remaining picking, rider arrival) + store→customer + handover, under the current condition. Before
assignment the rider arrival is the assumed 3 minutes ("estimate"). After collection: planned travel from the store
since collection + handover ("estimate", no live position). The first ETA is never overwritten; the routing source,
data version and condition are saved with every ETA.

**Travel conditions** (assumptions, configurable; set by ops → *Service health* → **routing preview**, not full Rain Mode):

| Condition | Road data | Adjustment |
| --- | --- | --- |
| `DRY` | dry | time-of-day factor |
| `LIGHT` | dry | time-of-day × 1.2 |
| `HEAVY` | rain | time-of-day × 1.2, handover + 1 min |

Time-of-day factors (Asia/Kolkata, start included, end excluded): 08:00–11:00 = 1.3, 17:00–21:00 = 1.4, else 1.0.
All adjustments happen in one place (`domain/travel.py: TravelRules.adjust`). A change is saved for all processes,
published on `world.events`, ETAs are re-planned and ops is alerted if an accepted trip could now cross a safety
limit (riders are never asked to speed up).

**Riders' locations:** a saved point (start point) or last-known point (their last delivery point). No GPS, no
animation, no invented movement; after a delivery the saved point becomes that delivery point.

## 5. Map data, profiles and OSRM

| Item | Value |
| --- | --- |
| Source | Geofabrik India Southern Zone, `https://download.geofabrik.de/asia/india/southern-zone-latest.osm.pbf` |
| Downloaded | 2026-11-26, 560,453,941 bytes; MD5 matches Geofabrik `a9e55b3a…e315`; SHA-256 `a4f1f263…c0ad`; OSM data as of 2026-11-25 21:22:46 UTC |
| Zone | 10 × 10 km around 12.9716 N, 77.5946 E: bbox `77.548508,12.926381,77.640692,13.016819`. (The 8 × 8 km default left stores S1/S2 < 2 km from the edge; approved change.) Every store ≥ 2 km inside |
| Clip | osmium 1.18.0, strategy `complete_ways`, 8 s → 8.0 MiB, SHA-256 `ec5ab0c1…1276` (869,109 nodes, 199,166 ways, 1,831 relations) |
| OSRM | `ghcr.io/project-osrm/osrm-backend:v26.11.0-arm64-debian`, digest `sha256:d0aca1e4…160ce`, MLD |
| Build | dry 3.0 s / 30.8 MiB, rain 3.4 s / 30.7 MiB (peak ≈ 200 MiB); data versions `ec5ab0c10d21-dry-ea7502d53c7d`, `…-rain-…` |
| Points | 2,053 (3 stores, 20 customers, 30 rider starts, 2,000 generated, seed 20261126); 217 generated rejected and replaced; snap ≤ 100 m (median 11.8 m) in both profiles; 7 Step 1 demo points that were 102–222 m from a road were moved to their nearest road point (approved; originals kept, migration 0002 reversible) |
| Matrices | 2,053 × 2,053 per profile, 441 table calls in ≈ 38 s each, 0 unreachable pairs; float32, 22.3 / 22.6 MiB compressed (32.2 MiB raw); 100 random pairs per profile equal live `table` within 0.0 s and ≤ 0.1 m |
| Road layer | 24,428 ways, 4.4 MiB GeoJSON (0.6 MiB gzipped), served by FastAPI |

**Reproducibility (verified in a clean clone, 2026-11-27):** from the same source file, `clip` gives a byte-identical
`zone.osm.pbf`, `build` gives identical data versions, `points` gives identical points (only the `created_at` field of
`points.json` differs), and `matrix` gives **identical travel times in all 4.2 million cells per profile**; distances
differ by exactly 0.1 m in about 0.02 % of cells (OSRM rounding), inside the documented tolerance. Runs that must be
exactly repeatable therefore record the checksums of the matrix files they used.

`map.py build`, `points` and `matrix` write into `.new` folders and replace the working data only after their own
checks pass. Every build verifies the clipped file's SHA-256 first. On x86 machines set `OSRM_IMAGE` in `.env` to the
amd64 tag of the same release (pin its digest the same way).

**Two-wheeler profiles** (`map/profiles/`): generated from the pinned OSRM v26.11.0 `car.lua` by
`make_base.py` (16 checked substitutions). Wrappers set the cap: **dry ≤ 30 km/h, rain ≤ 20 km/h**. The cap is applied
after road-type defaults, `maxspeed` tags and surface limits and before routing weights are computed, so lower road
limits stay lower and weights are consistent. **Access rules (project assumptions, not verified traffic law):**

1. Access tags read in order `motorcycle` → `motor_vehicle` → `vehicle` → `access`. Allowed: `yes, motorcycle,
   motor_vehicle, vehicle, permissive, designated, hov`. Blocked: `no, agricultural, forestry, emergency, psv, bus,
   taxi, share_taxi, minibus, foot, emergency_vehicle, restricted, military, official`. Start/end of a trip only:
   `private, delivery, destination, customers, permit, residents`.
2. One-way: first of `oneway:motorcycle`, `oneway:motor_vehicle`, `oneway:vehicle`, `oneway`; roundabouts are one-way.
3. Turn restrictions: `restriction:motorcycle`, `restriction:motor_vehicle`, `restriction:vehicle` and `restriction`; `except=motorcycle` honoured.
4. Never routed: motorways, motorway links, footways, pedestrian roads, cycleways, paths, steps, bridleways,
   corridors, platforms, elevators, escalators (whatever their access tags say); no ferries or shuttle trains.
5. Avoided: `area=yes`, reversible one-ways, impassable, HOV-only, construction (except no/widening/minor), proposed.
6. Barriers as in the car profile (bollards block; gates/lift gates pass with 60 s penalty).
7. Physical limits: width 0.9 m, height 1.5 m, length 2.1 m, weight 250 kg.
8. Speeds: road-type defaults (trunk 85, primary 65, secondary 55, tertiary 40, residential/unclassified 25,
   service 15, living street 10 km/h), `maxspeed` × 0.8, surface limits — then capped at 30 / 20 km/h.

**Speed tests** read segment speeds from route annotations (m/s → km/h). OSRM stores durations rounded to 0.1 s, so
inner segments pass at `duration ≥ distance / cap − 0.05 s`; the partial first/last segments of a route at −0.15 s
(largest observed 0.123 s); route averages must be ≤ the cap with no tolerance.

**Licence and the exact map file.** OpenStreetMap data is © OpenStreetMap contributors under the
[ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/); every map shows the attribution. Geofabrik's `latest`
file changes daily, so the file used here is identified by its SHA-256 in `map/manifest.json`. To reproduce exactly:
obtain `zone.osm.pbf` (8 MiB) from someone who has it — sharing it is allowed under the ODbL with attribution and
share-alike for derived databases — put it at `data/map/clipped/zone.osm.pbf`, then run `map.py build`, `points`,
`matrix`, `verify`; the build refuses any file whose checksum differs. Large map files are never committed.

## 6. Five-minute demo

1. `python3 scripts/dev.py up`; open `/ops`, `/rider`, `/customer`, `/store` in four tabs.
2. **Ops** → *Enter operations* → *Location view*: road map with stores, all 30 riders at their saved points and the
   routing panel (mode, condition, data and matrix versions, per-OSRM breaker state and latency).
3. **Rider** → *Aarav (R01)* → *Go on duty*.
4. **Customer** → *Demo Customer 01* → add two products → *Cart* → *Place order*. The ETA card says
   "live road routing, dry conditions"; the *Delivery route* map shows the planned road route from the chosen store.
5. **Rider**: the offer appears live with the planned route to the store and on to the customer → *Accept*.
6. **Store** → the store shown in Ops → *Map* tab: the assigned rider at their saved point and both route legs.
   Back to *Order queue* → *Start picking* → tick items → *Mark packed*.
7. **Rider** → *I'm at the store* → *Collect order* → *Mark delivered*. The rider's saved point is now the delivery point.
8. **Ops** → *Service health* → **routing preview** → *Heavy rain*: ETAs are re-planned with the 20 km/h rain data
   and +1 minute handover; switch back to *Dry*.
9. Resilience: *Force failure* → place another order: travel times come from the saved matrix ("saved road matrix"),
   maps show "Route line unavailable"; switch back to *Normal*.

## 7. Tests

`python3 scripts/dev.py test` (latest run: **163 backend tests, 3 frontend tests, 2 end-to-end runs — all passing**).

| Step 2 requirement | Test |
| --- | --- |
| 1 lng/lat never swapped | `tests/routing/test_live_speed_caps.py::test_longitude_latitude_order_is_correct` (+ single conversion functions `to_osrm`/`from_osrm`, `toLngLat`) |
| 2 one-way and access on controlled fixtures | `tests/routing/test_profile_fixtures.py` (11 access/one-way, 8 exclusion, 4 restriction cases × dry/rain) |
| 3 speed caps incl. defaults and `maxspeed` | `test_profile_fixtures.py::test_speed_defaults_maxspeed_and_cap` (14 × 2) and 200 real routes per profile |
| 4 matrix mode repeatable, no network | `tests/integration/test_step2_routing.py::test_4_…` (fresh processes, different `PYTHONHASHSEED`, sockets blocked) |
| 5 mismatched matrices rejected | `test_step2_routing.py::test_5_…` (8 identity fields, changed points, dry-for-rain, corrupt bytes) |
| 6 conditions, factors once, boundaries | `test_step2_routing.py::test_6_…` |
| 7 stopping each OSRM → its breaker + matrix; recovery | `test_step2_routing.py::test_7_…[dry/rain]` |
| 8 no live and no matching data → no assignment | `test_step2_routing.py::test_8_…`, `test_api.py::test_13_and_step2_8_…` |
| 9 valid no-route does not open the breaker | `test_step2_routing.py::test_9_…` |
| 10 road-time store choice, no overselling | `test_step2_routing.py::test_10_…` (2 tests) |
| 11 eligibility uses the full trip, fails closed | `test_step2_routing.py::test_11_…` (3 tests) |
| 12 no access to other users' routes | `tests/integration/test_map_scopes.py` |
| 13 one order, four screens, maps, live and fallback | `frontend/e2e/full-order.spec.ts` (two runs) |

All Step 1 tests still pass; the only changed expectation is Step 1 test 13 (with live routing down an order now gets
its travel time from the matching matrix instead of "ETA unavailable"). Step 1 tests 1–15 live in
`tests/integration/test_checkout_and_stock.py` (1, 2, 8, 9), `test_api.py` (3, 13, 14),
`test_events_and_dispatch.py` (4–7), `tests/resilience/test_recovery.py` (10–12), `tests/unit/` (7, 13) and the
end-to-end spec (15).

## 8. Routing latency (measured)

Apple M1, 8 CPU threads, 8 GB RAM, macOS 26.5, Docker Desktop; OSRM v26.11.0 MLD; 6 s per cell; no errors.

| Request | Concurrency | calls/s | p50 ms | p95 ms | p99 ms | max ms |
| --- | --- | --- | --- | --- | --- | --- |
| dispatch table (31 → 2), dry | 1 | 76 | 12.4 | 13.8 | 26.3 | 165.4 |
| | 4 | 291 | 13.5 | 16.1 | 17.4 | 30.3 |
| | 16 | 441 | 34.7 | 52.0 | 65.9 | 161.7 |
| | 32 | 448 | 67.0 | 102.3 | 119.9 | 281.9 |
| route shape, dry | 1 | 594 | 1.6 | 2.5 | 3.3 | 13.3 |
| | 4 | 2,079 | 1.8 | 2.7 | 3.5 | 20.7 |
| | 16 | 2,165 | 7.0 | 12.5 | 16.3 | 39.4 |
| | 32 | 2,159 | 13.7 | 26.6 | 34.4 | 88.9 |

Rain is within a few ms of dry (full table in `data/bench/`). All values stay below the 300 ms breaker timeout.
**This measures routing only; it does not prove the dispatch target at 500+ active orders** (Step 3).

## 9. Known limits

* One laptop is a single point of failure; no replicas, backups or Redis Sentinel.
* No simulator, rider movement, return trips, batching, smart dispatch, ML or Rain/Shortage Mode actions yet.
* Map data may be incomplete or out of date; no live traffic, road closures or flooding (`closure_version` stays 0).
* Travel condition factors and two-wheeler access rules are assumptions; speed checks cover planned travel only.
* Rider positions are saved or last-known points, not GPS. ETAs after collection have no live position.
* The OSRM image pin is arm64; x86 machines must pin the amd64 tag of the same release.
* Demo login is not production authentication; synthetic data only.

## 10. Next: Step 3 (not built)

A repeatable city simulator (SimPy, in-memory storage, `MatrixRouting`, scenario tapes) with rider movement, 30+
riders, thousands of daily orders, full-day baseline runs, an independent auditor and a live replay on the four screens.

## 11. Using your own PostgreSQL

Set `POSTGRES_MODE=local` and point `DATABASE_URL` / `TEST_DATABASE_URL` at a project user and two project
databases (`hyperspeed`, `hyperspeed_test`). `dev.py` never starts, stops or modifies other databases.
