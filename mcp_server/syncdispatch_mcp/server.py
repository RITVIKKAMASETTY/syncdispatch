"""SyncDispatch MCP server: 13 tools, 6 resources and 4 prompts over the HyperSpeed dispatch backend.

The server holds no business logic: every tool calls the backend's /api/v1/ops/dispatch/* API (services in
backend/app/services/ops_dispatch.py and manual_dispatch.py), which reads and writes the real PostgreSQL database
and uses the live dispatcher's rules, road routing and Safety Guard.

Transports: Streamable HTTP at /mcp (bearer token required, see security.py) or stdio (local process only).
"""
from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any, Awaitable, Callable, Literal, TypeVar

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__
from . import schemas as S
from .backend import Backend, BackendError
from .config import SCOPE_ASSIGN, SCOPE_READ, Config, load_config
from .security import AuditLog, RateLimiter, StaticTokenVerifier, redact

log = logging.getLogger("syncdispatch_mcp")
T = TypeVar("T", bound=BaseModel)

ORDER_ID = Annotated[str, Field(pattern=r"^[0-9a-fA-F-]{36}$", description="Order UUID, e.g. from get_active_orders")]
RIDER_ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,16}$", description="Rider id, e.g. R01")]
STORE_ID = Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_-]{1,16}$", description="Optional store id filter, e.g. S1")]
LIMIT = Annotated[int, Field(ge=1, le=200, description="Maximum rows to return")]
WINDOW = Annotated[int, Field(ge=5, le=10080, description="Look-back window in minutes (5 min to 7 days)")]

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
COMPUTE = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=False, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

INSTRUCTIONS = """SyncDispatch (HyperSpeed) quick-commerce dispatch for central Bengaluru.
All data is SYNTHETIC (a seeded / simulated city), never real customers. Times named *eta*, *estimate* or
*prediction* are estimates; only delivered_at / actual_* values are recorded facts.
Assigning a rider is two calls: assign_rider without confirm_token returns a preview and a token; show the preview to
the user and call again with the token ONLY after the user explicitly confirms. An assignment is an offer the rider
accepts in the rider app."""


@dataclass
class Runtime:
    cfg: Config
    backend: Backend
    limiter: RateLimiter
    audit: AuditLog


def build_server(cfg: Config | None = None, backend: Backend | None = None, *, http_auth: bool = True) -> MCPServer:
    cfg = cfg or load_config()
    rt = Runtime(cfg, backend or Backend(cfg.api_url, cfg.service_token, cfg.timeout_s),
                 RateLimiter(cfg.rate_limit_per_min, cfg.write_rate_limit_per_min), AuditLog(cfg.audit_log))

    @asynccontextmanager
    async def lifespan(_server):
        try:
            yield rt
        finally:
            await rt.backend.aclose()

    auth = None
    verifier = None
    if http_auth:
        if not cfg.clients:
            raise RuntimeError("MCP_CLIENT_TOKENS is empty: refusing to start an HTTP server nobody is authorised to use")
        auth = AuthSettings(issuer_url=cfg.public_url, resource_server_url=f"{cfg.public_url}/mcp",
                            required_scopes=[SCOPE_READ])
        verifier = StaticTokenVerifier(cfg.clients)

    mcp = MCPServer("syncdispatch", title="SyncDispatch dispatch intelligence", version=__version__,
                    instructions=INSTRUCTIONS, token_verifier=verifier, auth=auth, lifespan=lifespan,
                    log_level=None)

    # ------------------------------------------------------------ call wrapper: auth scope, rate limit, audit, errors
    def caller() -> tuple[str, set[str]]:
        tok = get_access_token()
        if tok is None:  # stdio / in-process: only reachable by whoever started this local process
            return "local", {SCOPE_READ, SCOPE_ASSIGN}
        return tok.client_id, set(tok.scopes)

    async def call(tool: str, args: dict[str, Any], fn: Callable[[], Awaitable[dict]], model: type[T], *,
                   write: bool = False, scope: str = SCOPE_READ) -> T:
        client, scopes = caller()
        t0 = time.perf_counter()
        outcome, code = "ok", None
        try:
            if scope not in scopes:
                raise ToolError(f"Not authorised: this client lacks the '{scope}' scope.")
            ok, retry = rt.limiter.allow(client, "write" if write else "read")
            if not ok:
                raise ToolError(f"Rate limit reached for {client}. Try again in {retry:.0f} s.")
            data = await fn()
            return model.model_validate(data)
        except BackendError as e:
            outcome, code = "error", e.code
            raise ToolError(f"{e.code}: {e.message}")
        except ToolError as e:
            outcome, code = "denied", str(e)[:80]
            raise
        except Exception as e:  # never leak internals; full detail stays in the server log
            outcome, code = "error", type(e).__name__
            log.exception("tool %s failed", tool)
            raise ToolError("Internal error in the MCP server (logged).")
        finally:
            rt.audit.write(client=client, tool=tool, args=redact(args), outcome=outcome, code=code,
                           ms=round((time.perf_counter() - t0) * 1000, 1))

    # ------------------------------------------------------------ A. orders
    @mcp.tool(annotations=READ, description=(
        "List ACTIVE orders (confirmed, picking, packed or out for delivery) from the live database, oldest first: "
        "status, store, rounded delivery location, promised and current ETA, rider assignment and timestamps."))
    async def get_active_orders(store_id: STORE_ID = None, limit: LIMIT = 50) -> S.OrderList:
        return await call("get_active_orders", {"store_id": store_id, "limit": limit},
                          lambda: rt.backend.orders("active", store_id, limit), S.OrderList)

    @mcp.tool(annotations=READ, description=(
        "Details of one order: status, timeline with timestamps, route to the customer, current assignment and "
        "assignment history. Customer names and addresses are never returned."))
    async def get_order_details(order_id: ORDER_ID) -> S.OrderDetail:
        return await call("get_order_details", {"order_id": order_id}, lambda: rt.backend.order(order_id), S.OrderDetail)

    @mcp.tool(annotations=READ, description=(
        "List PENDING orders: dispatchable (confirmed, picking or packed) with no active rider assignment, oldest "
        "first, including how long and why each has been waiting for a rider."))
    async def get_pending_orders(store_id: STORE_ID = None, limit: LIMIT = 50) -> S.OrderList:
        return await call("get_pending_orders", {"store_id": store_id, "limit": limit},
                          lambda: rt.backend.orders("pending", store_id, limit), S.OrderList)

    # ------------------------------------------------------------ B. riders
    @mcp.tool(annotations=READ, description=(
        "List riders who can take an order now (idle, not paused or stopped, shift not over), longest idle first, "
        "with saved location, workload (active trips, deliveries in 24 h, continuous work vs limit, break due). "
        "Set include_unavailable=true to list every rider with the reason they are unavailable."))
    async def get_available_riders(include_unavailable: bool = False, limit: LIMIT = 50) -> S.RiderList:
        scope = "all" if include_unavailable else "available"
        return await call("get_available_riders", {"include_unavailable": include_unavailable, "limit": limit},
                          lambda: rt.backend.riders(scope, limit), S.RiderList)

    @mcp.tool(annotations=READ, description=(
        "Details of one rider: status, availability, saved location, workload and work limits, and the 10 most "
        "recent assignments with planned vs actual trip minutes."))
    async def get_rider_details(rider_id: RIDER_ID) -> S.RiderDetail:
        return await call("get_rider_details", {"rider_id": rider_id}, lambda: rt.backend.rider(rider_id), S.RiderDetail)

    @mcp.tool(annotations=WRITE, description=(
        "Assign (offer) an order to a specific rider. STEP 1: call WITHOUT confirm_token: validates the order "
        "(dispatchable, not already assigned) and the rider (idle, eligible), plans the road trip and runs the Safety "
        "Guard; nothing changes; returns a preview and a confirm_token valid for about 2 minutes. STEP 2: only after "
        "the user explicitly confirms, call again with the same order_id, rider_id and confirm_token: the backend "
        "re-checks everything under database locks and writes the offer. Duplicate and concurrent assignments are "
        "refused. Requires the dispatch:assign scope."))
    async def assign_rider(order_id: ORDER_ID, rider_id: RIDER_ID,
                           confirm_token: Annotated[str | None, Field(min_length=20, max_length=2048, description=(
                               "Token from the preview call. Omit to preview."))] = None) -> S.AssignResult:
        args = {"order_id": order_id, "rider_id": rider_id, "confirm_token": confirm_token}
        if confirm_token is None:
            async def prev():
                return {"stage": "preview", **await rt.backend.assign_preview(order_id, rider_id)}
            return await call("assign_rider.preview", args, prev, S.AssignResult, scope=SCOPE_ASSIGN)

        async def do():
            client, _ = caller()
            return {"stage": "assigned", **await rt.backend.assign(order_id, rider_id, confirm_token, f"mcp:{client}")}
        return await call("assign_rider.commit", args, do, S.AssignResult, write=True, scope=SCOPE_ASSIGN)

    # ------------------------------------------------------------ C. routes and ETA
    @mcp.tool(annotations=COMPUTE, description=(
        "Optimise routes for all pending deliveries (DRY RUN, assigns nothing): runs the live smart dispatcher - "
        "Hungarian algorithm over riders x trips, 1-2 orders per trip with both drop orders tried, Safety Guard on "
        "every trip, OSRM road times - and returns the selected plan (rider, store, drop sequence, legs with km and "
        "minutes, estimated delivery per order, score breakdown, alternative riders), an alternative plan without "
        "batching for comparison, and why the selected plan is better."))
    async def optimise_routes(store_id: STORE_ID = None) -> S.RoutePlan:
        return await call("optimise_routes", {"store_id": store_id},
                          lambda: rt.backend.route_plan(store_id, rt.cfg.route_plan_timeout_s), S.RoutePlan)

    @mcp.tool(annotations=READ, description=(
        "Calculate an order's delivery ETA now with the live formula: remaining picking or rider arrival, planned "
        "road time store -> customer for the current travel condition and time of day, handover. Returns "
        "kind='estimate' with its components, or kind='actual' with the recorded delivery time if delivered."))
    async def calculate_delivery_eta(order_id: ORDER_ID) -> S.EtaResult:
        return await call("calculate_delivery_eta", {"order_id": order_id}, lambda: rt.backend.eta(order_id), S.EtaResult)

    # ------------------------------------------------------------ D. intelligence
    @mcp.tool(annotations=READ, description=(
        "Predict an order's delivery time from historical data: formula ETA plus the average lateness of past "
        "delivered orders (same store if 10+ exist, else all). Reports history size and in-sample error. This is a "
        "transparent baseline, not a validated machine-learning model; the response says whether any ML model exists."))
    async def predict_delivery_eta(order_id: ORDER_ID) -> S.EtaPrediction:
        return await call("predict_delivery_eta", {"order_id": order_id},
                          lambda: rt.backend.eta_prediction(order_id), S.EtaPrediction)

    @mcp.tool(annotations=READ, description=(
        "Find open orders at risk of missing their promised delivery time, most severe first, each with the reasons: "
        "already past the promise; current estimate later than the promise by more than grace_min; waiting for a "
        "rider longer than wait_min; offer not accepted; picking running long."))
    async def detect_delayed_orders(
            grace_min: Annotated[float, Field(ge=0, le=60, description="Minutes of slip tolerated before 'at_risk'")] = 2.0,
            wait_min: Annotated[float, Field(ge=0, le=120, description="Minutes waiting for a rider before flagging")] = 3.0,
            limit: LIMIT = 50) -> S.DelayReport:
        return await call("detect_delayed_orders", {"grace_min": grace_min, "wait_min": wait_min, "limit": limit},
                          lambda: rt.backend.delays(grace_min, wait_min, limit), S.DelayReport)

    @mcp.tool(annotations=READ, description=(
        "Recommend the best available rider for an order: plans every idle rider's full road trip, drops any the "
        "Safety Guard blocks, ranks by estimated delivery time, then continuous work, then idle time. Returns the "
        "pick, alternatives, blocked riders with reasons, what the live baseline rule would pick, and the reasoning. "
        "Does not assign; use assign_rider for that."))
    async def recommend_best_rider(order_id: ORDER_ID,
                                   top: Annotated[int, Field(ge=1, le=20, description="Alternatives to list")] = 5
                                   ) -> S.Recommendation:
        return await call("recommend_best_rider", {"order_id": order_id, "top": top},
                          lambda: rt.backend.recommend(order_id, top), S.Recommendation)

    # ------------------------------------------------------------ E. analytics
    @mcp.tool(annotations=READ, description=(
        "Dispatch metrics for orders created in the last window_min minutes, computed from database records: average "
        "dispatch time (created -> first offer), average delivery time, rider utilisation, on-time % (vs the first "
        "promise), orders processed, delivered, cancelled, delayed."))
    async def get_dispatch_metrics(window_min: WINDOW = 60, store_id: STORE_ID = None) -> S.MetricsReport:
        return await call("get_dispatch_metrics", {"window_min": window_min, "store_id": store_id},
                          lambda: rt.backend.metrics(window_min, store_id), S.MetricsReport)

    @mcp.tool(annotations=READ, description=(
        "Compare dispatch performance against a baseline with measured deltas and an improved / regressed verdict "
        "per metric. baseline='previous_window': last window_min minutes vs the window before it. baseline='policy': "
        "orders handled by different dispatch policies (e.g. longest_idle baseline vs manual_ops or smart) in the "
        "same window. Warns when samples are too small to mean anything."))
    async def compare_dispatch_performance(
            window_min: WINDOW = 60, baseline: Literal["previous_window", "policy"] = "previous_window",
            store_id: STORE_ID = None) -> S.ComparisonReport:
        return await call("compare_dispatch_performance", {"window_min": window_min, "baseline": baseline,
                                                            "store_id": store_id},
                          lambda: rt.backend.comparison(window_min, baseline, store_id), S.ComparisonReport)

    # ------------------------------------------------------------ resources (read scope; same data as the tools)
    async def res(name: str, fn: Callable[[], Awaitable[dict]]) -> dict:
        client, scopes = caller()
        if SCOPE_READ not in scopes:
            raise PermissionError("missing dispatch:read scope")
        ok, _ = rt.limiter.allow(client, "read")
        if not ok:
            raise PermissionError("rate limit reached")
        try:
            return await fn()
        finally:
            rt.audit.write(client=client, resource=name)

    @mcp.resource("syncdispatch://config/dispatch", mime_type="application/json",
                  description="Non-secret dispatch configuration: policy, rules version, trip limits, ETA and safety limits.")
    async def dispatch_config() -> dict:
        return await res("config/dispatch", rt.backend.config)

    @mcp.resource("syncdispatch://metrics/last-hour", mime_type="application/json",
                  description="Dispatch metrics for the last 60 minutes.")
    async def metrics_last_hour() -> dict:
        return await res("metrics/last-hour", lambda: rt.backend.metrics(60, None))

    @mcp.resource("syncdispatch://riders/available", mime_type="application/json",
                  description="Riders available for an order right now, with workload.")
    async def riders_available() -> dict:
        return await res("riders/available", lambda: rt.backend.riders("available", 200))

    @mcp.resource("syncdispatch://orders/active", mime_type="application/json",
                  description="Active orders (privacy-reduced).")
    async def orders_active() -> dict:
        return await res("orders/active", lambda: rt.backend.orders("active", None, 200))

    @mcp.resource("syncdispatch://orders/{order_id}", mime_type="application/json",
                  description="One order's details (privacy-reduced).")
    async def order_resource(order_id: str) -> dict:
        if len(order_id) != 36:
            raise ValueError("order_id must be a UUID")
        return await res("orders/{id}", lambda: rt.backend.order(order_id))

    @mcp.resource("syncdispatch://riders/{rider_id}", mime_type="application/json",
                  description="One rider's details and recent assignments.")
    async def rider_resource(rider_id: str) -> dict:
        if not rider_id.replace("-", "").replace("_", "").isalnum() or len(rider_id) > 16:
            raise ValueError("invalid rider_id")
        return await res("riders/{id}", lambda: rt.backend.rider(rider_id))

    # ------------------------------------------------------------ prompts
    @mcp.prompt(title="Dispatch performance analysis",
                description="Analyse dispatch performance over a window against the previous window and by policy.")
    def dispatch_performance_analysis(window_minutes: str = "60") -> str:
        return (f"Analyse SyncDispatch dispatch performance for the last {window_minutes} minutes.\n"
                f"1. Call get_dispatch_metrics(window_min={window_minutes}).\n"
                f"2. Call compare_dispatch_performance(window_min={window_minutes}, baseline='previous_window') and "
                f"again with baseline='policy'.\n"
                "3. Report: orders processed, average dispatch and delivery time, on-time %, rider utilisation, delayed "
                "orders; which metrics improved or regressed and by how much; and any small-sample caution.\n"
                "State that the data is synthetic and do not present estimates as measured facts.")

    @mcp.prompt(title="Daily delivery analysis",
                description="Summarise the last 24 hours of deliveries and the main problems.")
    def daily_delivery_analysis() -> str:
        return ("Produce a daily delivery report for the last 24 hours.\n"
                "1. get_dispatch_metrics(window_min=1440).\n"
                "2. compare_dispatch_performance(window_min=1440, baseline='previous_window').\n"
                "3. detect_delayed_orders() for orders still open.\n"
                "Summarise volumes, delivery and dispatch times, on-time %, utilisation, the trend against the previous "
                "day, and the open risks. Keep actual (recorded) values separate from estimates. Data is synthetic.")

    @mcp.prompt(title="Delayed order investigation",
                description="Investigate why orders are late or at risk and what to do about each.")
    def delayed_order_investigation(grace_minutes: str = "2") -> str:
        return (f"Investigate delayed SyncDispatch orders.\n"
                f"1. detect_delayed_orders(grace_min={grace_minutes}).\n"
                "2. For the most severe (up to 5): get_order_details, calculate_delivery_eta and, if no rider is "
                "assigned, recommend_best_rider.\n"
                "3. For each order explain the cause (picking, waiting for a rider, offer not accepted, long ride) and "
                "a concrete action. Do NOT call assign_rider with a confirm_token unless the user explicitly confirms "
                "a specific assignment.")

    @mcp.prompt(title="Rider allocation recommendations",
                description="Recommend rider allocation for pending orders, optionally for one store.")
    def rider_allocation_recommendations(store_id: str = "") -> str:
        scope = f"store_id='{store_id}'" if store_id else "all stores"
        return (f"Recommend rider allocation for pending orders ({scope}).\n"
                f"1. get_pending_orders({'store_id=' + repr(store_id) if store_id else ''}) and get_available_riders().\n"
                f"2. optimise_routes({'store_id=' + repr(store_id) if store_id else ''}) for the jointly optimal plan.\n"
                "3. For orders the plan leaves unmatched, recommend_best_rider.\n"
                "Present the proposed rider per order with estimated delivery minutes and the reasoning. These are "
                "proposals: to execute one, use assign_rider (preview first, then confirm only with the user's "
                "explicit approval).")

    # ------------------------------------------------------------ health (no auth: reveals no data)
    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        ok = await rt.backend.health()
        return JSONResponse({"status": "ok" if ok else "degraded", "backend": "ok" if ok else "unreachable",
                             "version": __version__}, status_code=200 if ok else 503)

    mcp.runtime = rt  # for tests and the HTTP app factory
    return mcp


def http_app(cfg: Config | None = None, backend: Backend | None = None):
    """The Streamable HTTP ASGI app, with DNS-rebinding protection and optional CORS."""
    cfg = cfg or load_config()
    mcp = build_server(cfg, backend, http_auth=True)
    hosts = [f"127.0.0.1:{cfg.port}", f"localhost:{cfg.port}"]
    from urllib.parse import urlparse
    pub = urlparse(cfg.public_url)
    if pub.netloc and pub.netloc not in hosts:
        hosts.append(pub.netloc)
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts,
                                         allowed_origins=list(cfg.allowed_origins))
    app = mcp.streamable_http_app(transport_security=security, host=cfg.host)
    if cfg.allowed_origins:
        from starlette.middleware.cors import CORSMiddleware
        app.add_middleware(CORSMiddleware, allow_origins=list(cfg.allowed_origins), allow_methods=["GET", "POST", "DELETE"],
                           allow_headers=["Authorization", "Content-Type", "Mcp-Session-Id", "Mcp-Protocol-Version",
                                          "Last-Event-ID"], expose_headers=["Mcp-Session-Id", "WWW-Authenticate"])
    return app
