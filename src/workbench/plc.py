"""Deterministic PLC diagnostic agent and persistent software twin; no network/device writes."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

BASELINE = {"ready_register": 100, "heartbeat_timeout_ms": 1000}
SCENARIOS = {
    "mapping": ("机器人就绪点位错配", "网关读取 101，已审核点表定义为 100；修复后回读。"),
    "watchdog": ("通信看门狗误报", "心跳仍在变化，但超时参数低于仿真通信间隔。"),
    "io_offline": ("远程 I/O 模块离线", "输入质量变坏，需要检查模块供电与总线。"),
    "heartbeat": ("PLC 心跳冻结", "多次采样不变；不自动复位或切换 CPU 模式。"),
    "handshake": ("机器人握手无应答", "PLC 请求存在、就绪信号有效，但机器人未应答。"),
    "safety": ("安全门联锁断开", "保持联锁，不提供强制信号或旁路修复。"),
    "quality": ("采集数据质量异常", "拒绝用坏质量数据推断设备正常。"),
    "normal": ("基线正常", "测试正常采样、无可执行修复的分支。"),
}


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScenarioRequest(Request):
    scenario: Literal[
        "mapping", "watchdog", "io_offline", "heartbeat", "handshake", "safety", "quality", "normal"
    ]
    expected_revision: int = Field(ge=1)


class DiagnoseRequest(Request):
    expected_revision: int = Field(ge=1)


class ExecuteRequest(Request):
    approved: StrictBool
    expected_revision: int = Field(ge=1)


def twin(scenario="mapping", revision=1):
    config = dict(BASELINE)
    if scenario == "mapping":
        config["ready_register"] = 101
    if scenario == "watchdog":
        config["heartbeat_timeout_ms"] = 200
    return {
        "revision": revision,
        "scenario": scenario,
        "config": config,
        "cpu_mode": "MAINTENANCE",
        "robot_moving": False,
        "isolated": True,
        "module_online": scenario != "io_offline",
        "heartbeat_frozen": scenario == "heartbeat",
        "robot_ack_stuck": scenario == "handshake",
        "safety_closed": scenario != "safety",
        "data_quality": "bad" if scenario == "quality" else "good",
    }


def observe(plant):
    """Three logical time samples; never presented as wall-clock or physical telemetry."""
    good = plant["data_quality"] == "good"
    online = plant["module_online"]
    registers = {100: 1, 101: 0}
    ready = bool(registers.get(plant["config"]["ready_register"], 0)) if good and online else None
    hb = [310, 310, 310] if plant["heartbeat_frozen"] else [310, 311, 312]
    heartbeat_ok = good and not plant["heartbeat_frozen"]
    communication_alarm = not heartbeat_ok or plant["config"]["heartbeat_timeout_ms"] < 600
    ack = (
        bool(
            ready
            and heartbeat_ok
            and not communication_alarm
            and plant["safety_closed"]
            and not plant["robot_ack_stuck"]
        )
        if good and online
        else None
    )
    return {
        "source": "software-twin",
        "synthetic": True,
        "time_basis": "virtual-ms",
        "sample_interval_ms": 500,
        "quality": plant["data_quality"],
        "cpu_mode": plant["cpu_mode"],
        "scan_ms": 8 if good else None,
        "module_online": online if good else None,
        "safety_closed": plant["safety_closed"] if good else None,
        "max_heartbeat_interval_ms": 600 if heartbeat_ok else None,
        "communication_alarm": communication_alarm if good else None,
        "configured_ready": ready,
        "reference_ready": True if good and online else None,
        "virtual_start_request": True,
        "robot_ack": ack,
        "samples": [
            {
                "t_ms": i * 500,
                "heartbeat": value if good else None,
                "ready": ready,
                "robot_ack": ack,
                "quality": plant["data_quality"],
            }
            for i, value in enumerate(hb)
        ],
        "note": "离线软件仿真；握手请求为虚拟探针，不发送启动指令。点位编号不对应厂家地址。",
    }


def analyze(plant):
    observation = observe(plant)
    findings = []
    changes = []
    trace = []

    def step(tool, result):
        trace.append({"tool": tool, "result": result})

    def finding(code, title, evidence, advice, repairable=False):
        findings.append(
            {
                "code": code,
                "title": title,
                "evidence": evidence,
                "advice": advice,
                "repairable": repairable,
            }
        )

    step("采集工具 / read_snapshot", "读取 3 个虚拟时间样本，保存质量、点值及采样间隔。")
    if observation["quality"] != "good":
        finding(
            "DATA_QUALITY",
            "采集质量异常，当前状态未知",
            "3 个样本 quality=bad，点值为 null。",
            "检查采集链路与时间戳；恢复有效采样后重新诊断。",
        )
        step("质量门禁 / validate_quality", "坏质量数据：停止点值推断与修复规划。")
    else:
        step("质量门禁 / validate_quality", "3 个样本均为 good，可用于本次仿真分析。")
        if not observation["module_online"]:
            finding(
                "IO_OFFLINE",
                "远程 I/O 模块离线",
                "module_online=false；就绪与应答点值未知。",
                "按现场规程检查模块电源、网络及总线诊断；不能用软件修改消除硬件离线。",
            )
        step(
            "模块工具 / check_modules",
            "I/O 在线。"
            if observation["module_online"]
            else "I/O 离线；依赖该模块的握手分析被跳过。",
        )
        heartbeat = [sample["heartbeat"] for sample in observation["samples"]]
        if len(set(heartbeat)) == 1:
            finding(
                "HEARTBEAT_FROZEN",
                "PLC 心跳未变化",
                "虚拟 t=0/500/1000 ms：心跳均为 310。",
                "核对通信质量、CPU 诊断和心跳逻辑；不可仅依据心跳冻结判定 CPU 故障。",
            )
        step("通信工具 / check_heartbeat", "心跳序列：" + " → ".join(map(str, heartbeat)))
        config = plant["config"]
        if not plant["heartbeat_frozen"] and config["heartbeat_timeout_ms"] < 600:
            finding(
                "WATCHDOG_CONFIG",
                "通信超时参数与基线不一致",
                f"心跳正常变化；仿真最大间隔 600 ms，阈值 {config['heartbeat_timeout_ms']} ms；"
                "审核基线 1000 ms。",
                "在仿真网关中恢复已审核阈值，再回读通信报警和握手应答。",
                True,
            )
            changes.append(
                {
                    "key": "heartbeat_timeout_ms",
                    "label": "网关心跳超时阈值 / ms",
                    "before": config["heartbeat_timeout_ms"],
                    "after": BASELINE["heartbeat_timeout_ms"],
                }
            )
        if observation["module_online"] and config["ready_register"] != BASELINE["ready_register"]:
            finding(
                "READY_MAPPING",
                "机器人就绪点位映射错误",
                f"网关映射={config['ready_register']}，"
                f"读取 ready={observation['configured_ready']}；"
                "审核点位=100，参考 ready=true。",
                "只恢复仿真网关点位映射，不改 PLC 程序或输出。",
                True,
            )
            changes.append(
                {
                    "key": "ready_register",
                    "label": "网关 RobotReady 点位",
                    "before": config["ready_register"],
                    "after": BASELINE["ready_register"],
                }
            )
        if not observation["safety_closed"]:
            finding(
                "SAFETY_OPEN",
                "安全门联锁断开",
                "safety_closed=false；虚拟握手应答=false。",
                "由现场人员确认安全区域与联锁设备状态；本模块不强制置位、不旁路联锁。",
            )
        if (
            observation["module_online"]
            and observation["configured_ready"]
            and not observation["communication_alarm"]
            and observation["safety_closed"]
            and not observation["robot_ack"]
        ):
            finding(
                "HANDSHAKE_TIMEOUT",
                "机器人握手无应答",
                "就绪=true、通信无报警、虚拟请求=true，但应答=false。",
                "核对机器人远程模式、外部启动条件与协议点表；不自动发送实机启动或复位。",
            )
        step("点表工具 / compare_baseline", f"当前配置 {config}；审核基线 {BASELINE}。")
        step(
            "握手工具 / correlate_handshake",
            "请求为软件探针；综合通信、模块、就绪、联锁及应答形成诊断。",
        )
    plan = None
    if changes:
        after = copy.deepcopy(plant)
        for change in changes:
            after["config"][change["key"]] = change["after"]
        plan = {
            "scope": "仅当前软件仿真网关配置",
            "changes": changes,
            "preconditions": [
                "诊断版本与当前版本一致",
                "仿真维护模式、机器人停止、已隔离",
                "数据质量有效，安全联锁闭合",
            ],
            "predicted": {"before": observation, "after": observe(after)},
            "rollback": "执行前保存完整配置；可按版本校验恢复备份。",
        }
    step(
        "规划工具 / build_plan",
        "生成配置差异和仿真预演，等待人工确认。" if plan else "没有可自动执行的配置修复。",
    )
    return {
        "engine": "deterministic-tool-agent-v1",
        "synthetic": True,
        "revision": plant["revision"],
        "observation": observation,
        "findings": findings,
        "trace": trace,
        "plan": plan,
        "summary": f"发现 {len(findings)} 项异常，{len(changes)} 项可在仿真中修复。"
        if findings
        else "本次仿真检查未发现异常；结论仅覆盖已建模项目。",
    }


class PLCService:
    """Shared PLC tools used by the dedicated page and the unified agent."""

    def __init__(self, connection, now):
        self._connection = connection
        self._now = now

    def connect(self):
        db = self._connection()
        db.executescript("""
            CREATE TABLE IF NOT EXISTS plc_twin (
                id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS plc_runs (
                id TEXT PRIMARY KEY, payload TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS plc_actions (
                id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE REFERENCES plc_runs(id),
                payload TEXT NOT NULL, created_at TEXT NOT NULL
            );
        """)
        db.execute("INSERT OR IGNORE INTO plc_twin VALUES (1,?)", (json.dumps(twin()),))
        db.commit()
        return db

    def load(self, db):
        return json.loads(
            db.execute("SELECT payload FROM plc_twin WHERE id=1").fetchone()["payload"]
        )

    def save(self, db, plant):
        db.execute("UPDATE plc_twin SET payload=? WHERE id=1", (json.dumps(plant),))

    def revision(self, plant, expected):
        if plant["revision"] != expected:
            raise HTTPException(409, "仿真状态已变化，请刷新并重新诊断，原方案不可继续执行")

    def state(self):
        db = self.connect()
        try:
            plant = self.load(db)
            runs = [
                json.loads(r["payload"])
                for r in db.execute("SELECT payload FROM plc_runs ORDER BY rowid DESC LIMIT 10")
            ]
            actions = [
                json.loads(r["payload"])
                for r in db.execute("SELECT payload FROM plc_actions ORDER BY rowid DESC LIMIT 20")
            ]
            return {
                "mode": "simulation",
                "connected_to_hardware": False,
                "plant": plant,
                "observation": observe(plant),
                "baseline": BASELINE,
                "scenarios": [
                    {"id": key, "name": val[0], "description": val[1]}
                    for key, val in SCENARIOS.items()
                ],
                "runs": runs,
                "actions": actions,
            }
        finally:
            db.close()

    def scenario(self, body: ScenarioRequest):
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                current = self.load(db)
                self.revision(current, body.expected_revision)
                plant = twin(body.scenario, current["revision"] + 1)
                self.save(db, plant)
            return {"plant": plant}
        finally:
            db.close()

    def diagnose(self, body: DiagnoseRequest):
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                plant = self.load(db)
                self.revision(plant, body.expected_revision)
                report = {"id": uuid.uuid4().hex, "created_at": self._now(), **analyze(plant)}
                db.execute(
                    "INSERT INTO plc_runs VALUES (?,?,?)",
                    (report["id"], json.dumps(report), report["created_at"]),
                )
            return report
        finally:
            db.close()

    def execute(self, run_id: str, body: ExecuteRequest):
        return self.execute_guarded(run_id, body)

    def execute_guarded(self, run_id, body, guard=None):
        if not body.approved:
            raise HTTPException(422, "请先确认已核对当前仿真修复差异")
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                existing = db.execute(
                    "SELECT payload FROM plc_actions WHERE run_id=?", (run_id,)
                ).fetchone()
                if existing:
                    return json.loads(existing["payload"])
                row = db.execute("SELECT payload FROM plc_runs WHERE id=?", (run_id,)).fetchone()
                if not row:
                    raise HTTPException(404, "诊断记录不存在")
                report = json.loads(row["payload"])
                if guard is not None:
                    guard(db)
                plant = self.load(db)
                self.revision(plant, body.expected_revision)
                self.revision(plant, report["revision"])
                age = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(report["created_at"])
                ).total_seconds()
                if age > 300:
                    raise HTTPException(409, "诊断已超过 5 分钟，请重新采样诊断")
                if not report["plan"]:
                    raise HTTPException(409, "当前问题没有可执行的配置修复")
                if (
                    plant["cpu_mode"] != "MAINTENANCE"
                    or plant["robot_moving"]
                    or not plant["isolated"]
                    or not plant["safety_closed"]
                    or plant["data_quality"] != "good"
                ):
                    raise HTTPException(409, "仿真状态不满足修复前置条件")
                backup = copy.deepcopy(plant)
                # Recompute from current trusted state; never accept client-provided patches.
                current = analyze(plant)
                if current["plan"] != report["plan"]:
                    raise HTTPException(409, "配置或诊断依据已变化，请重新诊断")
                for change in current["plan"]["changes"]:
                    if change["key"] not in BASELINE:
                        raise HTTPException(409, "修复字段不在允许列表")
                    plant["config"][change["key"]] = change["after"]
                plant["revision"] += 1
                self.save(db, plant)
                readback = self.load(db)
                validation = analyze(readback)
                passed = (
                    not validation["findings"] and validation["observation"]["robot_ack"] is True
                )
                if not passed:
                    restored = copy.deepcopy(backup)
                    restored["revision"] = plant["revision"] + 1
                    self.save(db, restored)
                action = {
                    "id": uuid.uuid4().hex,
                    "run_id": run_id,
                    "created_at": self._now(),
                    "status": "verified" if passed else "auto_rolled_back",
                    "synthetic": True,
                    "approved": True,
                    "before": backup,
                    "after": readback,
                    "validation": validation,
                    "applied_revision": plant["revision"],
                    "rolled_back": not passed,
                }
                db.execute(
                    "INSERT INTO plc_actions VALUES (?,?,?,?)",
                    (action["id"], run_id, json.dumps(action), action["created_at"]),
                )
            return action
        finally:
            db.close()

    def rollback(self, action_id: str, body: ExecuteRequest):
        if not body.approved:
            raise HTTPException(422, "请确认恢复此仿真配置备份")
        db = self.connect()
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT payload FROM plc_actions WHERE id=?", (action_id,)
                ).fetchone()
                if not row:
                    raise HTTPException(404, "修复记录不存在")
                action = json.loads(row["payload"])
                if action["rolled_back"]:
                    return action
                plant = self.load(db)
                self.revision(plant, body.expected_revision)
                self.revision(plant, action["applied_revision"])
                restored = copy.deepcopy(action["before"])
                restored["revision"] = plant["revision"] + 1
                self.save(db, restored)
                action.update(
                    {
                        "rolled_back": True,
                        "rolled_back_at": self._now(),
                        "rollback_revision": restored["revision"],
                        "rollback_observation": observe(self.load(db)),
                    }
                )
                db.execute(
                    "UPDATE plc_actions SET payload=? WHERE id=?", (json.dumps(action), action_id)
                )
            return action
        finally:
            db.close()


def build_router(connection, now, service=None):
    service = service or PLCService(connection, now)
    router = APIRouter(prefix="/api/plc", tags=["PLC 仿真智能体"])
    for path, method, handler in [
        ("/state", "GET", service.state),
        ("/scenario", "POST", service.scenario),
        ("/diagnose", "POST", service.diagnose),
        ("/runs/{run_id}/execute", "POST", service.execute),
        ("/actions/{action_id}/rollback", "POST", service.rollback),
    ]:
        router.add_api_route(path, handler, methods=[method])
    return router
