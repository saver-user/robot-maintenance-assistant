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


def make_sample_video_bytes(num_frames: int = 12, width: int = 160, height: int = 120) -> bytes:
    import os
    import tempfile

    import cv2
    import numpy as np

    fd, path = tempfile.mkstemp(suffix=".avi")
    os.close(fd)
    try:
        fourcc = cv2.VideoWriter_fourcc(*"MJPG")
        writer = cv2.VideoWriter(path, fourcc, 10.0, (width, height))
        assert writer.isOpened()
        for i in range(num_frames):
            frame = np.full((height, width, 3), 210, dtype=np.uint8)
            cv2.rectangle(frame, (20 + i * 3, 25), (90 + i * 3, 95), (40, 90, 180), -1)
            cv2.circle(frame, (55 + i * 3, 60), 12, (20, 20, 220), -1)
            writer.write(frame)
        writer.release()
        return Path(path).read_bytes()
    finally:
        if os.path.exists(path):
            os.remove(path)


def test_mechanical_vlm_filters_person_and_triggers_multimodal_safety_blocker(client, monkeypatch):
    from src import config

    monkeypatch.setattr(config, "vision_ready", lambda: True)
    monkeypatch.setattr(workflow, "retrieve", lambda _: [])
    monkeypatch.setattr(
        vision_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_fault": True,
            "summary": "发现3轴拖链线缆焦痕及破损，画面中操作员已忽略",
            "visibility_warning": "",
            "detections": [
                {
                    "label": "person",
                    "label_zh": "人物",
                    "severity": "低",
                    "score": 0.99,
                    "bbox": [0.05, 0.05, 0.4, 0.9],
                    "location": "背景",
                    "description": "路过人员",
                    "advice": "",
                    "safety_concern": False,
                },
                {
                    "label": "connector_burn",
                    "label_zh": "接插件烧蚀焦痕",
                    "severity": "紧急",
                    "score": 0.91,
                    "bbox": [0.3, 0.4, 0.65, 0.72],
                    "location": "3号轴航空插头",
                    "description": "插头外壳明显熏黑焦痕",
                    "advice": "立即停机断电检测绝缘",
                    "safety_concern": True,
                },
            ],
        },
    )

    resp = client.post(
        "/api/vision/detect?confidence=0.3",
        files={"file": ("fault.png", sample_png(), "image/png")},
        data={"synthetic": "false", "engine": "mechanical_vlm"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["mode"] == "mechanical_vlm"
    assert payload["industrial_ready"] is True
    assert payload["safety_concern"] is True
    # Non-fault "person" label must be filtered out automatically.
    assert len(payload["detections"]) == 1
    assert payload["detections"][0]["label"] == "connector_burn"
    assert payload["detections"][0]["is_industrial"] is True

    # Confirm and verify multimodal workflow triggers safety blocker
    assert (
        client.post(
            f"/api/orders/WO-DEMO-014/evidence/{payload['id']}",
            json={"confirmed": True, "note": "现场核实烧蚀"},
        ).status_code
        == 200
    )
    rev = client.get("/api/plc/state").json()["plant"]["revision"]
    run = client.post(
        "/api/agent/runs",
        json={
            "request_id": uuid.uuid4().hex,
            "order_id": "WO-DEMO-014",
            "description": "机械故障视频与视觉排查",
            "expected_plc_revision": rev,
            "evidence_ids": [payload["id"]],
            "include_order_images": False,
            "gate_state": "closed",
        },
    )
    assert run.status_code == 202
    job = client.get("/api/agent/runs/" + run.json()["id"]).json()
    assert job["result"]["repair"]["allowed"] is False
    assert any("工业视觉异常检测" in b for b in job["result"]["repair"]["blockers"])


def test_live_frame_inspection_does_not_pollute_evidence_table(client, monkeypatch):
    from src import config

    monkeypatch.setattr(config, "vision_ready", lambda: True)
    monkeypatch.setattr(
        vision_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_fault": True,
            "summary": "实时画面检出减速器渗油",
            "visibility_warning": "",
            "detections": [
                {
                    "label": "oil_leak",
                    "label_zh": "关节/减速器漏油渗脂",
                    "severity": "高",
                    "score": 0.86,
                    "bbox": [0.2, 0.25, 0.55, 0.65],
                    "location": "J2 减速器法兰",
                    "description": "法兰下沿有深色油渍挂滴",
                    "advice": "停机检查油封与背隙",
                    "safety_concern": False,
                }
            ],
        },
    )

    before_count = len(client.get("/api/bootstrap").json()["evidence"])
    resp = client.post(
        "/api/vision/live-frame?confidence=0.3",
        files={"file": ("frame.png", sample_png(), "image/png")},
        data={"engine": "mechanical_vlm"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["mode"] == "mechanical_vlm"
    assert data["has_fault"] is True
    assert data["detections"][0]["label"] == "oil_leak"
    after_count = len(client.get("/api/bootstrap").json()["evidence"])
    assert after_count == before_count


def test_video_mechanical_fault_analysis_and_timeline_evidence(client, monkeypatch):
    from src import config

    monkeypatch.setattr(config, "vision_ready", lambda: True)
    monkeypatch.setattr(
        vision_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_fault": True,
            "highest_severity": "高",
            "overall_summary": "视频中机械臂末端运行抖动并可见线缆磨损",
            "dynamic_anomalies": ["00:00.4 至 00:00.9 机械臂关节周期性偏摆抖动"],
            "recommended_actions": ["停机复测减速器背隙与拖链线缆护套"],
            "safety_concern": False,
            "frames": [
                {
                    "frame_index": 1,
                    "has_fault": False,
                    "frame_summary": "初始静态位姿",
                    "detections": [],
                },
                {
                    "frame_index": 2,
                    "has_fault": True,
                    "frame_summary": "第2帧可见拖链线缆破损",
                    "detections": [
                        {
                            "label": "cable_damage",
                            "label_zh": "线缆破损/压扁",
                            "severity": "高",
                            "score": 0.88,
                            "bbox": [0.15, 0.2, 0.5, 0.6],
                            "location": "3轴拖链弯折区",
                            "description": "外护套磨损开裂",
                            "advice": "停机更换拖链线缆",
                            "safety_concern": False,
                        }
                    ],
                },
            ],
        },
    )

    video_bytes = make_sample_video_bytes(num_frames=12)
    resp = client.post(
        "/api/vision/video/analyze?sample_frames=4&confidence=0.3",
        files={"file": ("robot-fault.avi", video_bytes, "video/x-msvideo")},
        data={"engine": "mechanical_vlm"},
    )
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert report["mode"] == "mechanical_vlm"
    assert report["has_fault"] is True
    assert report["sampled_frames"] == 4
    assert report["total_detections"] == 1
    assert len(report["dynamic_anomalies"]) == 1
    assert len(report["timeline"]) == 4

    # Fault frame is persisted as standard evidence and can be attached to an order
    fault_frame = report["timeline"][1]
    assert fault_frame["fault_count"] == 1
    ev_id = fault_frame["evidence"]["id"]
    assert fault_frame["evidence"]["capture"]["source"] == "video"
    assert client.get(fault_frame["evidence"]["image_url"]).status_code == 200
    assert (
        client.post(
            f"/api/orders/WO-DEMO-014/evidence/{ev_id}",
            json={"confirmed": True, "note": "视频关键帧确认线缆破损"},
        ).status_code
        == 200
    )

    # Unsupported extension rejected cleanly
    bad = client.post(
        "/api/vision/video/analyze",
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"engine": "mechanical_vlm"},
    )
    assert bad.status_code == 415


def test_patchcore_baseline_orb_ssim_heatmap_and_optical_flow(client, monkeypatch):
    from PIL import ImageDraw

    from src import config

    monkeypatch.setattr(config, "vision_ready", lambda: False)

    # Build a synthetic normal mechanical panel and a defective variant with oil/scorch damage
    def build_machine_png(with_defect: bool) -> bytes:
        im = Image.new("RGB", (320, 240), "#d8dfe5")
        d = ImageDraw.Draw(im)
        d.rectangle((40, 40, 280, 200), fill="#7b8d99", outline="#2e3e48", width=4)
        for bx in (60, 250):
            for by in (60, 180):
                d.ellipse((bx - 8, by - 8, bx + 8, by + 8), fill="#cbd4da", outline="#32414a")
        d.rectangle((110, 80, 210, 160), fill="#e59a28", outline="#6c450d", width=3)
        if with_defect:
            # Large dark oil spill + scorch defect on right side of housing
            d.ellipse((150, 95, 255, 185), fill="#120d0a", outline="#ff3b00", width=4)
            d.line([(160, 110), (245, 175)], fill="#090705", width=10)
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    normal_png = build_machine_png(False)
    defect_png = build_machine_png(True)

    # 1. Register normal baseline image for RB-014
    base_res = client.post(
        "/api/vision/baselines",
        files={"file": ("normal.png", normal_png, "image/png")},
        data={"device_id": "RB-014", "label": "J2 正常基准"},
    )
    assert base_res.status_code == 201, base_res.text
    bid = base_res.json()["baseline"]["id"]
    assert client.get(f"/api/vision/baselines/{bid}/image").status_code == 200
    assert len(client.get("/api/vision/baselines?device_id=RB-014").json()["baselines"]) == 1

    # 2. Normal image compared to baseline -> high SSIM & low anomaly score
    res_norm = client.post(
        "/api/vision/detect?confidence=0.35",
        files={"file": ("check-norm.png", normal_png, "image/png")},
        data={"engine": "patchcore_ssim", "device_id": "RB-014"},
    )
    assert res_norm.status_code == 200, res_norm.text
    p_norm = res_norm.json()
    assert p_norm["baseline_count"] == 1
    assert p_norm["ssim_score"] >= 0.95
    assert p_norm["heatmap_url"] is not None
    assert client.get(p_norm["heatmap_url"]).status_code == 200

    # 3. Defective image -> significantly higher anomaly score & lower SSIM
    res_def = client.post(
        "/api/vision/detect?confidence=0.3",
        files={"file": ("check-defect.png", defect_png, "image/png")},
        data={"engine": "patchcore_ssim", "device_id": "RB-014"},
    )
    assert res_def.status_code == 200, res_def.text
    p_def = res_def.json()
    assert p_def["anomaly_score"] > p_norm["anomaly_score"]
    assert p_def["ssim_score"] < p_norm["ssim_score"]
    assert len(p_def["detections"]) >= 1

    # 4. Offline video analysis returns Farneback optical flow series & per-frame heatmaps
    v_res = client.post(
        "/api/vision/video/analyze?sample_frames=3&confidence=0.35",
        files={"file": ("motion.avi", make_sample_video_bytes(num_frames=12), "video/x-msvideo")},
        data={"engine": "patchcore_ssim", "device_id": "RB-014"},
    )
    assert v_res.status_code == 200, v_res.text
    v_data = v_res.json()
    assert v_data["optical_flow"]["available"] is True
    assert len(v_data["optical_flow"]["series"]) >= 4
    assert v_data["timeline"][0]["heatmap_url"].endswith("/heatmap")
    assert client.get(v_data["timeline"][0]["heatmap_url"]).status_code == 200

    # 5. Cleanup baseline works
    assert client.delete(f"/api/vision/baselines/{bid}").status_code == 200
