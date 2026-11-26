# HyperSpeed — Step 1

A quick-commerce delivery system that runs as a **simulation** with **synthetic data only**.
Step 1 is the basic architecture: one complete order flow working across four live screens.

A customer places an order → stock is reserved at the nearest store that has everything → the store picks
and packs → a rider (chosen by the baseline policy and checked by the Safety Guard) accepts, collects and
delivers → the Customer, Store and Operations screens update live; the Rider screen shows its own tasks live.

> **Important limits.** One laptop runs everything, so it is a **single point of failure**.
> Step 1 **does not prove any delivery improvement**; it only builds the base that later steps measure against.
> Demo login is **not** production authentication. Safety limits are **assumed project limits**, not verified legal limits.
> Routing times are a **temporary straight-line estimate**.

---

## 1. What you need

| Tool | Version used | Notes |
| --- | --- | --- |
| Python | 3.12+ (tested 3.13.3) | macOS/Linux: `python3`. Windows: `py` |
| Node.js / npm | 22.12+ (tested 22.19.0 / 10.9.3) | |
| Docker + Compose | Docker Desktop (tested engine 29.9.1, Compose v5.6.0) | Must be running |

Everything else is installed **inside the project** (`.venv/`, `frontend/node_modules/`) or runs in Docker.
Redis always runs in Docker. PostgreSQL runs in Docker by default (`POSTGRES_MODE=docker`) because the
locally installed PostgreSQL 14 on the development laptop reached end of life on 12 Nov 2026; see §9 to use your own.

## 2. Setup and run

```bash
python3 scripts/check.py        # read-only system check (Windows: py scripts\check.py)
python3 scripts/dev.py setup    # .env with random secrets, .venv + hashed Python lock, npm ci, Playwright Chromium
python3 scripts/dev.py up       # Docker data services, migrate + seed, all native processes with labelled logs
```

Open **http://localhost:5173**. Ctrl+C stops every native process `dev.py` started.

| Command | What it does |
| --- | --- |
| `python3 scripts/dev.py test` | Backend (pytest), frontend (tsc + Vitest) and end-to-end (Playwright) tests. Uses the **test database** and **test Redis** only |
| `python3 scripts/dev.py test backend -k dispatch` | Only backend tests, with pytest arguments |
| `python3 scripts/dev.py down` | Stops what this project started. Never touches a local PostgreSQL |
| `python3 scripts/dev.py reset` | Destroys **only** HyperSpeed demo data (asks you to type `reset`), then re-migrates and re-seeds |
| `python3 scripts/dev.py gen-api` | Regenerates `frontend/src/shared/api/schema.d.ts` from FastAPI's OpenAPI |

### Screens

| Screen | URL | Best on |
| --- | --- | --- |
| Home | http://localhost:5173/ | |
| Customer | http://localhost:5173/customer | phone |
| Store | http://localhost:5173/store | laptop (usable on phone) |
| Rider | http://localhost:5173/rider | phone |
| Operations | http://localhost:5173/ops | laptop (usable on phone) |
| API docs (OpenAPI) | http://localhost:8000/docs | |
| Health | http://localhost:8000/health/live, `/health/ready` | |

Each screen keeps its own demo session, so all four can be open in one browser at once (one tab each).

## 3. Architecture

```mermaid
flowchart LR
  subgraph Browser["Browser — one React app, four routes"]
    C[/customer/]:::ui
    S[/store/]:::ui
    R[/rider/]:::ui
    O[/ops/]:::ui
  end
  V["web — Vite dev server<br/>proxies /api and /ws"]
  subgraph Native["Native processes (one .venv)"]
    API["api — FastAPI + Uvicorn<br/>REST /api/v1 · WebSocket /ws<br/>own XREAD cursor per process"]
    RELAY["outbox-relay (1 copy)"]
    SW["store-worker"]
    DW["dispatch-worker (1 copy)"]
    SCH["scheduler (1 copy)"]
    MIG["migrate (runs once)"]
  end
  subgraph Docker["Docker (127.0.0.1 only)"]
    PG[("PostgreSQL<br/>source of truth")]
    RD[("Redis Streams<br/>AOF on")]
  end
  C & S & R & O --> V --> API
  API -- "state + outbox rows<br/>(one transaction)" --> PG
  RELAY -- "read unpublished outbox" --> PG
  RELAY -- XADD --> RD
  RD -- "picking.tasks (group)" --> SW
  RD -- "dispatch.requests (group)" --> DW
  SW & DW -- "result + processed_events, commit, then XACK" --> PG
  SCH -- "expiry, breaks, retries,<br/>stalled-work sweep" --> PG
  RD -- "orders/assignments/inventory/alerts (XREAD)" --> API
  MIG --> PG
  classDef ui fill:#eeebff,stroke:#5b4cf0
```

```text
backend/app/
  domain/     pure rules: states, Safety Guard, work ledger, ETA, stock, preferences, policy (no FastAPI/SQL/Redis, no system time)
  services/   use cases + transactions: checkout, store_ops, dispatch, rider_ops, cancellation, maintenance, queries
  adapters/   db (models, session, seed), bus (outbox, Redis Streams, in-memory), routing (fake, breaker, router), clock
  api/        FastAPI app, demo auth, idempotent command runner, schemas, routes, WebSocket hub
  workers/    base (consumer loop, heartbeat, DLQ, retries, singleton lock), relay, store, dispatch, scheduler, migrate, health
backend/tests/  unit/ integration/ resilience/
frontend/src/   apps/{customer,store,rider,ops}  shared/{api,auth,live,components,util}  styles/
scripts/        check.py  dev.py
```

**Plug-in interfaces** (`backend/app/ports.py`): `EventBus` (Redis + in-memory), `Clock` (system + fake),
`RoutingProvider` (fake straight-line now; OSRM later), `DispatchPolicy` (longest-idle now; smart dispatch later),
`EtaEstimator` (baseline formula now; ML later). Business rules never import infrastructure or read the system clock
(enforced by a test), so a later repeatable benchmark can run them with the in-memory bus and a fake clock.

### States

* **Order:** `CONFIRMED → PICKING → PACKED → PICKED_UP → DELIVERED`, or `CANCELLED` before `PICKED_UP`.
* **Assignment:** `OFFERED → ACCEPTED → AT_STORE → COLLECTED → COMPLETED`, or `DECLINED` / `EXPIRED` / `CANCELLED`.
* **Rider:** `OFF_DUTY`, `IDLE`, `BUSY` (from offer until completion/decline/expiry/cancel), `ON_BREAK`.
* Collection needs order `PACKED` **and** assignment `AT_STORE` and changes both together.
  Picking and rider assignment run in parallel.

### Events and reliability

Streams: `orders.events`, `picking.tasks`, `dispatch.requests`, `assignments.events`, `inventory.events`,
`alerts.events`, plus `<stream>.dlq`. Reserved for later: `rider.telemetry`, `world.events`.
Every event has `event_id, type, entity_type, entity_id, version, occurred_at, sim_time, run_id, trace_id, payload`
(+ `order_id`, `rider_id`, `store_id`, `customer_id` when relevant).

| Mechanism | Where |
| --- | --- |
| Transactional outbox; relay may publish twice; published rows kept | `adapters/bus/outbox.py`, `workers/outbox_relay.py` |
| Idempotent consumers: `(consumer_group, event_id)` stored with the result, commit, then `XACK` | `workers/base.py` |
| Business-level dedupe (same task, new event id): unique picking task per order, partial unique active-assignment indexes | `services/store_ops.py`, `models.py` |
| `XAUTOCLAIM` of idle pending messages; after 5 failed deliveries → `dead_letters` table + `<stream>.dlq` + alert (duplicates harmless) | `workers/base.py` |
| Old events never undo newer state: handlers reload current rows under lock; early events are deferred (left pending) | services |
| Lost Redis data: scheduler sweeps PostgreSQL every 30 s and republishes the next task; groups are recreated | `services/maintenance.py` |
| Bounded exponential backoff with jitter, only for idempotent work | `workers/base.py`, frontend client |
| `Idempotency-Key` required on order creation and every action; same key + different data → 409 | `api/deps.py` |
| One copy of relay / dispatch / scheduler enforced with PostgreSQL advisory locks | `workers/base.py` |
| Heartbeats for every process (also carry breaker state); `python -m app.workers.health <name>` | `workers/base.py`, `workers/health.py` |

Live updates: each API process tails streams with **its own XREAD cursor** (not a shared consumer group). Clients
subscribe, buffer, fetch a snapshot, then apply only events with a **newer entity version**
(`frontend/src/shared/live/merge.ts`). Scopes are enforced on the server for REST and WebSocket.

### Stock, checkout, dispatch, Safety Guard, routing, ETA

* `available = on_hand − reserved`. Checkout tries stores by straight-line distance and picks the nearest that has
  **all** items: one transaction, inventory rows locked in SKU order, reserve all or nothing (savepoint per store).
  Collection reduces `on_hand` and `reserved`; cancellation before collection releases the reservation and cancels
  any assignment and picking task. The missing-item choice is validated and saved only.
* **Baseline dispatch:** longest-idle eligible rider, one order per trip. Riders are locked one at a time with
  `SKIP LOCKED`, so parallel dispatches never double-book. Declines keep the rider's idle time and the order is never
  offered to them again (Step 1). Offers expire after 120 s (configurable). "No rider" marks the order waiting in
  PostgreSQL and acks — never a dead letter; a rider becoming available publishes new requests, and the scheduler is the backup.
* **Safety Guard** (`domain/safety_guard.py`, checked at offer **and** at accept, fails closed): planning speed ≤ 30 km/h;
  one order per trip; ≤ 4 h continuous work, then a 30-min break; ≤ 9 h shift including breaks; no offer on a break;
  no offer if the cautious trip time (estimate × 1.25, incl. waiting and handover) would cross a limit; only a full
  30-min break resets continuous work; a required break cannot end early; going off/on duty does not reset limits;
  one shift per rider per calendar day (Asia/Kolkata). Active trips that cross a limit raise an ops alert and a
  recorded violation; riders are never asked to speed up and see no countdowns.
  *Assumptions:* idle on-duty time counts as work; shift time = on-duty time incl. breaks (off-duty pauses it).
* **Routing:** fake provider = straight line × 1.3 at 20 km/h, labelled "temporary estimate"; wrapped in our own
  circuit breaker (300 ms timeout, last 20 calls, ≥ 10 needed, opens at ≥ 50 % failures, 10 s open, 3 trial calls).
  Fallback = cached route for the same origin, destination and settings; otherwise "ETA unavailable", assignment held, alert.
  Dev control (ops, only with `DEV_CONTROLS=true`) forces fail/slow **inside each process that calls routing**.
* **ETA** = max(picking 3 min, rider arrival) + travel to customer + 1 min handover. Before assignment the arrival is an
  assumed 3 min and the ETA is labelled "estimate". It is recomputed on state changes; the **first ETA is stored separately**.

## 4. Five-minute demo script

1. `python3 scripts/dev.py up`, then open four tabs: `/ops`, `/rider`, `/customer`, `/store`.
2. **Ops** → *Enter operations*. Point out the KPIs (no invented numbers: empty values show "—"),
   *Service health* (5 processes with heartbeats, PostgreSQL/Redis, streams, breakers) and *Location view* (schematic).
3. **Rider** → pick *Aarav (R01)* → *Go on duty*. Show the work and shift meters and the "assumed limits" note.
4. **Customer** → pick *Demo Customer 01* → search "milk", add two products → *Cart*. Show the four missing-item choices
   (pick *Ask me first* + backup) → *Place order*. The ETA card says **estimate (temporary estimate)**.
5. **Ops**: the order appears live. **Rider**: the offer appears live (no countdown) → *Accept*.
6. **Store** → choose the store shown in Ops → the ticket is in *New* → *Start picking*. Customer timeline moves live.
7. **Rider** → *I'm at the store*. *Collect* is disabled: "The store has not packed this order yet."
8. **Store**: tick every item (Mark packed is disabled until all are ticked) → *Mark packed*.
   **Rider**: *Collect* unlocks live → *Collect order* → *Mark delivered*.
9. **Customer**: status *Delivered* live, full timeline. **Ops**: Delivered 1, average delivery time, "Delivered by first ETA"
   (labelled as a temporary measure, not the final SLA). **Store → Stock**: on hand dropped, reserved back to 0.
10. Resilience (optional): Ops → *Service health* → *Force failure*, place another order: it is saved with
    "ETA unavailable", the order waits with "Held: routing unavailable", and an alert appears; switch back to *Normal*.

## 5. Tests

`python3 scripts/dev.py test` starts the **test Redis container** (`redis-test`, port 6390, own volume) and uses the
**`hyperspeed_test` database**. Tests may stop or wipe only that Redis; they refuse to run against a non-`_test` database.
The Playwright test runs a separate stack on ports 8100/5174 against the test database.

| # | Requirement | Test |
| --- | --- | --- |
| 1 | Two checkouts compete for the last item | `integration/test_checkout_and_stock.py::test_1_…` |
| 2 | Partly unavailable cart reserves nothing | `…::test_2_…` |
| 3 | Repeated API command creates no duplicate (incl. concurrent, key reuse → 409) | `integration/test_api.py::test_3_…` |
| 4 | Same event twice → one effect (also new event id, relay double publish) | `integration/test_events_and_dispatch.py::test_4_…`, `test_relay_publishing_twice_is_harmless` |
| 5 | Parallel dispatch never double-books | `…::test_5_…` |
| 6 | No rider → waiting → assigned when one is available | `…::test_6_…` |
| 7 | Break and shift rules (fake clock) | `…::test_7_…`, `unit/test_safety_and_breaker.py` |
| 8 | Cannot collect unpacked | `test_checkout_and_stock.py::test_8_…` |
| 9 | Cancellation releases stock and rider; collected/delivered cannot be cancelled | `…::test_9_…` |
| 10 | Stop Redis, place order, restart: order continues | `resilience/test_recovery.py::test_10_…` |
| 11 | Wipe test Redis: unfinished work recovers, no duplicates | `…::test_11_…` |
| 12 | Kill worker after commit, before ack: no duplicate | `…::test_12_…` (real subprocess, `os._exit`) |
| 13 | Breaker: closed/open/half-open/re-open/close, timeouts, fallback; no cached route holds assignment | `unit/test_safety_and_breaker.py`, `test_api.py::test_13_…` |
| 14 | Users cannot read or change others' data (REST + WebSocket scopes) | `test_api.py::test_14_…` |
| 15 | One order across all four screens with live updates | `frontend/e2e/full-order.spec.ts` |

Also: seed twice (no duplicates, stock not reset), DLQ after 5 deliveries, Safety Guard re-check on accept,
active-trip violation alert, stalled-work sweep, domain import/clock rule, live-merge logic (Vitest).

## 6. Configuration

All settings live in `.env` (created by `setup` from `.env.example`; never committed). Ports are configurable and bound
to `127.0.0.1`; `setup` picks a free port if one is busy and updates `.env`. City zone defaults to central Bengaluru
(`CITY_*`). Safety, offer timeout and routing values are in `.env` / `backend/app/config.py`.
`DEV_CONTROLS=true` enables the ops-only routing fault switch.

## 7. Known limits (Step 1)

* Single laptop = single point of failure; no Redis Sentinel, no replicas, no backups.
* This step does **not** prove faster or safer delivery; there is no simulator or benchmark yet.
* Routing is a straight-line estimate; riders are assumed to wait at their saved location (no movement, no return trip).
* Store choice is by straight-line distance; one store per order; no stock transfers.
* Missing-item preferences are only saved; no recovery flow yet. No payments.
* Demo login (signed 15-minute tokens) is not production authentication.
* Safety limits are assumptions in configuration, not verified legal limits.
* "Delivered by first ETA" is a temporary measure, not the final SLA.
* Live updates rely on one Redis; while Redis is down, screens fall back to periodic refresh and show "reconnecting".

## 8. What Step 2 needs

* Self-hosted **OSRM** (Docker) behind `RoutingProvider`, with the same breaker and cache.
* The **simulator**: fake-clock world, rider movement and return trips on `rider.telemetry` / `world.events`,
  synthetic demand, and a repeatable benchmark using the in-memory `EventBus`.
* Baseline metrics captured from the simulator (delivery time, first-ETA accuracy, safety violations) so later
  policies can be compared fairly.
* Then: smart `DispatchPolicy`, batching, ML `EtaEstimator`, rider standby advice, Rain / Rider Shortage modes,
  missing-item recovery and stock transfers.

## 9. Using your own PostgreSQL

Set `POSTGRES_MODE=local` and point `DATABASE_URL` / `TEST_DATABASE_URL` at a project user and two project databases
(`hyperspeed`, `hyperspeed_test`). `dev.py` never starts, stops or modifies other databases on a local server.
