"""CORS is off by default and opt-in per origin."""
from fastapi.testclient import TestClient

from app.main import create_app

ORIGIN = "https://erp.example.com"


def preflight(app, origin):
    with TestClient(app) as c:
        return c.options("/auth/login", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,idempotency-key"})


def test_cors_is_disabled_by_default():
    r = preflight(create_app(), ORIGIN)
    assert "access-control-allow-origin" not in r.headers


def test_only_configured_origins_are_allowed():
    app = create_app([ORIGIN])
    ok = preflight(app, ORIGIN)
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == ORIGIN
    assert "idempotency-key" in ok.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-origin" not in preflight(app, "https://evil.example.net").headers
