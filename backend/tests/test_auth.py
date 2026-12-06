"""Role boundaries and cookie auth through the public HTTP interface."""
from sqlalchemy import func, select

from auth import COOKIE
from models import AppUser, Communication, DocumentSnapshot, ImportBatch, WorkCycle
from tests.credentials import PASSWORD, fixture_password_hash, sign_in
from tests.test_imports import CLIENT_HEADER, SNAPSHOT_HEADER, api, upload, xlsx


def test_password_cookie_logout_and_revocation(api):
    client, _ = api
    wrong = client.post("/api/auth/login", json={"login": "admin", "password": "invalid"})
    assert wrong.status_code == 401
    logged_in = sign_in(client, "admin")
    assert logged_in.json()["role"] == "ADMIN"
    cookie = logged_in.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "password" not in logged_in.json()
    assert client.get("/api/auth/me").json()["role"] == "ADMIN"
    prior = client.cookies.get(COOKIE)
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/clients").status_code == 401
    client.cookies.set(COOKIE, prior, path="/api")
    assert client.get("/api/auth/me").status_code == 401


def test_operator_cannot_cross_role_or_published_membership(api):
    client, sessions = api
    with sessions.begin() as db:
        db.add(AppUser(login="operator", full_name="Оператор", role="OPERATOR", is_active=True,
                       password_hash=fixture_password_hash()))

    directory = xlsx(CLIENT_HEADER, ("1000001", "0012345678", "Один"), ("1000002", "0012345679", "Два"))
    snapshot = xlsx(SNAPSHOT_HEADER, ("1000001", 20, 6), ("1000002", 20, 6))
    report = upload(client, "clients", directory).json()
    assert report["batch_id"]
    loaded = upload(client, "snapshots", snapshot).json()
    all_clients = client.get("/api/clients").json()["clients"]
    inside, outside = [item["id"] for item in all_clients]
    publication = {"period": "2026-Q1", "snapshot_ids": [loaded["changes"][0]["snapshot_id"]]}
    published = client.post("/api/call-lists", json=publication).json()
    list_id = published["id"]
    account = sign_in(client, "operator").json()
    assert account["role"] == "OPERATOR"
    assert [item["id"] for item in client.get("/api/clients").json()["clients"]] == [inside]
    assert client.get("/api/call-lists/current").json()["list"]["count"] == 1

    directory_request = {"files": {"file": ("directory.xlsx", directory)}}
    snapshot_request = {"files": {"file": ("snapshot.xlsx", snapshot)},
                        "data": {"reporting_period": "2026-Q1", "snapshot_date": "2026-04-25"}}
    denied = [
        ("GET", "/api/imports", {}, 403),
        ("GET", f"/api/imports/{report['batch_id']}", {}, 403),
        ("POST", "/api/imports/clients", directory_request, 403),
        ("POST", "/api/imports/clients?preview=true", directory_request, 403),
        ("POST", "/api/imports/snapshots", snapshot_request, 403),
        ("POST", "/api/imports/snapshots?preview=true", snapshot_request, 403),
        ("GET", "/api/call-lists", {}, 403),
        ("GET", f"/api/call-lists/{list_id}", {}, 403),
        ("POST", "/api/call-lists", {"json": publication}, 403),
        ("GET", "/api/users", {}, 403),
        ("POST", "/api/clients/search", {}, 403),
        ("GET", f"/api/clients/{outside}/dynamics", {}, 403),
        ("GET", f"/api/clients/{outside}/calls", {}, 403),
        ("GET", f"/api/clients/{outside}/work", {}, 403),
        ("POST", f"/api/clients/{outside}/summary", {}, 403),
        ("POST", f"/api/clients/{outside}/take", {"json": {}}, 403),
        ("POST", f"/api/clients/{outside}/calls", {"json": {"promised_date": "2026-05-01"}}, 403),
        ("POST", f"/api/clients/{inside}/take", {"json": {"operator_id": 1}}, 422),
        ("POST", f"/api/clients/{inside}/calls", {"json": {"operator_id": 1, "promised_date": "2026-05-01"}}, 422),
        ("POST", f"/api/clients/{inside}/take", {"json": {}, "headers": {"X-CSRF-Token": "invalid"}}, 403),
    ]
    assert len(denied) == 20
    # The preview flag is a multipart field.
    for method, route, kwargs, expected in denied:
        if route.endswith("?preview=true"):
            kwargs = {**kwargs, "data": {**kwargs.get("data", {}), "preview": "true"}}
        response = client.request(method, route, **kwargs)
        assert response.status_code == expected, (method, route, response.text)

    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(WorkCycle)) == 0
        assert db.scalar(select(func.count()).select_from(Communication)) == 0
        assert db.scalar(select(func.count()).select_from(ImportBatch)) == 2
        assert db.scalar(select(func.count()).select_from(DocumentSnapshot)) == 2

    operator_id = account["id"]
    assert client.post(f"/api/clients/{inside}/take", json={}).json()["operator_id"] == operator_id
    assert client.post(f"/api/clients/{inside}/calls", json={"promised_date": "2026-05-01"}).status_code == 201
    sign_in(client, "admin")
    assert client.post(f"/api/clients/{inside}/take", json={}).status_code == 403
    assert client.get(f"/api/clients/{inside}/calls").json()["calls"][0]["operator_id"] == operator_id
