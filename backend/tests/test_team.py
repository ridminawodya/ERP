from tests.helpers import PASSWORD, ok


def test_admin_manages_a_team_member(client, company, other_company):
    email = f"sam@{company.slug}.example.com"
    body = {"email": email, "full_name": "Sam Seller", "password": PASSWORD, "role": "Sales"}
    new_id = ok(client.post("/users", headers=company.admin, json=body))["id"]
    assert client.post("/users", headers=company.admin, json=body).status_code == 409
    sam = company.login(email)
    assert client.get("/users", headers=sam).status_code == 403
    assert client.get("/audit-log", headers=sam).status_code == 403

    url = f"/users/{new_id}"
    assert client.patch(url, headers=other_company.admin, json={"is_active": False}).status_code == 404
    ok(client.patch(url, headers=company.admin, json={"role": "Accountant"}), 200)
    assert "finance.journal.read" in ok(client.get("/auth/me", headers=sam), 200)["permissions"]
    ok(client.patch(url, headers=company.admin, json={"is_active": False}), 200)
    assert client.get("/auth/me", headers=sam).status_code == 401

    me = ok(client.get("/auth/me", headers=company.admin), 200)["id"]
    assert client.patch(f"/users/{me}", headers=company.admin, json={"is_active": False}).status_code == 409
    assert any(r["entity_type"] == "User" for r in ok(client.get("/audit-log", headers=company.admin), 200))


def test_password_change_and_reset(client, company):
    staff = company.user("Sales")
    email = f"sales@{company.slug}.example.com"
    body = {"current_password": "wrong-password", "new_password": "BrandNewPass-1"}
    assert client.post("/auth/change-password", headers=staff, json=body).status_code == 400
    body["current_password"] = PASSWORD
    assert client.post("/auth/change-password", headers=staff, json=body).status_code == 204
    company.login(email, "BrandNewPass-1")
    staff_id = ok(client.get("/auth/me", headers=staff), 200)["id"]
    url = f"/users/{staff_id}/reset-password"
    assert client.post(url, headers=staff, json={"password": PASSWORD}).status_code == 403
    assert client.post(url, headers=company.admin, json={"password": PASSWORD}).status_code == 204
    company.login(email)
