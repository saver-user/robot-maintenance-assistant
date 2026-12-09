"""Factory TPM preventive maintenance, spare parts inventory & operations dashboard."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PartCreateRequest(StrictModel):
    sku: str = Field(pattern=r"^[A-Za-z0-9_-]{2,40}$")
    name: str = Field(min_length=1, max_length=120)
    spec: str = Field(default="", max_length=200)
    category: str = Field(default="通用", max_length=40)
    compatible_models: str = Field(default="generic-six-axis", max_length=240)
    stock_qty: int = Field(default=0, ge=0, le=100000)
    min_stock: int = Field(default=2, ge=0, le=10000)
    unit: str = Field(default="件", min_length=1, max_length=20)
    location: str = Field(default="", max_length=80)
    unit_cost: float = Field(default=0.0, ge=0.0, le=1000000.0)


class PartRestockRequest(StrictModel):
    delta: int = Field(ge=1, le=10000)
    note: str = Field(default="", max_length=400)


class PartUsageRequest(StrictModel):
    sku: str = Field(min_length=1, max_length=40)
    qty: int = Field(ge=1, le=1000)
    operator_name: str = Field(default="现场维修员", min_length=1, max_length=80)
    note: str = Field(default="", max_length=500)


class PMPlanCreateRequest(StrictModel):
    device_id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=2, max_length=160)
    cycle_days: int = Field(ge=1, le=1825)
    checklist_items: list[str] = Field(default_factory=list, max_length=20)
    next_due_at: str | None = Field(default=None, max_length=64)


class PMExecuteRequest(StrictModel):
    inspector: str = Field(min_length=1, max_length=80)
    result: Literal["normal", "abnormal"]
    findings: str = Field(default="", max_length=2000)
    create_order: StrictBool = True
    priority: Literal["P0-停线", "P1-一般", "P2-隐患"] = "P1-一般"


def ensure_operations_tables(db, now_fn):
    """Create spare parts and TPM preventive maintenance tables with realistic demo seeds."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS spare_parts (
            sku TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            spec TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '通用',
            compatible_models TEXT NOT NULL DEFAULT 'generic-six-axis',
            stock_qty INTEGER NOT NULL DEFAULT 0,
            min_stock INTEGER NOT NULL DEFAULT 2,
            unit TEXT NOT NULL DEFAULT '件',
            location TEXT NOT NULL DEFAULT '',
            unit_cost REAL NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS part_usages (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            sku TEXT NOT NULL REFERENCES spare_parts(sku),
            qty INTEGER NOT NULL CHECK(qty > 0),
            operator_name TEXT NOT NULL DEFAULT '现场维修员',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pm_plans (
            id TEXT PRIMARY KEY,
            device_id TEXT NOT NULL REFERENCES devices(id),
            title TEXT NOT NULL,
            cycle_days INTEGER NOT NULL CHECK(cycle_days >= 1),
            checklist_items TEXT NOT NULL DEFAULT '[]',
            next_due_at TEXT NOT NULL,
            last_done_at TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pm_executions (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES pm_plans(id),
            device_id TEXT NOT NULL REFERENCES devices(id),
            inspector TEXT NOT NULL,
            result TEXT NOT NULL,
            findings TEXT NOT NULL DEFAULT '',
            generated_order_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    ts = now_fn()
    if not db.execute("SELECT 1 FROM spare_parts LIMIT 1").fetchone():
        seed_parts = [
            (
                "SP-ENC-01",
                "编码器拖链信号线缆",
                "高柔屏蔽 8 芯 / 6m",
                "电气",
                "generic-six-axis",
                1,
                2,
                "根",
                "A区-02架-03位",
                680.0,
                ts,
            ),
            (
                "SP-BAT-01",
                "控制器绝对编码器备份电池组",
                "3.6V 锂亚电池包",
                "传感器",
                "generic-six-axis",
                6,
                2,
                "组",
                "A区-01架-01位",
                220.0,
                ts,
            ),
            (
                "SP-FAN-01",
                "控制柜冷却风扇与防尘滤网套装",
                "24V DC 120mm + 滤棉",
                "机械",
                "generic-six-axis",
                5,
                2,
                "套",
                "B区-03架-02位",
                160.0,
                ts,
            ),
            (
                "SP-BRK-01",
                "关节伺服抱闸总成",
                "24V 失电制动 1-3轴通用",
                "机械",
                "generic-six-axis",
                2,
                1,
                "套",
                "C区-01架-04位",
                2400.0,
                ts,
            ),
            (
                "SP-RV-01",
                "3轴 RV 减速器总成",
                "精密摆线减速机（大修件）",
                "机械",
                "generic-six-axis",
                1,
                1,
                "台",
                "D区-重件库-01位",
                14800.0,
                ts,
            ),
        ]
        db.executemany(
            """INSERT OR IGNORE INTO spare_parts
            (sku, name, spec, category, compatible_models, stock_qty, min_stock,
             unit, location, unit_cost, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            seed_parts,
        )

    if (
        not db.execute("SELECT 1 FROM pm_plans LIMIT 1").fetchone()
        and db.execute("SELECT 1 FROM devices WHERE id='RB-014'").fetchone()
    ):
        now_dt = datetime.now(timezone.utc)
        seed_plans = [
            (
                "PM-DAILY-014",
                "RB-014",
                "每日外观与线缆拖链点检",
                1,
                json.dumps(
                    ["检查拖链线缆外皮无磨损压扁", "核对航空插头锁扣无松动", "听辨关节运行无异响"],
                    ensure_ascii=False,
                ),
                (now_dt - timedelta(hours=3)).isoformat(),
                None,
                1,
                ts,
            ),
            (
                "PM-QUARTER-014",
                "RB-014",
                "季度控制柜冷却风扇与滤网保养",
                90,
                json.dumps(
                    [
                        "清洗或更换风道防尘滤网",
                        "检查控制柜冷却风扇转速与异响",
                        "核对柜内散热风道畅通",
                    ],
                    ensure_ascii=False,
                ),
                (now_dt + timedelta(days=12)).isoformat(),
                None,
                1,
                ts,
            ),
            (
                "PM-SEMI-014",
                "RB-014",
                "半年控制器电池与抱闸保持力矩检查",
                180,
                json.dumps(
                    ["检测控制器备份电池电压", "停机核查各轴抱闸间隙与立姿下滑情况"],
                    ensure_ascii=False,
                ),
                (now_dt + timedelta(days=45)).isoformat(),
                None,
                1,
                ts,
            ),
        ]
        db.executemany(
            """INSERT OR IGNORE INTO pm_plans
            (id, device_id, title, cycle_days, checklist_items, next_due_at,
             last_done_at, active, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            seed_plans,
        )


def _format_part(row) -> dict:
    item = dict(row)
    item["is_low_stock"] = item["stock_qty"] <= item["min_stock"]
    return item


def _format_plan(row) -> dict:
    item = dict(row)
    item["checklist_items"] = json.loads(item["checklist_items"] or "[]")
    item["active"] = bool(item["active"])
    try:
        due = datetime.fromisoformat(item["next_due_at"])
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        delta_days = (due - datetime.now(timezone.utc)).total_seconds() / 86400.0
        item["is_overdue"] = delta_days < 0
        item["days_remaining"] = round(delta_days, 1)
    except ValueError:
        item["is_overdue"] = False
        item["days_remaining"] = None
    return item


def recommend_parts_for_device(db, device_id: str, keywords: str = "") -> list[dict]:
    """Find compatible spare parts for a device, prioritizing items matching fault keywords."""
    dev = db.execute("SELECT model FROM devices WHERE id=?", (device_id,)).fetchone()
    model = (dev["model"] if dev else "generic-six-axis").lower()
    rows = db.execute("SELECT * FROM spare_parts ORDER BY sku").fetchall()
    kw = (keywords or "").lower()
    scored = []
    for row in rows:
        item = _format_part(row)
        compat = item["compatible_models"].lower()
        if model not in compat and "generic-six-axis" not in compat and "*" not in compat:
            continue
        score = 1
        if any(token in kw for token in (item["category"].lower(), item["name"].lower()[:4])):
            score += 3
        if "线缆" in kw or "通讯" in kw or "e2001" in kw or "编码器" in kw:
            if "编码器" in item["name"] or "线缆" in item["name"]:
                score += 5
                if "e2001" in kw and "线缆" in item["name"]:
                    score += 20
        if "过温" in kw or "风扇" in kw or "滤网" in kw or "e1001" in kw:
            if "风扇" in item["name"] or "滤网" in item["name"]:
                score += 5
                if "e1001" in kw:
                    score += 8
        if "电池" in kw or "e4001" in kw:
            if "电池" in item["name"]:
                score += 5
                if "e4001" in kw:
                    score += 8
        if "抱闸" in kw or "下滑" in kw:
            if "抱闸" in item["name"]:
                score += 5
        if "异响" in kw or "减速器" in kw or "e1003" in kw:
            if "减速器" in item["name"]:
                score += 5
        scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["sku"]))
    return [item for _, item in scored[:4]]


def build_dashboard_summary(db) -> dict:
    from src.workbench.factory import enrich_orders, list_devices

    devices = list_devices(db)
    orders = enrich_orders(db)
    open_orders = [o for o in orders if o["status"] != "已关闭"]
    p0_open = [o for o in open_orders if (o.get("priority") or "").startswith("P0")]
    closed_orders = [o for o in orders if o["status"] == "已关闭"]
    mttr_values = [
        o["downtime_minutes"] for o in closed_orders if o.get("downtime_minutes") is not None
    ]
    avg_mttr = round(sum(mttr_values) / len(mttr_values), 1) if mttr_values else None
    reopen_count = sum(1 for o in orders if o.get("reopened_from"))

    parts = [_format_part(r) for r in db.execute("SELECT * FROM spare_parts").fetchall()]
    low_stock = [p for p in parts if p["is_low_stock"]]

    plans = [
        _format_plan(r)
        for r in db.execute("SELECT * FROM pm_plans WHERE active=1").fetchall()
    ]
    overdue_plans = [p for p in plans if p["is_overdue"]]

    return {
        "total_devices": len(devices),
        "down_devices": sum(1 for d in devices if d.get("status") == "停机报修中"),
        "total_orders": len(orders),
        "open_orders": len(open_orders),
        "p0_open_orders": len(p0_open),
        "closed_orders": len(closed_orders),
        "avg_mttr_minutes": avg_mttr,
        "reopen_count": reopen_count,
        "total_parts": len(parts),
        "low_stock_count": len(low_stock),
        "low_stock_parts": [
            {
                "sku": p["sku"],
                "name": p["name"],
                "stock_qty": p["stock_qty"],
                "min_stock": p["min_stock"],
            }
            for p in low_stock
        ],
        "total_pm_plans": len(plans),
        "overdue_pm_count": len(overdue_plans),
        "overdue_pm_plans": [
            {"id": p["id"], "device_id": p["device_id"], "title": p["title"]}
            for p in overdue_plans
        ],
    }


def build_operations_router(connection, now_fn) -> APIRouter:
    router = APIRouter(tags=["备件台账与TPM点检保养"])

    @router.get("/api/dashboard/summary")
    def dashboard_summary():
        db = connection()
        try:
            return build_dashboard_summary(db)
        finally:
            db.close()

    @router.get("/api/parts")
    def list_parts(
        model: str | None = Query(default=None),
        low_stock_only: bool = Query(default=False),
    ):
        db = connection()
        try:
            rows = db.execute("SELECT * FROM spare_parts ORDER BY sku").fetchall()
            parts = [_format_part(r) for r in rows]
            if model:
                m = model.strip().lower()
                parts = [
                    p
                    for p in parts
                    if m in p["compatible_models"].lower() or "*" in p["compatible_models"]
                ]
            if low_stock_only:
                parts = [p for p in parts if p["is_low_stock"]]
            return {"parts": parts}
        finally:
            db.close()

    @router.post("/api/parts", status_code=201)
    def create_part(body: PartCreateRequest):
        db = connection()
        try:
            if db.execute("SELECT 1 FROM spare_parts WHERE sku=?", (body.sku,)).fetchone():
                raise HTTPException(409, f"备件编码 {body.sku} 已存在")
            ts = now_fn()
            with db:
                db.execute(
                    """INSERT INTO spare_parts
                    (sku, name, spec, category, compatible_models, stock_qty, min_stock,
                     unit, location, unit_cost, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        body.sku,
                        body.name.strip(),
                        body.spec.strip(),
                        body.category.strip(),
                        body.compatible_models.strip(),
                        body.stock_qty,
                        body.min_stock,
                        body.unit.strip(),
                        body.location.strip(),
                        body.unit_cost,
                        ts,
                    ),
                )
            row = db.execute("SELECT * FROM spare_parts WHERE sku=?", (body.sku,)).fetchone()
            return _format_part(row)
        finally:
            db.close()

    @router.post("/api/parts/{sku}/restock")
    def restock_part(sku: str, body: PartRestockRequest):
        db = connection()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM spare_parts WHERE sku=?", (sku,)).fetchone()
                if not row:
                    raise HTTPException(404, "备件不存在")
                new_qty = row["stock_qty"] + body.delta
                db.execute(
                    "UPDATE spare_parts SET stock_qty=?, updated_at=? WHERE sku=?",
                    (new_qty, now_fn(), sku),
                )
            updated = db.execute("SELECT * FROM spare_parts WHERE sku=?", (sku,)).fetchone()
            return _format_part(updated)
        finally:
            db.close()

    @router.get("/api/orders/{order_id}/parts")
    def list_order_parts(order_id: str):
        db = connection()
        try:
            if not db.execute("SELECT 1 FROM orders WHERE id=?", (order_id,)).fetchone():
                raise HTTPException(404, "工单不存在")
            rows = db.execute(
                """
                SELECT u.*, p.name AS part_name, p.unit, p.unit_cost, p.location
                FROM part_usages u
                JOIN spare_parts p ON p.sku = u.sku
                WHERE u.order_id=?
                ORDER BY u.created_at DESC, u.rowid DESC
                """,
                (order_id,),
            ).fetchall()
            usages = [dict(r) for r in rows]
            total_cost = round(sum(u["qty"] * float(u["unit_cost"] or 0) for u in usages), 2)
            return {"order_id": order_id, "usages": usages, "total_cost": total_cost}
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/parts", status_code=201)
    def consume_part(order_id: str, body: PartUsageRequest):
        db = connection()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                order = db.execute("SELECT status FROM orders WHERE id=?", (order_id,)).fetchone()
                if not order:
                    raise HTTPException(404, "工单不存在")
                if order["status"] == "已关闭":
                    raise HTTPException(409, "已关闭工单不可再领用备件")
                part = db.execute("SELECT * FROM spare_parts WHERE sku=?", (body.sku,)).fetchone()
                if not part:
                    raise HTTPException(404, f"备件 {body.sku} 不存在")
                if part["stock_qty"] < body.qty:
                    raise HTTPException(
                        409,
                        (
                            f"备件 {part['name']} 库存不足：当前仅剩 "
                            f"{part['stock_qty']} {part['unit']}"
                        ),
                    )
                ts = now_fn()
                usage_id = uuid.uuid4().hex
                remaining = part["stock_qty"] - body.qty
                db.execute(
                    "UPDATE spare_parts SET stock_qty=?, updated_at=? WHERE sku=?",
                    (remaining, ts, body.sku),
                )
                db.execute(
                    """INSERT INTO part_usages
                    (id, order_id, sku, qty, operator_name, note, created_at)
                    VALUES (?,?,?,?,?,?,?)""",
                    (
                        usage_id,
                        order_id,
                        body.sku,
                        body.qty,
                        body.operator_name.strip(),
                        body.note.strip(),
                        ts,
                    ),
                )
            return {
                "id": usage_id,
                "order_id": order_id,
                "sku": body.sku,
                "part_name": part["name"],
                "qty": body.qty,
                "remaining_stock": remaining,
                "is_low_stock": remaining <= part["min_stock"],
                "created_at": ts,
            }
        finally:
            db.close()

    @router.get("/api/pm/plans")
    def list_pm_plans(device_id: str | None = Query(default=None)):
        db = connection()
        try:
            if device_id:
                rows = db.execute(
                    "SELECT * FROM pm_plans WHERE active=1 AND device_id=? ORDER BY next_due_at",
                    (device_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM pm_plans WHERE active=1 ORDER BY next_due_at"
                ).fetchall()
            return {"plans": [_format_plan(r) for r in rows]}
        finally:
            db.close()

    @router.post("/api/pm/plans", status_code=201)
    def create_pm_plan(body: PMPlanCreateRequest):
        db = connection()
        try:
            if not db.execute("SELECT 1 FROM devices WHERE id=?", (body.device_id,)).fetchone():
                raise HTTPException(404, f"设备 {body.device_id} 不存在")
            plan_id = "PM-" + uuid.uuid4().hex[:8].upper()
            ts = now_fn()
            next_due = body.next_due_at or (
                datetime.now(timezone.utc) + timedelta(days=body.cycle_days)
            ).isoformat()
            clean_items = [x.strip() for x in body.checklist_items if x.strip()]
            with db:
                db.execute(
                    """INSERT INTO pm_plans
                    (id, device_id, title, cycle_days, checklist_items, next_due_at,
                     last_done_at, active, created_at)
                    VALUES (?,?,?,?,?,?,NULL,1,?)""",
                    (
                        plan_id,
                        body.device_id,
                        body.title.strip(),
                        body.cycle_days,
                        json.dumps(clean_items, ensure_ascii=False),
                        next_due,
                        ts,
                    ),
                )
            row = db.execute("SELECT * FROM pm_plans WHERE id=?", (plan_id,)).fetchone()
            return _format_plan(row)
        finally:
            db.close()

    @router.post("/api/pm/plans/{plan_id}/execute", status_code=201)
    def execute_pm_plan(plan_id: str, body: PMExecuteRequest):
        if body.result == "abnormal" and not body.findings.strip():
            raise HTTPException(422, "点检发现异常时，请填写具体异常描述")
        db = connection()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                plan = db.execute(
                    "SELECT * FROM pm_plans WHERE id=? AND active=1", (plan_id,)
                ).fetchone()
                if not plan:
                    raise HTTPException(404, "点检保养计划不存在")
                ts = now_fn()
                exec_id = uuid.uuid4().hex
                generated_order_id = ""
                if body.result == "abnormal" and body.create_order:
                    date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
                    generated_order_id = f"WO-{date_part}-{uuid.uuid4().hex[:6].upper()}"
                    desc = f"[TPM点检异常 · {plan['title']}] {body.findings.strip()}"
                    db.execute(
                        "INSERT INTO orders VALUES (?,?,?,?,?,?)",
                        (
                            generated_order_id,
                            plan["device_id"],
                            desc,
                            "待排查",
                            "待分派",
                            ts,
                        ),
                    )
                    db.execute(
                        """INSERT INTO order_details
                        (order_id, priority, alarm_code, fault_category, reporter,
                         downtime_started_at, updated_at)
                        VALUES (?,?,?,?,?,?,?)""",
                        (
                            generated_order_id,
                            body.priority,
                            "",
                            "点检发现",
                            f"TPM点检({body.inspector.strip()})",
                            ts,
                            ts,
                        ),
                    )
                    if body.priority == "P0-停线":
                        db.execute(
                            "UPDATE devices SET status='停机报修中' WHERE id=?",
                            (plan["device_id"],),
                        )

                next_due = (
                    datetime.now(timezone.utc) + timedelta(days=int(plan["cycle_days"]))
                ).isoformat()
                db.execute(
                    "UPDATE pm_plans SET last_done_at=?, next_due_at=? WHERE id=?",
                    (ts, next_due, plan_id),
                )
                db.execute(
                    "UPDATE devices SET last_maintenance_at=? WHERE id=?",
                    (ts, plan["device_id"]),
                )
                db.execute(
                    """INSERT INTO pm_executions
                    (id, plan_id, device_id, inspector, result, findings,
                     generated_order_id, created_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        exec_id,
                        plan_id,
                        plan["device_id"],
                        body.inspector.strip(),
                        body.result,
                        body.findings.strip(),
                        generated_order_id,
                        ts,
                    ),
                )
            return {
                "id": exec_id,
                "plan_id": plan_id,
                "device_id": plan["device_id"],
                "result": body.result,
                "generated_order_id": generated_order_id,
                "next_due_at": next_due,
                "created_at": ts,
            }
        finally:
            db.close()

    @router.get("/api/pm/executions")
    def list_pm_executions(limit: int = Query(default=30, ge=1, le=200)):
        db = connection()
        try:
            rows = db.execute(
                """
                SELECT e.*, p.title AS plan_title
                FROM pm_executions e
                JOIN pm_plans p ON p.id = e.plan_id
                ORDER BY e.created_at DESC, e.rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return {"executions": [dict(r) for r in rows]}
        finally:
            db.close()

    return router
