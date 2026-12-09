"""Phase 3 regressions: spare parts inventory, TPM preventive maintenance & ops dashboard."""

import importlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.workbench.security import provision

wb = importlib.import_module("src.workbench.app")
workflow = importlib.import_module("src.agent.multimodal.workflow")
PASSWORD = "phase3-ops-password"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    with TestClient(wb.app) as c:
        yield c


def test_spare_parts_inventory_consumption_restock_and_low_stock_alert(client):
    parts = client.get("/api/parts").json()["parts"]
    assert len(parts) >= 5
    enc = next(p for p in parts if p["sku"] == "SP-ENC-01")
    assert enc["is_low_stock"] is True

    created = client.post(
        "/api/parts",
        json={
            "sku": "SP-MTR-02",
            "name": "2轴伺服电机",
            "spec": "1.5kW",
            "category": "电气",
            "compatible_models": "generic-six-axis",
            "stock_qty": 2,
            "min_stock": 1,
            "unit": "台",
            "location": "C区-02架",
            "unit_cost": 4500.0,
        },
    )
    assert created.status_code == 201
    assert (
        client.post(
            "/api/parts",
            json={"sku": "SP-MTR-02", "name": "重复编码"},
        ).status_code
        == 409
    )

    # Consume 1 unit -> stock becomes 1 (triggers low stock alert)
    used = client.post(
        "/api/orders/WO-DEMO-014/parts",
        json={"sku": "SP-MTR-02", "qty": 1, "note": "2轴绝缘击穿更换"},
    )
    assert used.status_code == 201
    assert used.json()["remaining_stock"] == 1
    assert used.json()["is_low_stock"] is True

    # Over-consuming beyond remaining stock is rejected with 409
    too_much = client.post(
        "/api/orders/WO-DEMO-014/parts",
        json={"sku": "SP-MTR-02", "qty": 5},
    )
    assert too_much.status_code == 409

    order_parts = client.get("/api/orders/WO-DEMO-014/parts").json()
    assert len(order_parts["usages"]) == 1
    assert order_parts["total_cost"] == 4500.0

    # Restock clears low-stock status
    restocked = client.post("/api/parts/SP-MTR-02/restock", json={"delta": 3})
    assert restocked.status_code == 200
    assert restocked.json()["stock_qty"] == 4
    assert restocked.json()["is_low_stock"] is False


def test_tpm_pm_execution_advances_cycle_and_generates_work_order_on_abnormal(client):
    plans = client.get("/api/pm/plans").json()["plans"]
    daily = next(p for p in plans if p["id"] == "PM-DAILY-014")
    assert daily["is_overdue"] is True

    assert (
        client.post(
            "/api/pm/plans",
            json={"device_id": "NO-DEV", "title": "测试计划", "cycle_days": 7},
        ).status_code
        == 404
    )
    custom = client.post(
        "/api/pm/plans",
        json={
            "device_id": "RB-014",
            "title": "月度螺栓力矩抽检",
            "cycle_days": 30,
            "checklist_items": ["底座螺栓力矩复紧"],
        },
    )
    assert custom.status_code == 201

    # Abnormal without findings is rejected
    assert (
        client.post(
            "/api/pm/plans/PM-DAILY-014/execute",
            json={"inspector": "巡检员甲", "result": "abnormal", "findings": "   "},
        ).status_code
        == 422
    )

    # Abnormal with create_order=True generates linked work order and advances next_due_at
    executed = client.post(
        "/api/pm/plans/PM-DAILY-014/execute",
        json={
            "inspector": "巡检员甲",
            "result": "abnormal",
            "findings": "3轴拖链外皮出现明显磨痕",
            "create_order": True,
            "priority": "P0-停线",
        },
    )
    assert executed.status_code == 201, executed.text
    gen_oid = executed.json()["generated_order_id"]
    assert gen_oid.startswith("WO-")

    orders = client.get("/api/orders").json()["orders"]
    gen_order = next(o for o in orders if o["id"] == gen_oid)
    assert "TPM点检异常" in gen_order["description"]
    assert gen_order["priority"] == "P0-停线"

    all_plans = client.get("/api/pm/plans").json()["plans"]
    refreshed = next(p for p in all_plans if p["id"] == "PM-DAILY-014")
    assert refreshed["is_overdue"] is False
    assert refreshed["last_done_at"] is not None

    execs = client.get("/api/pm/executions").json()["executions"]
    assert execs[0]["generated_order_id"] == gen_oid


def test_dashboard_summary_and_multimodal_recommended_parts(client, monkeypatch):
    monkeypatch.setattr(workflow, "retrieve", lambda _: [])
    dash = client.get("/api/dashboard/summary").json()
    assert dash["total_devices"] >= 1
    assert dash["open_orders"] >= 1
    assert dash["low_stock_count"] >= 1
    assert dash["overdue_pm_count"] >= 1

    rev = client.get("/api/plc/state").json()["plant"]["revision"]
    resp = client.post(
        "/api/agent/runs",
        json={
            "request_id": uuid.uuid4().hex,
            "order_id": "WO-DEMO-014",
            "description": "E2001 编码器通讯中断，请排查线缆",
            "expected_plc_revision": rev,
            "include_order_images": False,
        },
    )
    assert resp.status_code == 202
    job = client.get("/api/agent/runs/" + resp.json()["id"]).json()
    parts = job["result"]["recommended_parts"]
    assert parts
    assert parts[0]["sku"] == "SP-ENC-01"


def test_phase3_rbac_allows_operator_pm_and_consumption_without_plc_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [("op", "operator"), ("eng", "engineer"), ("vw", "viewer")]:
        provision(wb.connection, name, PASSWORD, role)

    def sign_in(name):
        c = TestClient(wb.app)
        res = c.post("/api/security/login", json={"username": name, "password": PASSWORD})
        c.headers["X-CSRF-Token"] = res.json()["csrf"]
        return c

    op, eng, vw = sign_in("op"), sign_in("eng"), sign_in("vw")
    # Operator can consume parts and execute PM (must NOT require PLC two-person approval!)
    assert (
        op.post("/api/orders/WO-DEMO-014/parts", json={"sku": "SP-BAT-01", "qty": 1}).status_code
        == 201
    )
    assert (
        op.post(
            "/api/pm/plans/PM-DAILY-014/execute",
            json={"inspector": "op", "result": "normal", "findings": "外观良好"},
        ).status_code
        == 201
    )
    # Operator cannot create/restock parts or create PM plans; engineer can
    assert op.post("/api/parts/SP-BAT-01/restock", json={"delta": 2}).status_code == 403
    assert eng.post("/api/parts/SP-BAT-01/restock", json={"delta": 2}).status_code == 200
    assert (
        op.post(
            "/api/pm/plans", json={"device_id": "RB-014", "title": "无权新建", "cycle_days": 7}
        ).status_code
        == 403
    )
    assert (
        eng.post(
            "/api/pm/plans", json={"device_id": "RB-014", "title": "工程师新建", "cycle_days": 7}
        ).status_code
        == 201
    )
    assert (
        vw.post("/api/orders/WO-DEMO-014/parts", json={"sku": "SP-BAT-01", "qty": 1}).status_code
        == 403
    )
