"""Model Context Protocol (MCP) stdio server for industrial robot maintenance.

Exposes read-only diagnostic, knowledge retrieval, PLC software-twin inspection,
and workbench query capabilities over JSON-RPC 2.0 stdio transport so external
AI clients (Claude Desktop, Cursor, Antigravity, VS Code) can call this project
directly without bespoke glue code.

Usage:
    python main.py mcp
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, TextIO

from loguru import logger

from src.agent.tools import _get_retriever_with_corpus
from src.config import diagnosis_ready, model_capabilities, settings
from src.rag.evidence_gate import assess_evidence
from src.workbench import plc as plc_mod
from src.workbench.industrial_anomaly import backbone_status

SERVER_NAME = "robot-maintenance-assistant"
SERVER_VERSION = "0.8.0"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

_FAULT_CODE_RE = re.compile(r"\b[EeWw]\d{3,4}\b")

_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def _load_json_knowledge(filename: str) -> list[dict[str, Any]]:
    fp = Path(settings.knowledge_dir) / filename
    if not fp.is_file():
        return []
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _tool_lookup_fault_code(args: dict[str, Any]) -> dict[str, Any]:
    code = str(args.get("code") or "").strip().upper()
    records = _load_json_knowledge("fault_codes.json")
    if not records:
        return {"found": False, "error": "故障码对照表未加载", "records": []}
    if not code or code in {"*", "ALL"}:
        return {
            "found": True,
            "count": len(records),
            "records": [
                {
                    "code": r.get("code"),
                    "category": r.get("category"),
                    "severity": r.get("severity"),
                    "symptom": r.get("symptom"),
                }
                for r in records
            ],
        }
    exact = [r for r in records if str(r.get("code", "")).upper() == code]
    if exact:
        return {"found": True, "match_type": "exact", "record": exact[0]}
    fuzzy = [
        r
        for r in records
        if code in str(r.get("code", "")).upper()
        or code.lower() in str(r.get("symptom", "")).lower()
    ]
    return {
        "found": bool(fuzzy),
        "match_type": "fuzzy" if fuzzy else "none",
        "query": code,
        "records": fuzzy,
    }


def _tool_search_maintenance_manual(args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("参数 query 不能为空")
    top_k = max(1, min(10, int(args.get("top_k") or settings.top_k)))
    robot_model = args.get("robot_model") or None
    doc_type = args.get("doc_type") or None

    docs = _get_retriever_with_corpus().retrieve(
        query, k=top_k, robot_model=robot_model, doc_type=doc_type
    )
    return {
        "query": query,
        "count": len(docs),
        "results": [
            {
                "rank": idx,
                "source": d.metadata.get("source", "unknown"),
                "doc_type": d.metadata.get("doc_type", "manual"),
                "robot_model": d.metadata.get("robot_model", "generic-six-axis"),
                "content": d.page_content,
            }
            for idx, d in enumerate(docs, 1)
        ],
    }


def _tool_query_work_orders(args: dict[str, Any]) -> dict[str, Any]:
    fault_description = str(args.get("fault_description") or "").strip()
    fault_type = str(args.get("fault_type") or "").strip()
    top_k = max(1, min(10, int(args.get("top_k") or 3)))

    matched_orders: list[dict[str, Any]] = []
    if fault_description:
        docs = _get_retriever_with_corpus().retrieve(
            fault_description, k=top_k, doc_type="work_order"
        )
        matched_orders = [
            {
                "source": d.metadata.get("source", "work_orders.json"),
                "content": d.page_content,
            }
            for d in docs
        ]

    raw_orders = _load_json_knowledge("work_orders.json")
    spare_parts: set[str] = set()
    for order in raw_orders:
        if not fault_type or fault_type in str(order.get("category", "")):
            for part in order.get("spare_parts", []):
                spare_parts.add(str(part))

    return {
        "fault_description": fault_description,
        "fault_type": fault_type or "all",
        "matched_orders": matched_orders,
        "recommended_spare_parts": sorted(spare_parts),
    }


def _tool_diagnose_robot_fault(args: dict[str, Any]) -> dict[str, Any]:
    fault_description = str(args.get("fault_description") or "").strip()
    if len(fault_description) < 2:
        raise ValueError("参数 fault_description 至少需要 2 个字符")
    robot_model = str(args.get("robot_model") or "generic-six-axis").strip()
    use_llm = bool(args.get("use_llm", False))

    if use_llm and diagnosis_ready():
        from src.agent.graph import run_diagnosis
        from src.schemas import DiagnosisRequest

        res = run_diagnosis(
            DiagnosisRequest(fault_description=fault_description, robot_model=robot_model)
        )
        return {
            "mode": "langgraph_llm",
            "robot_model": robot_model,
            **res,
        }

    # Deterministic offline evidence-gated triage (zero LLM calls, zero hallucinations)
    tool_trace: list[str] = []
    codes = [c.upper() for c in _FAULT_CODE_RE.findall(fault_description)]
    matched_code_rec: dict[str, Any] | None = None
    retrieved_for_gate: list[dict[str, str]] = []

    if codes:
        tool_trace.append(f"lookup_fault_code({codes[0]})")
        lookup = _tool_lookup_fault_code({"code": codes[0]})
        if lookup.get("found") and lookup.get("record"):
            matched_code_rec = lookup["record"]
            retrieved_for_gate.append(
                {
                    "name": f"fault_code:{codes[0]}",
                    "content": json.dumps(matched_code_rec, ensure_ascii=False),
                }
            )

    retriever = _get_retriever_with_corpus()
    docs = retriever.retrieve(fault_description, k=settings.top_k, robot_model=robot_model)
    tool_trace.append("search_maintenance_manual(fault_description)")
    for idx, doc in enumerate(docs, 1):
        retrieved_for_gate.append({"name": f"doc_{idx}", "content": doc.page_content})

    gate = assess_evidence(retrieved_for_gate)

    possible_causes: list[str] = []
    repair_steps: list[str] = []
    fault_type = "待人工确认"
    if matched_code_rec:
        fault_type = str(matched_code_rec.get("category") or fault_type)
        possible_causes = list(
            matched_code_rec.get("causes") or matched_code_rec.get("possible_causes") or []
        )
        repair_steps = list(matched_code_rec.get("actions") or [])

    spare_parts: list[str] = []
    if fault_type != "待人工确认":
        tool_trace.append(f"query_spare_parts({fault_type})")
        spare_parts = _tool_query_work_orders({"fault_type": fault_type})[
            "recommended_spare_parts"
        ]

    evidence = [
        {
            "source": d.metadata.get("source", "unknown"),
            "doc_type": d.metadata.get("doc_type", "manual"),
            "quote": d.page_content[:260],
        }
        for d in docs[:3]
    ]

    need_human = gate["force_human"] or matched_code_rec is None
    confidence = 0.78 if matched_code_rec and gate["sufficient"] else (
        0.45 if gate["sufficient"] else 0.0
    )
    notes = (
        "离线证据门控初诊模式：结论仅基于本地故障码表与检索证据，未调用外部 LLM。"
        if not use_llm
        else "未配置文本诊断模型密钥，已自动降级为离线证据门控初诊模式。"
    )
    if gate["force_human"]:
        notes = f"{notes} {gate['reason']}"

    return {
        "mode": "offline_evidence_triage",
        "robot_model": robot_model,
        "evidence_gate": gate,
        "tool_trace": tool_trace,
        "diagnosis": {
            "fault_type": fault_type,
            "possible_causes": possible_causes,
            "confidence": confidence,
            "repair_steps": repair_steps,
            "spare_parts": spare_parts,
            "evidence": evidence,
            "need_human": need_human,
            "notes": notes,
        },
    }


def _tool_inspect_plc_scenario(args: dict[str, Any]) -> dict[str, Any]:
    scenario = str(args.get("scenario") or "mapping").strip()
    if scenario not in plc_mod.SCENARIOS:
        allowed = ", ".join(plc_mod.SCENARIOS.keys())
        raise ValueError(f"未知仿真情景 {scenario!r}，可选值：{allowed}")
    plant = plc_mod.twin(scenario=scenario, revision=1)
    analysis = plc_mod.analyze(plant)
    title, desc = plc_mod.SCENARIOS[scenario]
    return {
        "scenario": scenario,
        "title": title,
        "description": desc,
        "read_only": True,
        **analysis,
    }


def _tool_list_workbench_records(args: dict[str, Any]) -> dict[str, Any]:
    from src.workbench import app as wb_app
    from src.workbench.factory import enrich_orders, list_devices
    from src.workbench.operations import build_dashboard_summary

    include_dashboard = bool(args.get("include_dashboard", True))
    limit = max(1, min(50, int(args.get("limit") or 10)))

    db = wb_app.connection()
    try:
        devices = list_devices(db)[:limit]
        orders = enrich_orders(db)[:limit]
        payload: dict[str, Any] = {
            "devices_count": len(devices),
            "orders_count": len(orders),
            "devices": devices,
            "work_orders": orders,
        }
        if include_dashboard:
            payload["dashboard"] = build_dashboard_summary(db)
        return payload
    finally:
        db.close()


def _tool_check_system_health(_args: dict[str, Any]) -> dict[str, Any]:
    knowledge_dir = Path(settings.knowledge_dir)
    knowledge_files = sorted(p.name for p in knowledge_dir.glob("*") if p.is_file())
    return {
        "service": SERVER_NAME,
        "version": SERVER_VERSION,
        "status": "ok",
        "capabilities": model_capabilities(),
        "vision_anomaly_engine": backbone_status(),
        "knowledge_files": knowledge_files,
        "plc_scenarios": list(plc_mod.SCENARIOS.keys()),
    }


TOOL_REGISTRY: list[dict[str, Any]] = [
    {
        "name": "lookup_fault_code",
        "description": (
            "按故障码精确或模糊查询工业机器人故障码对照表（如 E1001、E2001）；"
            "传入 '*' 可列出全部已收录故障码摘要。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "故障码（如 E1001）或 '*' 列出全部",
                }
            },
            "required": ["code"],
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_lookup_fault_code,
    },
    {
        "name": "search_maintenance_manual",
        "description": (
            "使用混合检索（工业标识符分词 + BM25 + 可选向量 RRF 融合）"
            "检索机器人维修手册、安全规程、故障码表与历史工单。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "故障现象或技术检索词"},
                "top_k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10,
                    "default": 5,
                    "description": "返回资料条数（1-10）",
                },
                "robot_model": {
                    "type": "string",
                    "description": "可选：按设备机型过滤（默认通用六轴）",
                },
                "doc_type": {
                    "type": "string",
                    "enum": ["manual", "fault_code", "work_order"],
                    "description": "可选：限定文档类型",
                },
            },
            "required": ["query"],
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_search_maintenance_manual,
    },
    {
        "name": "query_work_orders",
        "description": "检索相似历史维修工单，并按故障类别汇总常用备件清单。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fault_description": {
                    "type": "string",
                    "description": "故障现象描述（用于匹配历史工单）",
                },
                "fault_type": {
                    "type": "string",
                    "description": "可选：故障类别（机械 / 电气 / 控制 / 传感器）",
                },
                "top_k": {"type": "integer", "minimum": 1, "maximum": 10, "default": 3},
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_query_work_orders,
    },
    {
        "name": "diagnose_robot_fault",
        "description": (
            "执行带证据门控与溯源引用的机器人故障诊断。"
            "默认离线确定性证据初诊（零密钥可用），"
            "use_llm=true 且已配置模型时调用完整 LangGraph 诊断图。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "fault_description": {
                    "type": "string",
                    "description": "故障现象描述（建议包含报警码、关节号、发生工况）",
                },
                "robot_model": {
                    "type": "string",
                    "default": "generic-six-axis",
                    "description": "设备机型标识",
                },
                "use_llm": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否调用在线 LLM 诊断图（未配置密钥时自动安全降级为离线初诊）",
                },
            },
            "required": ["fault_description"],
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_diagnose_robot_fault,
    },
    {
        "name": "inspect_plc_scenario",
        "description": (
            "只读运行 PLC 软件仿真孪生体的 8 类典型故障场景诊断"
            "（采样、质量门禁、点表比对、修复预演），"
            "不连接或写入任何真实物理设备。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "scenario": {
                    "type": "string",
                    "enum": list(plc_mod.SCENARIOS.keys()),
                    "default": "mapping",
                    "description": "PLC 仿真故障场景名称",
                }
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_inspect_plc_scenario,
    },
    {
        "name": "list_workbench_records",
        "description": "只读查询本地维修工作台 SQLite 中的设备台账、活动工单与 TPM/备件总览。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "include_dashboard": {"type": "boolean", "default": True},
            },
        },
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_list_workbench_records,
    },
    {
        "name": "check_system_health",
        "description": (
            "检查系统离线就绪状态、知识库文件、模型能力与 PatchCore/OpenCV 视觉引擎状态。"
        ),
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": _READ_ONLY_ANNOTATIONS,
        "handler": _tool_check_system_health,
    },
]

_TOOL_BY_NAME = {t["name"]: t for t in TOOL_REGISTRY}

RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "maintenance://knowledge/fault-codes",
        "name": "Robot Fault Code Catalog",
        "description": "工业机器人脱敏故障码对照表（JSON）",
        "mimeType": "application/json",
    },
    {
        "uri": "maintenance://plc/scenarios",
        "name": "PLC Simulation Scenarios",
        "description": "8 类 PLC 软件孪生仿真诊断情景说明（JSON）",
        "mimeType": "application/json",
    },
    {
        "uri": "maintenance://system/capabilities",
        "name": "System Runtime Capabilities",
        "description": "当前环境模型配置与视觉引擎就绪状态（JSON）",
        "mimeType": "application/json",
    },
]

PROMPTS: list[dict[str, Any]] = [
    {
        "name": "robot_fault_triage",
        "description": (
            "基于证据门控的工业机器人故障分诊提示词模板"
            "（要求查故障码、检索手册与历史工单并标注引用）"
        ),
        "arguments": [
            {
                "name": "fault_description",
                "description": "现场故障现象描述",
                "required": True,
            },
            {
                "name": "robot_model",
                "description": "设备机型（默认 generic-six-axis）",
                "required": False,
            },
        ],
    },
    {
        "name": "shift_handover_brief",
        "description": "生成符合工业现场 LOTO 与交接规范的维修班次交接摘要",
        "arguments": [
            {
                "name": "device_id",
                "description": "设备编号（如 RB-014）",
                "required": True,
            },
            {
                "name": "summary",
                "description": "本班次已排查进展与遗留风险",
                "required": True,
            },
        ],
    },
]


class MCPServer:
    """Stateless-capable JSON-RPC 2.0 handler implementing the MCP specification."""

    def __init__(self) -> None:
        self.initialized = False

    def _ok(self, req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def _error(
        self, req_id: Any, code: int, message: str, data: Any = None
    ) -> dict[str, Any]:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err}

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "maintenance://knowledge/fault-codes":
            payload = _load_json_knowledge("fault_codes.json")
        elif uri == "maintenance://plc/scenarios":
            payload = [
                {"scenario": key, "title": title, "description": desc}
                for key, (title, desc) in plc_mod.SCENARIOS.items()
            ]
        elif uri == "maintenance://system/capabilities":
            payload = _tool_check_system_health({})
        else:
            raise KeyError(f"Unknown resource URI: {uri}")
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                }
            ]
        }

    def _get_prompt(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "robot_fault_triage":
            fault_desc = str(arguments.get("fault_description") or "").strip()
            if not fault_desc:
                raise ValueError("Missing required prompt argument: fault_description")
            model = str(arguments.get("robot_model") or "generic-six-axis").strip()
            text = (
                f"请针对工业机器人（机型：{model}）的现场故障执行循证分诊：\n"
                f"故障现象：{fault_desc}\n\n"
                "执行要求：\n"
                "1. 若包含故障码，先调用 lookup_fault_code 查询权威对照表；\n"
                "2. 调用 search_maintenance_manual 与 query_work_orders 收集手册规程及历史工单；\n"
                "3. 严格依据检索证据输出：可能原因、LOTO 安全前提、排查步骤、备件建议与原始引用；\n"
                "4. 若证据不足或存在冲突，明确标注不确定性并建议转人工工程师现场复核。"
            )
            return {
                "description": "工业机器人循证故障分诊",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }
        if name == "shift_handover_brief":
            device_id = str(arguments.get("device_id") or "").strip()
            summary = str(arguments.get("summary") or "").strip()
            if not device_id or not summary:
                raise ValueError("Missing required prompt arguments: device_id, summary")
            text = (
                f"请为设备 {device_id} 生成结构化维修交接单（包含当前 LOTO/停机状态、已排除项、"
                f"待复核证据、备件缺口与下一班次优先动作）：\n{summary}"
            )
            return {
                "description": "维修班次交接摘要",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }
        raise KeyError(f"Unknown prompt: {name}")

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request/notification. Returns None for notifications."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "Invalid Request: expected JSON-RPC 2.0 object")

        method = message.get("method")
        has_id = "id" in message
        req_id = message.get("id")
        params = message.get("params") or {}

        if not isinstance(method, str):
            if has_id:
                return self._error(req_id, -32600, "Invalid Request: missing method")
            return None

        # Notifications have no id and MUST NOT return a response.
        if not has_id:
            if method == "notifications/initialized":
                self.initialized = True
            return None

        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or "")
            protocol_version = (
                client_ver
                if client_ver in SUPPORTED_PROTOCOL_VERSIONS
                else DEFAULT_PROTOCOL_VERSION
            )
            return self._ok(
                req_id,
                {
                    "protocolVersion": protocol_version,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": (
                        "工业机器人维修诊断 MCP 服务：所有工具均为只读或仿真模式，"
                        "输出严格基于本地知识库证据，不直接控制物理设备。"
                    ),
                },
            )

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            tools = [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "inputSchema": t["inputSchema"],
                    "annotations": t["annotations"],
                }
                for t in TOOL_REGISTRY
            ]
            return self._ok(req_id, {"tools": tools})

        if method == "tools/call":
            if not isinstance(params, dict) or not params.get("name"):
                return self._error(req_id, -32602, "Invalid params: 'name' is required")
            name = str(params["name"])
            tool_def = _TOOL_BY_NAME.get(name)
            if not tool_def:
                return self._error(req_id, -32602, f"Unknown tool: {name}")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return self._error(req_id, -32602, "Invalid params: 'arguments' must be an object")
            try:
                result_obj = tool_def["handler"](arguments)
                return self._ok(
                    req_id,
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(result_obj, ensure_ascii=False, indent=2),
                            }
                        ],
                        "isError": False,
                    },
                )
            except ValueError as exc:
                return self._ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"参数错误：{exc}"}],
                        "isError": True,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("MCP tool '{}' failed", name)
                return self._ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": f"工具执行失败：{exc}"}],
                        "isError": True,
                    },
                )

        if method == "resources/list":
            return self._ok(req_id, {"resources": RESOURCES})

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if not uri:
                return self._error(req_id, -32602, "Invalid params: 'uri' is required")
            try:
                return self._ok(req_id, self._read_resource(uri))
            except KeyError as exc:
                return self._error(req_id, -32002, str(exc))

        if method == "prompts/list":
            return self._ok(req_id, {"prompts": PROMPTS})

        if method == "prompts/get":
            name = str(params.get("name") or "")
            if not name:
                return self._error(req_id, -32602, "Invalid params: 'name' is required")
            arguments = params.get("arguments") or {}
            try:
                return self._ok(req_id, self._get_prompt(name, arguments))
            except KeyError as exc:
                return self._error(req_id, -32602, str(exc))
            except ValueError as exc:
                return self._error(req_id, -32602, str(exc))

        return self._error(req_id, -32601, f"Method not found: {method}")


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    """Run MCP server loop reading newline-delimited JSON-RPC from stdin."""
    # Ensure loguru never pollutes stdout JSON-RPC framing.
    logger.remove()
    logger.add(sys.stderr, level="WARNING")

    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    server = MCPServer()

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = server._error(None, -32700, f"Parse error: {exc}")
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()
            continue

        resp = server.handle_message(message)
        if resp is not None:
            out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out_stream.flush()


if __name__ == "__main__":
    serve_stdio()
