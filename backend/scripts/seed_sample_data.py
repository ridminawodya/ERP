"""Creates a NEW company filled with sample data (all names are fictional).

    python scripts/seed_sample_data.py --password "Pick-A-Password-1"

The API must be running. Existing companies are not touched.
"""
import argparse

import httpx

SLUG = "lakeside"
PRODUCTS = [  # sku, name, cost, price, reorder level, bought, sold
    ("CHR-ERG-01", "Ergonomic office chair", 85, 145, 10, 60, 34),
    ("DSK-STD-14", "Standing desk 140cm", 210, 340, 5, 25, 21),
    ("MON-ARM-02", "Dual monitor arm", 38, 72, 15, 80, 45),
    ("LMP-LED-07", "LED desk lamp", 14, 29, 25, 120, 102),
    ("CAB-FIL-03", "3-drawer filing cabinet", 62, 110, 8, 30, 12),
    ("KEY-WRL-09", "Wireless keyboard set", 22, 45, 20, 90, 77),
]
SUPPLIERS = ["Northwind Furnishings", "Brightline Electronics", "Harbor Office Supply"]
CUSTOMERS = ["Cedar & Co Architects", "Bluepeak Logistics", "Marigold Clinic",
             "Summit Learning Centre", "Orchid Bay Hotel", "Fernway Studios"]
STAFF = [("Kavindi Fernando", "kavindi", "Sales"), ("Ruwan Jayasinghe", "ruwan", "Warehouse"),
         ("Amaya Silva", "amaya", "Accountant")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--password", required=True, help="at least 10 characters; used for every account")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.base, timeout=30)

    def post(url, body=None):
        r = c.post(url, json=body)
        if r.status_code >= 400:
            raise SystemExit(f"POST {url} failed: {r.status_code} {r.text}")
        return r.json() if r.content else None

    email = "nadeesha@lakeside.example.com"
    post("/auth/register-tenant", {"company_name": "Lakeside Office Supplies", "slug": SLUG,
                                   "admin_email": email, "admin_full_name": "Nadeesha Perera",
                                   "password": args.password})
    token = post("/auth/login", {"tenant": SLUG, "email": email, "password": args.password})["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    for name, user, role in STAFF:
        post("/users", {"full_name": name, "email": f"{user}@lakeside.example.com", "role": role,
                        "password": args.password})

    warehouse = post("/warehouses", {"code": "MAIN", "name": "Main warehouse"})["id"]
    suppliers = [post("/suppliers", {"code": f"SUP-{i:03}", "name": n})["id"] for i, n in enumerate(SUPPLIERS, 1)]
    customers = [post("/customers", {"code": f"CUS-{i:03}", "name": n})["id"] for i, n in enumerate(CUSTOMERS, 1)]

    for i, (sku, name, cost, price, reorder, bought, sold) in enumerate(PRODUCTS):
        product = post("/products", {"sku": sku, "name": name, "standard_cost": cost,
                                     "sale_price": price, "reorder_level": reorder})["id"]
        po = post("/purchase-orders", {"supplier_id": suppliers[i % 3], "lines": [
            {"product_id": product, "quantity": bought, "unit_price": cost}]})
        post(f"/purchase-orders/{po['id']}/approve")
        post(f"/purchase-orders/{po['id']}/receive", {"warehouse_id": warehouse, "lines": [
            {"po_line_id": po["lines"][0]["id"], "quantity": bought}]})

        so = post("/sales-orders", {"customer_id": customers[i], "warehouse_id": warehouse, "lines": [
            {"product_id": product, "quantity": sold, "tax_rate": 15}]})
        if i == 4:
            continue  # stays a draft
        post(f"/sales-orders/{so['id']}/confirm")
        if i == 5:
            continue  # waiting to be shipped
        post(f"/sales-orders/{so['id']}/ship", {"lines": [{"so_line_id": so["lines"][0]["id"], "quantity": sold}]})
        invoice = post(f"/sales-orders/{so['id']}/invoice")
        if i < 3:  # two paid in full, one in part, one unpaid
            amount = invoice["total_amount"] if i < 2 else "1000"
            post(f"/invoices/{invoice['id']}/payments", {"amount": amount, "method": "BANK"})

    print(f"Done. Sign in with company '{SLUG}', email {email} and the password you chose.")


if __name__ == "__main__":
    main()
