# Architecture (as built)

## Components

```
 Browser screens (React, Vite)                     scripts/ (sim.py, ml.py, map.py, judge.py, drill.py, backup.py, demo.py)
   /customer /store /rider /ops                         │  benchmark: SimPy engine (one process, no network)
        │  HTTPS-less local HTTP + WebSocket            │  engine.py (v1) / engine_v2.py (v2) + domain rules
        ▼                                               ▼
 FastAPI api (uvicorn) ──── PostgreSQL 19 (Docker, :5433)  ← source of truth: orders, stock, riders, assignments,
   │  commands: idempotency keys        ▲                   outbox, processed events, leases, decisions
   │  writes + outbox in ONE tx         │
   ▼                                    │
 outbox-relay ── Redis 8 Streams (Docker) ──► store-worker, dispatch-worker (active/standby lease),
                                              forecast-worker, conditions-worker, scheduler, WebSocket fan-out
 Routing: OSRM (Docker, dry + rain profiles) with breaker → local matrices (data/matrix, data/matrix-closure)
```

* Every state change and its outgoing event are written in the same PostgreSQL transaction (transactional outbox);
  consumers record processed event ids in the same transaction as the business change, so redelivery is harmless.
* `dispatch-worker`: one active copy holds `dispatcher_lease` (token increases on every take-over); every dispatcher
  write re-checks holder + token + expiry inside its own transaction (`services/fencing.py`).
* `scheduler`: offer expiry, break ends, stalled-order republish every 30 s, late notices, heartbeat checks.
* `conditions-worker` (Step 6): rain level, shortage level, hold and reply timeouts, transfer suggestions.
* `forecast-worker` (Step 5): demand forecast and standby suggestions every 5 simulated minutes.

## Event streams (`domain/events.py`)
`orders.events`, `picking.tasks`, `dispatch.requests`, `assignments.events`, `inventory.events`, `alerts.events`,
`world.events`, `forecast.events`, `positioning.events`; each with a `.dlq` dead-letter stream (alert raised).

## State machines (`domain/states.py`)
```
Order:      HELD → CONFIRMED → PICKING → PACKED → PICKED_UP → DELIVERED;  CONFIRMED/PICKING/PACKED → CANCELLED
            v2 recovery: PICKING/PACKED → CONFIRMED (moved to another store, picked again)
Assignment: OFFERED → ACCEPTED → AT_STORE → COLLECTED → COMPLETED;  OFFERED → DECLINED | EXPIRED | CANCELLED
Rider:      OFF_DUTY → IDLE ⇄ BUSY → RETURNING → IDLE;  IDLE ⇄ ON_BREAK;  v2: BUSY/RETURNING → OFF_DUTY (stopped),
            BUSY/RETURNING ⇄ ON_BREAK (required break taken while sheltering)
Rain:       DRY ⇄ LIGHT ⇄ HEAVY ⇄ SEVERE (up at once, down one level per 15 min)       domain/rain.py
Shortage:   NORMAL ⇄ WATCH ⇄ SHORTAGE ⇄ CRITICAL (up at once, down one level per 10 min)  domain/shortage.py
Closure:    OPEN → REPORTED → CLOSED → CLEAR_SEEN → OPEN                                    domain/closures.py
Transfer:   SUGGESTED → APPROVED → RESERVED → IN_TRANSIT → RECEIVED (CANCELLED before dispatch)  domain/transfers.py
```

## Shared rules (one implementation, used by the benchmark and the live system)
Safety Guard (`domain/safety_guard.py`), travel adjustment (`domain/travel.py`), capacity (`domain/capacity.py`),
intake (`domain/intake.py`), store choice (`domain/flow.py`, `domain/store_selection.py`), dispatch plan
(`domain/dispatch_plan.py`), standby (`domain/standby.py`), rain / shortage / closures / recovery / transfers.

## Benchmark vs live
The benchmark (SimPy) needs no network, Redis, PostgreSQL or OSRM after setup: it reads tapes it builds from seeds,
the configs, and local map / matrix / model files. An independent auditor (`sim/audit.py`, no domain imports) checks
every run. The live replay (`scripts/sim.py live`) drives the real API and workers from a tape on a shared simulated
clock, with its own database and Redis db.
