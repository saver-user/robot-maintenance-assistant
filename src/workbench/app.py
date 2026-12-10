"""Local-first workbench. Synthetic records are deliberately labelled; no device control."""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import os
import sqlite3
import threading
import time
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

from src.config import model_capabilities
from src.workbench.agent import AgentService, build_agent_router
from src.workbench.factory import (
    build_factory_router,
    enrich_orders,
    ensure_factory_tables,
    list_devices,
)
from src.workbench.knowledge import build_knowledge_router, ensure_knowledge_tables
from src.workbench.operations import (
    build_dashboard_summary,
    build_operations_router,
    ensure_operations_tables,
)
from src.workbench.plc import PLCService, build_router
from src.workbench.security import install as install_security
from src.workbench.vision import (
    build_vision_router,
    enrich_detection,
    ensure_vision_tables,
    inspect_model_capabilities,
)

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ.get("WORKBENCH_DATA_DIR", ROOT / "data" / "workbench"))
MODEL_PATH = Path(os.environ.get("YOLO_MODEL_PATH", ROOT / "data" / "models" / "yolo11n.pt"))
FRONTEND = ROOT / "frontend"
LOCK = threading.Lock()
_MODEL = None
_MODEL_FAILURE = False
MAX_UPLOAD = 10 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000
logger = logging.getLogger(__name__)

app = FastAPI(title="机维 · 工业机器人维修工作台", version="0.6.0")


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
    db.commit()
    return db


install_security(app, connection)

app.include_router(build_factory_router(connection, now))
app.include_router(build_vision_router(connection, now, lambda: RUNTIME, lambda: MODEL_PATH))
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
    installed = importlib.util.find_spec("ultralytics") is not None
    caps = inspect_model_capabilities(MODEL_PATH, _MODEL)
    return {
        "installed": installed,
        "weights_present": MODEL_PATH.is_file(),
        "ready": installed and MODEL_PATH.is_file() and not _MODEL_FAILURE,
        "loaded": _MODEL is not None,
        "model": MODEL_PATH.name,
        "scope": caps["scope"],
        "classes_note": "识别框分数不是故障概率；未检测到目标不代表设备正常",
        "model_kind": caps["model_kind"],
        "industrial_ready": caps["industrial_ready"],
        "loaded_class_count": caps["loaded_class_count"],
        "matched_industrial_classes": caps["matched_industrial_classes"],
        "defect_classes": caps["defect_classes"],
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
        "capabilities": model_capabilities(),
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


def predict(image, confidence):
    global _MODEL, _MODEL_FAILURE
    if not model_status()["ready"]:
        raise HTTPException(503, "YOLO 尚未就绪，请完成依赖和本地权重安装")
    with LOCK:
        if _MODEL is None:
            try:
                from ultralytics import YOLO

                _MODEL = YOLO(str(MODEL_PATH), task="detect")
            except Exception as exc:
                _MODEL_FAILURE = True
                logger.exception("YOLO model loading failed")
                raise HTTPException(503, "YOLO 权重加载失败，请查看本地服务日志") from exc
        started = time.perf_counter()
        try:
            result = _MODEL.predict(
                source=image, conf=confidence, imgsz=640, device="cpu", verbose=False
            )[0]
            detections = []
            for box in result.boxes:
                class_id = int(box.cls.item())
                detections.append(
                    enrich_detection(
                        {
                            "class_id": class_id,
                            "label": str(result.names[class_id]),
                            "score": round(float(box.conf.item()), 4),
                            "bbox": [round(float(v), 5) for v in box.xyxyn[0].tolist()],
                        }
                    )
                )
        except Exception as exc:
            logger.exception("YOLO inference failed")
            raise HTTPException(503, "YOLO 推理未完成，请稍后重试或查看本地日志") from exc
    return detections, round((time.perf_counter() - started) * 1000)


@app.post("/api/vision/detect")
def detect(
    file: Annotated[UploadFile, File()],
    confidence: Annotated[float, Query(ge=0.05, le=0.95)] = 0.3,
    synthetic: Annotated[bool, Form()] = False,
    capture_source: Annotated[Literal["upload", "camera"], Form()] = "upload",
    captured_at: Annotated[AwareDatetime | None, Form()] = None,
    camera_label: Annotated[str, Form(max_length=200)] = "",
):
    if capture_source == "camera" and (synthetic or captured_at is None):
        raise HTTPException(422, "摄像头照片需要有效拍摄时间，且不能标记为合成图")
    data = file.file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "图片不能超过 10 MB")
    if not data:
        raise HTTPException(422, "请选择图片")
    image = decode_image(data)
    detections, elapsed = predict(image, confidence)
    image.thumbnail((2000, 2000))
    RUNTIME.mkdir(parents=True, exist_ok=True)
    uploads = RUNTIME / "uploads"
    uploads.mkdir(exist_ok=True)
    evidence_id = uuid.uuid4().hex
    filename = evidence_id + ".jpg"
    image.save(uploads / filename, "JPEG", quality=90)
    status_meta = model_status()
    payload = {
        "id": evidence_id,
        "mode": "yolo",
        "model_kind": status_meta["model_kind"],
        "industrial_ready": status_meta["industrial_ready"],
        "synthetic": synthetic,
        "capture": {
            "source": "demo" if synthetic else capture_source,
            "captured_at": captured_at.isoformat() if capture_source == "camera" else None,
            "device_label": camera_label.strip() if capture_source == "camera" else None,
        },
        "model": MODEL_PATH.name,
        "width": image.width,
        "height": image.height,
        "threshold": confidence,
        "detections": detections,
        "manual_annotations": [],
        "elapsed_ms": elapsed,
        "image_url": "/api/evidence/" + evidence_id + "/image",
        "notice": (
            "工业缺陷专用权重推理结果，仍须结合人工核对与现场实测；无检出不代表无内部故障"
            if status_meta["industrial_ready"]
            else "通用 COCO 模型输出，不能识别机械/电气故障；请手工框选缺陷或切换工业微调权重"
        ),
    }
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
        "model": "固定演示标注 · 未运行 YOLO",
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
