"""Offline API regressions for image validation, durable records and review gating."""

import importlib
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

wb = importlib.import_module("src.workbench.app")
ORDER = "WO-DEMO-014"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    with TestClient(wb.app) as c:
        yield c


def image_bytes():
    out = io.BytesIO()
    Image.new("RGB", (48, 32), "orange").save(out, "PNG")
    return out.getvalue()


def test_records_survive_new_connection_and_duplicate_submit(client):
    body = {"id": "record-1", "text": "报警全文尚未取得"}
    route = f"/api/orders/{ORDER}/observations"
    assert client.post(route, json=body).status_code == 200
    assert client.post(route, json=body).status_code == 200
    records = client.get("/api/bootstrap").json()["observations"]
    assert len(records) == 1
    assert records[0]["text"] == body["text"]
    assert client.post(route, json={**body, "text": "different"}).status_code == 409
    assert client.post(route, json={"id": "record-2", "text": "   "}).status_code == 422


def test_invalid_upload_never_reaches_model(client, monkeypatch):
    def forbidden(*_):
        pytest.fail("invalid input must not reach inference")

    monkeypatch.setattr(wb, "predict", forbidden)
    route = "/api/vision/detect"
    assert (
        client.post(route, files={"file": ("bad.jpg", b"not an image", "image/jpeg")}).status_code
        == 422
    )
    assert (
        client.post(
            route, files={"file": ("big.jpg", b"a" * (wb.MAX_UPLOAD + 1), "image/jpeg")}
        ).status_code
        == 413
    )
    assert (
        client.post(route + "?confidence=1.2", files={"file": ("a.png", image_bytes())}).status_code
        == 422
    )


def test_real_inference_contract_and_review_gate(client, monkeypatch):
    monkeypatch.setattr(
        wb,
        "predict",
        lambda *_: (
            [{"class_id": 0, "label": "person", "score": 0.9, "bbox": [0.1, 0.1, 0.8, 0.8]}],
            12,
        ),
    )
    result = client.post(
        "/api/vision/detect",
        files={"file": ("../unsafe.png", image_bytes(), "image/png")},
        data={"synthetic": "true"},
    )
    assert result.status_code == 200
    evidence = result.json()
    assert evidence["mode"] == "patchcore_ssim" and evidence["synthetic"] is True
    assert evidence["detections"][0]["label"] == "person"
    assert client.get(evidence["image_url"]).headers["content-type"] == "image/jpeg"
    route = f"/api/orders/{ORDER}/evidence/{evidence['id']}"
    assert client.post(route, json={"confirmed": False}).status_code == 422
    assert client.post(route, json={"confirmed": True, "note": "仍需现场核实"}).status_code == 200
    saved = client.get("/api/bootstrap").json()["evidence"][0]
    assert saved["confirmed"] == 1 and saved["order_id"] == ORDER
    assert saved["payload"]["review_note"] == "仍需现场核实"
    db = wb.connection()
    with db:
        db.execute(
            "INSERT INTO orders VALUES (?,?,?,?,?,?)",
            ("WO-OTHER", "RB-015", "test", "待排查", "test", wb.now()),
        )
    db.close()
    assert (
        client.post(
            f"/api/orders/WO-OTHER/evidence/{evidence['id']}", json={"confirmed": True}
        ).status_code
        == 409
    )


def test_demo_does_not_claim_model_inference(client, monkeypatch):
    monkeypatch.setattr(wb, "predict", lambda *_: pytest.fail("demo must not run model"))
    body = client.post("/api/vision/demo").json()
    assert body["mode"] == "illustrative" and body["synthetic"]
    assert body["elapsed_ms"] is None
    assert all(b["score"] is None for b in body["detections"])


def test_handoff_updates_order_without_duplicate_or_notification(client):
    route = f"/api/orders/{ORDER}/handoff"
    body = {"assignee": "设备工程师", "note": "报警待核实"}
    first = client.post(route, json=body).json()
    repeat = client.post(route, json=body).json()
    assert first["notification_sent"] is False
    assert repeat["id"] == first["id"]
    data = client.get("/api/bootstrap").json()
    assert len(data["handoffs"]) == 1
    assert data["orders"][0]["status"] == "待复核"
    assert client.post("/api/orders/missing/handoff", json=body).status_code == 404


def test_ai_unconfigured_returns_actionable_error(client, monkeypatch):
    import src.config

    monkeypatch.setattr(src.config, "diagnosis_ready", lambda: False)
    response = client.post("/api/diagnosis", json={"description": "偶发通讯中断"})
    assert response.status_code == 503
    detail = response.json()["detail"]
    # 提示必须说明缺什么、怎么修、以及不配置时仍可用的本地流程
    assert "LLM_API_KEY" in detail and "env" in detail
    assert "本机证据融合" in detail


def test_bootstrap_reports_model_capabilities(client):
    """界面与诊断接口必须共用同一套能力口径，且不暴露密钥。"""
    caps = client.get("/api/bootstrap").json()["capabilities"]
    assert set(caps) == {"text_model", "embedding", "vision_model", "local"}
    assert caps["local"] is True and isinstance(caps["text_model"], bool)
    assert not any("key" in k.lower() or "secret" in k.lower() for k in caps)


def test_camera_capture_metadata_survives_review_and_reload(client, monkeypatch):
    monkeypatch.setattr(wb, "predict", lambda *_: ([], 8))
    response = client.post(
        "/api/vision/detect",
        files={"file": ("camera.jpg", image_bytes(), "image/jpeg")},
        data={
            "capture_source": "camera",
            "captured_at": "2026-11-24T09:30:00+08:00",
            "camera_label": "USB Camera / 工位 03",
        },
    )
    assert response.status_code == 200
    evidence = response.json()
    assert evidence["mode"] == "patchcore_ssim" and evidence["synthetic"] is False
    capture = evidence["capture"]
    assert capture == {
        "source": "camera",
        "captured_at": "2026-11-24T09:30:00+08:00",
        "device_label": "USB Camera / 工位 03",
    }
    assert (
        client.post(
            f"/api/orders/{ORDER}/evidence/{evidence['id']}",
            json={"confirmed": True, "note": "摄像头照片，需复核"},
        ).status_code
        == 200
    )
    saved = client.get("/api/bootstrap").json()["evidence"][0]
    assert saved["payload"]["capture"] == capture
    assert saved["confirmed"] == 1


@pytest.mark.parametrize(
    "data",
    [
        {"capture_source": "camera"},
        {"capture_source": "camera", "captured_at": "not-a-date"},
        {"capture_source": "camera", "captured_at": "2026-11-24T09:30:00"},
        {"capture_source": "camera", "captured_at": "2026-11-24T09:30:00Z", "synthetic": "true"},
        {"capture_source": "unrecognised"},
        {
            "capture_source": "camera",
            "captured_at": "2026-11-24T09:30:00Z",
            "camera_label": "a" * 201,
        },
    ],
)
def test_invalid_camera_metadata_never_reaches_inference(client, monkeypatch, data):
    monkeypatch.setattr(wb, "predict", lambda *_: pytest.fail("invalid metadata must be rejected"))
    result = client.post(
        "/api/vision/detect", files={"file": ("camera.jpg", image_bytes(), "image/jpeg")}, data=data
    )
    assert result.status_code == 422


def test_text_diagnosis_runs_bm25_without_embedding(client, monkeypatch):
    from unittest.mock import MagicMock

    from src import config
    from src.agent import graph, tools
    from src.rag import retriever
    from src.schemas import DiagnosisResult

    monkeypatch.setattr(config.settings, "llm_api_key", "sk-local-test")
    monkeypatch.setattr(config.settings, "embedding_api_key", "")
    monkeypatch.setattr(tools, "_retriever", None)
    monkeypatch.setattr(
        retriever, "get_vector_store",
        lambda: pytest.fail("BM25 mode must not create a vector client"),
    )
    model = MagicMock()
    model.with_structured_output.return_value.invoke.return_value = DiagnosisResult(
        fault_type="机械", possible_causes=["待核实的磨损"], confidence=0.4,
        repair_steps=["补充报警全文"], evidence=[], need_human=True,
    )
    monkeypatch.setattr(graph, "get_chat_model", lambda: model)
    response = client.post("/api/diagnosis", json={"description": "3号关节周期性异响"})
    assert response.status_code == 200
    assert response.json()["diagnosis"]["need_human"]
    assert tools._retriever.store is None
    assert model.with_structured_output.return_value.invoke.call_count == 1
    caps = client.get("/api/agent/context").json()["capabilities"]
    assert caps["text_model"] and not caps["embedding"]


def test_feedback_path_can_be_inside_runtime_volume(tmp_path, monkeypatch):
    from src import feedback

    target = tmp_path / "runtime" / "feedback.jsonl"
    monkeypatch.setattr(feedback, "FEEDBACK_PATH", target)
    record = feedback.save_feedback(
        fault_description="待核实报警", diagnosis={}, actual_cause="未确认", adopted="未采用",
    )
    assert feedback.load_feedback() == [record]
    assert target.is_file()
