"""Enterprise gate acceptance: authorization, approvals, session and recovery behavior."""

import importlib
import json

import pytest
from fastapi.testclient import TestClient

from scripts.runtime_backup import create, restore
from src.workbench.security import provision

wb = importlib.import_module("src.workbench.app")
PASSWORD = "acceptance-test-password"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path / "runtime")
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [
        ("reader", "viewer"),
        ("tech", "operator"),
        ("alice", "engineer"),
        ("bob", "engineer"),
    ]:
        provision(wb.connection, name, PASSWORD, role)
    return tmp_path


def login(name):
    client = TestClient(wb.app)
    result = client.post("/api/security/login", json={"username": name, "password": PASSWORD})
    assert result.status_code == 200
    client.headers["X-CSRF-Token"] = result.json()["csrf"]
    return client


def test_anonymous_and_roles(site):
    anonymous = TestClient(wb.app)
    for path in (
        "/api/bootstrap",
        "/api/plc/state",
        "/api/agent/context",
        "/docs",
        "/openapi.json",
    ):
        assert anonymous.get(path).status_code == 401
    assert anonymous.get("/api/health").status_code == 200
    reader, tech = login("reader"), login("tech")
    assert reader.get("/api/bootstrap").status_code == 200
    body = {"id": "test", "text": "现场报警待确认"}
    path = "/api/orders/WO-DEMO-014/observations"
    assert reader.post(path, json=body).status_code == 403
    assert tech.post(path, json=body).status_code == 200
    assert (
        tech.post(
            "/api/plc/scenario", json={"scenario": "normal", "expected_revision": 1}
        ).status_code
        == 403
    )
    assert reader.get("/api/security/audit").status_code == 403


def test_csrf_logout_and_password_rotation(site):
    user = login("alice")
    body = {"id": "test", "text": "现场报警待确认"}
    path = "/api/orders/WO-DEMO-014/observations"
    assert (
        user.post(path, json=body, headers={"Origin": "https://hostile.example"}).status_code == 403
    )
    csrf = user.headers.pop("X-CSRF-Token")
    assert user.post(path, json=body).status_code == 403
    user.headers["X-CSRF-Token"] = csrf
    assert user.post("/api/security/logout").status_code == 200
    assert user.get("/api/bootstrap").status_code == 401
    user = login("alice")
    provision(wb.connection, "alice", PASSWORD, "engineer")
    assert user.get("/api/bootstrap").status_code == 401


def test_two_person_approval_exact_revision_and_single_use(site):
    alice, bob = login("alice"), login("bob")
    revision = alice.get("/api/plc/state").json()["plant"]["revision"]
    report = alice.post("/api/plc/diagnose", json={"expected_revision": revision}).json()
    path = f"/api/plc/runs/{report['id']}/execute"
    body = {"approved": True, "expected_revision": revision}
    assert alice.post(path, json=body).status_code == 403
    approval = alice.post(
        "/api/security/approvals", json={"path": path, "expected_revision": revision}
    ).json()
    headers = {"X-Repair-Approval": approval["approval_id"]}
    assert alice.post(path, json=body, headers=headers).status_code == 403
    assert (
        bob.post(
            path, json={**body, "expected_revision": revision + 1}, headers=headers
        ).status_code
        == 403
    )
    result = bob.post(path, json=body, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "verified"
    assert bob.post(path, json=body, headers=headers).status_code == 403
    log = bob.get("/api/security/audit").json()
    assert log["valid_chain"]
    assert any(json.loads(r["payload"])["actor"] == "bob" for r in log["entries"])
    assert "csrf" not in str(log) and PASSWORD not in str(log)
    db = wb.connection()
    with db:
        db.execute("UPDATE security_audit SET payload='changed' WHERE sequence=1")
    db.close()
    assert bob.get("/api/security/audit").json()["valid_chain"] is False


def test_login_throttle_and_expiry(site):
    user = TestClient(wb.app)
    for _ in range(5):
        assert (
            user.post(
                "/api/security/login", json={"username": "alice", "password": "wrong"}
            ).status_code
            == 401
        )
    assert (
        user.post(
            "/api/security/login", json={"username": "alice", "password": PASSWORD}
        ).status_code
        == 429
    )
    bob = login("bob")
    db = wb.connection()
    with db:
        db.execute("UPDATE security_sessions SET expires=0")
    db.close()
    assert bob.get("/api/bootstrap").status_code == 401


def test_production_fails_closed_and_secure_cookie(site, monkeypatch):
    monkeypatch.setenv("WORKBENCH_ENV", "production")
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    assert TestClient(wb.app).get("/api/bootstrap").status_code == 503
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    result = TestClient(wb.app, base_url="https://testserver").post(
        "/api/security/login", json={"username": "alice", "password": PASSWORD}
    )
    assert "Secure" in result.headers["set-cookie"]
    assert "HttpOnly" in result.headers["set-cookie"]


def test_backup_integrity_and_restored_session_revocation(site):
    alice = login("alice")
    uploads = wb.RUNTIME / "uploads"
    uploads.mkdir()
    (uploads / "example.jpg").write_bytes(b"fixture")
    snapshot = site / "backup"
    create(wb.RUNTIME, snapshot)
    restored = site / "restored"
    restore(snapshot, restored)
    import sqlite3

    with sqlite3.connect(restored / "workbench.sqlite") as db:
        assert db.execute("SELECT count(*) FROM security_sessions").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM security_users").fetchone()[0] == 4
    assert (restored / "uploads/example.jpg").read_bytes() == b"fixture"
    assert alice.get("/api/bootstrap").status_code == 200
    with pytest.raises(ValueError):
        restore(snapshot, restored)
    (snapshot / "uploads/example.jpg").write_bytes(b"tampered")
    with pytest.raises(ValueError):
        restore(snapshot, site / "corrupt")


def test_demo_rejects_security_actions(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    client = TestClient(wb.app)
    assert client.get("/api/security/status").json()["enabled"] is False
    for path in ("/api/security/me", "/api/security/audit"):
        assert client.get(path).status_code == 409
    assert client.post("/api/security/approvals", json={}).status_code == 409


def test_expired_approval_and_rotation_revoke_permission(site):
    alice, bob = login("alice"), login("bob")
    revision = alice.get("/api/plc/state").json()["plant"]["revision"]
    report = alice.post("/api/plc/diagnose", json={"expected_revision": revision}).json()
    path = f"/api/plc/runs/{report['id']}/execute"
    body = {"approved": True, "expected_revision": revision}

    def approval():
        return alice.post(
            "/api/security/approvals", json={"path": path, "expected_revision": revision}
        ).json()["approval_id"]

    entry = approval()
    db = wb.connection()
    with db:
        db.execute("UPDATE security_approvals SET expires=0 WHERE id=?", (entry,))
    db.close()
    assert bob.post(path, json=body, headers={"X-Repair-Approval": entry}).status_code == 403
    entry = approval()
    provision(wb.connection, "alice", PASSWORD, "viewer")
    assert bob.post(path, json=body, headers={"X-Repair-Approval": entry}).status_code == 403


def test_security_config_file_fallback_and_environment_override(monkeypatch):
    from src.workbench import security

    monkeypatch.delenv("WORKBENCH_AUTH_ENABLED", raising=False)
    monkeypatch.delenv("WORKBENCH_ENV", raising=False)
    monkeypatch.setattr(security.settings, "workbench_auth_enabled", True)
    monkeypatch.setattr(security.settings, "workbench_env", "production")
    assert security.enabled() and security.production()
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    assert not security.enabled() and not security.production()
