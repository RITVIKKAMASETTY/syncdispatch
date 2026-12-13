# HyperSpeed — Steps 1 to 6

> This is the detailed manual for the original platform (Steps 1 to 6). For the project overview and the demo app, see the [main README](../README.md). Run every command from the repository root.

A quick-commerce delivery system that runs as a **simulation** with **synthetic data only**.

* **Step 1** built the architecture: one complete order flow across four live screens (customer, store, rider,
  operations), with reliable events, a baseline dispatcher and a Safety Guard.
* **Step 2** replaced the temporary straight-line travel estimates with **real road routes** (self-hosted OSRM on an
  OpenStreetMap extract of central Bengaluru), two-wheeler dry/rain profiles, precomputed travel-time matrices,
  travel conditions, and **maps on all four screens**.
* **Step 3** added a repeatable **city simulator** (SimPy benchmark mode, scenario tapes S1–S6, an independent
  auditor, KPIs and reports), a **frozen baseline** to compare later policies against, and a **live replay** that
  drives the real API, workers and four screens on one shared accelerated simulated clock. See [§10](#10-step-3-city-simulator-and-baseline).

> **Important limits.** One laptop runs everything, so it is a **single point of failure**. Nothing here proves
> faster or safer delivery: the Step 3 simulator uses **synthetic** demand, riders and stock, and a simulation does
> **not** prove real-world performance; the baseline is a **reference point, not an improvement**. Map data **may be incomplete or out of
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

`python3 scripts/dev.py test` (latest **full** run, at the end of Step 2: **163 backend tests, 3 frontend tests, 2
end-to-end runs — all passing**). The full suite has **not** been re-run after the Step 3 changes (see below).

**Step 3 tests** (`backend/tests/sim/`, `backend/tests/contracts/`):

| Step 3 requirement | Test | Status |
| --- | --- | --- |
| 1 same tape from fresh processes (different `PYTHONHASHSEED`) | `tests/sim/test_tapes_and_repeatability.py::test_1_…` | passed during Step 3 work |
| 2 same tape + policy → identical event log and KPIs | `…::test_2_…` | passed during Step 3 work |
| 3 scenarios change only the named conditions | `…::test_3_…`, `…::test_scenarios_…` | passed during Step 3 work |
| 4 benchmark uses no network, PostgreSQL, Redis or OSRM | `…::test_4_…` | passed during Step 3 work |
| 5 policies cannot see the future or hidden values | `…::test_5_…` (spy policy, object-graph walk, hidden-value variation) | passed during Step 3 work |
| 6 memory and SQL storage obey the same contracts | `tests/contracts/test_storage_contracts.py` (memory + PostgreSQL) | 8 passed during Step 3 work |
| 7 capacity limit boundaries (70 %/85 %, 30-min quote, feasibility, fail closed, stress bypass) | `tests/sim/test_capacity_rules.py` | 8 passed during Step 3 work |
| 8 shift ends, breaks, return legs, rain re-plan never faster, overnight cleanup | `tests/sim/test_behaviour_audit_kpis.py::test_8_…` | written, **not run** |
| 9 auditor catches injected violations | `…::test_9_…` | written, **not run** |
| 10 every attempt and stock unit accounted for | `…::test_10_…` | written, **not run** |
| 11 KPIs match a hand-calculated example | `…::test_11_…` | written, **not run** |
| 12 S6 reaches ≥ 500 active orders, latency measured | `…::test_12_…` | written, **not run** (the batch in §10.5 measures it) |
| 13 live replay pause/resume/speed/restart/reset, no duplicates or mixed runs | — | **not written** |
| 14 four-screen browser flow in live replay with server-side access checks | — | **not written** |

Tests 1–7 passed before the last Step 3 changes (shared `rider_window`, live capacity check, run ids) and have not been
re-run since; on request, Step 3 was finished without further test runs. Run `python3 scripts/dev.py test` before
relying on it.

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
* No batching, smart dispatch, ML or Rain/Shortage Mode actions yet (Step 4+). The simulator's demand, stock, riders,
  picking and travel variation are synthetic assumptions (see §10.3).
* Map data may be incomplete or out of date; no live traffic, road closures or flooding (`closure_version` stays 0).
* Travel condition factors and two-wheeler access rules are assumptions; speed checks cover planned travel only.
* Rider positions are saved or last-known points, not GPS. In live replay the ops map shows SIMULATED positions along
  planned routes (labelled). ETAs after collection have no live position.
* The OSRM image pin is arm64; x86 machines must pin the amd64 tag of the same release.
* Demo login is not production authentication; synthetic data only.

## 10. Step 3: city simulator and baseline

> **Disclaimers.** All demand, customers, riders, stock and picking/travel variation are **synthetic**. A simulation
> does **not** prove real-world performance. The frozen baseline is a **reference point, not an improvement**.
> Safety limits are assumed project limits, not verified legal limits.

### 10.1 Commands

```bash
python3 scripts/sim.py tape    --scenario S3 --seed 1                 # build + save a scenario tape (SHA-256 printed)
python3 scripts/sim.py run     --scenario S3 --seed 1 --policy baseline
python3 scripts/sim.py runs    --scenarios S1,S2,S3,S4,S5,S6 --seeds 1-20 --name baseline-frozen-v2
python3 scripts/sim.py roster  --sizes 200,250,300,350,400 --seeds 1-5   # roster sizing (S1)
python3 scripts/sim.py freeze  --roster 300 --window-min 15 --decided-by "<name>"
python3 scripts/sim.py compare --policies baseline,test-nearest --scenario S1 --seeds 1-5
python3 scripts/sim.py audit   data/sim/runs/<run_id>                  # re-audit a saved event log
python3 scripts/sim.py live    --scenario S3 --seed 1 --speed 60 [--paused] [--no-browser]
```

Windows: `py scripts\sim.py ...`. The script re-runs itself inside `.venv`. Seeds: **development 1–20**;
**training 100–199** need `--training`; **final evaluation 1000–1009 are refused** in Step 3 (not used or inspected).

### 10.2 Two modes, one set of rules

```
                      scenario tape (S1..S6, seed)  -- SHA-256, keyed RNG streams, no future access
                                   |
           +-----------------------+------------------------+
           | BENCHMARK (repeatable numbers)                 | LIVE REPLAY (watching / testing)
           | one process, SimPy clock, in-memory            | real API + workers + PostgreSQL + Redis
           | StockLedger/AssignmentBook, MatrixRouting,     | ONE shared run clock (table run_clock, 1x/10x/60x)
           | no PostgreSQL / Redis / OSRM / network         | simulated actors act ONLY via the HTTP API
           |                                                | (live_driver: Idempotency-Key = run id + tape event)
           +-----------------------+------------------------+
                                   |
        SHARED RULES (one copy):  domain.flow  rank_stores / plan_trip / select_rider / break_due / should_end_shift
                                  domain.safety_guard (full trip incl. return leg, scheduled shift end)
                                  domain.capacity  rider_window + decide (70 % / 85 % / 30-min quote / feasibility)
                                  domain.travel TravelRules.adjust     domain.work WorkLedger    domain.states
                                  sim.engine.leg_values (hidden travel variation; also used by the live driver)
        STORAGE CONTRACTS:        StockLedger / AssignmentBook / ProcessedLog: memory + SQL, same contract tests
                                   |
        independent AUDITOR (no domain imports) re-checks every event log; KPIs; HTML report; training export
```

The baseline policy is the Step 1/2 dispatcher: **longest-idle** rider first, first one whose full road trip passes
the Safety Guard; after each delivery the rider **rides back to the nearest store** by road and is eligible again on
arrival; breaks are taken at a safe point (idle at a store) by the shared break policy; the shared **capacity limit**
refuses an order (`REFUSED_CAPACITY`) when it cannot be delivered safely and on time; `REFUSED_STOCK` when no single
store can reserve the whole cart.

### 10.3 Scenario assumptions (synthetic, `sim/config.json`; scenarios unchanged in `sim-config-4`)

| | |
|---|---|
| Day | 2026-03-02 (Asia/Kolkata), orders 07:00–23:00, hard stop 02:00 next day |
| Demand | ≈ 2,500 attempts/day, non-homogeneous Poisson (thinning), hourly profile with lunch (12–14) and dinner (19–21) peaks; area weights on a 1 km grid (lognormal σ 0.6); Zipf(1.05) product popularity; baskets 1–6 lines; missing-item choice + backup |
| Stores | 3 stores, 4 pickers (6 at 12:00–14:00 and 19:00–21:30, 2 after 23:00); picking 80 s + 25 s/line + 6 s/extra unit × clipped lognormal (σ 0.2, 0.7–1.6) |
| Stock | opening cover 0.43 of expected daily units (min 3), restocks 11:00 (0.28) and 18:30 (0.33); calibrated so stock-outs sometimes happen (≈ 2 % refusals) |
| Riders | four shift templates (07:00–15:30, 11:00–19:30, 15:00–23:30, 18:30–23:30), one shift per rider per day, staggered planned breaks; ≥ 30 on duty at peaks |
| Travel | base road time from the matrices, condition and time-of-day factors (TravelRules), hidden variation clipped lognormal (median 1.0, 0.85–1.5) keyed by seed/origin/destination/15-min bucket/condition; actual = max(base, planned × variation); worse weather re-plans the remaining time of legs in progress (never faster) |
| Handover | planned handover × clipped lognormal (σ 0.35, 0.5–3.0) |
| S1 | normal day |
| S2 | S1 + dinner surge ×1.8, 19:00–20:30 (base orders untouched) |
| S3 | S2 + heavy rain 19:15, light 20:15, dry 20:30 (heavy rain uses the rain road data) |
| S4 | S2 + 30 % of dinner-shift riders absent (revealed only at their shift start) |
| S5 | S2 + the 18:30 restock of the top 60 SKUs delayed 60 min |
| S6 | decision stress: burst of 1,100 extra orders 19:00–19:20, capacity limit **bypassed (stress only)**, Safety Guard still applies |

Tape checksums (seed 1, roster 300) and the config checksum are listed in §10.5 with the results.

### 10.4 Frozen baseline (approved)

`sim/frozen-baseline.json` (config `sim-config-4`): **roster 300 riders**, **service window 15 minutes**
(sensitivity at 10 and 20 min) and the shared **planning reserve of 15 minutes**: all three were recommended by Claude
and **approved by the user on 2026-11-27**. Roster rule: smallest roster on development seeds 1–5 (S1) with zero
safety violations, capacity refusals ≤ 2.5 % of attempts and ≥ 30 riders on duty at every peak. To change anything:
edit `sim/config.json` (new `config_version`), then
`python3 scripts/sim.py freeze --roster N --window-min W --decided-by "<you>"` and re-run the batch.

Roster sizing (S1, seeds 1–5, earlier sweep): 200 riders 11.9 % on time / 340 capacity refusals per day;
250 → 16.0 % / 124; **300 → 20.6 % / 52 (2.1 %)**, ₹141 per delivery; 350 → 21.2 % / 23, ₹156; 400 → 21.9 % / 12, ₹171.
On-time plateaus near 300 because the longest-idle baseline often sends a rider from another store (median ride to
the store ≈ 5.9 km); that is exactly what Step 4 policies can improve.

### 10.5 Baseline results (frozen baseline, development seeds 1–20, config `sim-config-4`)

Laptop: Apple M1 (8 cores), 8 GB RAM, macOS 26.5, Python 3.13.3. Config sha256 `4fed739ab83ff6dd66142999ccb61a3ad6d069a8de3bdfbc5e9ad1b9505f1ee2`.
All 120 runs are audit-valid; stock is conserved in every run; every attempt has exactly one outcome.

| KPI (mean ± SD, dev seeds 1–20) | S1 | S2 | S3 | S4 | S5 | S6 |
|---|---|---|---|---|---|---|
| Runs · audit-valid | 20 · 20 | 20 · 20 | 20 · 20 | 20 · 20 | 20 · 20 | 20 · 20 |
| On-time ≤ 15 min (all attempts) | 18.9% ± 1.3% | 14.6% ± 1.1% | 15.0% ± 1.2% | 13.7% ± 1.2% | 14.7% ± 1.2% | 9.7% ± 0.9% |
| On-time ≤ 10 min | 5.8% ± 0.6% | 4.4% ± 0.5% | 4.6% ± 0.5% | 4.2% ± 0.5% | 4.5% ± 0.5% | 2.9% ± 0.4% |
| On-time ≤ 20 min | 32.9% ± 1.6% | 26.6% ± 1.4% | 26.5% ± 1.4% | 24.2% ± 1.5% | 26.5% ± 1.5% | 16.6% ± 1.1% |
| Delivery median (min) | 23.6 ± 0.5 | 24.7 ± 0.4 | 24.5 ± 0.5 | 25.0 ± 0.5 | 24.7 ± 0.4 | 31.3 ± 0.9 |
| Delivery p95 (min) | 39.7 ± 0.8 | 44.3 ± 0.7 | 52.3 ± 1.7 | 46.7 ± 1.1 | 44.2 ± 0.8 | 211.7 ± 3.9 |
| Wait for rider mean (min) | 1.7 ± 0.4 | 3.9 ± 0.4 | 3.6 ± 0.4 | 5.3 ± 0.4 | 3.7 ± 0.4 | 44.0 ± 1.4 |
| ETA error mean abs (min) | 9.7 ± 0.3 | 10.1 ± 0.3 | 11.6 ± 0.3 | 10.6 ± 0.3 | 10.3 ± 0.3 | 51.2 ± 1.4 |
| Attempts | 2490 ± 42 | 2782 ± 50 | 2782 ± 50 | 2782 ± 50 | 2782 ± 50 | 3590 ± 42 |
| Delivered | 2375 ± 33 | 2471 ± 32 | 2352 ± 33 | 2321 ± 25 | 2462 ± 31 | 2751 ± 34 |
| Refused capacity | 64.8 ± 12.9 | 237.5 ± 28.7 | 386.4 ± 30.1 | 425.9 ± 37.4 | 216.2 ± 33.1 | 0 (stress bypass) |
| Refused stock | 50.7 ± 16.8 | 73.7 ± 18.1 | 43.4 ± 15.0 | 34.6 ± 9.7 | 103.7 ± 23.9 | 742.2 ± 47.3 |
| Unfinished at hard stop | 0 | 0 | 0 | 0 | 0 | 96.7 ± 29.7 |
| Orders / paid rider-hour | 1.13 ± 0.02 | 1.17 ± 0.02 | 1.12 ± 0.02 | 1.27 ± 0.01 | 1.17 ± 0.01 | 1.30 ± 0.02 |
| Utilisation | 46.7% ± 0.7% | 47.9% ± 0.5% | 48.1% ± 0.6% | 50.7% ± 0.6% | 48.0% ± 0.6% | 53.2% ± 0.6% |
| Return-travel share | 20.8% ± 0.5% | 21.4% ± 0.4% | 21.4% ± 0.5% | 22.7% ± 0.5% | 21.3% ± 0.4% | 24.0% ± 0.5% |
| Stock availability | 98.0% ± 0.7% | 97.4% ± 0.6% | 98.4% ± 0.5% | 98.8% ± 0.3% | 96.3% ± 0.8% | 79.3% ± 1.2% |
| Cost per delivery (assumed rates) | ₹145 ± 2 | ₹140 ± 2 | ₹145 ± 2 | ₹132 ± 1 | ₹141 ± 1 | ₹130 ± 2 |
| Trips/hour CV (fairness) | 0.12 ± 0.01 | 0.13 ± 0.01 | 0.14 ± 0.01 | 0.14 ± 0.01 | 0.12 ± 0.01 | 0.16 ± 0.01 |
| Safety violations (auditor) | 0 | 0 | 0 | 0 | 0 | 0 |
| Max continuous work seen (min) | 227.6 | 227.5 | 227.5 | 227.5 | 227.6 | 227.5 |
| Dispatch latency p99 / max (ms) | 1.2 / 7.3 | 31.6 / 52.8 | 40.2 / 72.0 | 52.1 / 100.1 | 6.5 / 21.2 | 773 / 2,215 |
| Max active orders | 126 ± 8 | 186 ± 5 | 188 ± 6 | 142 ± 4 | 185 ± 5 | 972 ± 23 |
| Wall time per simulated day (s) | 11.1 ± 1.9 | 28.5 ± 3.1 | 29.5 ± 3.3 | 31.4 ± 3.0 | 31.2 ± 5.4 | 375.5 ± 51.2 |

**S6 (decision stress):** 932–1,013 active orders at once in every seed (≥ 500 required). Decision latency p99 up to
1,027 ms; the slowest single decision took 3.2 s, so the **under-2-second target is NOT met for every decision**
(≥ 99.86 % of decisions were under 2 s in every seed). The 2,500-order day (S1) runs in about 11 s, well inside the
2-minute target; S6 days take about 6 minutes.

Tape and event-log checksums (seed 1):

- S1 tape `fa48ee46538c375b631c833382a176e64a4b6caf7a781749b8113934f4b51be6`, events `defe202c0357b25ffd95c832fdc97f34f25fc095eae5939b26e5b73470909db9`
- S2 tape `92999d2e8cc165e478b422fd07e66836e82ab685eae01e54e3ebbe480f9252ca`, events `52efd352756a700716ecd3acb042e138cc1c390ab78c71af61c077ac4c3eaa92`
- S3 tape `e29faf20807a4f2e595711d1954810205c5ea9d1a4d85d1a61f24fcd45d8b2a5`, events `b1221004511e582ee48d77d2ec8fb925e45dfa51b41249aad9b5c57ac1d4c8de`
- S4 tape `aa1684c1e84652059cfdf01ab8fca35064503ce7501e1706cdec228cd44f42cf`, events `eba5a56156c4d346b0b1056d90d269d3714cb829df1bda962cd4650c5694ba58`
- S5 tape `a7e370722da05406ff3884c9d3ed4cca8051129db4c24c7053590558cf1be2b9`, events `71bc82c0d943617f2263d4e85b34a5bd3919cfe4537f8176fc37a84d56c3b11c`
- S6 tape `25744884467f5ab81850aab5a87480500f9e83a379d0926d4e5c9f4766a5212b`, events `88858458c5461ea0dda460f9f75ab6cccd7074e28f1d6838cbccbbf6a4baf0f4`

Every run folder's `manifest.json` lists all checksums (config, tape, event log, map, matrices, locks, code commit).

### 10.6 Safety finding and the approved planning reserve

With the original config (`sim-config-3`, no planning reserve) **13 of 108 development days** had one rider exceed
the 4-hour continuous-work limit (worst **244.1 min**), always because unpredictable travel delay made the last trip
of a stint longer than its cautious plan (first seen: rider SR115, S1 seed 1 stock variant, 241 min). These runs were
kept, not deleted. The user approved a shared **15-minute planning reserve** (`safety.planning_reserve_s = 900`): an
offer's cautious trip must now end ≥ 15 min before the limit, and the break rule uses the same limit.

| Scenario | days (reserve off / on) | audit-valid | max continuous work (min) | on-time | refused capacity |
|---|---|---|---|---|---|
| S1 | 20 / 20 | 18 / 20 | 244.1 / 227.6 | 19.4% / 18.9% | 56.8 / 64.8 |
| S2 | 20 / 20 | 18 / 20 | 244.1 / 227.5 | 15.4% / 14.6% | 231.4 / 237.5 |
| S3 | 20 / 20 | 17 / 20 | 244.1 / 227.5 | 15.6% / 15.0% | 380.1 / 386.4 |
| S4 | 20 / 20 | 17 / 20 | 244.1 / 227.5 | 14.4% / 13.7% | 411.3 / 425.9 |
| S5 | 20 / 20 | 18 / 20 | 244.1 / 227.6 | 15.5% / 14.7% | 204.3 / 216.2 |
| S6 | 8 / 8 (seeds 1–8) | 7 / 8 | 241.5 / 227.5 | 9.5% / 9.4% | 0 / 0 |

The reserve costs about 0.5–0.8 percentage points of on-time success and a few more capacity refusals; in exchange
no rider exceeds the limit in any of the 120 frozen-baseline days. (S6 seeds 9–20 were not run without the reserve.)


### 10.7 Live replay

```bash
python3 scripts/sim.py live --scenario S3 --seed 1 --speed 60
```

* Opens **http://localhost:5181/ops** (API on 127.0.0.1:8011). Customer `/customer`, Store `/store`, Rider `/rider`
  on the same address. Every screen shows a **“Live replay · simulated clock”** banner.
* A **separate stack**: database `hyperspeed_live`, Redis logical db 2, its own ports. The Step 1/2 demo database and
  Redis db 0 are never touched. Each start (and each reset) wipes **only** the live-replay database and Redis db,
  migrates, loads the tape (roster, opening stock, one synthetic customer per delivery point) and writes the run clock.
* **One shared run clock** (`run_clock` row): every process computes `anchor_sim + (wall − anchor_wall) × speed`;
  pause freezes it everywhere; 1×/10×/60× re-anchor so simulated time stays continuous. Scheduler business jobs keep
  their simulated-time resolution at any speed; heartbeats stay in real time.
* **Run ids everywhere**: every record (orders, items, reservations, picking, assignments, outbox, alerts, safety
  violations, audit, dead letters) and every event carries `run_id`. Commands carry `X-Run-Id`; a command for an
  earlier run gets **409 STALE_RUN**, and while resetting every command gets 409 RUN_RESETTING. Workers acknowledge
  and ignore events of another run; the WebSocket hub forwards only the current run's events and tells screens to
  re-snapshot when the run changes.
* **Ops → Live replay tab**: Start/Pause/Resume, 1×/10×/60×, **Reset** (type `reset`), live KPIs of the current run
  (attempts, delivered, on-time share within the window over all attempts, **service-window breaches**, refusals,
  average delivery, safety violations), simulated-actor progress, **manual switch** for any store or rider (the
  simulator stops acting for it; sign in as it and use its screen; switching back re-reads its state), and the map of
  **simulated rider positions** along planned road shapes (throttled to 1 s, `rider.telemetry` stream, labelled
  *simulated, not GPS*).
* Simulated actors (`app.sim.live_driver`) use only the HTTP API (customer checkout, store pick/pack, rider duty,
  accept, arrive, collect, deliver, **return arrived**, breaks; ops restocks and weather from the tape). They observe
  through read-only database queries and are restart-safe (same idempotency keys, state re-read from the database).
* The live system applies the same shared rules: return to the nearest store (`RIDER_RETURN_TO_STORE`), the shared
  capacity limit at checkout (`CAPACITY_LIMIT_ENABLED`; first ETA = capacity quote), Safety Guard on offer **and** on
  acceptance with the return leg, the scheduled shift end and the approved 15-minute planning reserve (also the default
  for the Step 1/2 demo, `PLANNING_RESERVE_S`). Live replay is for watching and testing; the benchmark
  numbers are the reference.

### 10.8 What each run saves (`data/sim/runs/<run_id>/`)

`manifest.json` (scenario, seed and seed class, roster, config/tape/event-log/map/matrix/lock checksums, code commit
and uncommitted-change flag, versions, laptop, wall time, stock conservation, every-attempt-has-an-outcome),
`events.jsonl.gz` (canonical event log), `orders.csv`, `riders.csv`, `inventory.csv`, `kpis.json`, `hourly.json`,
`audit.json`, `report.html`, `latency_wallclock.json` (outside the repeatable log) and `training/` (ETA features known
at confirmation time + target; demand hotspots). Tapes are saved to `data/sim/tapes/`. Batches go to
`data/sim/batches/<name>.json`. Results are never edited or hand-picked; invalid runs are kept and reported.

### 10.9 KPI definitions (short)

On-time success = delivered complete within the service window ÷ **all** attempts (refusals count as failures);
sensitivity at 10 and 20 min; delivery time mean/median/p95 (attempt → handover); ETA error = |delivered − first ETA|;
wait for rider = confirmation → offer; paid rider hours = scheduled shift (idle and breaks paid; absent riders unpaid);
orders per paid rider hour; utilisation = (to store + wait + delivery + handover) ÷ on-duty time excluding breaks;
return-travel share; stock availability = attempts some store could fill ÷ attempts; cost per delivery = (rider pay
₹110/h + travel ₹3.5/km + pickers ₹90/h) ÷ deliveries (assumed rates); workload fairness CVs; safety violations from
the independent auditor; dispatch decision latency p95/p99/max and share under 2 s (wall clock, measured outside the
repeatable log). Undefined values are shown as unavailable, never as 0. Comparisons report both the relative change
and the percentage-point difference.

## 11. Using your own PostgreSQL

Set `POSTGRES_MODE=local` and point `DATABASE_URL` / `TEST_DATABASE_URL` at a project user and two project
databases (`hyperspeed`, `hyperspeed_test`). `dev.py` never starts, stops or modifies other databases.

## 12. Step 4: safe, smarter dispatch (just-in-time assignment and batching)

> Results apply to this **synthetic simulation and its assumptions only**; they do not prove real-world delivery
> speed or safety. Gains may come only from better planning: never from higher speed, fewer breaks or hidden data.
> A shadow-mode pilot (the new planner proposing, the baseline deciding) is future work.

### 12.1 What changed (and what did not)

Both methods use the same tapes, roster, breaks, Safety Guard (with the 15-min reserve), capacity limit, stock rules,
travel data, picking (first-come), return to the nearest store, service window and independent auditor. The baseline
keeps its own code path (`Engine._dispatch_pass`, road-time store choice).

```
 order confirmed ──► StoreSelectionPolicy ─► shared capacity rule ─► reserve stock (atomic)
                     baseline: road time      (solo-trip estimate)
                     smart: earliest completion = max(bag ready incl. picker queue, rider arrival) + ride + handover
 dispatch cycle (events + 5 s simulated timer; live: events grouped ≤ 500 ms real time)
   1 waiting orders + riders idle now or free ≤ 10 min (current trip + return included; breaks / shift ends first)
   2 solo trips: ≤ 10 SAFE riders per order by predicted arrival (fixed id tie-breaks)
   3 pairs: same store, ≤ 6 partners per order, both drop orders, safe-batching rules ─► keep only if better than 2 solos
   4 scipy linear_sum_assignment(riders × trips + wait/idle options); unsafe = impossible; greedy above a fixed size
   5 expansion: trips without a rider try further riders
   6 just-in-time: offer only when bag ready − travel to store − 15 s − 30 s ≤ now; the rest stays TENTATIVE
   7 commit: versions + Safety Guard (full trip) in one transaction; again on acceptance; one active trip per rider
```

| Rule | Value (configurable, `sim/smart-dispatch.json`) |
|---|---|
| Orders per trip | ≤ 2, same store, collected together, nothing added after leaving the store |
| Max added delay per order | dry 3 min, light rain 2 min, heavy rain: no batching (pairs split before collection) |
| Added delay | completion in the pair − completion if that rider delivered the order alone as soon as order and rider are ready |
| Never | turn an order predicted on time alone into one predicted late |
| Minimum rider time saved by pairing | 2 min (vs the two solo trips, waits and returns included) |
| Packed-bag hold | ≤ 3 min waiting for its pair; otherwise the pair is split before collection and replanned |
| Planning window / shortlist | 10 min / 10 safe riders per trip |
| Just-in-time | release = bag ready − travel to store − 15 s response − 30 s buffer |

**Score** (seconds-equivalent, lower is better):
`1.0·Σ predicted delivery time + 3.0·Σ lateness beyond 15 min + 0.5·rider busy time (incl. return) + 0.2·Σ packed-bag
wait + 0.3·rider wait at store + 120·(rider work share − 0.5) + 60·(orders moved away from their tentative rider)`.
Delivery time already includes what the customer waits; bag and rider waits are counted again with small weights on
purpose because they cost something else (bag quality, rider time). **Waiting cost** of an unassigned trip =
Σ (1,000,000 + 5·age s + 100,000 if late-predicted or bag packed > 10 min), so waiting is never artificially cheap,
aged orders gain priority (no starvation) and late orders / old bags go first whenever a safe trip exists.
Workload balance never overrides safety (unsafe matches do not exist in the matrix). Pair choice before matching is a
heuristic, not a proof of optimality.

### 12.2 Live system

* `DISPATCH_POLICY=smart` (default `baseline`): the dispatch worker (single copy, advisory lock) runs the same
  policy from a PostgreSQL snapshot and the local matrices (`app/services/smart_dispatch.py`).
* Migration `0006` (reversible): `trips` (one ACTIVE trip per rider, 1–2 orders), `assignments.trip_id`,
  `decision_explanations`. Steps 1–3 assignments keep their old uniqueness rule; no data is lost.
* Batched orders stay separate orders (own state, ETA, delivery time) sharing one trip. Accepting, arriving and
  declining apply to the whole trip; collection needs **both** bags packed; the rider rides back only after the last
  drop. Cancelling one order before collection keeps the other as a shorter trip. The scheduler splits a pair before
  collection in heavy rain or when one bag has waited > 3 min; after collection it only alerts ops.
* Screens: Ops **Why?** per order (store, rider, trip, predicted times, added delay, score parts, Safety Guard,
  rejected choices, matching/fallback, policy version) and batch / tentative labels; Store: expected rider arrival
  and packing order (picking stays first-come), "batch: pack both bags"; Rider: both drops of its own batch only,
  no countdown; Customer: only its own ETA and status.
* Live replay with the new method: `python3 scripts/sim.py live --scenario S3 --seed 1 --speed 10 --policy smart`.

### 12.3 Commands

```bash
python3 scripts/sim.py run      --scenario S3 --seed 1 --policy smart
python3 scripts/sim.py compare  --policies baseline,smart --scenarios S3 --seeds 1-20   # paired, HTML + CSV + JSON
python3 scripts/sim.py ablation --scenarios S3 --seeds 1-20                             # A..E (see 12.4)
python3 scripts/sim.py explain  data/sim/runs/<run_id> <order id>
python3 scripts/sim.py freeze-evaluation --approved-by "<name>"    # after sim/evaluation-plan.md is approved
python3 scripts/sim.py evaluate [--rerun]                          # frozen inputs only; never overwrites results
```

Judges can rerun a frozen result with `evaluate --rerun`: it refuses changed or uncommitted inputs (code, configs,
plan, map, matrices, locks) and writes a separate folder labelled as a rerun.

### 12.4 Ablation on development seeds (S3, seeds 1–20, policy `smart-2`, all 120 runs audit-valid; E−noBatch is the same configuration as D)

Each variant switches features through `sim/smart-dispatch.json`; every shared rule is unchanged. Saved:
`data/sim/ablation/ablation-S3-1-20.json` (every configuration and result).

| Variant | Meaning | Valid | On-time ≤ 15 min | Delivery mean | p95 | Cost / delivery | Batched | Refused capacity |
|---|---|---|---|---|---|---|---|---|
| A | frozen baseline | 20/20 | 15.0% | 26.6 min | 52.3 min | ₹145 | 0% | 386 |
| B | A + new store choice | 20/20 | 15.1% | 26.6 min | 53.1 min | ₹145 | 0% | 386 |
| C | B + improved matching | 20/20 | 44.0% | 16.6 min | 30.6 min | ₹127 | 0% | 215 |
| D | C + just-in-time assignment (= full without batching) | 20/20 | 43.8% | 16.6 min | 30.2 min | ₹127 | 0% | 216 |
| E | full method (D + batching) | 20/20 | 44.8% | 16.4 min | 29.4 min | ₹125 | 13.5% | 204 |
| E−JIT | full method without just-in-time | 20/20 | 45.3% | 16.4 min | 29.7 min | ₹126 | 6.7% | 206 |

What the switches show (association within this simulation, not proof of cause): almost all of the gain comes with
the **matching** step (C): riders are chosen by predicted arrival and the whole waiting set is matched at once
instead of offering each order to the longest-idle rider, which in the baseline often lives at another store. The
store choice alone changes little (B ≈ A). Just-in-time calling did **not** improve on-time success here (D 43.8 %
vs C 44.0 %; the full method without it scored 45.3 % vs 44.8 % with it) although it is meant to cut rider and bag
waiting; it is kept in the frozen method because the evaluation plan froze the full method before this ablation.
Batching adds about one point of on-time success and lowers cost slightly (13.5 % of deliveries paired).

### 12.5 Status of Step 4 items

| Item | Status |
|---|---|
| Store choice, matching, just-in-time, batching (simulator) | built |
| Auditor batch rules, trip-aware assignment books (memory + SQL) | built |
| Live smart dispatch, migration 0006, trip-aware rider actions, batch split job | built, **not run** |
| Ops "Why?", store arrival/packing order, rider batch drops | built (type-checked), **not run in a browser** |
| compare / ablation / freeze-evaluation / evaluate / explain | built, **not run** (compare's predecessor was) |
| Tests 1–17 of the Step 4 brief | **not written / not run** (by request) |
| Baseline unchanged by Step 4 code (test 1) | **not verified** (the check was stopped on request) |
| Ablation (S3, dev seeds 1–20) | **run** (§12.4), all 120 runs audit-valid |
| Final evaluation on seeds 1000–1009 | **run (§12.6): targets met, safety audit FAILED (6/50 runs)** |
| On-time target meaning (relative % vs percentage points) | **ask the organisers**; reported both ways |

### 12.6 Frozen final evaluation (seeds 1000–1009, plan approved 2026-11-28)

Frozen inputs: `sim/evaluation-freeze.json` (code sha `9603179…` at commit `74f2c84`, config `sim-config-4`, policy
`smart-1`). Results: `data/sim/evaluation/final-attempt3-74f2c84fde/` (HTML, CSV, JSON, every run folder).
Run history (nothing hidden): attempt 1 (`final-74f2c84fde`) aborted after 72/100 runs when the external drive
disconnected (kept, marked `ABORTED.txt`, never inspected); attempt 2 died the same way before writing anything;
attempt 3 ran from an internal-disk checkout of the same commit, was stopped after 81/100 runs when the session
ended, and the 19 missing runs were completed with the same frozen inputs (`RESUMED.txt`).

**Result: the delivery targets are met, but the evaluation FAILS the safety requirement** ("every safety audit must
pass"): 6 of the 50 Step 4 runs are audit-invalid (S1–S4 seed 1006, S5 seeds 1005 and 1006). All 50 baseline runs are
valid. Overall status: **FAIL** until the defects below are fixed and a new reserved seed set is evaluated.

Paired means over 10 seeds (baseline → Step 4), 95 % paired bootstrap interval of the difference:

| Scenario | on-time ≤ 15 min | delivery time mean | cost / delivered | delivered | audit-valid (Step 4) |
|---|---|---|---|---|---|
| **S3 (primary)** | 15.1% → 44.4% (+29.3 pp [28.3, 30.3]; +194% rel) | 1,596 → 991 s (−37.9%, [−615, −594] s) | ₹144.9 → ₹125.5 (−13.4%) | 2,352 → 2,488 (+5.8%) | 9 / 10 |
| S1 | 19.4% → 55.9% (+36.5 pp; +188%) | 1,422 → 893 s (−37.2%) | ₹144.6 → ₹129.9 | 2,377 → 2,399 | 9 / 10 |
| S2 | 14.8% → 45.7% (+30.9 pp; +209%) | 1,548 → 957 s (−38.2%) | ₹140.0 → ₹122.8 | 2,471 → 2,568 | 9 / 10 |
| S4 | 14.0% → 44.2% (+30.3 pp; +217%) | 1,583 → 971 s (−38.7%) | ₹132.8 → ₹110.9 | 2,316 → 2,538 | 9 / 10 |
| S5 | 14.8% → 46.7% (+31.9 pp; +216%) | 1,539 → 948 s (−38.4%) | ₹140.4 → ₹123.1 | 2,466 → 2,563 | 8 / 10 |

Targets (S3): delivery time −15 %: **met** (−37.9 %); on-time +20 %: **met under both meanings** (relative +194 %,
+29.3 pp); cost not higher: **met**; completion did not get worse (more orders delivered, 0 unfinished). Orders
delivered by BOTH methods (S3): 1,585 → 947 s. **But safety audits failed → overall FAIL.**

Where Step 4 is better (S3): p95 delivery 3,190 → 1,800 s; capacity refusals 401 → 223; packed-bag wait 729 → 78 s;
ETA error 697 → 145 s; orders per paid rider-hour 1.12 → 1.18; 13.7 % of deliveries batched.
Where it is **worse** (S3): stock refusals 48 → 90 (+86 %; the store choice draws stock unevenly) and stock
availability 98.3 % → 96.8 %; workload fairness CV 0.14 → 0.26 (trips concentrate on well-placed riders); rider
utilisation 48 % → 27 % (much less waiting at stores, so riders are idle more of their paid shift); mean wait for a
rider is lower in S2–S5 but higher in S1 (96 → 155 s, just-in-time calling); decision latency p99 higher in S1, S4, S5.

**Defects behind the audit failures** (found only on the final seeds; not fixed yet, because the brief requires approval
for shared changes and a NEW seed set after a change):
1. *Speed*: drop-to-drop rides use matrix values; a few very short point-to-point values are faster than the 30 km/h
   cap (e.g. 15.8 m in 1.8 s = 31.6 km/h). The Safety Guard checks the trip's overall speed, not each leg; the baseline
   never rides drop to drop. Proposed fix (shared, baseline-neutral because every baseline leg is already within the
   cap): plan every leg at no less than distance / cap.
2. *"Batch collected apart"*: after a pair is split at the store, the released order was re-offered under the SAME trip
   id (`T-<first order>`), so the auditor saw one trip collected at two times. Proposed fix: unique trip ids.

Next steps (need approval): fix both on development seeds 1–20, re-freeze, evaluate once on a new reserved set
(2000–2009); this result stays recorded as the first final result.

## 13. Step 5: demand forecast, rider standby advice and customer ETA

> A model trained on simulated data only shows it can learn this simulator's patterns; it does not prove real-world
> accuracy. Standby advice can improve rider availability but cannot guarantee a free rider during a peak.

### 13.1 Fairness rules (built in)

* **Two ETAs.** The *capacity ETA* (frozen formula / quote) still drives acceptance, the 30-minute rule and dispatch.
  The *customer ETA* (`customer_eta_t` / `orders.customer_eta_at`) is display only: the engine never reads it, so
  turning the ETA model on or off leaves orders, assignments, movements and outcomes identical. Runs report how many
  accepted orders show a customer ETA above 30 min only because the two ETAs differ.
* Demand forecasts change only standby advice and manager warnings. The baseline and the frozen Step 4 method are
  unchanged (standby and the ETA model are separate policy variants: `P4-E`, `P4-A`, `P4-M`, `P5`, `P4-A@50`, ...).
* No model reads the future: demand inputs use attempts before the prediction time only; ETA inputs are the values
  recorded at confirmation plus errors of COMPLETED picking and rides. Surges are unannounced by default.
* The simulated rain forecast is derived from the tape's weather plus its own keyed error stream (`rain-forecast`);
  nothing is added to the tape, so every old tape, checksum and frozen result is unchanged (format `tape-1+rf1`).
* No weekday input: every tape is the same calendar day, so a weekday input would be fake.

### 13.2 Seeds

| Seeds | Use | Status |
|---|---|---|
| 1–20 | development (Steps 3–4 comparisons, ablation) | used |
| 100–159 | model training (scenario = seed mod 5 → S1..S5) | used by `ml.py export` / training |
| 160–179 | model validation and selection | used |
| 180–199 | held-out model test (opened once by `ml.py evaluate`) | used once |
| 200–299 | reserved for Step 6 retraining | not used |
| 1000–1009 | Step 4 final evaluation 1 | used (§12.6) |
| 2000–2009 | Step 4 final evaluation 2 (fixed method) | partly run, stopped on request, never reported |
| 3000–3009, 4000–4009 | reserved for Step 7 | never generated |

### 13.3 Models (plain-language cards)

* **Demand hotspot forecast** (`app/ml/demand.py`): counts order *attempts* (refused ones too) per ~500 m cell for the
  next 15 min and the 15 min after, every 5 min. Inputs: time of day, recent attempts in the cell (15/30/60 min) and its
  neighbours, zone total, the historical average for that time (training days only), current rain and the simulated
  rain forecast. Candidates: the historical average, and LightGBM (Poisson) when the `lightgbm` package is installed.
  Rule fixed before validation: LightGBM only if it beats the average at both horizons. Metrics: MAE, total abs error ÷
  total orders, top-5 hit rate, per horizon and per normal / surge / rain period. Areas → stores by each cell's share
  of delivery points nearest to each store (simplification: current stock is not modelled in this mapping).
* **Store warnings**: rush when expected pickups exceed what the pickers can pack in 15 min; stock risk when expected
  SKU demand before restock exceeds unreserved stock minus a buffer. Warnings only (no extra pickers).
* **Standby advice** (`app/domain/standby.py`): need = ceil(expected pickups ÷ orders per trip, 1 in heavy rain),
  checked per 5-minute slice; gap = need − riders counted once (waiting, heading or due back there); one slot per
  missing rider; `linear_sum_assignment` over free riders with a "stay" option; a move only if net benefit (slot value −
  travel − distance cost) passes the threshold; advice changes at most every 5 min; Safety Guard on every move,
  break-due riders take their break instead. A moving rider is treated like a returning rider (available on arrival).
  Simulated riders accept with a tape-seeded value per rider and 15-min block (default 80 %; `@50`, `@100` variants).
  Live: suggestion card on the Rider screen ("Go there" / "No thanks"; no penalty, no countdown).
* **Customer ETA** (`app/ml/eta.py`): correction = actual completion − first formula ETA; candidates: formula alone,
  average correction by store × condition, LightGBM L1 (if installed); rule: LightGBM only if it beats both on
  validation days. Never below handover + capped ride. Live: formula fallback on any failure, circuit breaker after 5
  failures, source labelled on the order. Later updates use the formula; the customer screen changes the shown time
  only for updates of 3 min or more.

Model files live in `data/ml/models/<name>/` with `manifest.json` (features and order, config version, training seeds,
settings, Python version, model checksum); mismatched models are refused (`python3 scripts/ml.py verify`). They are not
committed.

### 13.4 Commands and screens

```bash
python3 scripts/ml.py export [--estimate]   # ETA training data (P4 runs on seeds 100-199); --estimate = one day only
python3 scripts/ml.py train-demand          # historical average (+ LightGBM if installed), fixed selection rule
python3 scripts/ml.py train-eta             # formula vs average correction (+ LightGBM if installed)
python3 scripts/ml.py evaluate              # held-out test seeds 180-199
python3 scripts/ml.py verify                # model manifests and checksums
python3 scripts/sim.py run --scenario S3 --seed 1 --policy P4-A     # Step 4 method + standby (historical average)
python3 scripts/sim.py live --scenario S3 --seed 1 --policy smart   # + forecast-worker: suggestions and warnings
```

Screens: Customer: ETA at order time (model ETA when enabled, `ETA_MODEL_ENABLED=true`), updates of 3+ min. Store:
rush warning and low-stock risk for its own store only. Rider: its own standby suggestion, reason, approximate ride,
accept or decline. Operations: **Forecast & standby** tab: expected pickups, need, counted riders, gap, warnings,
hotspot cells, suggestions with **Why?**, model source and staleness (advice pauses when the forecast is > 10 min old).
Live mode adds the `forecast-worker` process (one copy, advisory lock) publishing `forecast.events` and
`positioning.events` through the outbox; migration `0007` adds `forecasts`, `standby_advice` and the customer ETA columns.

### 13.5 Model results (simulated data; validation 160–179, held-out test 180–199)

**Demand** (validation days, 1.44 M cell × time rows; selected by the fixed rule: **LightGBM**, which beat the
historical average at both horizons, but only slightly):

| Period / horizon | Historical average: MAE · WAPE · top-5 hit | LightGBM (Poisson): MAE · WAPE · top-5 hit |
|---|---|---|
| all, next 15 min | 0.191 · 1.70 · 4.2 % | 0.188 · 1.67 · 6.8 % |
| all, 15–30 min | 0.192 · 1.71 · 4.1 % | 0.189 · 1.68 · 6.7 % |
| surge, next 15 min | 0.400 · 1.42 · 5.6 % | 0.391 · 1.39 · 11.6 % |
| rain, next 15 min | 0.391 · 1.44 · 8.3 % | 0.388 · 1.43 · 11.7 % |

Where it did not help: at ~500 m cells and 15-minute windows demand is very sparse (most cells see 0–1 attempts), so
total error stays above total demand (WAPE ≈ 1.7) and the top-5 hotspots are rarely found. Each simulated day has its
own hotspot pattern (area weights depend on the seed), which an average over days washes out. Treat the forecast as
weak; store-level sums (used by standby advice) are much less noisy than single cells. Demand metrics on the test days
were not computed.

**Customer ETA** (correction to the frozen formula; validation MAE: formula 117.6 s, store × condition average
117.1 s, **LightGBM 106.9 s → selected**). Held-out test days (50,197 delivered orders):

| | MAE | median | p90 | bias (+ = later than shown) | within 2 min | within 5 min | MAE < 2 min |
|---|---|---|---|---|---|---|---|
| all | 109 s | 66 s | 242 s | +29 s | 72.0 % | 93.3 % | **pass** |
| S1 | 96 s | 62 s | 208 s | +27 s | 75.7 % | 95.2 % | pass |
| S2 | 106 s | 68 s | 233 s | +23 s | 72.0 % | 93.9 % | pass |
| S3 | 125 s | 71 s | 284 s | +42 s | 68.9 % | 90.8 % | **fail** |
| S4 | 116 s | 68 s | 261 s | +30 s | 70.4 % | 92.2 % | pass |
| S5 | 103 s | 65 s | 225 s | +25 s | 73.3 % | 94.3 % | pass |

Only delivered orders have an actual completion time; undelivered orders are reported in each run's KPIs and are never
removed. The model is only modestly better than the formula (≈ 9 % lower MAE): the formula error is already small in
this simulator. The physical lower bound is applied when the ETA is shown, not in this offline score.

### 13.6 Status

| Item | Status |
|---|---|
| Rain forecast input, data export, demand average + LightGBM path, selection rule, metrics | built |
| Standby rule (need / gap / slots / matching / hold / acceptance), engine integration, live worker and screens | built, not run |
| Customer ETA (sim + live), fallback and circuit breaker | built; live not run |
| LightGBM 4.7.0 | installed (user-approved; native API, no scikit-learn), deterministic one-thread settings |
| Model training and held-out test | run (§13.5); reports in `data/ml/reports/`, models in `data/ml/models/` (5.6 MB, not committed) |
| Development comparison P0 / P4 / P4-E / P4-A / P4-M / P5, standby tuning, S6 timing | **not run** (no simulations on request) |
| Step 5 tests 1–15 | **not written / not run** (on request) |

## 14. Step 6: rain, rider shortage, stock-outs and transfers (ruleset v2)

Built as **code only**, as asked: no tests, simulations, comparisons or live runs were run for Step 6, except the
model data generation and retraining in §14.9. Nothing below claims to work in practice unless it says it was run.
Every number is an **assumed project setting** in `sim/rules-v2.json` (not a weather standard, labour law or a proven
safe limit). Passing these rules in the simulator would not prove real-world safety.

### 14.1 Rule versions

* **Ruleset v1** = everything frozen before Step 6 (`sim/config.json`, `sim/smart-dispatch.json`, tape-1). The v1
  engine, tapes and auditor checks are unchanged, so v1 results still reproduce. A v1 tape always runs on the v1 engine.
* **Ruleset v2** = `sim/rules-v2.json` (rules-v2.0, sha256 `701dd0fda458a94a…`), tapes `tape-2`, engine
  `backend/app/sim/engine_v2.py` (a subclass of the v1 engine). Every v2 manifest says `"ruleset": "v2"`, and
  `compare-v2` refuses mixed rule versions.
* The live system runs v2 by default (`RULESET=v1` in `.env` restores the pre-Step 6 live behaviour).

Shared-behaviour changes (both policies, v2 only):

| Change | Where |
| --- | --- |
| Rain level from mm/h: DRY 0 / LIGHT (0, 7.5) / HEAVY [7.5, 30) / SEVERE ≥ 30; stricter at once; relax one level after 15 min; PREPARE at ≥ 60 % within 30 min (warnings only); data older than 5 min → never relax, at least HEAVY | `domain/rain.py` |
| SEVERE: no new trips, standby moves or transfers; active trips: ride on (never faster) to shelter after a tape-seeded 1–5 min, wait (paid), resume only on a safe route | `domain/rain.py`, `engine_v2._leg` |
| Intake: the v1 capacity rule plus SEVERE (no immediate delivery), SHORTAGE (refuse above 80 % load), CRITICAL / store critical (pause); an unconfirmed later slot if one fits (≤ 70 %), `DEFERRED` outcome | `domain/intake.py` |
| Closed roads: fixed sections C1–C3, rider report closes at once, operator check, reopen = seen clear AND operator; new legs only if proved to avoid every closed section (ellipse proof) or routed on a matrix built for exactly that closure version | `domain/closures.py` |
| Shortage levels WATCH / SHORTAGE / CRITICAL (90 / 75 / 50 % of planned rider-minutes, 70 / 85 % load, packed bag > 5 min, nobody in time); relax one level after 10 min; reserves (only where the tape has them) 20 min after request; no break or batch change | `domain/shortage.py` |
| Riders: tape pauses (rain) remove capacity; tape stops: uncollected bags released, collected bags tracked, operator check after 10 min, duplicate only with consent + operator approval + a passing trip | `engine_v2` |
| Two-step checkout: hold (all or nothing) → confirm; unconfirmed hold released after 5 min | `engine_v2._checkout`, `recovery_live` |
| Stock-out recovery: shelf check (1 min), confirmed units written off and recounted, other holders rechecked, named substitute, another whole store (reserve there first), two-store split with consent, ASK_ME 2-min choice, later time with consent (no reply → cancel) | `domain/recovery.py` |
| New state changes (never used by v1): rider BUSY/RETURNING → OFF_DUTY (stopped) and ↔ ON_BREAK (break in shelter); order HELD; PICKING/PACKED → CONFIRMED (moved to another store) | `domain/states.py` |

Proposed method only: Step 4 store ranking / matching / just-in-time / batching, shortage priority (late or packed
> 10 min first, then least spare time: `dispatch_plan.wait_cost_shortage`), Step 5 standby advice, stock transfers.
**Not built:** moving an unpicked order to another store because of rain or shortage (proposed-only, optional).

### 14.2 State diagrams

```
Rain:      DRY ⇄ LIGHT ⇄ HEAVY ⇄ SEVERE      up: at once (any number of levels)   down: one level per 15 min below the limit
           stale data (> 5 min): level = max(current, HEAVY), no relaxing;  PREPARE flag: forecast ≥ 60 % heavy in 30 min
Shortage:  NORMAL ⇄ WATCH ⇄ SHORTAGE ⇄ CRITICAL   up: at once   down: one level per 10 clear minutes
Closure:   OPEN → REPORTED (closed for new routes) → CLOSED (operator: flooded) → CLEAR_SEEN (world) → OPEN (operator)
                         └→ OPEN (operator: not blocked)
Order:     ATTEMPT → HELD → CONFIRMED → PICKING → [shelf check → recovery] → PACKED → PICKED_UP → DELIVERED
           recovery: SUBSTITUTE → PACKED | MOVE → CONFIRMED at the other store | SPLIT → PACKED + shipment
                     | SEND_REST → PACKED (partial) | ASK (2 min) → choice / backup | LATER_TIME (2 min) → DEFERRED / CANCELLED
Transfer:  SUGGESTED → APPROVED → RESERVED → IN_TRANSIT → RECEIVED      (CANCELLED before dispatch; RETURNED after)
```

### 14.3 Scenarios (v2 tapes, `backend/app/sim/tape_v2.py`)

| ID | Scenario | Base | Reserve riders |
| --- | --- | --- | --- |
| S1–S6 | as v1; rain readings derived from the v1 conditions (DRY 0, LIGHT 3, HEAVY 12 mm/h) | – | no |
| S7 | light rain 12:00–14:40, normal demand | S1 | no |
| S8 | dinner surge, heavy rain 19:15–20:50, 30 % fewer dinner riders, rider rain pauses | S4 | yes (10) |
| S9 | C2 flooded 19:05, rider report 19:12, operator check +15 min, clear 20:30, reopen +10 min; false report on C1 | S2 | no |
| S10 | severe rain 19:20–19:50, heavy around it, rider pauses | S2 | no |
| S11 | wrong forecast (false alarm 18:20–19:30, missed rain 20:00), weather data stale 20:10–20:28 | S2 | no |
| S12 | 10 riders stop mid-order 19:05–20:10 (before and after collection) | S2 | yes (6) |
| S13 | phantom stock on 30 popular SKUs, last-item SKUs, 40 % silent customers, 3 % abandoned holds | S1 | no |
| S14 | S13 + dinner surge + heavy rain 19:15–20:15 | S2 | yes (6) |
| D1 | demo evening 18:00–21:00: surge, rain, one stopped rider, a stock-out | S2 | yes (3) |
| S7X, S9X, S10X, S11X | the rain scenarios with +50 % demand while it rains | | as base |

Customer replies, pauses, stops, closures and stock errors are tape events keyed by stable ids
(`customer_behaviour` seed + order id), so policy choices cannot change them.

### 14.4 Auditor (new v2 checks, only for logs that start with a v2 RULESET event)

`new_trip_in_severe_rain`, `new_trip_through_known_closure` and `leg_started_through_known_closure` (its own
ellipse proof from the logged section points and the public point coordinates), `leg_started_in_severe_rain`,
`negative_reservation`, `recount_below_reserved`, `transfer_without_reservation_or_negative`,
`transfer_received_without_dispatch`, `unapproved_substitution`, `shipment_without_consent`, `shipment_outcome_count`
(plus every v1 check). Trips already active when conditions changed are reported separately
(`active_when_conditions_changed`), not counted as violations.

### 14.5 Outcomes and metrics (`backend/app/sim/runner_v2.py`)

Success = complete on time; approved substitute on time (shown separately); split complete, timed by the last part.
Late, partial, cancelled, refused, deferred and unfinished are unsuccessful; every attempt stays in the denominator.
The report also gives level minutes, the response time to each disruption, waiting time, workload spread, stock
availability, recovery and reply counts, transfers on/off (`P6` vs `P6-noT`), and cost per successful order including
reserves, rain pay, shelter time, recovery picks, duplicates and transfers.

### 14.6 Live system and screens

* Migration `0008` (reversible): rain_state, weather_readings, road_closures, shortage_state, recovery_cases,
  shipments, stock_transfers, judge_actions, step6_decisions; order hold / recovery columns; rider pause / stop; the
  reservation uniqueness rule widened to one ACTIVE row per (order, store, sku).
* `conditions-worker` (started by `scripts/dev.py`): Rain Mode and Shortage Mode every simulated minute, hold and reply
  timeouts every 10 s, transfer suggestions every 15 min.
* Screens: **Customer** (http://localhost:5173/customer): rain notice, *Hold items & review* → *Confirm order*, later-slot
  message, recovery choices with a countdown. **Store**: rain tips, packed-bag waiting time, *Missing?* per item, recount,
  transfers (approve / dispatch / receive). **Rider**: rain-gear check, shelter instruction, pause 10/20/30 min, road
  report, *I have to stop*. **Operations** → *Rain, shortage & recovery*: levels, load, roads (confirm / clear /
  reopen), paused / stopped riders, bag decisions, delayed orders, safety alerts, recovery cases, transfers, response
  timeline, **Why?** per decision and **judge test buttons** (live simulation runs only, confirmation required, through
  world.events, logged with simulated time).

### 14.7 Commands

```bash
python3 scripts/sim.py tape-v2    --scenario S9 --seed 1
python3 scripts/sim.py run-v2     --scenario S10 --seed 1 --policy baseline|P6|P6-noT|P6-noS
python3 scripts/sim.py runs-v2    --scenarios dev --seeds 1-20 --policies baseline,P6 --estimate
python3 scripts/sim.py compare-v2 --policies baseline,P6 --scenarios dev --seeds 1-20 --estimate
python3 scripts/map.py closures --estimate        # disk / memory / time per closure set (builds nothing)
python3 scripts/map.py closures --build C2        # blocked-road OSRM datasets + matrices for closure set C2
python3 scripts/ml.py train-demand --v2 ; python3 scripts/ml.py export --v2 ; python3 scripts/ml.py train-eta --v2
python3 scripts/ml.py evaluate --v2               # old (ml-1) vs new (ml-2) ETA model on the same test days
```

Seeds 3000–3009 and 4000–4009 are refused by every v2 command.

### 14.8 Simplifications and what was not done

* **Closure data built for C2 only** (the S9 road; `closure_version 2525358966`, 106 MB, about a minute): OSRM
  segment-speed update with speed 0 on both directions, then dry + rain matrices; 60 routes around the section were
  checked to avoid it and stay within 30 / 20 km/h. The simulator uses it when exactly C2 is closed; any other
  closed set (C1, C3, C1+C2 ...) still holds every new trip it cannot prove safe. The live system always uses the
  proof (it never loads closure matrices yet).
* Found while generating the model data (and fixed before the final data run): the v2 event log kept references to
  baskets that recovery later changed, so stock audits of stock-out days read wrong numbers; trips held at shelter
  could pass the 9-hour shift limit — now an operator task, and the auditor reports such overruns separately
  (only when the held time explains the whole overrun), as the rules ask.
* Before a rider report the system does not know about a flood; legs ridden during that time are not slowed.
* A rider's position during a leg is not modelled; shelter means "keep riding at the planned pace for the seeded
  reach time, then wait".
* Store transfer approval in the benchmark is a fixed 5-minute manager rule; one stock vehicle; ambient items only.
* The live replay driver sends weather readings and simulates the judge's stock errors and surges; it does not model
  shelter stops for live riders.
* Tests for §13 of the brief are written (`tests/unit/test_step6_rules.py`, `tests/sim/test_step6_engine.py`,
  `tests/integration/test_step6_live.py`) but **not run**. The development comparison (baseline vs P6 under v2, seeds
  1–20), standby re-tuning on development seeds, the S6 speed measurement and decision-time measurements were **not
  run**, so no improvement or slowdown is claimed.
* Laptop: Apple M1, 8 GB, macOS 26.5.2.

### 14.9 Retraining (ml-2, seeds 200–259 / 260–279 / 280–299)

Run (the only Step 6 runs, as allowed): config `sim/ml-config-v2.json` (ml-2); models in `data/ml/models-v2`
(the Step 5 models are untouched). Data regenerated on the final Step 6 code: 100 P6 days, **all 100 audit-valid**.

1. **Demand forecast** (validation 260–279, h1 = next 15 min, all periods): historical average MAE 0.190,
   WAPE 1.71, top-5 hit 5.3 %; LightGBM MAE 0.186, WAPE 1.68, top-5 hit 8.4 % → **LightGBM selected** (it beats the
   average at both horizons, the fixed rule). Still weak: cell-level demand is sparse.
2. **Standby settings:** not re-tuned (kept from Step 5) — a development-seed check was not run.
3. **Customer ETA model** (train 200–259: 142,849 orders; validation 48,041): validation MAE formula 120.5 s,
   store × condition average 121.4 s, LightGBM 109.4 s → **LightGBM selected**.

Held-out test days 280–299 (opened once), mean absolute error in seconds, old Step 5 model (ml-1) vs new (ml-2) on the
SAME days:

| Scenario | all | S1 | S2 | S3 | S4 | S5 | S7 | S8 | S9 | S10 | S11 | S12 | S13 | S14 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| old ml-1 | 121 | 93 | 103 | 131 | 108 | 93 | 93 | 137 | 126 | 197 | 135 | 109 | 91 | 132 |
| **new ml-2** | **114** | 93 | 99 | **127** | 111 | 93 | 93 | 129 | 125 | 146 | 126 | 107 | 92 | 129 |
| < 2 min? | yes | yes | yes | **no** | yes | yes | yes | no | no | no | no | yes | yes | no |

New model overall: median 66 s, 90th percentile 248 s, bias +34 s (deliveries a little later than shown), 71.9 %
within 2 minutes. It misses the 2-minute target in S3 (the primary scenario) and in the other heavy-rain / surge
scenarios (S8–S11, S14); S10 (severe rain) improves most (197 → 146 s).

## 15. Step 7: recovery, final evaluation, judge rerun, demo and pilot plan

Status is kept honest here: **built** means the code exists; **run** means it was actually run, with the result.

| Part | Built | Run |
| --- | --- | --- |
| Recovery from the ten listed failures (restart with backoff, outbox, consumer-group recreation, breaker + matching saved data, fail-closed Safety Guard, ETA / forecast fallbacks, dead letters, fresh snapshots) | mostly from Steps 1–5; Step 7 added project-only drill faults (`services/faults.py`) | not yet |
| `scripts/drill.py list / run / report` (refuses anything outside the live replay stack and the project's containers) | yes | not yet |
| Backup + restore into a NEW test database + table-by-table compare: `scripts/backup.py` | yes | not yet |
| Standby dispatcher: PostgreSQL lease with an increasing fencing token checked in every dispatcher write (migration 0009, `services/fencing.py`) | yes (extra) | not yet |
| Redis Sentinel, two API copies | **skipped** (extras; approved): Docker port mapping on macOS makes Sentinel announce unreachable addresses for native processes, and no proxy is installed | – |
| Frozen v2 evaluation: `freeze-evaluation-v2`, `evaluate-v2` (refuses changed / uncommitted inputs, never overwrites), `report-v2`; ablations P6-noStore / -noMatch / -noJIT / -noBatch / -noS / P4v2, transfers on/off, ETA on/off, S6 speed, cost sensitivity | yes | not yet (plan not written) |
| Delivery-time parts that add up exactly (`runner_v2.breakdown`) | yes | – |
| `scripts/judge.py` (checksums, one frozen S3 pair, audits, comparison with the frozen runs, HTML report; `--quick`, `--full`) | yes | not yet |
| Side-by-side recorded replay (ops → *Side-by-side replay*), live replay of v2 tapes (D1) | yes | not yet |
| `scripts/demo.py check / reset / start`, docs/demo-script.md | yes | no rehearsal yet |
| docs/pilot-plan.md, docs/architecture.md, docs/assumptions.md, docs/licences.md (paid APIs: none) | yes | – |
| Tests for §12 (`tests/sim/test_step7.py`, `tests/integration/test_step7_fencing.py`) | written | not run |

Final seeds 3000–3009 and backup seeds 4000–4009 have never been generated or inspected.

## 16. Known limits

One city zone, three stores, simulated data only (demand, stock, picking, travel, rain, riders, customers, costs),
no live traffic, one laptop (a single point of failure for every service), and no proof of real-world performance or
safety.
