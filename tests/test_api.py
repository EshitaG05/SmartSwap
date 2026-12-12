from pathlib import Path

import pytest

import main

ROOT = Path(__file__).resolve().parents[1]
BASE = {"current_tool": "Jira", "team_size": 10, "max_budget_monthly": 100,
        "must_have_features": [], "natural_query": ""}


# ---------------------------------------------------------------- access control
@pytest.mark.parametrize("method,path", [("get", "/api/tools"), ("get", "/api/features"), ("get", "/api/auth/me")])
def test_get_endpoints_require_auth(client, method, path):
    assert getattr(client, method)(path).status_code == 401


def test_recommend_requires_auth(client):
    assert client.post("/api/recommend", json=BASE).status_code == 401


def test_old_unauthenticated_routes_are_gone(client):
    for p in ["/tools", "/features", "/recommend"]:
        assert client.get(p).status_code in (404, 405)


def test_dashboard_redirects_when_logged_out(client):
    r = client.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_dashboard_and_login_flow_when_logged_in(auth_client):
    assert auth_client.get("/dashboard").status_code == 200
    r = auth_client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"


def test_login_page_served_when_logged_out(client):
    r = client.get("/")
    assert r.status_code == 200 and "Sign in" in r.text


def test_cors_not_open_to_arbitrary_origins(client):
    r = client.options("/api/recommend", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


def test_security_headers(client):
    r = client.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"


def test_no_duplicate_routes():
    sigs = [(m, path) for path, ops in main.app.openapi()["paths"].items() for m in ops]
    assert len(sigs) == len(set(sigs))
    assert [getattr(r, "path", None) for r in main.app.routes].count("/") == 1   # single login page route


# ---------------------------------------------------------------- API behaviour
def test_tools_and_features(auth_client):
    assert len(auth_client.get("/api/tools").json()["tools"]) == 36
    cat = auth_client.get("/api/features", params={"category": "Monitoring"}).json()["features"]
    assert "has_kanban" not in {f["id"] for f in cat}


def test_recommend_ok(auth_client):
    r = auth_client.post("/api/recommend", json=BASE)
    assert r.status_code == 200 and r.json()["recommendations"]


def test_unknown_tool_404(auth_client):
    assert auth_client.post("/api/recommend", json={**BASE, "current_tool": "Nope"}).status_code == 404


def test_unknown_feature_400(auth_client):
    assert auth_client.post("/api/recommend", json={**BASE, "must_have_features": ["has_nonexistent"]}).status_code == 400


def test_no_match_consistent_schema(auth_client):
    r = auth_client.post("/api/recommend", json={**BASE, "max_budget_monthly": 0, "must_have_features": ["has_sso"]})
    assert r.status_code == 200 and r.json()["recommendations"] == [] and r.json()["message"]


@pytest.mark.parametrize("field,value", [
    ("team_size", 0), ("team_size", -3), ("team_size", 10**12), ("team_size", "abc"),
    ("max_budget_monthly", -10), ("max_budget_monthly", 1e308),
    ("natural_query", "x" * 2_000_000), ("must_have_features", ["a"] * 21),
    ("current_tool", ""), ("limit", 0), ("limit", 11),
])
def test_input_validation(auth_client, field, value):
    assert auth_client.post("/api/recommend", json={**BASE, field: value}).status_code == 422


def test_html_in_query_is_inert(auth_client):
    r = auth_client.post("/api/recommend", json={**BASE, "natural_query": "<script>alert(1)</script>"})
    assert r.status_code == 200


# ---------------------------------------------------------------- deployment hygiene (files)
def test_frontend_has_no_localhost_or_demo_credentials():
    for f in ["index.html", "login.html"]:
        text = (ROOT / "static" / f).read_text(encoding="utf-8")
        assert "127.0.0.1" not in text and "demo12345" not in text and "admin@smartswap.io" not in text


def test_frontend_escapes_dynamic_html():
    assert "const esc" in (ROOT / "static" / "index.html").read_text(encoding="utf-8")


def test_requirements_is_utf8_and_has_core_deps():
    text = (ROOT / "requirements.txt").read_bytes().decode("utf-8")
    for dep in ["fastapi", "pymongo", "argon2-cffi", "PyJWT"]:
        assert dep in text


def test_no_secrets_committed():
    assert "JWT_SECRET=" in (ROOT / ".env.example").read_text() and not (ROOT / ".env").exists()
    assert ".env" in (ROOT / ".gitignore").read_text()
