"""Local-first workbench. Synthetic records are deliberately labelled; no device control."""

from __future__ import annotations

import io
import json
import logging
import os
import sqlite3
import uuid
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError
from pydantic import AwareDatetime, BaseModel, Field

from src import config as app_config
from src.workbench.agent import AgentService, build_agent_router
from src.workbench.face_auth import ensure_face_tables, install_face_auth
from src.workbench.factory import (
    build_factory_router,
    enrich_orders,
    ensure_factory_tables,
    list_devices,
)
from src.workbench.industrial_anomaly import backbone_status, run_industrial_anomaly_inspection
from src.workbench.knowledge import build_knowledge_router, ensure_knowledge_tables
from src.workbench.operations import (
    build_dashboard_summary,
    build_operations_router,
    ensure_operations_tables,
)
from src.workbench.plc import PLCService, build_router
from src.workbench.security import install as install_security
from src.workbench.vision import (
    INDUSTRIAL_DEFECT_CLASSES,
    MECHANICAL_FAULT_CATALOG,
    build_vision_router,
    detect_mechanical_faults_vlm,
    ensure_vision_tables,
    load_device_baselines,
)

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ.get("WORKBENCH_DATA_DIR", ROOT / "data" / "workbench"))
MODEL_PATH = Path(os.environ.get("VISION_BACKBONE_PATH", ROOT / "data" / "models"))
FRONTEND = ROOT / "frontend"
MAX_UPLOAD = 10 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000
logger = logging.getLogger(__name__)

app = FastAPI(title="机维 · 工业机器人维修工作台", version="0.8.0")


def now():
    return datetime.now(timezone.utc).isoformat()


def connection():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(RUNTIME / "workbench.sqlite", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY, device TEXT NOT NULL, description TEXT NOT NULL,
            status TEXT NOT NULL, assignee TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS observations (
            id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id),
            text TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evidence (
            id TEXT PRIMARY KEY, order_id TEXT REFERENCES orders(id), filename TEXT NOT NULL,
            payload TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handoffs (
            id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES orders(id),
            assignee TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
        );
    """)
    if not db.execute("SELECT 1 FROM orders LIMIT 1").fetchone():
        db.execute(
            "INSERT INTO orders VALUES (?,?,?,?,?,?)",
            (
                "WO-DEMO-014",
                "RB-014",
                "运动时偶发通讯中断，报警原文与具体工况待核实。",
                "待排查",
                "李工",
                now(),
            ),
        )
    ensure_factory_tables(db, now)
    ensure_vision_tables(db)
    ensure_operations_tables(db, now)
    ensure_knowledge_tables(db)
    ensure_face_tables(db)
    db.commit()
    return db


install_face_auth(
    app,
    connection,
    now,
    lambda: RUNTIME,
)
install_security(app, connection)

app.include_router(build_factory_router(connection, now))
app.include_router(
    build_vision_router(
        connection,
        now,
        lambda: RUNTIME,
        lambda: MODEL_PATH,
    )
)
app.include_router(build_operations_router(connection, now))
app.include_router(
    build_knowledge_router(connection, now, lambda: RUNTIME, lambda: ROOT / "data" / "knowledge")
)
plc_service = PLCService(connection, now)
app.include_router(build_router(connection, now, plc_service))
agent_service = AgentService(connection, now, plc_service, lambda: RUNTIME / "uploads")
app.include_router(build_agent_router(agent_service))


def order_exists(db, order_id, *, allow_closed: bool = True):
    row = db.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        raise HTTPException(404, "工单不存在")
    if not allow_closed and row["status"] == "已关闭":
        raise HTTPException(409, "已关闭工单不可修改，请先发起复发重开")


def model_status():
    st = backbone_status()
    vlm_ok = app_config.vision_ready()
    db = connection()
    try:
        baseline_count = db.execute("SELECT COUNT(*) FROM vision_baselines").fetchone()[0]
    except sqlite3.OperationalError:
        baseline_count = 0
    finally:
        db.close()
    return {
        "installed": True,
        "weights_present": True,
        "ready": True,
        "loaded": st["loaded"],
        "model": f"{st['backbone']} + ORB/SSIM + 光流" + (" + VLM" if vlm_ok else ""),
        "backbone": st["backbone"],
        "scope": (
            "无监督 PatchCore 深度特征热力图 + ORB 视角对齐/SSIM 结构残差 + "
            "Farneback 稠密光流振动分析"
            + (" + 多模态 VLM 机械故障语义定性" if vlm_ok else "（纯本地离线）")
        ),
        "classes_note": "异常热力图分数用于提示偏离正常态的可疑部位；须结合现场实测确认根因",
        "model_kind": "industrial_fusion" if vlm_ok else "patchcore_ssim",
        "industrial_ready": True,
        "patchcore_ready": st["patchcore_ready"],
        "orb_ssim_ready": st["orb_ssim_ready"],
        "optical_flow_ready": st["optical_flow_ready"],
        "mechanical_vlm_ready": vlm_ok,
        "baseline_count": baseline_count,
        "video_supported": True,
        "recommended_engine": "industrial_fusion" if vlm_ok else "patchcore_ssim",
        "defect_classes": INDUSTRIAL_DEFECT_CLASSES,
        "mechanical_fault_classes": MECHANICAL_FAULT_CATALOG,
    }


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "service": "maintenance-workbench",
        "mode": os.getenv("WORKBENCH_ENV", "development"),
    }


@app.get("/api/bootstrap")
def bootstrap():
    db = connection()
    try:
        devices = list_devices(db)
        orders = enrich_orders(db)
        obs = [dict(r) for r in db.execute("SELECT * FROM observations ORDER BY created_at")]
        evidence = [
            {**dict(r), "payload": json.loads(r["payload"])}
            for r in db.execute("SELECT * FROM evidence ORDER BY created_at DESC")
        ]
        handoffs = [dict(r) for r in db.execute("SELECT * FROM handoffs ORDER BY created_at DESC")]
        handoff_logs = [
            dict(r) for r in db.execute("SELECT * FROM handoff_logs ORDER BY created_at DESC")
        ]
        safety_checks = [
            {**dict(r), "passed": bool(r["passed"])}
            for r in db.execute("SELECT * FROM safety_checks ORDER BY created_at DESC")
        ]
        diagnostic_checks = [
            dict(r) for r in db.execute("SELECT * FROM diagnostic_checks ORDER BY created_at DESC")
        ]
        dashboard = build_dashboard_summary(db)
    finally:
        db.close()
    return {
        "devices": devices,
        "orders": orders,
        "observations": obs,
        "evidence": evidence,
        "handoffs": handoffs,
        "handoff_logs": handoff_logs,
        "safety_checks": safety_checks,
        "diagnostic_checks": diagnostic_checks,
        "dashboard": dashboard,
        "vision": model_status(),
        # 纯布尔能力位，不暴露密钥/网关地址；供前端在点击前提示模型状态
        "capabilities": app_config.model_capabilities(),
        "synthetic": all(d.get("synthetic") for d in devices),
    }


class ObservationRequest(BaseModel):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    text: str = Field(min_length=1, max_length=2000)


@app.post("/api/orders/{order_id}/observations")
def add_observation(order_id: str, body: ObservationRequest):
    if not body.text.strip():
        raise HTTPException(422, "观察记录不能为空")
    db = connection()
    try:
        order_exists(db, order_id, allow_closed=False)
        existing = db.execute(
            "SELECT order_id,text FROM observations WHERE id=?", (body.id,)
        ).fetchone()
        if existing and (existing["order_id"] != order_id or existing["text"] != body.text):
            raise HTTPException(409, "重复标识对应的记录不一致")
        db.execute(
            "INSERT OR IGNORE INTO observations VALUES (?,?,?,?)",
            (body.id, order_id, body.text, now()),
        )
        db.commit()
    finally:
        db.close()
    return {"saved": True, "id": body.id}


class HandoffRequest(BaseModel):
    assignee: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=4000)
    allow_multiple: bool = False
    request_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    shift: str = Field(default="", max_length=40)
    from_assignee: str = Field(default="", max_length=80)
    completed_work: str = Field(default="", max_length=2000)
    pending_items: str = Field(default="", max_length=2000)


@app.post("/api/orders/{order_id}/handoff")
def handoff(order_id: str, body: HandoffRequest):
    if not body.assignee.strip():
        raise HTTPException(422, "请选择负责人")
    db = connection()
    try:
        order = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            raise HTTPException(404, "工单不存在")
        if order["status"] == "已关闭":
            raise HTTPException(409, "已关闭工单不可交接，请发起复发重开")
        previous = db.execute("SELECT * FROM handoffs WHERE order_id=?", (order_id,)).fetchone()
        if previous and not body.allow_multiple:
            return {"saved": True, "id": previous["id"], "already_handed_off": True}
        if body.request_id:
            dup = db.execute(
                "SELECT id FROM handoff_logs WHERE request_id=?", (body.request_id,)
            ).fetchone()
            if dup:
                return {"saved": True, "id": dup["id"], "already_handed_off": True}
        entry = uuid.uuid4().hex
        ts = now()
        from_user = body.from_assignee.strip() or order["assignee"]
        db.execute(
            "INSERT OR REPLACE INTO handoffs VALUES (?,?,?,?,?)",
            (entry, order_id, body.assignee.strip(), body.note, ts),
        )
        db.execute(
            """INSERT INTO handoff_logs
            (id, request_id, order_id, shift, from_assignee, to_assignee,
             completed_work, pending_items, note, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                entry,
                body.request_id,
                order_id,
                body.shift.strip(),
                from_user,
                body.assignee.strip(),
                body.completed_work.strip(),
                body.pending_items.strip(),
                body.note.strip(),
                ts,
            ),
        )
        db.execute(
            "UPDATE orders SET status=?,assignee=? WHERE id=?",
            ("待复核", body.assignee.strip(), order_id),
        )
        db.commit()
    finally:
        db.close()
    return {"saved": True, "id": entry, "notification_sent": False}


@app.get("/api/vision/status")
def vision_status():
    return model_status()


def decode_image(data: bytes):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as source:
                if source.format not in {"JPEG", "PNG", "WEBP"}:
                    raise HTTPException(415, "仅支持 PNG、JPEG、WebP 图片")
                source.load()
                return ImageOps.exif_transpose(source).convert("RGB")
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise HTTPException(422, "图片无法解码或像素过大，请更换图片") from exc


def predict(image, confidence, device_id: str = ""):
    """Local industrial visual inspection: PatchCore deep feature anomaly + ORB/SSIM alignment."""
    db = connection()
    try:
        baselines = load_device_baselines(db, RUNTIME, device_id or None)
    finally:
        db.close()
    return run_industrial_anomaly_inspection(
        image, baseline_images=baselines, confidence=confidence
    )


@app.post("/api/vision/detect")
def detect(
    file: Annotated[UploadFile, File()],
    confidence: Annotated[float, Query(ge=0.05, le=0.95)] = 0.35,
    synthetic: Annotated[bool, Form()] = False,
    capture_source: Annotated[Literal["upload", "camera"], Form()] = "upload",
    captured_at: Annotated[AwareDatetime | None, Form()] = None,
    camera_label: Annotated[str, Form(max_length=200)] = "",
    engine: Annotated[
        Literal["industrial_fusion", "patchcore_ssim", "mechanical_vlm"], Form()
    ] = "patchcore_ssim",
    device_id: Annotated[str, Form(max_length=80)] = "",
):
    if capture_source == "camera" and (synthetic or captured_at is None):
        raise HTTPException(422, "摄像头照片需要有效拍摄时间，且不能标记为合成图")
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "图片不能超过 10 MB")
    if not data:
        raise HTTPException(422, "请选择图片")
    image = decode_image(data)

    anomaly_res: dict | None = None
    heatmap_image = None
    frame_summary = ""
    has_fault = False
    safety_concern = False
    visibility_warning = ""
    detections: list[dict] = []
    elapsed = 0

    if engine in {"patchcore_ssim", "industrial_fusion"}:
        raw_local = predict(image, confidence)
        if isinstance(raw_local, dict):
            anomaly_res = raw_local
            detections = list(raw_local.get("detections") or [])
            elapsed = int(raw_local.get("elapsed_ms") or 0)
            heatmap_image = raw_local.get("heatmap_image")
            frame_summary = str(raw_local.get("summary") or "")
            has_fault = bool(raw_local.get("has_anomaly"))
            safety_concern = any(d.get("safety_concern") for d in detections)
        else:
            # Backward-compatible tuple return for lightweight unit-test mocks
            detections, elapsed = raw_local
            frame_summary = (
                f"PatchCore + ORB/SSIM 检出 {len(detections)} 处异常区"
                if detections
                else "未检出明显外观异常"
            )
            has_fault = bool(detections)

    vlm_res = None
    if engine in {"industrial_fusion", "mechanical_vlm"}:
        if app_config.vision_ready():
            try:
                vlm_res = detect_mechanical_faults_vlm(image, confidence)
            except HTTPException:
                if engine == "mechanical_vlm":
                    raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("Mechanical VLM detection failed")
                if engine == "mechanical_vlm":
                    raise HTTPException(
                        502, f"机械故障视觉识别未完成（{type(exc).__name__}），请稍后重试"
                    ) from exc
        elif engine == "mechanical_vlm":
            raise HTTPException(
                503,
                "机械故障视觉模型尚未配置（缺少 VISION_*），请切换至 PatchCore+ORB/SSIM 本地模式",
            )

    if vlm_res:
        elapsed += int(vlm_res["elapsed_ms"])
        visibility_warning = vlm_res["visibility_warning"]
        safety_concern = safety_concern or bool(vlm_res["safety_concern"])
        if vlm_res["detections"]:
            detections = vlm_res["detections"]
        elif engine == "industrial_fusion" and anomaly_res and anomaly_res["baseline_count"] == 0:
            detections = []
        has_fault = bool(vlm_res["has_fault"]) or bool(detections)
        if anomaly_res:
            frame_summary = (
                f"[PatchCore 异常分 {anomaly_res['anomaly_score']:.2f}"
                + (
                    f" · SSIM {anomaly_res['ssim_score']:.3f}"
                    if anomaly_res.get("ssim_score") is not None
                    else ""
                )
                + f"] {vlm_res['summary']}"
            )
        else:
            frame_summary = vlm_res["summary"]

    if engine == "industrial_fusion":
        mode = "industrial_fusion"
        backbone_name = anomaly_res["backbone"] if anomaly_res else "PatchCore"
        model_display = (
            f"{backbone_name} + ORB/SSIM + VLM ({vlm_res['model']})"
            if vlm_res
            else f"{backbone_name} + ORB/SSIM（本地融合）"
        )
        notice = (
            "PatchCore 深度特征热力图 + ORB/SSIM 基准比对 + VLM 故障定性融合结果，"
            "须由现场工程师核对后用于维修决策。"
        )
    elif engine == "mechanical_vlm":
        mode = "mechanical_vlm"
        model_display = f"机械故障视觉模型 ({vlm_res['model']})" if vlm_res else "机械故障视觉模型"
        notice = (
            "机械故障 AI 视觉识别结果（已自动过滤人物/无关背景），"
            "仍须由现场工程师核对后用于维修决策。"
        )
    else:
        mode = "patchcore_ssim"
        backbone_name = anomaly_res["backbone"] if anomaly_res else "ResNet18-PatchCore"
        model_display = f"{backbone_name} + ORB/SSIM"
        notice = (
            "本地无监督 PatchCore 深度特征热力图 + ORB/SSIM 基准比对结果（零外网依赖）；"
            "热力图热点须结合现场实测核实。"
        )

    image.thumbnail((2000, 2000))
    RUNTIME.mkdir(parents=True, exist_ok=True)
    uploads = RUNTIME / "uploads"
    uploads.mkdir(exist_ok=True)
    evidence_id = uuid.uuid4().hex
    filename = evidence_id + ".jpg"
    image.save(uploads / filename, "JPEG", quality=90)

    heatmap_url = None
    if heatmap_image is not None:
        h_img = heatmap_image.copy()
        h_img.thumbnail((2000, 2000))
        h_img.save(uploads / (evidence_id + "_heatmap.jpg"), "JPEG", quality=88)
        heatmap_url = "/api/evidence/" + evidence_id + "/heatmap"

    payload = {
        "id": evidence_id,
        "mode": mode,
        "model_kind": mode,
        "industrial_ready": True,
        "synthetic": synthetic,
        "capture": {
            "source": "demo" if synthetic else capture_source,
            "captured_at": captured_at.isoformat() if capture_source == "camera" else None,
            "device_label": camera_label.strip() if capture_source == "camera" else None,
        },
        "model": model_display,
        "width": image.width,
        "height": image.height,
        "threshold": confidence,
        "detections": detections,
        "manual_annotations": [],
        "elapsed_ms": elapsed,
        "image_url": "/api/evidence/" + evidence_id + "/image",
        "heatmap_url": heatmap_url,
        "frame_summary": frame_summary,
        "has_fault": has_fault,
        "safety_concern": safety_concern,
        "visibility_warning": visibility_warning,
        "notice": notice,
    }
    if anomaly_res:
        payload["backbone"] = anomaly_res["backbone"]
        payload["baseline_mode"] = anomaly_res["baseline_mode"]
        payload["baseline_count"] = anomaly_res["baseline_count"]
        payload["anomaly_score"] = anomaly_res["anomaly_score"]
        payload["patchcore_score"] = anomaly_res["patchcore_score"]
        payload["ssim_score"] = anomaly_res["ssim_score"]
        payload["aligned"] = anomaly_res["aligned"]
        payload["inlier_matches"] = anomaly_res["inlier_matches"]
    db = connection()
    try:
        db.execute(
            "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
            (evidence_id, None, filename, json.dumps(payload, ensure_ascii=False), 0, now()),
        )
        db.commit()
    finally:
        db.close()
    return payload


@app.get("/api/evidence/{evidence_id}/image")
def evidence_image(evidence_id: str):
    db = connection()
    try:
        row = db.execute("SELECT filename FROM evidence WHERE id=?", (evidence_id,)).fetchone()
    finally:
        db.close()
    if not row:
        raise HTTPException(404, "证据不存在")
    return FileResponse(RUNTIME / "uploads" / row["filename"], media_type="image/jpeg")


@app.get("/api/evidence/{evidence_id}/heatmap")
def evidence_heatmap(evidence_id: str):
    db = connection()
    try:
        row = db.execute("SELECT filename FROM evidence WHERE id=?", (evidence_id,)).fetchone()
    finally:
        db.close()
    if not row:
        raise HTTPException(404, "证据不存在")
    heat_path = RUNTIME / "uploads" / (Path(row["filename"]).stem + "_heatmap.jpg")
    if not heat_path.is_file():
        raise HTTPException(404, "该证据未生成异常热力图")
    return FileResponse(heat_path, media_type="image/jpeg")


class ConfirmEvidence(BaseModel):
    confirmed: bool
    note: str = Field(default="", max_length=2000)


@app.post("/api/orders/{order_id}/evidence/{evidence_id}")
def confirm_evidence(order_id: str, evidence_id: str, body: ConfirmEvidence):
    if not body.confirmed:
        raise HTTPException(422, "请先核对原图并确认观察")
    db = connection()
    try:
        order_exists(db, order_id, allow_closed=False)
        row = db.execute("SELECT * FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        if not row:
            raise HTTPException(404, "证据不存在")
        if row["order_id"] not in (None, order_id):
            raise HTTPException(409, "证据已关联其他工单")
        payload = json.loads(row["payload"])
        payload["review_note"] = body.note
        payload["confirmed_at"] = now()
        db.execute(
            "UPDATE evidence SET order_id=?,confirmed=1,payload=? WHERE id=?",
            (order_id, json.dumps(payload, ensure_ascii=False), evidence_id),
        )
        db.commit()
    finally:
        db.close()
    return {"saved": True}


@app.get("/api/demo/image")
def demo_image():
    """Synthetic robot drawing, never presented as an actual photograph or model output."""
    image = Image.new("RGB", (1200, 800), "#e9edf0")
    d = ImageDraw.Draw(image)
    for x in range(0, 1200, 60):
        d.line((x, 0, x, 800), fill="#dce2e6")
    for y in range(0, 800, 60):
        d.line((0, y, 1200, y), fill="#dce2e6")
    d.ellipse((220, 650, 1010, 760), fill="#ced7dc")
    d.rounded_rectangle((305, 625, 695, 700), 12, fill="#4d5e68")
    d.polygon([(345, 630), (395, 505), (600, 505), (655, 630)], fill="#e79b30")
    d.line([(490, 535), (420, 330), (665, 200), (830, 325)], fill="#b36b15", width=110)
    d.line([(490, 530), (420, 330), (665, 200), (830, 325)], fill="#f1ae42", width=84)
    for x, y, r in [(490, 530, 62), (420, 330, 70), (665, 200, 62), (830, 325, 44)]:
        d.ellipse((x - r, y - r, x + r, y + r), fill="#566670", outline="#c8d1d5", width=8)
        d.ellipse((x - r // 2, y - r // 2, x + r // 2, y + r // 2), fill="#263d49")
    d.rounded_rectangle((815, 337, 886, 450), 8, fill="#657782")
    d.line([(830, 445), (815, 495)], fill="#405564", width=16)
    d.line([(866, 445), (883, 495)], fill="#405564", width=16)
    d.line([(478, 584), (338, 501), (316, 362), (394, 285), (606, 168)], fill="#32444d", width=13)
    d.line([(326, 449), (338, 474)], fill="#ed6c45", width=16)
    d.rectangle((453, 555, 533, 592), fill="#eef3f4", outline="#526571", width=2)
    d.text((466, 565), "RB-014", fill="#213846")
    d.text((45, 35), "SYNTHETIC ROBOT / WORKFLOW DEMO ONLY", fill="#425661")
    d.text((45, 755), "Illustration is not a real machine or YOLO prediction.", fill="#425661")
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")


@app.post("/api/vision/demo")
def demo_detection():
    """Fixed visual annotations for workflow demonstration, explicitly synthetic."""
    RUNTIME.mkdir(parents=True, exist_ok=True)
    uploads = RUNTIME / "uploads"
    uploads.mkdir(exist_ok=True)
    eid = uuid.uuid4().hex
    filename = eid + ".jpg"
    image = Image.open(io.BytesIO(demo_image().body)).convert("RGB")
    image.save(uploads / filename, "JPEG", quality=90)
    payload = {
        "id": eid,
        "mode": "illustrative",
        "synthetic": True,
        "model": "固定演示标注 · 未运行异常检测",
        "width": 1200,
        "height": 800,
        "elapsed_ms": None,
        "threshold": None,
        "image_url": "/api/evidence/" + eid + "/image",
        "notice": "合成示意图与固定框，仅用于体验流程",
        "detections": [
            {"label": "线缆外观疑点（演示）", "score": None, "bbox": [0.245, 0.515, 0.32, 0.64]},
            {"label": "铭牌区域（演示）", "score": None, "bbox": [0.375, 0.69, 0.45, 0.75]},
        ],
    }
    db = connection()
    try:
        db.execute(
            "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
            (eid, None, filename, json.dumps(payload, ensure_ascii=False), 0, now()),
        )
        db.commit()
    finally:
        db.close()
    return payload


class AIRequest(BaseModel):
    description: str = Field(min_length=3, max_length=6000)
    robot_model: str | None = Field(default=None, max_length=80)
    order_id: str | None = Field(default=None, max_length=80)


@app.post("/api/diagnosis")
def ai_diagnosis(body: AIRequest):
    """Explicit UI action only; existing configured external model may be called."""
    # 运行时从 config 模块取，保持 monkeypatch 可注入（测试与降级逻辑依赖此点）
    from src.config import diagnosis_ready

    if not diagnosis_ready():
        raise HTTPException(
            503,
            "当前运行环境未配置文本诊断模型（缺少 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL）。"
            "如需 AI 诊断：在项目根目录 .env 填入模型网关配置后重启服务；"
            "Docker 环境需通过 env_file 或 -e 注入这些变量。"
            "不配置也可继续使用现场信息采集与本机证据融合流程（不调用外部模型）。",
        )
    robot_model = (body.robot_model or "").strip() or "generic-six-axis"
    if not body.robot_model and body.order_id:
        db = connection()
        try:
            row = db.execute(
                """SELECT d.model FROM orders o
                JOIN devices d ON d.id = o.device WHERE o.id=?""",
                (body.order_id,),
            ).fetchone()
            if row and row["model"]:
                robot_model = row["model"]
        finally:
            db.close()
    try:
        from src.agent.graph import run_diagnosis
        from src.schemas import DiagnosisRequest

        result = run_diagnosis(
            DiagnosisRequest(fault_description=body.description, robot_model=robot_model)
        )
        return {**result, "notice": "现有知识库含合成样例，诊断必须人工复核，不能直接用于现场操作"}
    except Exception as exc:
        logger.exception("Diagnosis failed")
        raise HTTPException(502, "诊断服务暂不可用，现场记录已保留，请稍后重试") from exc


app.mount("/static", StaticFiles(directory=str(FRONTEND)), name="frontend")


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")
