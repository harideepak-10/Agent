"""Sign-in, roles and who gets recorded on approvals."""
from fastapi.testclient import TestClient

from app.main import app
from tests.test_flow import VILLA, checklist, full_inspection


def login(email, password):
    c = TestClient(app)
    r = c.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    c.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    return c


def test_admin_created_and_login(client):
    admin = login("admin@example.com", "admin-pass-123")
    me = admin.get("/auth/me").json()
    assert me["role"] == "admin" and me["name"] == "Admin"
    bad = TestClient(app).post("/auth/login", json={"email": "admin@example.com", "password": "nope"})
    assert bad.status_code == 401
    assert TestClient(app).get("/properties").status_code == 401
    assert TestClient(app, headers={"Authorization": "Bearer junk"}).get("/properties").status_code == 401


def test_roles_and_approver_name(client):
    admin = login("admin@example.com", "admin-pass-123")
    admin.post("/users", json={"name": "Meena", "email": "meena@example.com", "password": "manager-123", "role": "manager"})
    admin.post("/users", json={"name": "Anu", "email": "anu@example.com", "password": "inspect-123", "role": "inspector"})
    assert admin.post("/users", json={"name": "X", "email": "anu@example.com", "password": "12345678"}).status_code == 409

    manager = login("meena@example.com", "manager-123")
    inspector = login("anu@example.com", "inspect-123")

    assert inspector.post("/properties", json=VILLA).status_code == 403
    pid = manager.post("/properties", json=VILLA).json()["id"]
    manager.post("/vendors", json={"name": "Shop", "email": "s@example.com", "categories": ["*"]})
    assert inspector.get("/users").status_code == 403

    # inspector records the inspection; their name is used automatically
    cl = checklist(inspector, pid)
    insp = inspector.post(f"/properties/{pid}/inspections", json={"submit": True, "items": full_inspection(cl, kettle=(0, 0))}).json()
    assert insp["inspector_name"] == "Anu"

    pr = manager.get("/purchase-requests", params={"property_id": pid}).json()[0]
    assert inspector.post(f"/purchase-requests/{pr['id']}/approve", json={}).status_code == 403
    pr = manager.post(f"/purchase-requests/{pr['id']}/approve", json={}).json()
    assert pr["approved_by"] == "Meena"


def test_password_change_and_deactivate(client):
    admin = login("admin@example.com", "admin-pass-123")
    u = admin.post("/users", json={"name": "Ravi", "email": "ravi@example.com", "password": "first-pass-1"}).json()
    ravi = login("ravi@example.com", "first-pass-1")
    assert ravi.post("/auth/password", json={"current_password": "wrong", "new_password": "second-pass-2"}).status_code == 400
    assert ravi.post("/auth/password", json={"current_password": "first-pass-1", "new_password": "second-pass-2"}).status_code == 204
    login("ravi@example.com", "second-pass-2")
    admin.patch(f"/users/{u['id']}", json={"active": False})
    assert ravi.get("/auth/me").status_code == 401
    me = admin.get("/auth/me").json()
    assert admin.patch(f"/users/{me['id']}", json={"role": "inspector"}).status_code == 400
