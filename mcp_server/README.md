# SyncDispatch MCP server

An MCP (Model Context Protocol) server that gives AI assistants such as Claude, ChatGPT or any MCP client access to the **HyperSpeed dispatch platform** in [`backend/`](../backend). Through it, an assistant can:
- list live orders and riders
- recommend and assign riders
- optimise routes
- calculate and predict ETAs
- flag delayed orders
- report dispatch performance

Every answer comes from the real backend: the PostgreSQL database, the live dispatcher's rules, the Safety Guard and OSRM road routing on OpenStreetMap data. The server has no business logic and returns no hard-coded responses.

> **All data is synthetic.** The platform runs a seeded, simulated city (central Bengaluru, 3 stores, 30 riders, 20 demo customers). None of it is real customers or real operations. Every response includes a `data_notice` that says so.

It also has five **what-if tools** over the simulator in [`compare/`](../compare): stress tests, your own what-if hour, tomorrow's staffing and stock plans, and a price quote. Each plays the same synthetic hour with the Traditional rules and with SyncDispatch. They are read-only and need no database, no map build and no tokens. That is the fastest way to try the server.

## Fastest start: what-if tools only (5 minutes)

The live dispatch tools need the full platform below. These five tools need only the simulator.

```bash
cd compare && ./dev.sh                                  # terminal 1: simulator API :8100 and web app :5180
python3 -m venv .venv && .venv/bin/pip install -r mcp_server/requirements.txt   # once, from the repository root
cd mcp_server && ../.venv/bin/python scripts/demo_whatif.py          # 1-second demo in the terminal
```

To use it from Claude Code, put this in `.mcp.json` in the repository root (git-ignored). stdio needs no token, because only the person who starts the process can reach it:
```json
{ "mcpServers": { "syncdispatch": { "command": "sh",
  "args": ["-c", "cd mcp_server && exec ../.venv/bin/python -m syncdispatch_mcp stdio"] } } }
```
Then ask things like:
- *"What does SyncDispatch do differently when half of Ulsoor's riders log off?"*
- *"Simulate 120 orders with 26 riders in the rain."*
- *"Get me ready for tomorrow evening, rain expected."* (the `evening_readiness` prompt)

Without `SYNCDISPATCH_SERVICE_TOKEN`, the server still starts. The 13 live dispatch tools then answer `BACKEND_NOT_CONFIGURED`.

| Tool | What it does | Simulator API |
|---|---|---|
| `run_stress_test(case, seed=42)` | `rush`, `rain`, `riders` (rider shortage), `stockout` or `normal`. For orders placed during the condition: scorecard with change and verdict, minutes by stage, each system's decisions, SyncDispatch's moves in order, one example order both ways with the reasons, story link | `GET /api/conditions/{case}` |
| `simulate_what_if(orders, riders, demand, customers, rain, rain_from_min, rain_to_min, riders_offline_share, riders_offline_store, stockout_store, seed)` | Your own hour. Scorecard on 10 metrics (delivery, p90, on time, cancelled, cost per order, rider km, ETA error, rider wait, utilisation, complete orders), plus links to the results and the replay | `POST /api/runs`, `GET /api/runs/{id}` |
| `plan_tomorrow(rain, verify=false)` | Orders per store and hour with the likely range, riders and pickers per hour, and forecast accuracy. `verify` runs the peak hour as planned vs riders spread evenly (about 10 s) | `GET /api/plan`, `POST /api/plan/check` |
| `stock_plan_tomorrow(rain, verify=false)` | 7-10 pm items most at risk per store, units short with one stock list vs the local plan, and van moves. `verify` runs the rush with both lists | `GET /api/stock`, `POST /api/stock/check` |
| `quote_price(stores, orders_per_store_per_day)` | Price per store for that many stores, the monthly fee with GST, the estimated rider cost saved and what the operator keeps. Same numbers as the `/bill` page | none (mirrors `compare/frontend/src/lib/pricing.ts`) |

Prompts: `stress_test_briefing(case)`, `evening_readiness(rain)` and `rider_shortage_what_if(orders)`. The answers label simulation results, forecasts and proposed prices as such.

## Quick setup (new laptop, macOS)

Do steps 1 to 6 once per laptop. Run every command from the repository root unless a step says otherwise.

**1. Install the tools.** You need Homebrew.
```bash
brew install colima docker docker-compose python@3.12 node
colima start
```

**2. Get the code.**
```bash
git clone https://github.com/RITVIKKAMASETTY/syncdispatch.git
cd syncdispatch
```

**3. Install dependencies.** This creates `.venv` and a `.env` file with random local secrets.
```bash
python3 scripts/dev.py setup
.venv/bin/pip install -r mcp_server/requirements.txt
```

**4. Build the road data.** This downloads about 560 MB and can take 10 to 20 minutes.
```bash
python3 scripts/map.py fetch --yes
python3 scripts/map.py clip
python3 scripts/map.py build
python3 scripts/map.py points
python3 scripts/map.py matrix
python3 scripts/map.py verify
```

**5. Create your tokens.**
```bash
cd mcp_server
../.venv/bin/python -m syncdispatch_mcp service-token
../.venv/bin/python -m syncdispatch_mcp token me
cd ..
```

Open `.env` in the repository root, find the lines starting `SERVICE_TOKENS=`, `SYNCDISPATCH_SERVICE_TOKEN=` and `MCP_CLIENT_TOKENS=`, and fill them in from what the two commands printed:
- `service-token` printed the full `SYNCDISPATCH_SERVICE_TOKEN=` and `SERVICE_TOKENS=` lines. Copy both lines in as they are.
- `token me` printed a `token` line and an `add to MCP_CLIENT_TOKENS` line. Put the value from the second line after `MCP_CLIENT_TOKENS=`. Keep the `token` value (`sdm_…`): you need it in step 6.

Every laptop makes its own tokens. Don't copy someone else's `.env`.

**6. Connect Claude Code (VS Code extension or CLI).** Create `.mcp.json` in the repository root, using your `sdm_…` token from step 5:
```json
{"mcpServers": {"syncdispatch": {"type": "http", "url": "http://127.0.0.1:8765/mcp",
  "headers": {"Authorization": "Bearer sdm_PASTE_YOUR_TOKEN"}}}}
```
`.env` and `.mcp.json` are git-ignored, so your tokens are never committed.

### Every time you use it

In terminal 1, start the backend:
```bash
python3 scripts/dev.py up
```

In terminal 2, start the MCP server:
```bash
cd mcp_server && ../.venv/bin/python -m syncdispatch_mcp http
```

Then:
1. In VS Code, run **Developer: Reload Window** and open a new Claude Code chat.
2. Approve the `syncdispatch` server if Claude Code asks.
3. Check that `/mcp` shows it as connected.
4. Ask "Show me the pending orders".

After a laptop restart, run `colima start` first.

To create test activity (riders on duty, new orders):
```bash
.venv/bin/python mcp_server/scripts/demo_activity.py --riders 4 --orders 3
```

### Demo mode: auto-dispatch off

Normally the backend's automatic dispatcher offers every new order to a rider within about a second. That leaves nothing for the assistant to recommend or assign. For a demo where Claude does the dispatching, start the backend in terminal 1 with this instead of `dev.py up`:
```bash
python3 mcp_server/scripts/demo_backend.py
```

It runs the API, the website and every worker except the automatic dispatcher. Orders then wait until you assign them through Claude. Stop it with Ctrl+C and use `dev.py up` again for normal mode.

A demo run:
1. Create orders: `demo_activity.py --riders 4 --orders 3`.
2. Ask "Show me the pending orders".
3. Ask "Optimise routes for my pending orders".
4. Ask "Recommend the best rider for order …".
5. Ask "Assign that rider". Claude shows a preview; reply "yes" to confirm.
6. The offer appears on the rider screen at http://localhost:5173/rider.

### Troubleshooting

| What you see | Fix |
|---|---|
| `/mcp` shows `ECONNREFUSED` | The MCP server isn't running. Start terminal 2, then click **Reconnect**. |
| `BACKEND_UNREACHABLE` | The backend isn't running. Start terminal 1. |
| `BACKEND_AUTH_FAILED` | `SERVICE_TOKENS` and `SYNCDISPATCH_SERVICE_TOKEN` in `.env` don't match. Redo step 5, then restart both terminals. |
| `401` from the MCP server | The token in `.mcp.json` isn't in `MCP_CLIENT_TOKENS`. |
| Recommend finds no rider | No rider is idle. Run `demo_activity.py --riders 4 --orders 0`, or use demo mode. |
| `vite: command not found` | Run `cd frontend && npm ci`. |
| claude.ai in the browser doesn't see the server | Expected: a web app can't reach `127.0.0.1` on your laptop. Use Claude Code or the Claude desktop app. |

## Architecture

```
 AI client (Claude Code / Desktop, ChatGPT, any MCP client)
      │  MCP over Streamable HTTP  http://127.0.0.1:8765/mcp
      │  Authorization: Bearer sdm_…   (per-client token; scopes dispatch:read / dispatch:assign)
      ▼
 ┌──────────────────────────────┐  validates input, checks scope, rate limit, audit log (mcp_server/logs)
 │ SyncDispatch MCP server      │  18 tools · 6 resources · 7 prompts · /healthz
 │ mcp_server/syncdispatch_mcp  │  official MCP Python SDK 2.4.1 (MCPServer)
 └──────────────┬───────────────┘
                │  HTTPS/HTTP + service token (Bearer hss_…, acts with the ops role), 10 s timeout
                ▼
 ┌──────────────────────────────┐  new routes: backend/app/api/routes/ops_dispatch.py  (/api/v1/ops/dispatch/*)
 │ HyperSpeed backend (FastAPI) │  new services: ops_dispatch.py (reads, dry runs) · manual_dispatch.py (the write)
 │ backend/app                  │  reuses: dispatch.prepare / dispatch_order, Safety Guard, refresh_eta,
 └───┬──────────┬──────────┬────┘          SmartDispatchPolicy (Hungarian), queries.orders_out
     ▼          ▼          ▼
 PostgreSQL   Redis     OSRM (dry + rain road profiles) + all-to-all road matrices
  (orders,   (events)   built from OpenStreetMap by scripts/map.py
  riders,
  assignments,
  audit_log)
```

The five what-if tools take a second path: plain HTTP to the simulator API (`SIM_API_URL`, default `http://127.0.0.1:8100`, see `syncdispatch_mcp/sim.py`). The same scope check, rate limit and audit log apply to them.

The dispatch workers (outbox relay, store, dispatch, scheduler and others) keep running as before. The MCP server is one more client of the backend, with no direct database access.

## Tools

| # | Tool | What it does | Writes? |
|---|---|---|---|
| 1 | `get_active_orders(store_id?, limit=50)` | Orders in CONFIRMED, PICKING, PACKED or PICKED_UP | no |
| 2 | `get_order_details(order_id)` | One order: timeline, route, current assignment and assignment history | no |
| 3 | `get_pending_orders(store_id?, limit=50)` | Dispatchable orders with no active assignment, plus how long and why each is waiting | no |
| 4 | `get_available_riders(include_unavailable=false, limit=50)` | Idle, eligible riders: location, active trips, deliveries in 24 h, continuous work against the limit, break due | no |
| 5 | `get_rider_details(rider_id)` | One rider, plus the last 10 assignments with planned and actual minutes | no |
| 6 | `assign_rider(order_id, rider_id, confirm_token?)` | **Two steps.** Without a token it previews: every check runs and nothing changes. With the token it writes the offer. | **yes** (scope `dispatch:assign`) |
| 7 | `optimise_routes(store_id?)` | Dry run of the live smart dispatcher (see below): selected plan, comparison plan, reasons | no |
| 8 | `calculate_delivery_eta(order_id)` | Formula ETA now, with its components (`kind: estimate`), or the recorded time (`kind: actual`) | no |
| 9 | `predict_delivery_eta(order_id)` | Formula ETA plus a bias learned from past delivered orders, with history size and in-sample error | no |
| 10 | `detect_delayed_orders(grace_min=2, wait_min=3, limit=50)` | Open orders that are late, at risk or worth watching, each with its reasons | no |
| 11 | `recommend_best_rider(order_id, top=5)` | Safe riders ranked by estimated delivery time, with reasoning and the baseline rule's pick | no |
| 12 | `get_dispatch_metrics(window_min=60, store_id?)` | Dispatch and delivery time, utilisation, on-time %, processed and delayed orders | no |
| 13 | `compare_dispatch_performance(window_min=60, baseline=previous_window\|policy, store_id?)` | Measured change and an improved or regressed verdict for each metric | no |

How the tools behave:
- **Schemas:** every tool has strict input validation (UUID and ID patterns, numeric ranges, enums) and a typed output schema (`outputSchema`, structured content). Fields not in the schema are dropped.
- **Annotations:** every read tool is marked `readOnlyHint`. `assign_rider` is marked not read-only but idempotent.
- **Errors:** errors come back as MCP tool errors with the backend's code, for example `ORDER_ALREADY_ASSIGNED: Order … already has an active assignment.` Internal details, tokens and stack traces never reach the client.

### How each tool works underneath

- **Assignment (`assign_rider`)** uses the same code path as the automatic baseline dispatcher, `services.dispatch.dispatch_order`, limited to the chosen rider:
  - The order row is locked, and the rider row is locked with `SKIP LOCKED` plus a version check.
  - The Safety Guard checks the whole road trip.
  - Two partial unique indexes stop duplicates: one active assignment per order and one per rider.
  - The result is an **offer** (`OFFERED`), labelled `policy=manual_ops` and recorded in `audit_log` with the acting service and MCP client. The rider accepts in the rider app; otherwise the offer expires after 120 s and dispatch tries again.
  - The confirmation token is a signed JWT bound to the order, the rider and the caller, valid for 120 s. Its hash becomes the request's Idempotency-Key, so a retried call never makes a second offer.
- **Route optimisation (`optimise_routes`)** runs the live `SmartDispatchPolicy`. It never commits anything.
  - Trips hold 1–2 orders from the same store, and both drop orders are tried.
  - Pairs are kept only if they beat two separate trips under the safe-batching rules.
  - The Hungarian algorithm (`scipy.optimize.linear_sum_assignment`) matches riders to trips, and unsafe trips are impossible.
  - Road times come from the OSRM all-to-all matrices, adjusted for weather condition and time of day.
  - The comparison plan is the same optimal matcher with one order per trip.
- **ETA (`calculate_delivery_eta`)** is the live `refresh_eta` rule, recomputed in memory and rolled back, never saved: the later of remaining picking and rider arrival at the store, plus the planned road time from store to customer, plus handover.
- **Prediction (`predict_delivery_eta`)** is a transparent baseline, *not* machine learning:
  - It takes the formula ETA and adds the mean lateness (delivered minus promised) of past delivered orders: from the same store if there are at least 10, otherwise from all stores.
  - With fewer than 10 delivered orders it returns the formula ETA and says so.
  - Its error figures are in-sample and labelled `validated: false`.
  - The repository has an ML ETA trainer (`backend/app/ml/eta.py`), but no trained model is present, and the tool reports that.
- **Metrics** are computed from order and assignment timestamps for orders created in the window. Utilisation is approximate: rider time on accepted trips divided by (riders on duty *now* × window).

### Example responses

These are real responses from the local stack, shortened.

`get_pending_orders`:
```json
{"scope": "pending", "total": 5, "returned": 1, "orders": [{
  "order_id": "2de59b4c-0704-42e0-a275-b45c7ad0ac7f", "status": "CONFIRMED", "store_id": "S2",
  "delivery_location": {"lat": 12.975, "lng": 77.61, "precision": "rounded to ~100 m"}, "items_count": 1,
  "promised_eta_at": "2026-12-28T15:02:29+00:00", "waiting_reason": "NO_IDLE_RIDER", "assignment": null}],
 "data_notice": "Synthetic data (seeded / simulated city). Not real customers or real operations."}
```

`recommend_best_rider`:
```json
{"recommended": {"rider_id": "R04", "allowed": true, "to_store_min": 3.9, "to_store_km": 1.01,
  "to_customer_min": 9.0, "estimated_delivery_in_min": 13.9, "route_source": "live"},
 "reasoning": ["R04 gives the earliest estimated delivery: 3.9 min to the store (1.01 km by road), 0.0 min waiting for the bag, 9.0 min to the customer, about 13.9 min in total.",
  "Workload: 0.2 min of continuous work so far (limit 240 min); the Safety Guard allows this trip.",
  "Next best is R07 at about 19.4 min (5.5 min later)."]}
```

`assign_rider`, step 1 (preview), then step 2 (with `confirm_token`):
```json
{"stage": "preview", "can_assign": true, "confirm_token": "eyJhbGciOi…", "confirm_expires_at": 1798469495,
 "checks": {"order_dispatchable": true, "order_has_no_active_assignment": true, "rider_idle_and_eligible": true,
            "safety_guard_allowed": true}, "trip": {"estimated_delivery_in_min": 13.9, "trip_km": 3.97}}
{"stage": "assigned", "assigned": true, "assignment_id": "1d2b2330-…", "assignment_status": "OFFERED",
 "offer_expires_at": "2026-12-28T14:51:35+00:00", "planned_trip_min": 13.9}
```

`optimise_routes`, with 4 idle riders and 11 waiting orders:
```json
{"dry_run": true, "selected_plan": {"totals": {"orders_matched": 6, "trips": 4, "avg_delivery_in_min": 19.87}},
 "alternative_plan": {"totals": {"orders_matched": 4, "trips": 4, "avg_delivery_in_min": 21.35}},
 "why_selected": ["Optimal rider-trip matching (hungarian) over 4 riders and 11 waiting orders, …",
  "2 trip(s) carry two nearby orders from the same store; …",
  "Compared with one order per trip: 6 vs 4 orders matched, 106.7 vs 102.4 rider-minutes, average delivery 19.87 vs 21.35 min."]}
```

## Resources and prompts

**Resources** (JSON, read scope):
- `syncdispatch://config/dispatch`: non-secret configuration only (policy, rules, limits).
- `syncdispatch://metrics/last-hour`
- `syncdispatch://riders/available`
- `syncdispatch://orders/active`
- `syncdispatch://orders/{order_id}`
- `syncdispatch://riders/{rider_id}`

**Prompts:**
- `dispatch_performance_analysis(window_minutes)`
- `daily_delivery_analysis()`
- `delayed_order_investigation(grace_minutes)`
- `rider_allocation_recommendations(store_id)`

Each prompt tells the model which tools to call. Each one also says to keep estimates apart from recorded facts and to assign only after explicit user confirmation.

## Install

You need Python 3.12+, Docker (on macOS, Colima works: `brew install colima docker docker-compose`) and the backend set up as in the [platform manual](../docs/platform-steps-1-6.md). From the repository root:

```bash
python3 -m venv .venv                                     # if not done yet
.venv/bin/pip install --require-hashes -r backend/requirements-dev.lock
.venv/bin/pip install -r mcp_server/requirements.txt
python3 scripts/map.py fetch && python3 scripts/map.py clip && python3 scripts/map.py build \
  && python3 scripts/map.py points && python3 scripts/map.py matrix   # road data, ~560 MB download, once
```

## Environment variables

Set these in the repository-root `.env`. The file is git-ignored; `.env.example` lists every variable.

| Variable | Read by | Meaning |
|---|---|---|
| `SERVICE_TOKENS` | backend | `name:sha256` of each accepted service token. A service account acts with the ops role. |
| `SYNCDISPATCH_SERVICE_TOKEN` | MCP | The raw service token (`hss_…`) the MCP server sends to the backend |
| `SYNCDISPATCH_API_URL` | MCP | Backend URL (default `http://127.0.0.1:$API_PORT`) |
| `MCP_CLIENT_TOKENS` | MCP | `name:sha256:scopes` for each allowed client. Scopes are `dispatch:read` and `dispatch:assign`, joined by `+`. |
| `MCP_HOST`, `MCP_PORT` | MCP | Bind address (default `127.0.0.1:8765`) |
| `MCP_PUBLIC_URL` | MCP | External URL, if the server sits behind a proxy (sets the allowed Host and auth metadata) |
| `MCP_ALLOWED_ORIGINS` | MCP | Comma-separated browser origins for CORS (default: none) |
| `MCP_BACKEND_TIMEOUT_S`, `MCP_ROUTE_PLAN_TIMEOUT_S` | MCP | Backend call timeouts (10 s and 30 s) |
| `MCP_RATE_LIMIT_PER_MIN`, `MCP_WRITE_RATE_LIMIT_PER_MIN` | MCP | Calls per client per minute (60 read, 10 write) |
| `MCP_AUDIT_LOG` | MCP | Audit log path (default `mcp_server/logs/audit.jsonl`) |
| `SIM_API_URL` | MCP | Simulator API for the what-if tools (default `http://127.0.0.1:8100`) |
| `SIM_WEB_URL` | MCP | Simulator web app, used for links in answers (default `http://127.0.0.1:5180`) |
| `SIM_TIMEOUT_S` | MCP | Timeout for simulator runs (default 60 s) |
| `DEMO_OPS_LOGIN_ENABLED` | backend | `false` turns off the open ops demo login. Do this on any shared host. |

Generate the tokens:
```bash
cd mcp_server
../.venv/bin/python -m syncdispatch_mcp service-token        # prints SYNCDISPATCH_SERVICE_TOKEN and SERVICE_TOKENS
../.venv/bin/python -m syncdispatch_mcp token claude          # prints a client token and its MCP_CLIENT_TOKENS entry
```

Only hashes go into `SERVICE_TOKENS` and `MCP_CLIENT_TOKENS`. Give the raw client token to the client and keep it secret.

## Run locally

```bash
python3 scripts/dev.py up      # starts Postgres, Redis, OSRM in Docker; migrate + seed; API (API_PORT), workers, web app
cd mcp_server && ../.venv/bin/python -m syncdispatch_mcp http      # MCP on http://127.0.0.1:8765/mcp
curl http://127.0.0.1:8765/healthz              # {"status":"ok","backend":"ok",...}
```

To create some activity (riders on duty, customer orders) through the normal public API:
`.venv/bin/python mcp_server/scripts/demo_activity.py --riders 4 --orders 8`

For a local client that runs the server as a subprocess, there is also stdio: `python -m syncdispatch_mcp stdio`. It needs no client token, because only whoever starts the process can reach it.

## Connect an MCP client

**Claude Code:**
```bash
claude mcp add --transport http syncdispatch http://127.0.0.1:8765/mcp --header "Authorization: Bearer sdm_…"
```

**Claude Desktop or another client launching stdio** (no network port):
Add this to `~/Library/Application Support/Claude/claude_desktop_config.json`, then quit and reopen the app. The backend still has to be running.
```json
{"mcpServers": {"syncdispatch": {"command": "/bin/sh",
  "args": ["-c", "cd /path/to/syncdispatch/mcp_server && exec ../.venv/bin/python -m syncdispatch_mcp stdio"]}}}
```

**Python, with the official SDK:**
```python
import httpx2
from mcp import Client

class Bearer(httpx2.Auth):
    def __init__(self, t): self.t = t
    def auth_flow(self, r): r.headers["Authorization"] = f"Bearer {self.t}"; yield r

async with Client("http://127.0.0.1:8765/mcp", auth=Bearer("sdm_…")) as c:
    print(await c.call_tool("get_pending_orders", {}))
```

**claude.ai and ChatGPT web connectors** can only reach a public HTTPS URL. They usually sign in with OAuth, which this server does not implement yet (it uses static bearer tokens). See Deployment.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest tests/integration/test_ops_dispatch.py   # backend API, TEST database + TEST OSRM
cd mcp_server && ../.venv/bin/python -m pytest tests/test_unit.py tests/test_protocol.py tests/test_sim.py
cd mcp_server && ../.venv/bin/python -m pytest tests/test_sim_live.py  # what-if tools against the running simulator
cd mcp_server && ../.venv/bin/python -m pytest tests/test_live.py      # needs the running stack (below)
```

These kinds of test are kept separate:
- **`test_sim.py`** (no network) and **`test_sim_live.py`** (the running simulator, skipped if it is down): the what-if tools.
- **`test_unit.py` and `test_protocol.py`:** no network. The backend is replaced by an `httpx.MockTransport`, a fake used only in tests, to check error mapping, validation and MCP discovery.
- **`backend/tests/integration/test_ops_dispatch.py`:** the real API on the separate test database (`*_test`), test Redis and test OSRM containers.
- **`test_live.py`:** an official MCP client over Streamable HTTP against the running MCP server, backend, Postgres and OSRM.
  - Run it with the automatic dispatch worker stopped, otherwise it can offer the test's orders before the test does. For example, start the backend processes without `dispatch-worker`.
  - It pauses the Postgres container for about 10 s to test a database outage. Set `SKIP_DB_OUTAGE=1` to skip that part.

## Deployment

**Today it runs locally only.** It binds to `127.0.0.1`, and nothing is reachable from outside this machine.

**Why not Vercel:** the existing Vercel site (`compare/`) is a separate demo app. The dispatch backend has never been deployed, and it needs long-running processes: the API, 6 workers, PostgreSQL, Redis and two OSRM servers with about 100 MB of map data. Vercel functions are short-lived and can't host these. The MCP server must also stay close to the backend.

**Recommended when you want it remote:**
1. One small VM or container host (for example 2 vCPU and 4 GB). Run `docker compose` with Redis, OSRM dry and rain, the backend API, the workers and the MCP server. Use a managed PostgreSQL (for example Neon), or the compose Postgres with backups.
2. Put a TLS reverse proxy in front (Caddy or nginx) and expose **only** `/mcp` and `/healthz`, as `https://mcp.example.com/mcp`. Keep the backend API private on the internal network.
3. Set `MCP_PUBLIC_URL=https://mcp.example.com` and `DEMO_OPS_LOGIN_ENABLED=false`, and use new random tokens (`service-token`, `token <client>`).
4. Clients then use `https://mcp.example.com/mcp` with their bearer token.

For claude.ai or ChatGPT web connectors, add an OAuth 2.1 authorization server. The SDK supports this through `auth_server_provider` or an external identity provider with `token_verifier`. It isn't built yet.

## Security

- **Two separate credentials:**
  - Clients authenticate to the MCP server with bearer tokens. Only their SHA-256 hashes are stored, they are compared in constant time, and each has a `dispatch:read` or `dispatch:assign` scope.
  - The MCP server authenticates to the backend with a service token. The backend also stores only its hash, and the token acts with the ops role.
  - Unauthenticated requests get `401` with a `WWW-Authenticate` header and protected-resource metadata.
- **Writes are limited:**
  - `assign_rider` needs the assign scope, a fresh confirmation token bound to the order, the rider and the caller, and an Idempotency-Key.
  - The backend re-checks everything under row locks, and unique indexes make duplicate or concurrent assignments impossible.
  - No tool can cancel orders or change other data.
- **Privacy:** customer names, address text and customer IDs are never returned. Delivery coordinates are rounded to about 100 m. Responses never contain secrets, tokens or connection strings.
- **Input and transport:** inputs are validated twice, by the MCP schema and by the backend route. DNS-rebinding protection checks the Host and Origin headers. CORS is off unless you set `MCP_ALLOWED_ORIGINS`.
- **Limits and timeouts:** rate limits are per client (60 reads and 10 writes per minute). Backend calls time out after 10 s (30 s for route plans), and OSRM calls inside the backend after 2 s, with a circuit breaker and a saved-matrix fallback.
- **Audit:** every tool call goes to `mcp_server/logs/audit.jsonl` with the client, tool, redacted arguments, outcome and duration. Every assignment also writes `audit_log` rows in the database (actor `ops:svc-mcp`, `on_behalf_of: mcp:<client>`).
- **Demo login:** the existing demo login (`/auth/demo-login`) is still open in local development. Turn it off with `DEMO_OPS_LOGIN_ENABLED=false` anywhere else.

## Known limitations

- **Synthetic data:** all orders, riders and customers are synthetic, and results describe a simulated city.
- **Assignment is an offer:** a manual assignment is an offer the rider accepts in the rider app, the same as an automatic one.
- **The automatic dispatcher keeps running:** if it is on, it may assign an order before you do. That is correct behaviour; the loser gets `ORDER_ALREADY_ASSIGNED`.
- **No ML in predictions:** `predict_delivery_eta` is a transparent bias correction, not a validated ML model. Its error figures are in-sample.
- **Rider locations:** these are saved or last-known road points, not live GPS.
- **Utilisation is approximate:** its denominator is the riders on duty now.
- **Not visible to `compare_dispatch_performance`:** the live system runs one policy at a time (`DISPATCH_POLICY=baseline` by default). `policy` comparisons need orders handled by two policies in the window, for example `longest_idle` and `manual_ops`.
- **One process:** the rate limiter is in memory. If several MCP processes run, use a shared store such as Redis.
- **No OAuth or remote hosting yet:** see Deployment.
