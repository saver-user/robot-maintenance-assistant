"""Factory operations domain: asset registry, work-order lifecycle, LOTO gates and checklists.

Designed to extend the workbench SQLite schema without breaking existing 6-column
`orders` inserts or legacy handoff/observation contracts.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

ROOT = Path(__file__).resolve().parents[2]
FAULT_CODE_PATTERN = re.compile(r"[EeWw]\d{3,4}")

ORDER_STATUSES = {"待排查", "处理中", "待复核", "已关闭"}
PRIORITIES = Literal["P0-停线", "P1-一般", "P2-隐患"]
WORK_TYPES = Literal["observe_only", "mechanical_loto", "electrical_live", "parameter_change"]
CHECK_CONCLUSIONS = Literal["confirmed", "excluded", "inconclusive"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DeviceCreateRequest(StrictModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{2,40}$")
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default="通用示范", min_length=1, max_length=80)
    model: str = Field(default="generic-six-axis", min_length=1, max_length=80)
    line: str = Field(min_length=1, max_length=120)
    controller: str = Field(min_length=1, max_length=80)
    firmware: str = Field(min_length=1, max_length=80)
    status: str = Field(default="运行中", min_length=1, max_length=60)
    runtime_hours: float = Field(default=0.0, ge=0.0, le=500000.0)


class DeviceUpdateRequest(StrictModel):
    status: str | None = Field(default=None, min_length=1, max_length=60)
    firmware: str | None = Field(default=None, min_length=1, max_length=80)
    runtime_hours: float | None = Field(default=None, ge=0.0, le=500000.0)
    line: str | None = Field(default=None, min_length=1, max_length=120)


class OrderCreateRequest(StrictModel):
    device: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=3, max_length=4000)
    priority: PRIORITIES = "P1-一般"
    alarm_code: str = Field(default="", max_length=40)
    fault_category: str = Field(default="待确认", max_length=40)
    reporter: str = Field(default="产线报修", min_length=1, max_length=80)
    assignee: str = Field(default="待分派", min_length=1, max_length=80)
    downtime_started_at: str | None = Field(default=None, max_length=64)


class OrderAcceptRequest(StrictModel):
    assignee: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=1000)


class SafetyCheckRequest(StrictModel):
    work_type: WORK_TYPES
    estop_verified: StrictBool = False
    power_locked: StrictBool = False
    zero_energy_verified: StrictBool = False
    fence_cleared: StrictBool = False
    ppe_checked: StrictBool = False
    live_work_permit: str = Field(default="", max_length=80)
    lock_tag_no: str = Field(default="", max_length=80)
    operator_name: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=1000)


class DiagnosticCheckRequest(StrictModel):
    step_title: str = Field(min_length=1, max_length=240)
    hypothesis: str = Field(default="", max_length=300)
    measured_value: str = Field(default="", max_length=120)
    unit: str = Field(default="", max_length=40)
    conclusion: CHECK_CONCLUSIONS
    note: str = Field(default="", max_length=1000)
    operator_name: str = Field(default="", max_length=80)


class OrderCloseRequest(StrictModel):
    actual_cause: str = Field(min_length=2, max_length=1000)
    repair_actions: str = Field(min_length=2, max_length=2000)
    verification_result: Literal["pass", "fail"]
    verification_note: str = Field(min_length=2, max_length=1000)
    loto_removed: StrictBool = False
    verified_by: str = Field(min_length=1, max_length=80)
    require_safety_check: StrictBool = True


class OrderReopenRequest(StrictModel):
    reason: str = Field(min_length=3, max_length=1000)
    reporter: str = Field(default="现场复发报修", min_length=1, max_length=80)
    priority: PRIORITIES = "P0-停线"


def ensure_factory_tables(db, now_fn):
    """Create normalized factory operation tables and seed default demo asset."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS devices (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            brand TEXT NOT NULL DEFAULT '通用示范',
            model TEXT NOT NULL DEFAULT 'generic-six-axis',
            line TEXT NOT NULL,
            controller TEXT NOT NULL,
            firmware TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '现场状态待确认',
            runtime_hours REAL NOT NULL DEFAULT 0,
            last_maintenance_at TEXT,
            synthetic INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS order_details (
            order_id TEXT PRIMARY KEY REFERENCES orders(id),
            priority TEXT NOT NULL DEFAULT 'P1-一般',
            alarm_code TEXT NOT NULL DEFAULT '',
            fault_category TEXT NOT NULL DEFAULT '待确认',
            reporter TEXT NOT NULL DEFAULT '',
            downtime_started_at TEXT,
            accepted_at TEXT,
            resolved_at TEXT,
            closed_at TEXT,
            actual_cause TEXT NOT NULL DEFAULT '',
            repair_actions TEXT NOT NULL DEFAULT '',
            verification_result TEXT NOT NULL DEFAULT '',
            verification_note TEXT NOT NULL DEFAULT '',
            verified_by TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            reopened_from TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS safety_checks (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            work_type TEXT NOT NULL,
            estop_verified INTEGER NOT NULL DEFAULT 0,
            power_locked INTEGER NOT NULL DEFAULT 0,
            zero_energy_verified INTEGER NOT NULL DEFAULT 0,
            fence_cleared INTEGER NOT NULL DEFAULT 0,
            ppe_checked INTEGER NOT NULL DEFAULT 0,
            live_work_permit TEXT NOT NULL DEFAULT '',
            lock_tag_no TEXT NOT NULL DEFAULT '',
            operator_name TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            passed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS handoff_logs (
            id TEXT PRIMARY KEY,
            request_id TEXT UNIQUE,
            order_id TEXT NOT NULL REFERENCES orders(id),
            shift TEXT NOT NULL DEFAULT '',
            from_assignee TEXT NOT NULL DEFAULT '',
            to_assignee TEXT NOT NULL,
            completed_work TEXT NOT NULL DEFAULT '',
            pending_items TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS diagnostic_checks (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id),
            step_title TEXT NOT NULL,
            hypothesis TEXT NOT NULL DEFAULT '',
            measured_value TEXT NOT NULL DEFAULT '',
            unit TEXT NOT NULL DEFAULT '',
            conclusion TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            operator_name TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
    """)
    if not db.execute("SELECT 1 FROM devices WHERE id='RB-014'").fetchone():
        db.execute(
            """INSERT OR IGNORE INTO devices
            (id, name, brand, model, line, controller, firmware, status, runtime_hours,
             last_maintenance_at, synthetic, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "RB-014",
                "六轴搬运机器人",
                "示范机型",
                "generic-six-axis",
                "装配一线 · 03 工位",
                "SIM-C6",
                "Demo 1.0",
                "现场状态待确认",
                1248.5,
                None,
                1,
                now_fn(),
            ),
        )
    if db.execute("SELECT 1 FROM orders WHERE id='WO-DEMO-014'").fetchone():
        db.execute(
            """INSERT OR IGNORE INTO order_details
            (order_id, priority, alarm_code, fault_category, reporter, downtime_started_at,
             updated_at)
            VALUES (?,?,?,?,?,?,?)""",
            (
                "WO-DEMO-014",
                "P1-一般",
                "E2001",
                "电气",
                "产线示范报修",
                now_fn(),
                now_fn(),
            ),
        )


def _compute_downtime_minutes(started_at: str | None, closed_at: str | None) -> int | None:
    if not started_at:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(closed_at) if closed_at else datetime.now(timezone.utc)
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        return max(0, round((end - start).total_seconds() / 60))
    except ValueError:
        return None


def list_devices(db) -> list[dict]:
    rows = db.execute(
        "SELECT * FROM devices ORDER BY synthetic DESC, created_at DESC, id"
    ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["synthetic"] = bool(item["synthetic"])
        result.append(item)
    return result


def enrich_orders(db, status: str | None = None, device: str | None = None) -> list[dict]:
    clauses = []
    params: list[str] = []
    if status:
        clauses.append("o.status = ?")
        params.append(status)
    if device:
        clauses.append("o.device = ?")
        params.append(device)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT
            o.id, o.device, o.description, o.status, o.assignee, o.created_at,
            d.priority, d.alarm_code, d.fault_category, d.reporter,
            d.downtime_started_at, d.accepted_at, d.resolved_at, d.closed_at,
            d.actual_cause, d.repair_actions, d.verification_result,
            d.verification_note, d.verified_by, d.closed_by, d.reopened_from,
            d.updated_at
        FROM orders o
        LEFT JOIN order_details d ON d.order_id = o.id
        {where}
        ORDER BY o.created_at DESC, o.rowid DESC
        """,
        params,
    ).fetchall()
    safety_map: dict[str, dict] = {}
    for row in db.execute(
        "SELECT * FROM safety_checks ORDER BY created_at ASC, rowid ASC"
    ).fetchall():
        safety_map[row["order_id"]] = dict(row)
    checks_count = {
        r["order_id"]: r["cnt"]
        for r in db.execute(
            "SELECT order_id, COUNT(*) AS cnt FROM diagnostic_checks GROUP BY order_id"
        ).fetchall()
    }
    handoff_count = {
        r["order_id"]: r["cnt"]
        for r in db.execute(
            "SELECT order_id, COUNT(*) AS cnt FROM handoff_logs GROUP BY order_id"
        ).fetchall()
    }
    enriched = []
    for row in rows:
        item = dict(row)
        item["priority"] = item.get("priority") or "P1-一般"
        item["alarm_code"] = item.get("alarm_code") or ""
        item["fault_category"] = item.get("fault_category") or "待确认"
        item["reporter"] = item.get("reporter") or ""
        item["actual_cause"] = item.get("actual_cause") or ""
        item["repair_actions"] = item.get("repair_actions") or ""
        item["verification_result"] = item.get("verification_result") or ""
        item["verification_note"] = item.get("verification_note") or ""
        item["verified_by"] = item.get("verified_by") or ""
        item["closed_by"] = item.get("closed_by") or ""
        item["reopened_from"] = item.get("reopened_from") or ""
        latest_safety = safety_map.get(item["id"])
        item["safety_passed"] = bool(latest_safety and latest_safety["passed"])
        item["latest_safety_work_type"] = latest_safety["work_type"] if latest_safety else None
        item["checks_count"] = checks_count.get(item["id"], 0)
        item["handoff_count"] = handoff_count.get(item["id"], 0)
        item["downtime_minutes"] = _compute_downtime_minutes(
            item.get("downtime_started_at") or item["created_at"], item.get("closed_at")
        )
        enriched.append(item)
    return enriched


def _load_fault_codes() -> list[dict]:
    fp = ROOT / "data" / "knowledge" / "fault_codes.json"
    if not fp.is_file():
        return []
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def build_interactive_checklist(order: dict, checks: list[dict]) -> dict:
    """Build deterministic next-step troubleshooting checklist grounded in fault codes & checks."""
    text = f"{order.get('alarm_code', '')} {order.get('description', '')}"
    matched_codes = [c.upper() for c in FAULT_CODE_PATTERN.findall(text)]
    catalog = _load_fault_codes()
    matched_record = next(
        (rec for rec in catalog if rec.get("code", "").upper() in matched_codes), None
    )

    recommended: list[dict] = []
    if matched_record:
        for idx, cause in enumerate(matched_record.get("causes", []), 1):
            action = (
                matched_record["actions"][idx - 1]
                if idx - 1 < len(matched_record.get("actions", []))
                else "核实该假设对应的现场物理状态与读数"
            )
            recommended.append(
                {
                    "id": f"{matched_record['code']}-S{idx}",
                    "step_title": action,
                    "hypothesis": cause,
                    "risk_level": "高风险 · 需 LOTO/许可"
                    if any(k in action for k in ("断电", "更换", "通电", "绝缘", "盘车"))
                    else "低风险 · 外观/日志核查",
                    "source": f"fault_codes.json ({matched_record['code']})",
                }
            )
    else:
        recommended = [
            {
                "id": "GEN-S1",
                "step_title": "读取示教器完整报警码、报警时间戳与涉及轴号",
                "hypothesis": "报警原文与发生工况尚不完整",
                "risk_level": "低风险 · 围栏外读屏",
                "source": "maintenance_manual_sample.md (先读报警，再动手)",
            },
            {
                "id": "GEN-S2",
                "step_title": "核对异常是否在机器人运动/振动时复现，还是静止即触发",
                "hypothesis": "拖链线缆弯折断芯或接插件接触不良",
                "risk_level": "低风险 · 历史工况核对",
                "source": "maintenance_manual_sample.md (间歇性故障排查)",
            },
            {
                "id": "GEN-S3",
                "step_title": "停机并完成 LOTO 后检查线缆接头、控制柜风道与电源端子状态",
                "hypothesis": "机械/电气连接松动或散热不良",
                "risk_level": "高风险 · 需 LOTO 上锁挂牌",
                "source": "maintenance_manual_sample.md (安全规程)",
            },
        ]

    by_title = {}
    for chk in checks:
        by_title[chk["step_title"]] = chk

    confirmed_hypotheses = []
    excluded_hypotheses = []
    for chk in checks:
        label = chk["hypothesis"] or chk["step_title"]
        if chk["conclusion"] == "confirmed":
            confirmed_hypotheses.append(label)
        elif chk["conclusion"] == "excluded":
            excluded_hypotheses.append(label)

    for item in recommended:
        matched_chk = by_title.get(item["step_title"])
        item["status"] = matched_chk["conclusion"] if matched_chk else "pending"
        item["last_value"] = (
            f"{matched_chk['measured_value']} {matched_chk['unit']}".strip()
            if matched_chk and matched_chk.get("measured_value")
            else ""
        )

    return {
        "order_id": order["id"],
        "matched_fault_code": matched_record["code"] if matched_record else None,
        "matched_symptom": matched_record["symptom"] if matched_record else None,
        "recommended_steps": recommended,
        "completed_checks": checks,
        "confirmed_hypotheses": confirmed_hypotheses,
        "excluded_hypotheses": excluded_hypotheses,
    }


def validate_safety_requirements(body: SafetyCheckRequest) -> list[str]:
    """Enforce mandatory LOTO / permit rules by work_type."""
    missing: list[str] = []
    if body.work_type == "mechanical_loto":
        if not body.estop_verified:
            missing.append("确认急停开关已按下")
        if not body.power_locked:
            missing.append("主电源/气源已断开并执行 LOTO 上锁挂牌")
        if not body.zero_energy_verified:
            missing.append("已执行零能量验证（验电/残压泄放）")
        if not body.fence_cleared:
            missing.append("安全围栏及危险区域清场确认")
        if not body.lock_tag_no.strip():
            missing.append("填写个人 LOTO 锁具/挂牌编号")
    elif body.work_type == "electrical_live":
        if not body.estop_verified:
            missing.append("确认急停回路可用及监护人到位")
        if not body.fence_cleared:
            missing.append("作业隔离区清场并设置警示标识")
        if not body.ppe_checked:
            missing.append("已穿戴绝缘防护用品（PPE）")
        if not body.live_work_permit.strip():
            missing.append("填写经批准的带电作业许可编号")
    elif body.work_type == "parameter_change":
        if not body.estop_verified:
            missing.append("确认设备处于停机/维护模式")
        if not body.fence_cleared:
            missing.append("确认围栏内无人员并闭合安全联锁")
    return missing


def build_factory_router(connection, now_fn) -> APIRouter:
    router = APIRouter(tags=["工厂资产与运维闭环"])

    def require_order(db, order_id: str):
        row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(404, "工单不存在")
        return dict(row)

    @router.get("/api/devices")
    def get_devices():
        db = connection()
        try:
            return {"devices": list_devices(db)}
        finally:
            db.close()

    @router.post("/api/devices", status_code=201)
    def create_device(body: DeviceCreateRequest):
        db = connection()
        try:
            if db.execute("SELECT 1 FROM devices WHERE id=?", (body.id,)).fetchone():
                raise HTTPException(409, f"设备编号 {body.id} 已存在")
            created_at = now_fn()
            with db:
                db.execute(
                    """INSERT INTO devices
                    (id, name, brand, model, line, controller, firmware, status, runtime_hours,
                     last_maintenance_at, synthetic, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,0,?)""",
                    (
                        body.id,
                        body.name.strip(),
                        body.brand.strip(),
                        body.model.strip(),
                        body.line.strip(),
                        body.controller.strip(),
                        body.firmware.strip(),
                        body.status.strip(),
                        body.runtime_hours,
                        None,
                        created_at,
                    ),
                )
            return {
                "id": body.id,
                "name": body.name.strip(),
                "brand": body.brand.strip(),
                "model": body.model.strip(),
                "line": body.line.strip(),
                "controller": body.controller.strip(),
                "firmware": body.firmware.strip(),
                "status": body.status.strip(),
                "runtime_hours": body.runtime_hours,
                "synthetic": False,
                "created_at": created_at,
            }
        finally:
            db.close()

    @router.patch("/api/devices/{device_id}")
    def update_device(device_id: str, body: DeviceUpdateRequest):
        db = connection()
        try:
            row = db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            if not row:
                raise HTTPException(404, "设备不存在")
            updates = []
            params = []
            for field in ("status", "firmware", "runtime_hours", "line"):
                val = getattr(body, field)
                if val is not None:
                    updates.append(f"{field}=?")
                    params.append(val.strip() if isinstance(val, str) else val)
            if not updates:
                raise HTTPException(422, "请至少提供一项待更新字段")
            params.append(device_id)
            with db:
                db.execute(f"UPDATE devices SET {', '.join(updates)} WHERE id=?", params)
            updated = dict(db.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone())
            updated["synthetic"] = bool(updated["synthetic"])
            return updated
        finally:
            db.close()

    @router.get("/api/orders")
    def get_orders(
        status: str | None = Query(default=None),
        device: str | None = Query(default=None),
    ):
        db = connection()
        try:
            return {"orders": enrich_orders(db, status=status, device=device)}
        finally:
            db.close()

    @router.post("/api/orders", status_code=201)
    def create_order(body: OrderCreateRequest):
        if not body.description.strip():
            raise HTTPException(422, "故障现象描述不能为空")
        db = connection()
        try:
            if not db.execute("SELECT 1 FROM devices WHERE id=?", (body.device,)).fetchone():
                raise HTTPException(404, f"设备 {body.device} 不存在，请先在设备档案建档")
            ts = now_fn()
            date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
            order_id = f"WO-{date_part}-{uuid.uuid4().hex[:6].upper()}"
            downtime_start = body.downtime_started_at or ts
            alarm_code = body.alarm_code.strip().upper()
            if not alarm_code:
                found = FAULT_CODE_PATTERN.findall(body.description)
                alarm_code = found[0].upper() if found else ""
            with db:
                db.execute(
                    "INSERT INTO orders VALUES (?,?,?,?,?,?)",
                    (
                        order_id,
                        body.device,
                        body.description.strip(),
                        "待排查",
                        body.assignee.strip(),
                        ts,
                    ),
                )
                db.execute(
                    """INSERT INTO order_details
                    (order_id, priority, alarm_code, fault_category, reporter,
                     downtime_started_at, updated_at)
                    VALUES (?,?,?,?,?,?,?)""",
                    (
                        order_id,
                        body.priority,
                        alarm_code,
                        body.fault_category.strip(),
                        body.reporter.strip(),
                        downtime_start,
                        ts,
                    ),
                )
                if body.priority == "P0-停线":
                    db.execute(
                        "UPDATE devices SET status=? WHERE id=?",
                        ("停机报修中", body.device),
                    )
            return next(o for o in enrich_orders(db, device=body.device) if o["id"] == order_id)
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/accept")
    def accept_order(order_id: str, body: OrderAcceptRequest):
        db = connection()
        try:
            order = require_order(db, order_id)
            if order["status"] == "已关闭":
                raise HTTPException(409, "已关闭工单不能接单，请发起复发重开")
            ts = now_fn()
            with db:
                db.execute(
                    "UPDATE orders SET status=?, assignee=? WHERE id=?",
                    ("处理中", body.assignee.strip(), order_id),
                )
                db.execute(
                    """INSERT INTO order_details (order_id, accepted_at, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(order_id) DO UPDATE SET
                        accepted_at=COALESCE(order_details.accepted_at, excluded.accepted_at),
                        updated_at=excluded.updated_at""",
                    (order_id, ts, ts),
                )
                if body.note.strip():
                    db.execute(
                        "INSERT INTO observations VALUES (?,?,?,?)",
                        (
                            "accept-" + uuid.uuid4().hex[:12],
                            order_id,
                            f"[接单处理] {body.assignee.strip()}：{body.note.strip()}",
                            ts,
                        ),
                    )
            return {"saved": True, "order_id": order_id, "status": "处理中", "accepted_at": ts}
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/safety-checks", status_code=201)
    def create_safety_check(order_id: str, body: SafetyCheckRequest):
        db = connection()
        try:
            order = require_order(db, order_id)
            if order["status"] == "已关闭":
                raise HTTPException(409, "已关闭工单不能新增安全前检记录")
            missing = validate_safety_requirements(body)
            if missing:
                raise HTTPException(
                    422,
                    "LOTO / 作业前安全确认未通过，缺失项：" + "；".join(missing),
                )
            entry_id = uuid.uuid4().hex
            ts = now_fn()
            with db:
                db.execute(
                    """INSERT INTO safety_checks
                    (id, order_id, work_type, estop_verified, power_locked,
                     zero_energy_verified, fence_cleared, ppe_checked, live_work_permit,
                     lock_tag_no, operator_name, note, passed, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                    (
                        entry_id,
                        order_id,
                        body.work_type,
                        int(body.estop_verified),
                        int(body.power_locked),
                        int(body.zero_energy_verified),
                        int(body.fence_cleared),
                        int(body.ppe_checked),
                        body.live_work_permit.strip(),
                        body.lock_tag_no.strip(),
                        body.operator_name.strip(),
                        body.note.strip(),
                        ts,
                    ),
                )
            return {
                "id": entry_id,
                "order_id": order_id,
                "work_type": body.work_type,
                "lock_tag_no": body.lock_tag_no.strip(),
                "live_work_permit": body.live_work_permit.strip(),
                "operator_name": body.operator_name.strip(),
                "passed": True,
                "created_at": ts,
            }
        finally:
            db.close()

    @router.get("/api/orders/{order_id}/checklist")
    def get_checklist(order_id: str):
        db = connection()
        try:
            require_order(db, order_id)
            order = next(o for o in enrich_orders(db) if o["id"] == order_id)
            checks = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM diagnostic_checks WHERE order_id=? ORDER BY created_at, rowid",
                    (order_id,),
                ).fetchall()
            ]
            return build_interactive_checklist(order, checks)
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/checks", status_code=201)
    def add_diagnostic_check(order_id: str, body: DiagnosticCheckRequest):
        db = connection()
        try:
            order = require_order(db, order_id)
            if order["status"] == "已关闭":
                raise HTTPException(409, "已关闭工单不可追加检查结果")
            entry_id = uuid.uuid4().hex
            ts = now_fn()
            with db:
                db.execute(
                    """INSERT INTO diagnostic_checks
                    (id, order_id, step_title, hypothesis, measured_value, unit,
                     conclusion, note, operator_name, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        entry_id,
                        order_id,
                        body.step_title.strip(),
                        body.hypothesis.strip(),
                        body.measured_value.strip(),
                        body.unit.strip(),
                        body.conclusion,
                        body.note.strip(),
                        body.operator_name.strip(),
                        ts,
                    ),
                )
                if order["status"] == "待排查":
                    db.execute("UPDATE orders SET status='处理中' WHERE id=?", (order_id,))
                    db.execute(
                        """INSERT INTO order_details (order_id, accepted_at, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(order_id) DO UPDATE SET
                            accepted_at=COALESCE(order_details.accepted_at, excluded.accepted_at),
                            updated_at=excluded.updated_at""",
                        (order_id, ts, ts),
                    )
            return {
                "id": entry_id,
                "order_id": order_id,
                "step_title": body.step_title.strip(),
                "hypothesis": body.hypothesis.strip(),
                "measured_value": body.measured_value.strip(),
                "unit": body.unit.strip(),
                "conclusion": body.conclusion,
                "created_at": ts,
            }
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/close")
    def close_order(order_id: str, body: OrderCloseRequest):
        db = connection()
        try:
            order = require_order(db, order_id)
            if order["status"] == "已关闭":
                raise HTTPException(409, "该工单已经关闭，不能重复验收")
            if body.require_safety_check:
                safety = db.execute(
                    "SELECT 1 FROM safety_checks WHERE order_id=? AND passed=1 LIMIT 1",
                    (order_id,),
                ).fetchone()
                if not safety:
                    raise HTTPException(
                        409,
                        "请先在排障工作台完成本工单的 LOTO / 作业前安全确认，再提交维修闭环",
                    )
            if body.verification_result == "pass" and not body.loto_removed:
                raise HTTPException(
                    422,
                    "试机验证通过并关闭工单前，必须确认已撤除 LOTO 锁具并完成围栏清场",
                )
            ts = now_fn()
            next_status = "已关闭" if body.verification_result == "pass" else "处理中"
            closed_at = ts if next_status == "已关闭" else None
            with db:
                db.execute("UPDATE orders SET status=? WHERE id=?", (next_status, order_id))
                db.execute(
                    """INSERT INTO order_details
                    (order_id, resolved_at, closed_at, actual_cause, repair_actions,
                     verification_result, verification_note, verified_by, closed_by, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(order_id) DO UPDATE SET
                        resolved_at=excluded.resolved_at,
                        closed_at=excluded.closed_at,
                        actual_cause=excluded.actual_cause,
                        repair_actions=excluded.repair_actions,
                        verification_result=excluded.verification_result,
                        verification_note=excluded.verification_note,
                        verified_by=excluded.verified_by,
                        closed_by=excluded.closed_by,
                        updated_at=excluded.updated_at""",
                    (
                        order_id,
                        ts,
                        closed_at,
                        body.actual_cause.strip(),
                        body.repair_actions.strip(),
                        body.verification_result,
                        body.verification_note.strip(),
                        body.verified_by.strip(),
                        body.verified_by.strip() if next_status == "已关闭" else "",
                        ts,
                    ),
                )
                if next_status == "已关闭":
                    db.execute(
                        "UPDATE devices SET status=? WHERE id=? AND status='停机报修中'",
                        ("运行中", order["device"]),
                    )
            detail = next(o for o in enrich_orders(db) if o["id"] == order_id)
            return {
                "saved": True,
                "order_id": order_id,
                "status": next_status,
                "downtime_minutes": detail["downtime_minutes"],
                "closed_at": closed_at,
            }
        finally:
            db.close()

    @router.post("/api/orders/{order_id}/reopen", status_code=201)
    def reopen_order(order_id: str, body: OrderReopenRequest):
        db = connection()
        try:
            old = require_order(db, order_id)
            if old["status"] != "已关闭":
                raise HTTPException(409, "仅已关闭的工单可发起复发重开")
            old_detail = db.execute(
                "SELECT * FROM order_details WHERE order_id=?", (order_id,)
            ).fetchone()
            ts = now_fn()
            date_part = datetime.now(timezone.utc).strftime("%Y%m%d")
            new_id = f"WO-{date_part}-{uuid.uuid4().hex[:6].upper()}"
            desc = f"[复发重开自 {order_id}] {body.reason.strip()}"
            alarm_code = old_detail["alarm_code"] if old_detail else ""
            fault_category = old_detail["fault_category"] if old_detail else "待确认"
            with db:
                db.execute(
                    "INSERT INTO orders VALUES (?,?,?,?,?,?)",
                    (new_id, old["device"], desc, "待排查", old["assignee"], ts),
                )
                db.execute(
                    """INSERT INTO order_details
                    (order_id, priority, alarm_code, fault_category, reporter,
                     downtime_started_at, reopened_from, updated_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        new_id,
                        body.priority,
                        alarm_code,
                        fault_category,
                        body.reporter.strip(),
                        ts,
                        order_id,
                        ts,
                    ),
                )
                if body.priority == "P0-停线":
                    db.execute(
                        "UPDATE devices SET status='停机报修中' WHERE id=?",
                        (old["device"],),
                    )
            return next(o for o in enrich_orders(db) if o["id"] == new_id)
        finally:
            db.close()

    return router
