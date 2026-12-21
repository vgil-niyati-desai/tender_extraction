"""App sign-in: every API route refuses an anonymous caller; login, logout, CSRF, lockout, expiry. Real guard."""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend.app import job_views, rubric_api
from backend.app.auth import passwords, sessions, users
from backend.app.main import app
from backend.app.rubric import jobs
from rubric_helpers import make_settings

pytestmark = pytest.mark.real_auth
ADMIN, PASSWORD = "vgadmin", "correct horse battery staple 42"
OPEN = {("POST", "/api/auth/login"), ("POST", "/api/auth/logout"), ("GET", "/api/health")}
PARAMS = {"job_id": "3f8b2a0e-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "conv_id": "3f8b2a0e-1c2d-4e5f-8a9b-0c1d2e3f4a5b",
          "name": "RFP.pdf", "page": "1", "report_type": "requirements", "tdr": "59066887"}


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    cfg = make_settings(tmp_path)
    for module in (jobs, rubric_api, job_views):
        monkeypatch.setattr(module, "settings", cfg, raising=False)
    admin = tmp_path / "admin-login.env"
    admin.write_text(f"APP_ADMIN_USER={ADMIN}\nAPP_ADMIN_PASSWORD='{PASSWORD}'\n")
    admin.chmod(0o600)
    monkeypatch.setenv("TENDER_ADMIN_LOGIN_FILE", str(admin))
    monkeypatch.setenv("TENDER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(passwords, "N", 2**12)  # fast hashes in tests
    sessions.reset_cache()
    yield tmp_path
    sessions.reset_cache()


@pytest.fixture()
def client(env):
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def _login(client, password=PASSWORD, user=ADMIN):
    return client.post("/api/auth/login", json={"username": user, "password": password})


def _walk(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):  # FastAPI's included-router wrapper
            yield from _walk(route.original_router.routes)
        elif hasattr(route, "routes"):
            yield from _walk(route.routes)


def _api_routes():
    """Every (method, path) the app serves under /api: walked from the router tree and from the OpenAPI schema."""
    found = {(m, r.path) for r in _walk(app.routes) for m in r.methods - {"HEAD"} if r.path.startswith("/api")}
    found |= {(m.upper(), path) for path, ops in app.openapi()["paths"].items() for m in ops if path.startswith("/api")}
    return [(m, re.sub(r"\{(\w+)(?::\w+)?\}", lambda x: PARAMS[x.group(1)], t), t) for m, t in sorted(found)]


def test_every_api_route_refuses_an_anonymous_caller(client):
    routes = _api_routes()
    templates = {t for _, _, t in routes}
    # the enumeration really covers the app: jobs, files/pages, desk, chat, imports, legacy, auth
    for expected in ("/api/jobs", "/api/jobs/{job_id}/files/{name}", "/api/jobs/{job_id}/files/{name}/pages/{page}.png",
                     "/api/jobs/{job_id}/desk/decision", "/api/tender-chat/conversations/{conv_id}/import",
                     "/api/legacy/jobs", "/api/auth/me", "/api/config"):
        assert expected in templates
    assert len(routes) >= 30
    checked = 0
    for method, path, template in routes:
        if (method, template) in OPEN:
            continue
        r = client.request(method, path)
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a session"
        assert r.json()["code"] == "AUTH_REQUIRED"
        checked += 1
    assert checked == len(routes) - len(OPEN)
    for path in ("/docs", "/openapi.json", "/redoc"):
        assert client.get(path).status_code == 401
    assert client.get("/api/health").json() == {"ok": True}
    assert client.get("/").status_code == 200  # the static frontend loads (and shows the sign-in page)
    assert client.get("//api/jobs").status_code != 200 or not isinstance(client.get("//api/jobs").json(), list)


def test_admin_is_bootstrapped_with_a_hash_only(client, env):
    stored = (env / "data" / "auth" / "users.json").read_text()
    assert PASSWORD not in stored
    record = json.loads(stored)["users"][ADMIN]
    assert record["role"] == "admin" and record["password_hash"].startswith("scrypt$")
    assert (env / "data" / "auth" / "users.json").stat().st_mode & 0o077 == 0


def test_login_sets_a_safe_cookie_and_me_works(client, env, caplog):
    caplog.set_level(logging.DEBUG)
    assert _login(client, "wrong").status_code == 401
    assert _login(client, user="nobody").status_code == 401
    r = _login(client)
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == ADMIN and body["role"] == "admin" and len(body["csrf_token"]) > 20
    cookie = r.headers["set-cookie"]
    assert "td_session=" in cookie and "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    assert "Max-Age=" in cookie
    me = client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["username"] == ADMIN
    assert client.get("/api/jobs").status_code == 200
    assert PASSWORD not in caplog.text
    token = client.cookies.get("td_session")
    stored = (env / "data" / "auth" / "sessions.json").read_text()
    assert token not in stored  # only a digest of the token is kept


def test_csrf_is_needed_for_state_changes(client):
    csrf = _login(client).json()["csrf_token"]
    assert client.post("/api/tender-chat/conversations").status_code == 403
    assert client.post("/api/tender-chat/conversations", headers={"X-CSRF-Token": "nope"}).status_code == 403
    r = client.post("/api/tender-chat/conversations", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201
    conv = r.json()["id"]
    assert client.get(f"/api/tender-chat/conversations/{conv}").status_code == 200  # reads need no token
    assert client.post(f"/api/tender-chat/conversations/{conv}/import", json={"tdr": "59066887"}).status_code == 403
    assert client.delete(f"/api/tender-chat/conversations/{conv}").status_code == 403


def test_logout_ends_the_session(client):
    csrf = _login(client).json()["csrf_token"]
    token = client.cookies.get("td_session")
    assert client.post("/api/auth/logout").status_code == 403  # needs the CSRF token while signed in
    r = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200 and "td_session=" in r.headers["set-cookie"]
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.clear()
    assert client.get("/api/jobs", headers={"Cookie": f"td_session={token}"}).status_code == 401  # dead server-side
    assert client.post("/api/auth/logout").status_code == 200  # harmless when signed out


def test_lockout_after_repeated_failures(client, monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(sessions.time, "time", lambda: now[0])
    for _ in range(5):
        assert _login(client, "wrong").status_code == 401
    r = _login(client)  # right password, but locked
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    assert _login(client, "wrong").status_code == 429
    now[0] += 16 * 60
    assert _login(client).status_code == 200
    # a success clears the count
    for _ in range(4):
        _login(client, "wrong")
    assert _login(client).status_code == 200


def test_sessions_expire_when_idle(client, monkeypatch):
    now = [time.time()]
    monkeypatch.setattr(sessions.time, "time", lambda: now[0])
    _login(client)
    now[0] += 11 * 3600
    assert client.get("/api/auth/me").status_code == 200  # activity slides the expiry
    now[0] += 11 * 3600
    assert client.get("/api/auth/me").status_code == 200
    now[0] += 13 * 3600
    assert client.get("/api/auth/me").status_code == 401


def test_sessions_survive_a_restart(env):
    with TestClient(app, base_url="https://testserver") as c:
        _login(c)
        token = c.cookies.get("td_session")
    sessions.reset_cache()
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/api/auth/me", headers={"Cookie": f"td_session={token}"}).status_code == 200


def test_bid_desk_records_the_signed_in_user(client):
    csrf = _login(client).json()["csrf_token"]
    rubric = {"tender_meta": {"title": "T"}, "pq_criteria": [{"id": "PQ-1", "stage": "bid"}]}
    r = client.post("/api/jobs/import", files=[("rubric", ("rubric.json", json.dumps(rubric).encode(), "application/json"))],
                    headers={"X-CSRF-Token": csrf})
    assert r.status_code == 201
    job = r.json()["job_id"]
    state = client.put(f"/api/jobs/{job}/desk/criteria", headers={"X-CSRF-Token": csrf},
                       json={"criterion_id": "PQ-1", "status": "meets", "evaluator": "Someone Else"}).json()
    assert state["criteria"]["PQ-1"]["by"] == ADMIN and state["audit"][-1]["by"] == ADMIN


def test_admin_file_password_change_updates_the_hash(env):
    users.bootstrap_admin()
    assert users.authenticate(ADMIN, PASSWORD)
    admin = env / "admin-login.env"
    admin.write_text(f"APP_ADMIN_USER={ADMIN}\nAPP_ADMIN_PASSWORD=new-pass-123\n")
    assert users.bootstrap_admin() == "admin password updated"
    assert users.authenticate(ADMIN, "new-pass-123") and not users.authenticate(ADMIN, PASSWORD)
    assert users.bootstrap_admin() == "admin unchanged"


def test_a_group_readable_admin_file_is_refused(env):
    admin = env / "admin-login.env"
    admin.chmod(0o644)
    assert users.read_admin_file() is None


def test_cookie_secure_flag_can_be_turned_off_for_local_http(env, monkeypatch):
    monkeypatch.setenv("TENDER_COOKIE_SECURE", "false")
    with TestClient(app) as c:
        r = _login(c)
        assert "Secure" not in r.headers["set-cookie"]
        assert c.get("/api/auth/me").status_code == 200
