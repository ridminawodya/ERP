"""Runs a complete business cycle through the API and prints the resulting books.

Usage (API must be running):
    python scripts/order_to_cash_demo.py --tenant acme --email you@example.com --password "CorrectHorse-42"

Buy stock from a supplier -> sell it -> ship -> invoice (with tax) -> get paid,
then show the trial balance, profit & loss and balance sheet. Every number on the
statements comes from automatic double-entry postings made along the way.
"""
import argparse
import time

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--password", required=True)
    args = ap.parse_args()

    c = httpx.Client(base_url=args.base, timeout=30)

    def call(method, url, **kw):
        r = c.request(method, url, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"{method} {url} failed: {r.status_code} {r.text}")
        return r.json()

    token = call("POST", "/auth/login", json={"tenant": args.tenant, "email": args.email,
                                              "password": args.password})["access_token"]
    c.headers["Authorization"] = f"Bearer {token}"
    run = str(int(time.time()))[-6:]

    # master data (created if missing)
    c.post("/warehouses", json={"code": "MAIN", "name": "Main warehouse"})
    warehouse = next(w for w in call("GET", "/warehouses") if w["code"] == "MAIN")["id"]
    supplier = call("POST", "/suppliers", json={"code": f"SUP{run}", "name": "Demo Supplier"})["id"]
    customer = call("POST", "/customers", json={"code": f"CUS{run}", "name": "Demo Customer"})["id"]
    widget = call("POST", "/products", json={"sku": f"WIDGET-{run}", "name": "Widget", "sale_price": 25})["id"]

    print("\n1. BUY    100 widgets @ 10.00 from the supplier")
    po = call("POST", "/purchase-orders", json={"supplier_id": supplier, "lines": [
        {"product_id": widget, "quantity": 100, "unit_price": 10}]})
    call("POST", f"/purchase-orders/{po['id']}/approve")
    rec = call("POST", f"/purchase-orders/{po['id']}/receive", json={
        "warehouse_id": warehouse, "lines": [{"po_line_id": po["lines"][0]["id"], "quantity": 100}]})
    print(f"   {po['po_number']} received as {rec['receipt_number']}, posted {rec['journal_entry']['entry_number']}: Dr Inventory / Cr Accounts Payable {rec['total_value']}")

    print("\n2. SELL   40 widgets @ 25.00, 10% discount, 15% tax")
    so = call("POST", "/sales-orders", json={"customer_id": customer, "warehouse_id": warehouse, "lines": [
        {"product_id": widget, "quantity": 40, "discount_pct": 10, "tax_rate": 15}]})
    call("POST", f"/sales-orders/{so['id']}/confirm")
    print(f"   {so['so_number']}: net {so['subtotal']} + tax {so['tax_total']} = {so['total_amount']}  (40 units now reserved)")

    print("\n3. SHIP   all 40")
    ship = call("POST", f"/sales-orders/{so['id']}/ship", json={"lines": [
        {"so_line_id": so["lines"][0]["id"], "quantity": 40}]})
    print(f"   {ship['shipment_number']}, cost of goods sold {ship['cost_of_goods_sold']} ({ship['journal_entry']['entry_number']})")

    print("\n4. INVOICE and 5. GET PAID")
    inv = call("POST", f"/sales-orders/{so['id']}/invoice")
    print(f"   {inv['invoice_number']}: total {inv['total_amount']} due {inv['due_date']} ({inv['journal_entry']})")
    pay = call("POST", f"/invoices/{inv['id']}/payments", json={"amount": inv["total_amount"], "method": "BANK"})
    print(f"   payment recorded ({pay['journal_entry']}), invoice is {pay['invoice_status']}")

    print("\n=== PROFIT & LOSS (whole ledger) ===")
    pnl = call("GET", "/finance/profit-and-loss")
    for r in pnl["revenue"]:
        print(f"   {r['code']} {r['name']:<24}{r['amount']:>14}")
    for r in pnl["expenses"]:
        print(f"   {r['code']} {r['name']:<24}{r['amount']:>14}")
    print(f"   {'NET INCOME':<29}{pnl['net_income']:>14}")

    print("\n=== BALANCE SHEET ===")
    bs = call("GET", "/finance/balance-sheet")
    for title, rows, total in [("Assets", bs["assets"], bs["total_assets"]),
                               ("Liabilities", bs["liabilities"], bs["total_liabilities"]),
                               ("Equity", bs["equity"], bs["total_equity"])]:
        print(f"   {title}")
        for r in rows:
            print(f"      {r['name']:<26}{r['amount']:>14}")
        print(f"   {'Total ' + title.lower():<32}{total:>14}")
    tb = call("GET", "/finance/trial-balance")
    print(f"\n   Assets = Liabilities + Equity: {bs['balanced']}   |   Trial balance debits = credits: {tb['balanced']}")


if __name__ == "__main__":
    main()
