"""HTTP client for the SyncDispatch backend (/api/v1/ops/dispatch/*), authenticated with a service token.

Every call has a timeout. Failures become BackendError with a safe, meaningful message: the backend's own error code and
message for 4xx, a generic text for 5xx and network problems. The service token is never put in a message or a log.
"""
from __future__ import annotations

import hashlib
from typing import Any

import httpx

BASE = "/api/v1/ops/dispatch"


class BackendError(Exception):
    def __init__(self, message: str, *, code: str = "BACKEND_ERROR", status: int | None = None,
                 details: dict | None = None):
        super().__init__(message)
        self.message, self.code, self.status, self.details = message, code, status, details or {}


class Backend:
    def __init__(self, base_url: str, service_token: str, timeout_s: float, *, transport: httpx.AsyncBaseTransport | None = None,
                 optional: bool = False):
        # optional=True: the server may start without the dispatch platform (only the simulator tools then work);
        # every dispatch call answers BACKEND_NOT_CONFIGURED instead of going out without credentials.
        if not service_token and not optional:
            raise ValueError("SYNCDISPATCH_SERVICE_TOKEN is not set")
        self.configured = bool(service_token)
        self.timeout_s = timeout_s
        self._client = httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout_s, connect=5.0),
                                         headers={"Authorization": f"Bearer {service_token}"}, transport=transport)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, *, params: dict | None = None, json: Any = None,
                       headers: dict | None = None, timeout_s: float | None = None) -> dict:
        if not self.configured:
            raise BackendError("The live dispatch platform is not configured (SYNCDISPATCH_SERVICE_TOKEN is not set). "
                               "The simulator tools (run_stress_test, simulate_what_if, plan_tomorrow, ...) still work.",
                               code="BACKEND_NOT_CONFIGURED")
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            r = await self._client.request(method, BASE + path, params=params, json=json, headers=headers,
                                           timeout=httpx.Timeout(timeout_s, connect=5.0) if timeout_s else httpx.USE_CLIENT_DEFAULT)
        except httpx.TimeoutException:
            raise BackendError(f"The SyncDispatch backend did not answer within {timeout_s or self.timeout_s:.0f} s.",
                               code="BACKEND_TIMEOUT")
        except httpx.HTTPError:
            raise BackendError("The SyncDispatch backend is unreachable. Is the API running?", code="BACKEND_UNREACHABLE")
        if r.status_code < 400:
            return r.json()
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        if r.status_code in (401, 403) and err.get("code") in (None, "NOT_SIGNED_IN", "BAD_TOKEN", "TOKEN_EXPIRED"):
            raise BackendError("The MCP server's service token was rejected by the backend.", code="BACKEND_AUTH_FAILED",
                               status=r.status_code)
        if r.status_code >= 500:
            code = err.get("code") or "BACKEND_ERROR"
            msg = err.get("message") if code in ("ROUTING_UNAVAILABLE",) else "The backend failed to handle the request."
            raise BackendError(msg, code=code, status=r.status_code)
        raise BackendError(err.get("message") or f"Request rejected ({r.status_code}).", code=err.get("code", "REJECTED"),
                           status=r.status_code, details=err.get("details") or {})

    async def get(self, path: str, **params) -> dict:
        return await self._request("GET", path, params=params)

    # ---- typed calls
    async def config(self) -> dict:
        return await self.get("/config")

    async def orders(self, scope: str, store_id: str | None, limit: int) -> dict:
        return await self.get("/orders", scope=scope, store_id=store_id, limit=limit)

    async def order(self, order_id: str) -> dict:
        return await self.get(f"/orders/{order_id}")

    async def riders(self, scope: str, limit: int) -> dict:
        return await self.get("/riders", scope=scope, limit=limit)

    async def rider(self, rider_id: str) -> dict:
        return await self.get(f"/riders/{rider_id}")

    async def recommend(self, order_id: str, top: int) -> dict:
        return await self.get(f"/orders/{order_id}/recommend-rider", top=top)

    async def eta(self, order_id: str) -> dict:
        return await self.get(f"/orders/{order_id}/eta")

    async def eta_prediction(self, order_id: str) -> dict:
        return await self.get(f"/orders/{order_id}/eta-prediction")

    async def delays(self, grace_min: float, wait_min: float, limit: int) -> dict:
        return await self.get("/delays", grace_min=grace_min, wait_min=wait_min, limit=limit)

    async def metrics(self, window_min: int, store_id: str | None) -> dict:
        return await self.get("/metrics", window_min=window_min, store_id=store_id)

    async def comparison(self, window_min: int, baseline: str, store_id: str | None) -> dict:
        return await self.get("/comparison", window_min=window_min, baseline=baseline, store_id=store_id)

    async def route_plan(self, store_id: str | None, timeout_s: float) -> dict:
        return await self._request("POST", "/route-plan", params={"store_id": store_id}, timeout_s=timeout_s)

    async def assign_preview(self, order_id: str, rider_id: str) -> dict:
        return await self._request("POST", f"/orders/{order_id}/assign/preview", json={"rider_id": rider_id})

    async def assign(self, order_id: str, rider_id: str, confirm_token: str, on_behalf_of: str) -> dict:
        # The same confirmation always maps to the same Idempotency-Key: a retried call never makes a second offer.
        key = "mcp-" + hashlib.sha256(confirm_token.encode()).hexdigest()[:40]
        return await self._request("POST", f"/orders/{order_id}/assign",
                                   json={"rider_id": rider_id, "confirm_token": confirm_token},
                                   headers={"Idempotency-Key": key, "X-On-Behalf-Of": on_behalf_of})

    async def health(self) -> bool:
        if not self.configured:
            return False
        try:
            r = await self._client.get("/health/ready", timeout=3.0)
            return r.status_code == 200
        except httpx.HTTPError:
            return False
