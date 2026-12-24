from tests.helpers import assert_books_consistent, make_product, ok, stock_in


def test_voiding_an_invoice_reverses_it_and_allows_reissue(shop):
    co, client = shop.co, shop.co.client
    product = make_product(co, price=20, cost=5)
    stock_in(co, shop.wh, shop.supplier, [(product, 10, 5)])
    so = ok(client.post("/sales-orders", headers=co.admin, json={
        "customer_id": shop.customer, "warehouse_id": shop.wh,
        "lines": [{"product_id": product, "quantity": 4, "tax_rate": 10}]}))
    url = f"/sales-orders/{so['id']}"
    ok(client.post(f"{url}/confirm", headers=co.admin), 200)
    ok(client.post(f"{url}/ship", headers=co.admin,
                   json={"lines": [{"so_line_id": so["lines"][0]["id"], "quantity": 4}]}))
    invoice = ok(client.post(f"{url}/invoice", headers=co.admin))
    void = f"/invoices/{invoice['id']}/void"
    assert ok(client.post(void, headers=co.admin), 200)["status"] == "VOID"
    assert client.post(void, headers=co.admin).status_code == 409
    assert_books_consistent(co.tenant_id)
    again = ok(client.post(f"{url}/invoice", headers=co.admin))
    assert again["total_amount"] == invoice["total_amount"]
    assert_books_consistent(co.tenant_id)
