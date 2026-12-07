"""Unified multimodal integration: provenance, conflicts, consent and guarded execution."""

import importlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

wb = importlib.import_module("src.workbench.app")
workflow = importlib.import_module("src.agent.multimodal.workflow")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setattr(
        workflow,
        "retrieve",
        lambda _: [
            {
                "id": "K1",
                "kind": "knowledge",
                "title": "SIM PLC 点表",
                "text": "100 为就绪点；101 不适用",
                "synthetic": True,
                "quality": "unreviewed-reference",
            }
        ],
    )
    with TestClient(wb.app) as c:
        yield c


def state(c):
    return c.get("/api/plc/state").json()


def request(c, **overrides):
    return {
        "request_id": uuid.uuid4().hex,
        "order_id": "WO-DEMO-014",
        "description": "机器人握手无应答，检查 PLC 点表与影像",
        "expected_plc_revision": state(c)["plant"]["revision"],
        "include_order_images": False,
        **overrides,
    }


def run(c, **overrides):
    response = c.post("/api/agent/runs", json=request(c, **overrides))
    assert response.status_code == 202, response.text
    job = c.get("/api/agent/runs/" + response.json()["id"]).json()
    assert job["status"] == "completed", job
    return job


def execute(c, job, **overrides):
    return c.post(
        "/api/agent/runs/" + job["id"] + "/execute",
        json={"approved": True, "expected_revision": job["result"]["plc"]["revision"], **overrides},
    )


def image(c, confirmed=False):
    payload = c.post("/api/vision/demo").json()
    if confirmed:
        assert (
            c.post(
                "/api/orders/WO-DEMO-014/evidence/" + payload["id"],
                json={"confirmed": True, "note": "示例，不确认缺陷"},
            ).status_code
            == 200
        )
    return payload


def test_one_graph_combines_sources_and_keeps_plant_readonly(client, monkeypatch):
    monkeypatch.setattr(workflow, "explain", lambda *_: pytest.fail("local mode called model"))
    monkeypatch.setattr(workflow, "inspect_images", lambda *_: pytest.fail("local mode sent photo"))
    client.post(
        "/api/orders/WO-DEMO-014/observations",
        json={"id": "manual-1", "text": "通讯灯闪烁，故障间歇发生"},
    )
    before = state(client)["plant"]
    pic = image(client, True)
    job = run(client, evidence_ids=[pic["id"]], gate_state="closed")
    result = job["result"]
    assert state(client)["plant"] == before
    assert result["engine"] == "langgraph-multimodal-v1"
    assert {s["kind"] for s in result["sources"]} == {"operator", "vision", "plc", "knowledge"}
    ids = {s["id"] for s in result["sources"]}
    assert all(set(c["evidence_ids"]) <= ids for c in result["candidates"])
    assert "O-manual-1" in ids
    assert result["repair"]["allowed"] is True
    assert [e["node"] for e in job["trace"]] == [
        "collect",
        "vision",
        "retrieve",
        "fuse",
        "finalize",
    ]
    assert all(e["elapsed_ms"] >= 0 for e in job["trace"])
    assert any(
        s["synthetic"] and "未运行检测" in s["text"]
        for s in result["sources"]
        if s["kind"] == "vision"
    )


def test_repair_readback_backup_rollback_and_order_attachment(client):
    job = run(client)
    assert execute(client, job, approved=False).status_code == 422
    assert execute(client, job, approved="true").status_code == 422
    assert execute(client, job, patch={"safety_closed": True}).status_code == 422
    attached = client.post("/api/agent/runs/" + job["id"] + "/attach", json={})
    assert attached.status_code == 200
    applied = execute(client, job)
    assert applied.status_code == 200, applied.text
    action = applied.json()["result"]["repair"]["action"]
    assert action["status"] == "verified"
    assert action["validation"]["observation"]["robot_ack"] is True
    assert state(client)["plant"]["config"]["ready_register"] == 100
    assert execute(client, job).json()["result"]["repair"]["action"]["id"] == action["id"]
    rollback = client.post(
        "/api/agent/runs/" + job["id"] + "/rollback",
        json={"approved": True, "expected_revision": action["applied_revision"]},
    )
    assert rollback.status_code == 200
    assert state(client)["plant"]["config"]["ready_register"] == 101
    assert (
        client.get("/api/agent/runs/" + job["id"]).json()["result"]["repair"]["action"][
            "rolled_back"
        ]
        is True
    )
    context = client.get("/api/agent/context").json()
    assert context["observations"] == []  # Reports never become fresh operator facts.
    assert context["history"][0]["id"] == job["id"]


@pytest.mark.parametrize("gate,reviewed,conflict", [("open", True, True), ("closed", False, False)])
def test_conflicts_and_unreviewed_images_block_repairs(client, gate, reviewed, conflict):
    pic = image(client, reviewed)
    job = run(client, gate_state=gate, evidence_ids=[pic["id"]])
    assert bool(job["result"]["conflicts"]) is conflict
    assert job["result"]["repair"]["allowed"] is False
    assert execute(client, job).status_code == 409
    assert state(client)["actions"] == []


@pytest.mark.parametrize(
    "scenario", ["normal", "quality", "safety", "io_offline", "heartbeat", "handshake"]
)
def test_manual_faults_and_bad_data_do_not_offer_repair(client, scenario):
    client.post(
        "/api/plc/scenario",
        json={"scenario": scenario, "expected_revision": state(client)["plant"]["revision"]},
    )
    job = run(client)
    assert job["result"]["repair"]["allowed"] is False
    assert execute(client, job).status_code == 409
    if scenario == "quality":
        assert job["result"]["plc"]["observation"]["safety_closed"] is None


@pytest.mark.parametrize("change", ["observation", "image_review", "revision", "order"])
def test_stale_context_rejected(client, change):
    pic = image(client, True)
    job = run(client, evidence_ids=[pic["id"]])
    if change == "observation":
        client.post(
            "/api/orders/WO-DEMO-014/observations",
            json={"id": "later-observation", "text": "新的现场观察"},
        )
    elif change == "image_review":
        client.post(
            "/api/orders/WO-DEMO-014/evidence/" + pic["id"],
            json={"confirmed": True, "note": "后续核对结果变化"},
        )
    elif change == "revision":
        client.post(
            "/api/plc/scenario",
            json={"scenario": "watchdog", "expected_revision": job["result"]["plc"]["revision"]},
        )
    else:
        db = wb.connection()
        with db:
            db.execute("UPDATE orders SET description='new' WHERE id='WO-DEMO-014'")
        db.close()
    assert execute(client, job).status_code == 409
    assert state(client)["actions"] == []


def test_job_idempotency_even_after_plc_changes(client):
    body = request(client)
    response = client.post("/api/agent/runs", json=body)
    job = client.get("/api/agent/runs/" + response.json()["id"]).json()
    assert execute(client, job).status_code == 200
    repeated = client.post("/api/agent/runs", json=body)
    assert repeated.status_code == 202
    assert repeated.json()["id"] == job["id"]
    assert len(state(client)["runs"]) == 1
    assert client.post("/api/agent/runs", json={**body, "description": "other"}).status_code == 409


def test_evidence_isolation_and_request_validation(client):
    pic = image(client)
    db = wb.connection()
    with db:
        db.execute(
            "INSERT INTO orders VALUES ('OTHER','RB-999','test','new','test',?)", (wb.now(),)
        )
        db.execute("UPDATE evidence SET order_id='OTHER' WHERE id=?", (pic["id"],))
    db.close()
    assert (
        client.post("/api/agent/runs", json=request(client, evidence_ids=[pic["id"]])).status_code
        == 409
    )
    assert (
        client.post("/api/agent/runs", json=request(client, evidence_ids=["missing"])).status_code
        == 404
    )
    assert client.post("/api/agent/runs", json=request(client, send_images=True)).status_code == 422
    assert client.post("/api/agent/runs", json=request(client, patch={})).status_code == 422


def test_invalid_model_citation_falls_back_without_changing_plan(client, monkeypatch):
    monkeypatch.setattr(
        workflow,
        "explain",
        lambda *_: {
            "summary": "invalid",
            "claims": [{"title": "bad", "reason": "bad", "evidence_ids": ["invented"]}],
            "questions": [],
        },
    )
    job = run(client, mode="model")
    assert job["result"]["enhancement"]["status"] == "fallback"
    assert job["result"]["repair"]["plan"]["changes"][0]["after"] == 100
    assert state(client)["actions"] == []


def test_model_image_consent_and_safety_review(client, monkeypatch):
    pic = image(client, True)
    calls = []
    monkeypatch.setattr(
        workflow,
        "explain",
        lambda *_: {
            "summary": "根据证据提出候选解释",
            "claims": [
                {"title": "点表错配", "reason": "仿真参考点位100", "evidence_ids": ["P1", "K1"]}
            ],
            "questions": ["请核对实际设备型号"],
        },
    )

    def inspect(images, loader):
        calls.append(images)
        assert loader(images[0]["record_id"]).startswith("data:image/jpeg;base64,")
        return {
            "findings": [
                {
                    "image_id": images[0]["id"],
                    "description": "待复核的安全疑点",
                    "safety_concern": True,
                }
            ]
        }

    monkeypatch.setattr(workflow, "inspect_images", inspect)
    local = run(client, mode="model", evidence_ids=[pic["id"]])
    assert calls == []
    assert local["result"]["enhancement"]["status"] == "enhanced"
    enhanced = run(client, mode="model", send_images=True, evidence_ids=[pic["id"]])
    assert len(calls) == 1
    assert enhanced["result"]["repair"]["allowed"] is False
    assert execute(client, enhanced).status_code == 409


def test_unknown_image_reference_falls_back(client, monkeypatch):
    pic = image(client, True)
    monkeypatch.setattr(
        workflow,
        "inspect_images",
        lambda *_: {
            "findings": [{"image_id": "invented", "description": "bad", "safety_concern": False}]
        },
    )
    monkeypatch.setattr(
        workflow, "explain", lambda *_: {"summary": "test", "claims": [], "questions": []}
    )
    result = run(client, mode="model", send_images=True, evidence_ids=[pic["id"]])["result"]
    assert result["enhancement"]["images"] is None
    assert result["enhancement"]["notice"]


def test_real_offline_retrieval_includes_simulation_reference():
    references = workflow.retrieve("PLC RobotReady 点位 100 101 映射")
    assert references
    assert any(s["title"] == "plc_simulation_reference.md" for s in references)


def test_report_expiry_and_rollback_cas(client):
    job = run(client)
    report = job["result"]["plc"]
    report["created_at"] = "2000-01-01T00:00:00+00:00"
    db = wb.connection()
    with db:
        db.execute("UPDATE plc_runs SET payload=? WHERE id=?", (json.dumps(report), report["id"]))
    db.close()
    assert execute(client, job).status_code == 409
    fresh = run(client)
    applied = execute(client, fresh).json()
    current = state(client)["plant"]
    client.post(
        "/api/plc/scenario", json={"scenario": "safety", "expected_revision": current["revision"]}
    )
    response = client.post(
        "/api/agent/runs/" + applied["id"] + "/rollback",
        json={"approved": True, "expected_revision": current["revision"] + 1},
    )
    assert response.status_code == 409


def test_raw_image_observations_reach_combined_text_reasoning(client, monkeypatch):
    pic = image(client, True)
    monkeypatch.setattr(
        workflow,
        "inspect_images",
        lambda images, _: {
            "findings": [
                {
                    "image_id": images[0]["id"],
                    "description": "铭牌可见，型号仍需人工读取",
                    "safety_concern": False,
                }
            ]
        },
    )

    def explain(sources, task):
        kinds = {s["kind"] for s in sources}
        assert {"model_observation", "vision", "plc", "knowledge", "operator"} <= kinds
        observation = next(s for s in sources if s["id"] == "M1")
        assert observation["quality"] == "model-unreviewed"
        assert observation["evidence_ids"] == ["V-" + pic["id"]]
        return {
            "summary": "外观线索与 PLC 判断适用范围不同",
            "claims": [
                {"title": "型号需核实", "reason": "原图观察待复核", "evidence_ids": ["M1", "P0"]}
            ],
            "questions": [],
        }

    monkeypatch.setattr(workflow, "explain", explain)
    result = run(client, mode="model", send_images=True, evidence_ids=[pic["id"]])["result"]
    assert result["enhancement"]["status"] == "enhanced"
    assert next(s for s in result["sources"] if s["id"] == "M1")["evidence_ids"] == [
        "V-" + pic["id"]
    ]


def test_failed_jobs_keep_readable_status_and_cannot_execute_or_rollback(client, monkeypatch):
    def broken(_):
        raise RuntimeError("do not expose internal details")

    monkeypatch.setattr(workflow, "retrieve", broken)
    response = client.post("/api/agent/runs", json=request(client))
    job = client.get("/api/agent/runs/" + response.json()["id"]).json()
    assert job["status"] == "failed"
    assert "RuntimeError" in job["error"]
    assert "do not expose" not in job["error"]
    assert (
        client.post(
            "/api/agent/runs/" + job["id"] + "/execute",
            json={"approved": True, "expected_revision": 1},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/agent/runs/" + job["id"] + "/rollback",
            json={"approved": True, "expected_revision": 1},
        ).status_code
        == 409
    )


def test_retrieval_uses_operator_and_visual_hints(client, monkeypatch):
    captured = []
    monkeypatch.setattr(workflow, "retrieve", lambda query: captured.append(query) or [])
    client.post(
        "/api/orders/WO-DEMO-014/observations",
        json={"id": "manual-hint", "text": "接插件松动的现场观察"},
    )
    pic = image(client, True)
    db = wb.connection()
    with db:
        row = db.execute("SELECT payload FROM evidence WHERE id=?", (pic["id"],)).fetchone()
        payload = json.loads(row[0])
        payload.update(
            mode="yolo",
            synthetic=False,
            detections=[{"label": "person", "score": 0.9, "bbox": [0, 0, 1, 1]}],
        )
        db.execute("UPDATE evidence SET payload=? WHERE id=?", (json.dumps(payload), pic["id"]))
    db.close()
    run(client, evidence_ids=[pic["id"]])
    assert "接插件松动" in captured[0]
    assert "person" in captured[0]
