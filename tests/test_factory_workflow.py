"""Phase 1 factory workflow regressions: assets, order lifecycle, LOTO gates & checklists."""

import importlib

import pytest
from fastapi.testclient import TestClient

from src.workbench.security import provision

wb = importlib.import_module("src.workbench.app")
PASSWORD = "factory-workflow-password"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    with TestClient(wb.app) as c:
        yield c


def test_multi_device_registry_and_update(client):
    initial = client.get("/api/devices").json()["devices"]
    assert any(d["id"] == "RB-014" and d["synthetic"] is True for d in initial)

    payload = {
        "id": "RB-021",
        "name": "六轴点焊机器人",
        "brand": "示范品牌A",
        "model": "weld-six-axis-v2",
        "line": "焊装二线 · 08 工位",
        "controller": "C6-PRO",
        "firmware": "V3.2.1",
        "status": "运行中",
        "runtime_hours": 3420.5,
    }
    created = client.post("/api/devices", json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["synthetic"] is False
    assert client.post("/api/devices", json=payload).status_code == 409

    patched = client.patch(
        "/api/devices/RB-021", json={"status": "待保养", "runtime_hours": 3500.0}
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "待保养"
    assert patched.json()["runtime_hours"] == 3500.0
    assert client.patch("/api/devices/RB-021", json={}).status_code == 422
    assert client.patch("/api/devices/MISSING", json={"status": "运行中"}).status_code == 404


def test_full_factory_order_lifecycle_loto_checklist_handoff_close_and_reopen(client):
    # 1. Provision a factory robot and open a P0 downtime order
    client.post(
        "/api/devices",
        json={
            "id": "RB-030",
            "name": "六轴装配机器人",
            "line": "装配二线 · 01 工位",
            "controller": "C6-STD",
            "firmware": "V2.8",
            "status": "运行中",
        },
    )
    assert (
        client.post(
            "/api/orders",
            json={"device": "NO-SUCH-BOT", "description": "未知设备报修测试"},
        ).status_code
        == 404
    )

    order_resp = client.post(
        "/api/orders",
        json={
            "device": "RB-030",
            "priority": "P0-停线",
            "fault_category": "电气",
            "reporter": "张班长",
            "description": "运行中随机停机并报 E2001 编码器通讯丢失，振动时更易复现",
        },
    )
    assert order_resp.status_code == 201, order_resp.text
    order = order_resp.json()
    oid = order["id"]
    assert order["status"] == "待排查"
    assert order["alarm_code"] == "E2001"
    assert order["priority"] == "P0-停线"
    assert order["safety_passed"] is False

    # P0 order automatically marks device as down
    devs = {d["id"]: d for d in client.get("/api/devices").json()["devices"]}
    assert devs["RB-030"]["status"] == "停机报修中"

    # 2. Accept order -> 处理中
    accepted = client.post(
        f"/api/orders/{oid}/accept", json={"assignee": "王工", "note": "已到场核实报警"}
    )
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "处理中"

    # 3. Closure blocked before LOTO safety check
    premature_close = client.post(
        f"/api/orders/{oid}/close",
        json={
            "actual_cause": "线缆断芯",
            "repair_actions": "更换线缆",
            "verification_result": "pass",
            "verification_note": "空跑正常",
            "loto_removed": True,
            "verified_by": "王工",
        },
    )
    assert premature_close.status_code == 409
    assert "LOTO" in premature_close.json()["detail"]

    # 4. LOTO safety gate validation by work_type
    incomplete_loto = client.post(
        f"/api/orders/{oid}/safety-checks",
        json={
            "work_type": "mechanical_loto",
            "estop_verified": True,
            "power_locked": True,
            "zero_energy_verified": False,
            "fence_cleared": True,
            "lock_tag_no": "",
            "operator_name": "王工",
        },
    )
    assert incomplete_loto.status_code == 422
    assert "零能量" in incomplete_loto.json()["detail"]

    incomplete_live = client.post(
        f"/api/orders/{oid}/safety-checks",
        json={
            "work_type": "electrical_live",
            "estop_verified": True,
            "fence_cleared": True,
            "ppe_checked": False,
            "live_work_permit": "",
            "operator_name": "王工",
        },
    )
    assert incomplete_live.status_code == 422

    passed_loto = client.post(
        f"/api/orders/{oid}/safety-checks",
        json={
            "work_type": "mechanical_loto",
            "estop_verified": True,
            "power_locked": True,
            "zero_energy_verified": True,
            "fence_cleared": True,
            "lock_tag_no": "LOTO-030-A",
            "operator_name": "王工",
            "note": "主断路器已上锁挂牌并验电归零",
        },
    )
    assert passed_loto.status_code == 201
    assert passed_loto.json()["passed"] is True

    # 5. Interactive checklist grounded in E2001 + hypothesis exclusion/confirmation
    checklist = client.get(f"/api/orders/{oid}/checklist").json()
    assert checklist["matched_fault_code"] == "E2001"
    assert len(checklist["recommended_steps"]) >= 2

    step_0 = checklist["recommended_steps"][0]
    step_1 = checklist["recommended_steps"][1]
    assert (
        client.post(
            f"/api/orders/{oid}/checks",
            json={
                "step_title": step_1["step_title"],
                "hypothesis": step_1["hypothesis"],
                "measured_value": "24.05",
                "unit": "V",
                "conclusion": "excluded",
                "operator_name": "王工",
            },
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/orders/{oid}/checks",
            json={
                "step_title": step_0["step_title"],
                "hypothesis": step_0["hypothesis"],
                "measured_value": "通断抖动",
                "unit": "",
                "conclusion": "confirmed",
                "operator_name": "王工",
            },
        ).status_code
        == 201
    )
    updated_checklist = client.get(f"/api/orders/{oid}/checklist").json()
    assert step_1["hypothesis"] in updated_checklist["excluded_hypotheses"]
    assert step_0["hypothesis"] in updated_checklist["confirmed_hypotheses"]

    # 6. Multi-shift handoffs with request_id idempotency
    h1 = client.post(
        f"/api/orders/{oid}/handoff",
        json={
            "assignee": "陈工",
            "allow_multiple": True,
            "request_id": "shift-1",
            "shift": "白班",
            "completed_work": "已排除编码器供电异常",
            "pending_items": "更换拖链内编码器线缆",
            "note": "备件已领出",
        },
    )
    assert h1.status_code == 200
    h1_dup = client.post(
        f"/api/orders/{oid}/handoff",
        json={
            "assignee": "陈工",
            "allow_multiple": True,
            "request_id": "shift-1",
            "shift": "白班",
        },
    )
    assert h1_dup.json()["id"] == h1.json()["id"]

    h2 = client.post(
        f"/api/orders/{oid}/handoff",
        json={
            "assignee": "赵工",
            "allow_multiple": True,
            "request_id": "shift-2",
            "shift": "中班",
            "completed_work": "已换线待试机",
            "pending_items": "低速空跑 3 周期并验收",
        },
    )
    assert h2.status_code == 200
    assert h2.json()["id"] != h1.json()["id"]
    boot = client.get("/api/bootstrap").json()
    logs = [x for x in boot["handoff_logs"] if x["order_id"] == oid]
    assert len(logs) == 2

    # 7. Failed trial run returns order to 处理中; pass requires loto_removed=True
    failed_try = client.post(
        f"/api/orders/{oid}/close",
        json={
            "actual_cause": "编码器线缆拖链断芯",
            "repair_actions": "更换编码器线缆并固定走线",
            "verification_result": "fail",
            "verification_note": "第 2 节拍接头仍偶发告警，需复紧",
            "loto_removed": True,
            "verified_by": "赵工",
        },
    )
    assert failed_try.status_code == 200
    assert failed_try.json()["status"] == "处理中"

    no_loto_remove = client.post(
        f"/api/orders/{oid}/close",
        json={
            "actual_cause": "编码器线缆拖链断芯",
            "repair_actions": "更换编码器线缆并复紧航空插头",
            "verification_result": "pass",
            "verification_note": "连续运行 20 节拍无报警",
            "loto_removed": False,
            "verified_by": "赵工",
        },
    )
    assert no_loto_remove.status_code == 422

    closed = client.post(
        f"/api/orders/{oid}/close",
        json={
            "actual_cause": "编码器线缆拖链断芯",
            "repair_actions": "更换编码器线缆并复紧航空插头",
            "verification_result": "pass",
            "verification_note": "低速空跑 3 周期 + 自动 20 节拍正常",
            "loto_removed": True,
            "verified_by": "赵工",
        },
    )
    assert closed.status_code == 200
    assert closed.json()["status"] == "已关闭"
    assert closed.json()["downtime_minutes"] is not None

    # Device restored to 运行中; closed order is immutable
    devs_after = {d["id"]: d for d in client.get("/api/devices").json()["devices"]}
    assert devs_after["RB-030"]["status"] == "运行中"
    assert (
        client.post(
            f"/api/orders/{oid}/observations", json={"id": "late-obs", "text": "关闭后尝试写入"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/orders/{oid}/handoff", json={"assignee": "李工", "allow_multiple": True}
        ).status_code
        == 409
    )

    # 8. Reopen creates a linked new order while preserving historical closed record
    reopened = client.post(
        f"/api/orders/{oid}/reopen",
        json={"reason": "运行 4 小时后再次出现 E2001 报警", "priority": "P0-停线"},
    )
    assert reopened.status_code == 201
    new_order = reopened.json()
    assert new_order["id"] != oid
    assert new_order["reopened_from"] == oid
    assert new_order["alarm_code"] == "E2001"
    assert new_order["status"] == "待排查"


def test_factory_routes_enforce_role_boundaries(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [("viewer1", "viewer"), ("op1", "operator"), ("eng1", "engineer")]:
        provision(wb.connection, name, PASSWORD, role)

    def sign_in(name):
        c = TestClient(wb.app)
        res = c.post("/api/security/login", json={"username": name, "password": PASSWORD})
        assert res.status_code == 200
        c.headers["X-CSRF-Token"] = res.json()["csrf"]
        return c

    viewer, operator, engineer = sign_in("viewer1"), sign_in("op1"), sign_in("eng1")
    dev_payload = {
        "id": "RB-088",
        "name": "六轴码垛机器人",
        "line": "包装线 · 02 工位",
        "controller": "C6-M",
        "firmware": "V1.4",
    }
    assert viewer.post("/api/devices", json=dev_payload).status_code == 403
    assert operator.post("/api/devices", json=dev_payload).status_code == 403
    assert engineer.post("/api/devices", json=dev_payload).status_code == 201

    assert (
        viewer.post(
            "/api/orders", json={"device": "RB-088", "description": "无权报修测试"}
        ).status_code
        == 403
    )
    order = operator.post(
        "/api/orders", json={"device": "RB-088", "description": "操作员报修 E1001 关节过温"}
    )
    assert order.status_code == 201


def test_diagnosis_propagates_order_device_model(client, monkeypatch):
    from src import config
    from src.agent import graph

    client.post(
        "/api/devices",
        json={
            "id": "RB-099",
            "name": "定制六轴机器人",
            "model": "custom-arm-x9",
            "line": "总装三线 · 05 工位",
            "controller": "C9",
            "firmware": "V4.0",
        },
    )
    order = client.post(
        "/api/orders",
        json={"device": "RB-099", "description": "3号关节异响严重"},
    ).json()

    seen = []

    def fake_run(req):
        seen.append(req.robot_model)
        return {
            "diagnosis": {
                "fault_type": "机械",
                "possible_causes": ["减速器磨损"],
                "confidence": 0.75,
                "repair_steps": ["停机后检查减速器背隙"],
                "evidence": [],
                "need_human": False,
                "notes": "",
            },
            "tool_trace": [],
        }

    monkeypatch.setattr(config, "diagnosis_ready", lambda: True)
    monkeypatch.setattr(graph, "run_diagnosis", fake_run)
    resp = client.post(
        "/api/diagnosis",
        json={"description": "3号关节异响严重", "order_id": order["id"]},
    )
    assert resp.status_code == 200
    assert seen == ["custom-arm-x9"]
