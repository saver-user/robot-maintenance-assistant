"""Knowledge lifecycle governance: case review, publish, withdrawal and document upload."""

from __future__ import annotations

import io
import json
import re
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from src.agent.tools import reset_retriever_cache

MAX_DOC_UPLOAD = 10 * 1024 * 1024
ALLOWED_DOC_EXTS = {".md", ".txt", ".pdf"}
SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff._-]+")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseCreateRequest(StrictModel):
    order_id: str | None = Field(default=None, max_length=80)
    title: str = Field(default="", max_length=200)
    robot_model: str = Field(default="generic-six-axis", max_length=80)
    controller: str = Field(default="", max_length=80)
    alarm_code: str = Field(default="", max_length=40)
    symptom: str = Field(default="", max_length=2000)
    actual_cause: str = Field(default="", max_length=1000)
    resolution: str = Field(default="", max_length=2000)
    spare_parts: str = Field(default="", max_length=500)
    author: str = Field(default="现场维修员", min_length=1, max_length=80)


class CaseReviewRequest(StrictModel):
    reviewer: str = Field(min_length=1, max_length=80)
    review_note: str = Field(default="", max_length=1000)


def ensure_knowledge_tables(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS knowledge_cases (
            id TEXT PRIMARY KEY,
            order_id TEXT REFERENCES orders(id),
            title TEXT NOT NULL,
            robot_model TEXT NOT NULL DEFAULT 'generic-six-axis',
            controller TEXT NOT NULL DEFAULT '',
            alarm_code TEXT NOT NULL DEFAULT '',
            symptom TEXT NOT NULL,
            actual_cause TEXT NOT NULL,
            resolution TEXT NOT NULL,
            spare_parts TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            version INTEGER NOT NULL DEFAULT 1,
            author TEXT NOT NULL DEFAULT '现场维修员',
            reviewer TEXT NOT NULL DEFAULT '',
            review_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            published_at TEXT,
            withdrawn_at TEXT
        );
    """)


def _inspect_doc_file(path: Path, *, synthetic: bool) -> dict | None:
    ext = path.suffix.lower()
    if ext not in {".md", ".txt", ".json", ".pdf"}:
        return None
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            page_count = len(reader.pages)
            first_text = (reader.pages[0].extract_text() or "").strip() if page_count else ""
            return {
                "name": path.name,
                "count": page_count,
                "unit": "页",
                "synthetic": synthetic,
                "doc_type": "pdf",
                "excerpt": first_text[:1800] or "（PDF 扫描件或无提取文本，建议 OCR 后再入库）",
            }
        except Exception:  # noqa: BLE001
            return {
                "name": path.name,
                "count": None,
                "synthetic": synthetic,
                "doc_type": "pdf",
                "excerpt": "（PDF 文件暂无法解析预览）",
            }
    text = path.read_text(encoding="utf-8", errors="replace")
    count = None
    if ext == ".json":
        try:
            parsed = json.loads(text)
            count = len(parsed) if isinstance(parsed, list) else None
        except json.JSONDecodeError:
            count = None
    return {
        "name": path.name,
        "count": count,
        "synthetic": synthetic,
        "doc_type": ext.lstrip("."),
        "excerpt": text[:1800],
    }


def _sanitize_filename(original: str) -> str:
    base = Path(original or "document.txt").name
    stem = SAFE_NAME_RE.sub("_", Path(base).stem).strip("._") or "doc"
    ext = Path(base).suffix.lower()
    return f"{stem[:60]}{ext}"


def build_knowledge_router(connection, now_fn, runtime_getter, knowledge_dir_getter) -> APIRouter:
    router = APIRouter(prefix="/api/knowledge", tags=["知识生命周期与案例审核"])

    @router.get("")
    def list_knowledge(case_status: str | None = Query(default=None)):
        items = []
        base_dir = knowledge_dir_getter()
        if base_dir.is_dir():
            for fp in sorted(base_dir.iterdir()):
                if fp.is_file():
                    meta = _inspect_doc_file(fp, synthetic=True)
                    if meta:
                        items.append(meta)

        uploaded_items = []
        uploaded_dir = runtime_getter() / "knowledge_docs"
        if uploaded_dir.is_dir():
            for fp in sorted(uploaded_dir.iterdir()):
                if fp.is_file():
                    meta = _inspect_doc_file(fp, synthetic=False)
                    if meta:
                        uploaded_items.append(meta)

        db = connection()
        try:
            if case_status:
                rows = db.execute(
                    "SELECT * FROM knowledge_cases WHERE status=? ORDER BY created_at DESC",
                    (case_status,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM knowledge_cases ORDER BY created_at DESC"
                ).fetchall()
            all_counts = {
                r["status"]: r["cnt"]
                for r in db.execute(
                    "SELECT status, COUNT(*) AS cnt FROM knowledge_cases GROUP BY status"
                ).fetchall()
            }
            cases = [dict(r) for r in rows]
        finally:
            db.close()

        return {
            "items": [*items, *uploaded_items],
            "uploaded_count": len(uploaded_items),
            "cases": cases,
            "summary": {
                "base_docs": len(items),
                "uploaded_docs": len(uploaded_items),
                "draft_cases": all_counts.get("draft", 0),
                "published_cases": all_counts.get("published", 0),
                "withdrawn_cases": all_counts.get("withdrawn", 0),
            },
            "notice": "基础目录含合成示例知识；仅经工程师审核发布的经验案例与授权文档进入正式检索",
        }

    @router.post("/cases", status_code=201)
    def create_case_draft(body: CaseCreateRequest):
        db = connection()
        try:
            title = body.title.strip()
            robot_model = body.robot_model.strip() or "generic-six-axis"
            controller = body.controller.strip()
            alarm_code = body.alarm_code.strip().upper()
            symptom = body.symptom.strip()
            actual_cause = body.actual_cause.strip()
            resolution = body.resolution.strip()
            spare_parts = body.spare_parts.strip()

            if body.order_id:
                order = db.execute(
                    "SELECT * FROM orders WHERE id=?", (body.order_id,)
                ).fetchone()
                if not order:
                    raise HTTPException(404, "来源工单不存在")
                if order["status"] != "已关闭":
                    raise HTTPException(
                        409, "仅已完成试机验证并关闭的工单可沉淀为经验案例草稿"
                    )
                detail = db.execute(
                    "SELECT * FROM order_details WHERE order_id=?", (body.order_id,)
                ).fetchone()
                device = db.execute(
                    "SELECT model, controller FROM devices WHERE id=?", (order["device"],)
                ).fetchone()
                used_parts = db.execute(
                    """SELECT p.name, u.qty, p.unit FROM part_usages u
                    JOIN spare_parts p ON p.sku = u.sku WHERE u.order_id=?""",
                    (body.order_id,),
                ).fetchall()
                if device:
                    robot_model = device["model"] or robot_model
                    controller = controller or (device["controller"] or "")
                if detail:
                    alarm_code = alarm_code or (detail["alarm_code"] or "")
                    actual_cause = actual_cause or (detail["actual_cause"] or "")
                    resolution = resolution or (detail["repair_actions"] or "")
                symptom = symptom or order["description"]
                if not spare_parts and used_parts:
                    spare_parts = "、".join(
                        f"{p['name']}×{p['qty']}{p['unit']}" for p in used_parts
                    )
                if not title:
                    code_prefix = f"{alarm_code} · " if alarm_code else ""
                    title = f"{code_prefix}{order['device']} 维修复盘案例"

            if not title or not symptom or not actual_cause or not resolution:
                raise HTTPException(
                    422, "案例草稿必须包含标题、故障现象、确认根因与验证措施"
                )

            case_id = "CASE-" + uuid.uuid4().hex[:8].upper()
            ts = now_fn()
            with db:
                db.execute(
                    """INSERT INTO knowledge_cases
                    (id, order_id, title, robot_model, controller, alarm_code, symptom,
                     actual_cause, resolution, spare_parts, status, version, author, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,'draft',1,?,?)""",
                    (
                        case_id,
                        body.order_id,
                        title,
                        robot_model,
                        controller,
                        alarm_code,
                        symptom,
                        actual_cause,
                        resolution,
                        spare_parts,
                        body.author.strip(),
                        ts,
                    ),
                )
            row = db.execute("SELECT * FROM knowledge_cases WHERE id=?", (case_id,)).fetchone()
            return dict(row)
        finally:
            db.close()

    @router.post("/cases/{case_id}/publish")
    def publish_case(case_id: str, body: CaseReviewRequest):
        db = connection()
        try:
            with db:
                row = db.execute(
                    "SELECT * FROM knowledge_cases WHERE id=?", (case_id,)
                ).fetchone()
                if not row:
                    raise HTTPException(404, "经验案例不存在")
                if row["status"] == "published":
                    raise HTTPException(409, "该案例已处于发布生效状态")
                next_ver = int(row["version"]) + (1 if row["status"] == "withdrawn" else 0)
                ts = now_fn()
                db.execute(
                    """UPDATE knowledge_cases
                    SET status='published', version=?, reviewer=?, review_note=?,
                        published_at=?, withdrawn_at=NULL
                    WHERE id=?""",
                    (next_ver, body.reviewer.strip(), body.review_note.strip(), ts, case_id),
                )
            reset_retriever_cache()
            updated = db.execute("SELECT * FROM knowledge_cases WHERE id=?", (case_id,)).fetchone()
            return dict(updated)
        finally:
            db.close()

    @router.post("/cases/{case_id}/withdraw")
    def withdraw_case(case_id: str, body: CaseReviewRequest):
        db = connection()
        try:
            with db:
                row = db.execute(
                    "SELECT * FROM knowledge_cases WHERE id=?", (case_id,)
                ).fetchone()
                if not row:
                    raise HTTPException(404, "经验案例不存在")
                if row["status"] != "published":
                    raise HTTPException(409, "仅已发布的案例可执行撤回")
                ts = now_fn()
                db.execute(
                    """UPDATE knowledge_cases
                    SET status='withdrawn', reviewer=?, review_note=?, withdrawn_at=?
                    WHERE id=?""",
                    (body.reviewer.strip(), body.review_note.strip(), ts, case_id),
                )
            reset_retriever_cache()
            updated = db.execute("SELECT * FROM knowledge_cases WHERE id=?", (case_id,)).fetchone()
            return dict(updated)
        finally:
            db.close()

    @router.post("/upload", status_code=201)
    def upload_knowledge_doc(file: Annotated[UploadFile, File()]):
        filename = _sanitize_filename(file.filename or "")
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_DOC_EXTS:
            raise HTTPException(415, "仅支持上传 Markdown (.md)、纯文本 (.txt) 或 PDF (.pdf) 手册")
        data = file.file.read(MAX_DOC_UPLOAD + 1)
        if not data:
            raise HTTPException(422, "上传文件不能为空")
        if len(data) > MAX_DOC_UPLOAD:
            raise HTTPException(413, "单个文档不能超过 10 MB")

        pages = None
        if ext == ".pdf":
            try:
                from pypdf import PdfReader

                reader = PdfReader(io.BytesIO(data))
                pages = len(reader.pages)
                if pages < 1:
                    raise ValueError("PDF 页面为空")
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(422, "PDF 文件损坏或无法解析，请核对后重传") from exc
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise HTTPException(422, "文本/Markdown 文件必须使用 UTF-8 编码") from exc
            if not text.strip():
                raise HTTPException(422, "文档内容不能为空")

        target_dir = runtime_getter() / "knowledge_docs"
        target_dir.mkdir(parents=True, exist_ok=True)
        unique_name = f"{Path(filename).stem}-{uuid.uuid4().hex[:6]}{ext}"
        dest = (target_dir / unique_name).resolve()
        if dest.parent != target_dir.resolve():
            raise HTTPException(400, "非法文件名")
        dest.write_bytes(data)
        reset_retriever_cache()
        return {
            "saved": True,
            "name": unique_name,
            "pages": pages,
            "size_bytes": len(data),
            "synthetic": False,
        }

    return router
