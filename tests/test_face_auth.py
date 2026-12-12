"""Tests for face-recognition write-permission gate (OpenCV face precheck + VLM/offline verify)."""

import importlib
import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

wb = importlib.import_module("src.workbench.app")
face_mod = importlib.import_module("src.workbench.face_auth")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(wb, "RUNTIME", tmp_path)
    monkeypatch.setenv("WORKBENCH_AUTH_ENABLED", "0")
    monkeypatch.setenv("WORKBENCH_ENV", "development")
    monkeypatch.delenv("WORKBENCH_FACE_AUTH_REQUIRED", raising=False)
    with TestClient(wb.app) as c:
        yield c


def make_face_png(bg="#e8edf2", skin="#d9a88a", accent="#243440") -> bytes:
    img = Image.new("RGB", (240, 240), bg)
    d = ImageDraw.Draw(img)
    d.ellipse((60, 40, 180, 180), fill=skin, outline="#6b4b38", width=3)
    d.ellipse((88, 90, 104, 106), fill=accent)
    d.ellipse((136, 90, 152, 106), fill=accent)
    d.arc((96, 128, 144, 158), 10, 170, fill="#8a3f32", width=3)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_face_gate_blocks_all_writes_until_face_verified(client, monkeypatch):
    monkeypatch.setattr(face_mod, "vision_ready", lambda: True)

    # 1. Reject non-face enrollment photo
    monkeypatch.setattr(
        face_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_clear_face": False,
            "face_count": 0,
            "is_live_person": False,
            "face_bbox": [],
            "reason": "画面为机械设备，未检测到人脸",
        },
    )
    bad = client.post(
        "/api/face-auth/profiles",
        files={"file": ("robot.png", make_face_png(), "image/png")},
        data={"name": "李工", "role": "设备工程师"},
    )
    assert bad.status_code == 422
    assert "人脸" in bad.json()["detail"]

    # 2. Enroll valid operator face -> auto-enables write gate & grants initial session
    monkeypatch.setattr(
        face_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_clear_face": True,
            "face_count": 1,
            "is_live_person": True,
            "face_bbox": [0.25, 0.15, 0.75, 0.75],
            "reason": "清晰正面单人真实人脸",
        },
    )
    enrolled = client.post(
        "/api/face-auth/profiles",
        files={"file": ("li.png", make_face_png(), "image/png")},
        data={"name": "李工", "role": "设备工程师", "department": "装配一线"},
    )
    assert enrolled.status_code == 201, enrolled.text
    profile_id = enrolled.json()["profile"]["id"]
    assert enrolled.json()["enforced"] is True
    assert enrolled.json()["unlocked"] is True
    assert client.get(f"/api/face-auth/profiles/{profile_id}/photo").status_code == 200

    # 3. Lock session -> all mutating endpoints must be blocked with 403 FACE_AUTH_REQUIRED
    assert client.post("/api/face-auth/lock").status_code == 200
    status_locked = client.get("/api/face-auth/status").json()
    assert status_locked["enforced"] is True
    assert status_locked["unlocked"] is False
    assert status_locked["write_allowed"] is False

    # Read-only GET still allowed
    assert client.get("/api/bootstrap").status_code == 200

    # Writes across different business modules are all blocked
    blocked_obs = client.post(
        "/api/orders/WO-DEMO-014/observations",
        json={"id": "obs-locked", "text": "未刷脸尝试写入"},
    )
    assert blocked_obs.status_code == 403
    assert blocked_obs.json()["code"] == "FACE_AUTH_REQUIRED"

    blocked_cfg = client.patch("/api/face-auth/config", json={"enforce_writes": False})
    assert blocked_cfg.status_code == 403
    assert blocked_cfg.json()["code"] == "FACE_AUTH_REQUIRED"

    blocked_del = client.delete(f"/api/face-auth/profiles/{profile_id}")
    assert blocked_del.status_code == 403

    # 4. Stranger face rejected -> writes remain blocked
    monkeypatch.setattr(
        face_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_clear_face": True,
            "is_live_person": True,
            "matched": False,
            "matched_profile_id": "",
            "similarity": 0.31,
            "face_bbox": [0.25, 0.15, 0.75, 0.75],
            "reason": "人脸特征与授权库不匹配",
        },
    )
    stranger = client.post(
        "/api/face-auth/verify",
        files={"file": ("stranger.png", make_face_png(skin="#8b5a2b"), "image/png")},
    )
    assert stranger.status_code == 403
    assert stranger.json()["verified"] is False
    assert (
        client.post(
            "/api/orders/WO-DEMO-014/observations",
            json={"id": "obs-still-locked", "text": "陌生人仍不可写入"},
        ).status_code
        == 403
    )

    # 5. Authorized operator face verified -> writes succeed & audit logs recorded
    monkeypatch.setattr(
        face_mod,
        "_invoke_vision_structured",
        lambda schema, sys_p, parts: {
            "has_clear_face": True,
            "is_live_person": True,
            "matched": True,
            "matched_profile_id": profile_id,
            "similarity": 0.95,
            "face_bbox": [0.25, 0.15, 0.75, 0.75],
            "reason": "五官轮廓高度一致，确认系李工本人",
        },
    )
    verified = client.post(
        "/api/face-auth/verify",
        files={"file": ("li-live.png", make_face_png(), "image/png")},
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["verified"] is True
    assert verified.json()["operator"]["name"] == "李工"
    assert verified.json()["person_check"]["person_detected"] is True

    allowed_obs = client.post(
        "/api/orders/WO-DEMO-014/observations",
        json={"id": "obs-unlocked", "text": "刷脸通过后成功记录现场观察"},
    )
    assert allowed_obs.status_code == 200

    # Deleting the last profile auto-disables gate so system never deadlocks
    deleted = client.delete(f"/api/face-auth/profiles/{profile_id}")
    assert deleted.status_code == 200
    assert deleted.json()["gate_auto_disabled"] is True
    assert client.get("/api/face-auth/status").json()["enforced"] is False


def test_offline_opencv_face_precheck_and_feature_verify(client, monkeypatch):
    monkeypatch.setattr(face_mod, "vision_ready", lambda: False)

    # Blank / solid-color image with no face region is rejected by OpenCV precheck
    blank_buf = io.BytesIO()
    Image.new("RGB", (240, 240), "#203040").save(blank_buf, "PNG")
    no_person = client.post(
        "/api/face-auth/profiles",
        files={"file": ("empty.png", blank_buf.getvalue(), "image/png")},
        data={"name": "王工"},
    )
    assert no_person.status_code == 422
    assert "OpenCV" in no_person.json()["detail"]

    # Valid face photo passes OpenCV precheck and offline feature verification
    face_bytes = make_face_png()
    en = client.post(
        "/api/face-auth/profiles",
        files={"file": ("wang.png", face_bytes, "image/png")},
        data={"name": "王工", "role": "现场维修员"},
    )
    assert en.status_code == 201
    client.post("/api/face-auth/lock")

    ok = client.post(
        "/api/face-auth/verify",
        files={"file": ("wang2.png", face_bytes, "image/png")},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["verified"] is True
    assert ok.json()["engine"] == "opencv_offline_face"


def test_env_flag_forces_face_gate_and_prevents_disabling(client, monkeypatch):
    monkeypatch.setenv("WORKBENCH_FACE_AUTH_REQUIRED", "1")
    monkeypatch.setattr(face_mod, "vision_ready", lambda: False)
    # Even before enrolling any profile, writes to orders are blocked
    resp = client.post(
        "/api/orders/WO-DEMO-014/observations",
        json={"id": "blocked-by-env", "text": "强制模式拦截"},
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == "FACE_AUTH_REQUIRED"

    # Bootstrap enrollment still allowed so admin can register
    en = client.post(
        "/api/face-auth/profiles",
        files={"file": ("admin.png", make_face_png(), "image/png")},
        data={"name": "管理员"},
    )
    assert en.status_code == 201
    # Disabling gate via API is rejected when env flag locks it
    dis = client.patch("/api/face-auth/config", json={"enforce_writes": False})
    assert dis.status_code == 409
