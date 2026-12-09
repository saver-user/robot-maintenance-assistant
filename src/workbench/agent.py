"""Persistent, inspectable multimodal jobs; execution delegates to guarded PLC tools."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from src.agent.multimodal import workflow
from src.workbench.plc import ExecuteRequest


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    order_id: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=3, max_length=6000)
    expected_plc_revision: int = Field(ge=1)
    evidence_ids: list[str] = Field(default_factory=list, max_length=8)
    include_order_images: StrictBool = True
    gate_state: Literal["unknown", "open", "closed"] = "unknown"
    mode: Literal["local", "model"] = "local"
    send_images: StrictBool = False


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class AgentService:
    def __init__(self, connection, now, plc, uploads):
        self.connection, self.now, self.plc, self.uploads = connection, now, plc, uploads

    def connect(self):
        db = self.connection()
        db.executescript("""
            CREATE TABLE IF NOT EXISTS agent_runs (
                id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                order_id TEXT NOT NULL REFERENCES orders(id), payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """)
        return db

    def save(self, job):
        db = self.connect()
        try:
            with db:
                db.execute(
                    "UPDATE agent_runs SET payload=? WHERE id=?",
                    (json.dumps(job, ensure_ascii=False), job["id"]),
                )
        finally:
            db.close()

    def get(self, run_id):
        db = self.connect()
        try:
            row = db.execute("SELECT payload FROM agent_runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise HTTPException(404, "统一诊断记录不存在")
            job = json.loads(row[0])
        finally:
            db.close()
        if (
            job["status"] in {"queued", "running"}
            and (
                datetime.now(timezone.utc) - datetime.fromisoformat(job["created_at"])
            ).total_seconds()
            > 180
        ):
            job.update(status="failed", error="任务中断或超时，请重新运行；已有证据仍保留。")
            self.save(job)
        result = job.get("result")
        if result:
            # Reflect actions performed from the dedicated PLC page as well.
            db = self.plc.connect()
            try:
                row = db.execute(
                    "SELECT payload FROM plc_actions WHERE run_id=?",
                    (result["repair"]["plc_run_id"],),
                ).fetchone()
                if row:
                    result["repair"]["action"] = json.loads(row[0])
            finally:
                db.close()
        return job

    def collect(self, body, db=None):
        own_connection = db is None
        db = db if db is not None else self.connect()
        try:
            order = db.execute("SELECT * FROM orders WHERE id=?", (body.order_id,)).fetchone()
            if not order:
                raise HTTPException(404, "工单不存在")
            observations = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM observations WHERE order_id=? ORDER BY created_at,id",
                    (body.order_id,),
                )
                if not r["id"].startswith(("plc-", "agent-"))
            ][-50:]
            ids = set(body.evidence_ids)
            if body.include_order_images:
                ids.update(
                    r[0]
                    for r in db.execute(
                        "SELECT id FROM evidence WHERE order_id=? AND confirmed=1 "
                        "ORDER BY created_at DESC LIMIT 8",
                        (body.order_id,),
                    )
                )
            if len(ids) > 8:
                raise HTTPException(422, "每次最多纳入 8 张影像，请减少选择")
            images = []
            for eid in sorted(ids):
                row = db.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
                if not row:
                    raise HTTPException(404, "所选影像不存在")
                if row["order_id"] and row["order_id"] != body.order_id:
                    raise HTTPException(409, "不能读取其他工单的影像")
                images.append(
                    {
                        "id": eid,
                        "payload": json.loads(row["payload"]),
                        "confirmed": bool(row["confirmed"]),
                        "created_at": row["created_at"],
                    }
                )
            return {"order": dict(order), "observations": observations, "images": images}
        finally:
            if own_connection:
                db.close()

    def context(self, order_id: str = "WO-DEMO-014"):
        from src.config import model_capabilities

        body = RunRequest(
            request_id="context",
            order_id=order_id,
            description="context",
            expected_plc_revision=1,
            include_order_images=False,
        )
        context = self.collect(body)
        db = self.connect()
        try:
            context["images"] = [
                {
                    "id": r["id"],
                    "payload": json.loads(r["payload"]),
                    "confirmed": bool(r["confirmed"]),
                }
                for r in db.execute(
                    "SELECT * FROM evidence WHERE order_id=? ORDER BY created_at DESC LIMIT 8",
                    (order_id,),
                )
            ]
            context["history"] = [
                {
                    "id": r["id"],
                    "created_at": r["created_at"],
                    "status": json.loads(r["payload"])["status"],
                }
                for r in db.execute(
                    "SELECT * FROM agent_runs WHERE order_id=? ORDER BY rowid DESC LIMIT 10",
                    (order_id,),
                )
            ]
        finally:
            db.close()
        context.update(
            plc=self.plc.state(),
            capabilities=model_capabilities(),
        )
        return context

    def create(self, body: RunRequest, background_tasks: BackgroundTasks):
        if not body.description.strip() or (body.send_images and body.mode != "model"):
            raise HTTPException(422, "请填写现场描述；原图发送仅可在模型增强模式选择")
        request = body.model_dump()
        db = self.connect()
        try:
            row = db.execute(
                "SELECT payload FROM agent_runs WHERE request_id=?", (body.request_id,)
            ).fetchone()
            if row:
                existing = json.loads(row[0])
                if existing["request"] != request:
                    raise HTTPException(409, "重复请求标识对应不同内容")
                return self.get(existing["id"])
        finally:
            db.close()
        context = self.collect(body)
        self.plc.revision(self.plc.state()["plant"], body.expected_plc_revision)
        job = {
            "id": uuid.uuid4().hex,
            "request": request,
            "created_at": self.now(),
            "status": "queued",
            "events": [],
            "result": None,
            "context": {
                **context,
                "description": body.description,
                "plc_revision": body.expected_plc_revision,
                "gate_state": body.gate_state,
                "mode": body.mode,
                "send_images": body.send_images,
            },
            "context_digest": digest(context),
        }
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT payload FROM agent_runs WHERE request_id=?", (body.request_id,)
                ).fetchone()
                if row:
                    existing = json.loads(row[0])
                    if existing["request"] != request:
                        raise HTTPException(409, "重复请求标识对应不同内容")
                    return existing
                busy = db.execute(
                    "SELECT payload FROM agent_runs WHERE order_id=? ORDER BY rowid DESC LIMIT 1",
                    (body.order_id,),
                ).fetchone()
                if busy:
                    previous = json.loads(busy[0])
                    age = (
                        datetime.now(timezone.utc) - datetime.fromisoformat(previous["created_at"])
                    ).total_seconds()
                    if previous["status"] in {"queued", "running"} and age < 180:
                        raise HTTPException(409, "该工单已有统一诊断正在运行，请等待完成")
                db.execute(
                    "INSERT INTO agent_runs VALUES (?,?,?,?,?)",
                    (
                        job["id"],
                        body.request_id,
                        body.order_id,
                        json.dumps(job, ensure_ascii=False),
                        job["created_at"],
                    ),
                )
        finally:
            db.close()
        background_tasks.add_task(self.run, job)
        return job

    def image(self, evidence_id):
        db = self.connect()
        try:
            row = db.execute("SELECT filename FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        finally:
            db.close()
        if not row:
            raise ValueError("Missing image")
        folder = self.uploads().resolve()
        path = (folder / row[0]).resolve()
        if path.parent != folder:
            raise ValueError("Invalid image path")
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((1024, 1024))
            buf = io.BytesIO()
            image.save(buf, "JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()

    def run(self, job):
        job["status"] = "running"
        self.save(job)

        def emit(event):
            job["events"].append({**event, "at": self.now()})
            self.save(job)

        try:
            run_context = dict(job["context"])
            run_context["runtime_dir"] = str(self.uploads().parent)
            try:
                db = self.connect()
                try:
                    dev_row = db.execute(
                        "SELECT model FROM devices WHERE id=?",
                        (job["context"]["order"]["device"],),
                    ).fetchone()
                    if dev_row and dev_row["model"]:
                        run_context["robot_model"] = dev_row["model"]
                finally:
                    db.close()
            except Exception:  # noqa: BLE001
                pass
            state = workflow.run_workflow(run_context, self.plc, emit, self.image)
            result = state["result"]
            try:
                from src.workbench.operations import recommend_parts_for_device

                db = self.connect()
                try:
                    kw = job["context"]["description"] + " " + result.get("summary", "")
                    result["recommended_parts"] = recommend_parts_for_device(
                        db, job["context"]["order"]["device"], kw
                    )
                finally:
                    db.close()
            except Exception:  # noqa: BLE001
                result["recommended_parts"] = []
            job.update(
                status="completed",
                result=result,
                trace=state["trace"],
                completed_at=self.now(),
            )
        except HTTPException as exc:
            job.update(status="failed", error=str(exc.detail))
        except Exception as exc:
            job.update(
                status="failed",
                error="统一诊断未完成（" + type(exc).__name__ + "），请重新运行或检查本地日志。",
            )
        self.save(job)

    def execute(self, run_id: str, body: ExecuteRequest):
        job = self.get(run_id)
        if job["status"] != "completed" or not job["result"]["repair"]["allowed"]:
            raise HTTPException(409, "报告未完成或存在修复阻断项，请核对统一报告")

        def guard(db):
            if digest(self.collect(RunRequest(**job["request"]), db)) != job["context_digest"]:
                raise HTTPException(409, "影像、人工观察或工单已变化，请重新运行统一诊断")

        action = self.plc.execute_guarded(job["result"]["repair"]["plc_run_id"], body, guard)
        job["result"]["repair"]["action"] = action
        self.save(job)
        return job

    def rollback(self, run_id: str, body: ExecuteRequest):
        job = self.get(run_id)
        action = (job.get("result") or {}).get("repair", {}).get("action")
        if not action:
            raise HTTPException(409, "当前报告没有修复备份")
        job["result"]["repair"]["action"] = self.plc.rollback(action["id"], body)
        self.save(job)
        return job

    def attach(self, run_id: str):
        job = self.get(run_id)
        if job["status"] != "completed":
            raise HTTPException(409, "报告尚未完成")
        result = job["result"]
        text = "统一多模态诊断（PLC 软件仿真，需人工复核）：" + result["summary"]
        text += " 证据：" + "、".join(s["id"] for s in result["sources"])
        db = self.connect()
        try:
            with db:
                db.execute(
                    "INSERT OR IGNORE INTO observations VALUES (?,?,?,?)",
                    ("agent-" + run_id, job["request"]["order_id"], text[:2000], self.now()),
                )
        finally:
            db.close()
        return {"saved": True, "id": "agent-" + run_id}


def build_agent_router(service):
    router = APIRouter(prefix="/api/agent", tags=["统一多模态智能体"])
    router.add_api_route("/context", service.context, methods=["GET"])
    router.add_api_route("/runs", service.create, methods=["POST"], status_code=202)
    router.add_api_route("/runs/{run_id}", service.get, methods=["GET"])
    router.add_api_route("/runs/{run_id}/execute", service.execute, methods=["POST"])
    router.add_api_route("/runs/{run_id}/rollback", service.rollback, methods=["POST"])
    router.add_api_route("/runs/{run_id}/attach", service.attach, methods=["POST"])
    return router
