"""Proof that stock can't be oversold, even under concurrent requests.

Usage (API must be running):
    python scripts/oversell_demo.py --tenant acme --email you@example.com --password "CorrectHorse-42"

It receives 10 units, then fires 25 simultaneous "remove 1 unit" requests.
Exactly 10 must succeed, 15 must be rejected, and stock must end at exactly 0.
"""
import argparse
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--stock", type=int, default=10)
    ap.add_argument("--requests", type=int, default=25)
    args = ap.parse_args()

    with httpx.Client(base_url=args.base, timeout=30) as c:
        r = c.post("/auth/login", json={"tenant": args.tenant, "email": args.email,
                                        "password": args.password})
        r.raise_for_status()
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # reuse or create a warehouse
        c.post("/warehouses", json={"code": "MAIN", "name": "Main warehouse"}, headers=headers)
        warehouse = next(w for w in c.get("/warehouses", headers=headers).json() if w["code"] == "MAIN")

        sku = f"DEMO-{int(time.time())}"
        product = c.post("/products", json={"sku": sku, "name": "Oversell demo item"},
                         headers=headers)
        product.raise_for_status()
        pid = product.json()["id"]

        c.post("/stock/receive", headers=headers, json={
            "product_id": pid, "warehouse_id": warehouse["id"],
            "quantity": args.stock, "unit_cost": 5}).raise_for_status()
        print(f"Received {args.stock} units of {sku}. Now firing {args.requests} simultaneous withdrawals...")

        def withdraw(_):
            with httpx.Client(base_url=args.base, timeout=30) as cc:
                return cc.post("/stock/adjust", headers=headers, json={
                    "product_id": pid, "warehouse_id": warehouse["id"],
                    "quantity_delta": -1, "reason": "oversell demo"}).status_code

        with ThreadPoolExecutor(max_workers=args.requests) as pool:
            codes = list(pool.map(withdraw, range(args.requests)))

        ok, rejected = codes.count(201), codes.count(409)
        final = c.get("/stock/levels", params={"product_id": pid}, headers=headers).json()[0]["on_hand"]
        print(f"Accepted: {ok}   Rejected (insufficient stock): {rejected}   Other: {len(codes) - ok - rejected}")
        print(f"Final on-hand: {final}")
        assert ok == args.stock and rejected == args.requests - args.stock, "oversell detected!"
        assert float(final) == 0, "stock should be exactly zero"
        print("PASS: no overselling.")


if __name__ == "__main__":
    main()
