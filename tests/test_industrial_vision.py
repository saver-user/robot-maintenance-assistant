"""Industrial vision regressions: model taxonomy, manual bbox, VLM/OCR extraction & YOLO export."""

import importlib
import io
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from src.workbench.security import provision
from src.workbench.vision import enrich_detection, inspect_model_capabilities

wb = importlib.import_module("src.workbench.app")
vision_mod = importlib.import_module("src.workbench.vision")
workflow = importlib.import_module("src.agent.multimodal.workflow")
PASSWORD = "vision-test-password"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    with TestClient(wb.app) as c:
        yield c


def sample_png():
    buf = io.BytesIO()
    Image.new("RGB", (200, 120), "steelblue").save(buf, "PNG")
    return buf.getvalue()


def test_model_capability_detection_distinguishes_generic_and_industrial(tmp_path):
    generic = inspect_model_capabilities(
        tmp_path / "yolo11n.pt", SimpleNamespace(names={0: "person", 1: "bicycle"})
    )
    assert generic["model_kind"] == "generic_coco"
    assert generic["industrial_ready"] is False

    industrial = inspect_model_capabilities(
        tmp_path / "industrial_defect.pt",
        SimpleNamespace(names={0: "cable_damage", 1: "oil_leak", 3: "connector_burn"}),
    )
    assert industrial["model_kind"] == "industrial_defect"
    assert industrial["industrial_ready"] is True
    assert "oil_leak" in industrial["matched_industrial_classes"]

    enriched = enrich_detection({"label": "connector_burn", "score": 0.88, "bbox": [0, 0, 1, 1]})
    assert enriched["is_industrial"] is True
    assert enriched["severity"] == "紧急"
    assert "烧蚀" in enriched["label_zh"]


def test_manual_annotations_exclude_synthetic_from_yolo_dataset_export(client, monkeypatch):
    monkeypatch.setattr(wb, "predict", lambda *_: ([], 5))
    classes = client.get("/api/vision/classes").json()
    assert len(classes["classes"]) == 9

    # Synthetic demo image annotation must NOT be exported into training set
    demo = client.post("/api/vision/demo").json()
    assert (
        client.post(
            f"/api/vision/evidence/{demo['id']}/annotations",
            json={
                "order_id": "WO-DEMO-014",
                "label": "cable_damage",
                "bbox": [0.1, 0.2, 0.5, 0.6],
                "note": "合成演示标注测试",
            },
        ).status_code
        == 201
    )
    assert client.post("/api/vision/dataset/export").status_code == 409

    # Real uploaded image with valid & invalid bbox tests
    real = client.post(
        "/api/vision/detect",
        files={"file": ("robot-arm.png", sample_png(), "image/png")},
        data={"synthetic": "false"},
    ).json()
    assert (
        client.post(
            f"/api/vision/evidence/{real['id']}/annotations",
            json={"label": "unknown_cls", "bbox": [0.1, 0.1, 0.5, 0.5]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/vision/evidence/{real['id']}/annotations",
            json={"label": "oil_leak", "bbox": [0.5, 0.5, 0.501, 0.501]},
        ).status_code
        == 422
    )

    ann = client.post(
        f"/api/vision/evidence/{real['id']}/annotations",
        json={
            "order_id": "WO-DEMO-014",
            "label": "oil_leak",
            "bbox": [0.2, 0.3, 0.6, 0.7],
            "note": "3轴减速器底部渗油",
        },
    )
    assert ann.status_code == 201, ann.text
    ann_id = ann.json()["annotation"]["id"]

    summary = client.get("/api/vision/dataset/summary").json()
    assert summary["real_annotated_images"] == 1
    assert summary["total_real_boxes"] == 1
    assert summary["excluded_synthetic_images"] == 1

    exported = client.post("/api/vision/dataset/export")
    assert exported.status_code == 200, exported.text
    manifest = exported.json()
    assert manifest["image_count"] == 1
    assert manifest["total_boxes"] == 1
    yaml_path = Path(manifest["dataset_yaml"])
    assert yaml_path.is_file()
    assert "oil_leak" in yaml_path.read_text(encoding="utf-8")
    label_txt = (yaml_path.parent / "labels" / "train" / f"{real['id']}.txt").read_text(
        encoding="utf-8"
    )
    assert label_txt.startswith("1 0.400000 0.500000 0.400000 0.400000")

    # Delete annotation works and keeps summary consistent
    deleted = client.delete(f"/api/vision/evidence/{real['id']}/annotations/{ann_id}")
    assert deleted.status_code == 200
    assert client.get("/api/vision/dataset/summary").json()["total_real_boxes"] == 0


def test_structured_alarm_analysis_and_apply_to_order(client, monkeypatch):
    monkeypatch.setattr(wb, "predict", lambda *_: ([], 4))
    pic = client.post(
        "/api/vision/detect",
        files={"file": ("pendant.png", sample_png(), "image/png")},
        data={"synthetic": "false"},
    ).json()

    # Offline fallback returns manual_required without fabricating data
    monkeypatch.setattr(vision_mod, "_try_local_ocr_text", lambda _: None)
    offline = client.post(
        f"/api/vision/evidence/{pic['id']}/analyze",
        json={"task": "alarm_screen", "allow_model": False},
    )
    assert offline.status_code == 200
    assert offline.json()["mode"] == "manual_required"

    # VLM enabled extracts structured alarm fields
    from src import config

    monkeypatch.setattr(config, "vision_ready", lambda: True)
    monkeypatch.setattr(
        vision_mod,
        "_run_vlm_analysis",
        lambda task, url: {
            "alarm_code": "E2002",
            "axis": "2号轴",
            "alarm_text": "伺服驱动器过流报警，上电跳闸",
            "device_hint": "RB-014",
            "ambiguous_chars": ["核对 0 与 O"],
            "needs_verification": True,
        },
    )
    vlm = client.post(
        f"/api/vision/evidence/{pic['id']}/analyze",
        json={"task": "alarm_screen", "allow_model": True},
    )
    assert vlm.status_code == 200
    assert vlm.json()["mode"] == "vision_model"
    assert vlm.json()["data"]["alarm_code"] == "E2002"

    # Human verifies & applies alarm to current order -> updates checklist match!
    applied = client.post(
        f"/api/vision/evidence/{pic['id']}/apply-alarm",
        json={
            "order_id": "WO-DEMO-014",
            "alarm_code": "E2002",
            "axis": "2号轴",
            "alarm_text": "伺服驱动器过流报警，上电跳闸",
            "operator_name": "李工",
        },
    )
    assert applied.status_code == 200
    assert applied.json()["alarm_code"] == "E2002"
    checklist = client.get("/api/orders/WO-DEMO-014/checklist").json()
    assert checklist["matched_fault_code"] == "E2002"


def test_urgent_manual_burn_annotation_blocks_multimodal_repair(client, monkeypatch):
    monkeypatch.setattr(wb, "predict", lambda *_: ([], 4))
    monkeypatch.setattr(workflow, "retrieve", lambda _: [])
    pic = client.post(
        "/api/vision/detect",
        files={"file": ("connector.png", sample_png(), "image/png")},
        data={"synthetic": "false"},
    ).json()
    client.post(
        f"/api/vision/evidence/{pic['id']}/annotations",
        json={
            "order_id": "WO-DEMO-014",
            "label": "connector_burn",
            "bbox": [0.2, 0.2, 0.5, 0.5],
            "note": "航空插头针脚明显焦黑",
        },
    )
    client.post(
        f"/api/orders/WO-DEMO-014/evidence/{pic['id']}",
        json={"confirmed": True, "note": "现场核实焦痕"},
    )
    rev = client.get("/api/plc/state").json()["plant"]["revision"]
    resp = client.post(
        "/api/agent/runs",
        json={
            "request_id": uuid.uuid4().hex,
            "order_id": "WO-DEMO-014",
            "description": "接头异常，联合排查",
            "expected_plc_revision": rev,
            "evidence_ids": [pic["id"]],
            "include_order_images": False,
            "gate_state": "closed",
        },
    )
    assert resp.status_code == 202
    job = client.get("/api/agent/runs/" + resp.json()["id"]).json()
    assert job["result"]["repair"]["allowed"] is False
    assert any("烧蚀焦痕" in b for b in job["result"]["repair"]["blockers"])


def test_dataset_export_requires_engineer_role(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "1")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    for name, role in [("op", "operator"), ("eng", "engineer")]:
        provision(wb.connection, name, PASSWORD, role)

    def sign_in(name):
        c = TestClient(wb.app)
        r = c.post("/api/security/login", json={"username": name, "password": PASSWORD})
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        return c

    op, eng = sign_in("op"), sign_in("eng")
    assert op.post("/api/vision/dataset/export").status_code == 403
    # Engineer passes RBAC and hits 409 because no annotated real images exist yet
    assert eng.post("/api/vision/dataset/export").status_code == 409
