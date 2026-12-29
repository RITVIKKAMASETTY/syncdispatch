"""Create realistic activity in the LOCAL demo backend through its normal public API (no direct database writes):
put some riders on duty, and have demo customers place orders. All data is synthetic.

  python mcp_server/scripts/demo_activity.py --riders 4 --orders 8

Uses the demo login, so it only works where DEMO_OPS_LOGIN_ENABLED / demo logins are on (local development).
"""
from __future__ import annotations

import argparse
import os
import random
import uuid

import httpx


def login(c: httpx.Client, role: str, subject: str) -> dict:
    r = c.post("/api/v1/auth/demo-login", json={"role": role, "subject_id": subject})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default=f"http://127.0.0.1:{os.environ.get('API_PORT', '8001')}")
    ap.add_argument("--riders", type=int, default=4)
    ap.add_argument("--orders", type=int, default=8)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    with httpx.Client(base_url=a.api, timeout=30) as c:
        subjects = c.get("/api/v1/auth/demo-subjects").json()
        on = 0
        for r in subjects["riders"]:
            if on >= a.riders:
                break
            h = login(c, "rider", r["id"])
            if r["detail"] == "OFF_DUTY":
                resp = c.post("/api/v1/rider/duty/on", headers={**h, "Idempotency-Key": uuid.uuid4().hex})
                print("rider", r["id"], "duty on:", resp.status_code)
            on += 1
        customers = [x["id"] for x in subjects["customers"]]
        placed = 0
        for i in range(a.orders * 3):
            if placed >= a.orders:
                break
            cid = customers[i % len(customers)]
            h = login(c, "customer", cid)
            locs = c.get("/api/v1/customer/locations", headers=h).json()
            cat = c.get("/api/v1/customer/catalog", headers=h, params={"limit": 60}).json()
            items = [p for p in cat["items"] if p.get("available", True)] if "items" in cat else cat.get("products", [])
            basket = rnd.sample(items, k=min(len(items), rnd.randint(1, 3)))
            body = {"location_id": rnd.choice(locs)["id"], "missing_item_mode": "SEND_REST",
                    "items": [{"sku": p["sku"], "qty": rnd.randint(1, 2)} for p in basket]}
            path = "/api/v1/customer/checkout/hold"
            resp = c.post(path, json=body, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
            if resp.status_code == 201:
                oid = resp.json()["id"]
                conf = c.post(f"/api/v1/customer/orders/{oid}/confirm", headers={**h, "Idempotency-Key": uuid.uuid4().hex})
                if conf.status_code != 200:  # ruleset v1: holds are not used, place directly
                    print("confirm failed", conf.status_code, conf.text[:200])
                    continue
                placed += 1
                print("order", oid, "placed by", cid, "->", conf.json()["status"], "store", conf.json()["store_id"])
            elif resp.status_code == 404:
                resp = c.post("/api/v1/customer/orders", json=body, headers={**h, "Idempotency-Key": uuid.uuid4().hex})
                if resp.status_code == 201:
                    placed += 1
                    print("order", resp.json()["id"], "placed by", cid)
            else:
                print("checkout refused for", cid, resp.status_code, resp.json().get("error", {}).get("code"))
        print(f"done: {on} riders on duty, {placed} orders placed")


if __name__ == "__main__":
    main()
