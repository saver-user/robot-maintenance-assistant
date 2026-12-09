"""Phase 2 governance & model fallback diagnostics regressions."""

import importlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agent.multimodal.workflow import classify_model_error
from src.workbench.security import provision

wb = importlib.import_module("src.workbench.app")
workflow = importlib.import_module("src.agent.multimodal.workflow")
PASSWORD = "phase2-governance-password"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [
        ("rootadmin", "admin"),
        ("alice", "engineer"),
        ("bob", "engineer"),
        ("charlie", "engineer"),
        ("tech", "operator"),
        ("reader", "viewer"),
    ]:
        provision(wb.connection, name, PASSWORD, role)
    return tmp_path


def sign_in(username: str) -> TestClient:
    client = TestClient(wb.app)
    res = client.post("/api/security/login", json={"username": username, "password": PASSWORD})
    assert res.status_code == 200, res.text
    client.headers["X-CSRF-Token"] = res.json()["csrf"]
    return client


def test_model_error_classification_and_multimodal_timeout_notice(tmp_path, monkeypatch):
    assert "超时" in classify_model_error(TimeoutError("Request timed out after 30s"))
    assert "401" in classify_model_error(RuntimeError("Error code: 401 - invalid_api_key"))
    assert "越界证据引用" in classify_model_error(ValueError("Unknown evidence citation"))
    assert "限流" in classify_model_error(RuntimeError("429 rate limit exceeded"))

    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    monkeypatch.setattr(workflow, "retrieve", lambda _: [])
    monkeypatch.setattr(
        workflow, "explain", lambda *_: (_ for _ in ()).throw(TimeoutError("timed out"))
    )
    client = TestClient(wb.app)
    rev = client.get("/api/plc/state").json()["plant"]["revision"]
    resp = client.post(
        "/api/agent/runs",
        json={
            "request_id": uuid.uuid4().hex,
            "order_id": "WO-DEMO-014",
            "description": "测试模型增强超时降级原因展示",
            "expected_plc_revision": rev,
            "include_order_images": False,
            "mode": "model",
        },
    )
    assert resp.status_code == 202
    job = client.get("/api/agent/runs/" + resp.json()["id"]).json()
    assert job["status"] == "completed"
    assert job["result"]["enhancement"]["status"] == "fallback"
    assert any("超时" in n for n in job["result"]["enhancement"]["notice"])
    enhance_event = next(e for e in job["trace"] if e["node"] == "enhance")
    assert "超时" in enhance_event["detail"]


def test_visual_two_person_approval_queue_end_to_end(site):
    alice, bob, charlie = sign_in("alice"), sign_in("bob"), sign_in("charlie")
    rev = alice.get("/api/plc/state").json()["plant"]["revision"]
    report = alice.post("/api/plc/diagnose", json={"expected_revision": rev}).json()
    path = f"/api/plc/runs/{report['id']}/execute"

    # Alice creates an approval request; duplicate is idempotent
    req_body = {
        "path": path,
        "expected_revision": rev,
        "order_id": "WO-DEMO-014",
        "action_type": "execute",
        "summary": "恢复 RobotReady 点位 101 -> 100",
    }
    first = alice.post("/api/security/approval-requests", json=req_body)
    assert first.status_code == 201, first.text
    req_id = first.json()["id"]
    dup = alice.post("/api/security/approval-requests", json=req_body)
    assert dup.status_code == 201 and dup.json()["id"] == req_id
    assert dup.json()["already_pending"] is True

    # Self-approval is strictly blocked
    assert (
        alice.post(
            f"/api/security/approval-requests/{req_id}/decide",
            json={"decision": "approve", "review_note": "尝试自批"},
        ).status_code
        == 403
    )

    # Bob sees pending review, rejects first request
    bob_queue = bob.get("/api/security/approval-requests").json()
    assert bob_queue["pending_for_me"] == 1
    assert bob_queue["requests"][0]["can_review"] is True
    rej = bob.post(
        f"/api/security/approval-requests/{req_id}/decide",
        json={"decision": "reject", "review_note": "请先补充现场照片"},
    )
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"
    assert (
        bob.post(
            f"/api/security/approval-requests/{req_id}/decide",
            json={"decision": "approve"},
        ).status_code
        == 409
    )

    # Alice resubmits and Bob approves
    req2_id = alice.post("/api/security/approval-requests", json=req_body).json()["id"]
    approved = bob.post(
        f"/api/security/approval-requests/{req2_id}/decide",
        json={"decision": "approve", "review_note": "已核对差异与版本"},
    )
    assert approved.status_code == 200
    approval_id = approved.json()["approval_id"]

    # Third party engineer cannot see requester's approval_id
    charlie_reqs = charlie.get("/api/security/approval-requests").json()["requests"]
    charlie_item = next(r for r in charlie_reqs if r["id"] == req2_id)
    assert charlie_item["approval_id"] == ""

    # Alice sees can_execute=True and executes with approval_id
    alice_reqs = alice.get("/api/security/approval-requests").json()["requests"]
    alice_item = next(r for r in alice_reqs if r["id"] == req2_id)
    assert alice_item["can_execute"] is True
    assert alice_item["approval_id"] == approval_id

    executed = alice.post(
        path,
        json={"approved": True, "expected_revision": rev},
        headers={"X-Repair-Approval": approval_id},
    )
    assert executed.status_code == 200 and executed.json()["status"] == "verified"

    # Status automatically transitions to executed
    after_reqs = alice.get("/api/security/approval-requests").json()["requests"]
    after = next(r for r in after_reqs if r["id"] == req2_id)
    assert after["status"] == "executed"

    # Filtered audit preserves full chain validation and records action labels
    audit_res = bob.get("/api/security/audit?actor=bob&q=decide").json()
    assert audit_res["valid_chain"] is True
    assert audit_res["filtered_total"] >= 2
    actions = [json.loads(e["payload"]).get("action") for e in audit_res["entries"]]
    assert "双人审批决议" in actions


def test_admin_user_governance_and_self_lockout_protection(site):
    admin = sign_in("rootadmin")
    alice, tech, reader = sign_in("alice"), sign_in("tech"), sign_in("reader")

    for client in (alice, tech, reader):
        assert client.get("/api/security/users").status_code == 403
        assert (
            client.post(
                "/api/security/users",
                json={"username": "newbie", "password": PASSWORD, "role": "operator"},
            ).status_code
            == 403
        )

    users = admin.get("/api/security/users").json()["users"]
    assert all("password_hash" not in u for u in users)
    assert any(u["username"] == "alice" and u["active_sessions"] >= 1 for u in users)

    # Admin creates new operator
    created = admin.post(
        "/api/security/users",
        json={"username": "op_shift2", "password": PASSWORD, "role": "operator"},
    )
    assert created.status_code == 201
    assert (
        admin.post(
            "/api/security/users",
            json={"username": "op_shift2", "password": PASSWORD, "role": "operator"},
        ).status_code
        == 409
    )

    # Cannot disable self or demote last active admin
    assert admin.patch("/api/security/users/rootadmin", json={"active": False}).status_code == 409
    demote = admin.patch("/api/security/users/rootadmin", json={"role": "engineer"})
    assert demote.status_code == 409

    # Disabling tech immediately revokes active sessions
    assert tech.get("/api/bootstrap").status_code == 200
    disabled = admin.patch("/api/security/users/tech", json={"active": False})
    assert disabled.status_code == 200 and disabled.json()["active"] is False
    assert tech.get("/api/bootstrap").status_code == 401
