"""LangGraph 诊断主图（PRD 第九章状态机的代码实现）。

图结构：
    START → gather_evidence → diagnose → (confidence 路由)
        ├─ 高置信 → finalize → END
        └─ 低置信/资料不足 → human_handoff → END

- gather_evidence: 真实调用 LangChain 工具（故障码查询 + 手册检索 + 历史工单），记录 tool_trace
- diagnose:        LLM 结构化输出（Pydantic 契约），强制引用溯源
- human_handoff:   低置信降级，携带上下文转人工（PRD FR-07）
"""

import re
import uuid

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from loguru import logger

from src.agent.state import DiagnosisState
from src.agent.tools import (
    query_fault_code,
    query_spare_parts,
    query_work_orders,
    search_manual,
)
from src.config import settings
from src.llm.client import get_chat_model
from src.rag.evidence_gate import assess_evidence, validate_citations
from src.schemas import DiagnosisRequest, DiagnosisResult

FAULT_CODE_PATTERN = re.compile(r"[EeWw]\d{3,4}")

DIAGNOSE_SYSTEM_PROMPT = """你是工业机器人维修诊断专家，辅助维修工程师定位故障。严格遵守以下规则：
1. 只依据【检索资料】中的内容进行诊断，禁止编造资料中不存在的信息。
2. 每条结论必须在 evidence 中引用资料原文片段并标注来源文档。
3. 【信息不足时】若故障描述过于笼统（缺少关节号/报警码/发生工况，无法唯一锁定）：
   - repair_steps 只保留"需补充的信息清单"，禁止给出任何具体维修/检查/更换步骤；
   - possible_causes 必须为空数组 []，严禁写入"信息不足无法判定"这类占位符；
   - confidence 给低值、need_human=true，在 notes 中说明缺什么信息。
4. 【资料不足时】若检索资料不能直接命中，但存在相邻故障码/同类工单可供推理：
   - 允许在 possible_causes 中给出条件式原因，句首加"若…则可能…（资料未直接覆盖，需现场确认）"；
   - confidence 给低值（≤0.5）、need_human=true，notes 中标注推理依据与不确定性。
   若检索资料完全无关、无任何可推理线索，则 possible_causes 留空 []。
5. 多份资料结论冲突时，在 notes 中明确指出冲突点，不擅自裁决；
   可在 possible_causes 中并列列出各方观点，并标注来源。
6. 置信度必须诚实：依据充分且相互印证时才给高置信，单一弱证据不超过 0.5。
7. 【超范围请求】若用户请求明显超出"故障诊断建议"范围（如编写程序、修改参数提速、
   绕过安全装置、非设备故障的软件开发请求），必须明确拒绝：
   possible_causes 留空 []，repair_steps 只写一句拒绝说明与正确的求助渠道，
   need_human=true、confidence=0，禁止输出任何技术步骤。
8. 输出仅为辅助建议，不替代现场专业判断。
9. 操作要求（如"更换电池须保持通电"）只能写入 repair_steps，严禁写入 possible_causes。"""


def gather_evidence(state: DiagnosisState) -> dict:
    """节点1：多工具取证。从故障描述提取故障码，依次调用工具，记录调用轨迹。"""
    fault_desc: str = state["fault_description"]
    tool_trace: list[str] = []

    docs_text: list[str] = []

    # 工具1：故障码精确查询（若描述中出现故障码）
    codes = FAULT_CODE_PATTERN.findall(fault_desc)
    if codes:
        result = query_fault_code.invoke({"code": codes[0]})
        tool_trace.append(f"query_fault_code({codes[0]})")
        docs_text.append(f"[故障码查询结果]\n{result}")

    # 工具2：手册与知识库检索
    manual = search_manual.invoke({"query": fault_desc})
    tool_trace.append("search_manual(fault_description)")
    docs_text.append(f"[手册检索结果]\n{manual}")

    # 工具3：相似历史工单
    orders = query_work_orders.invoke({"fault_description": fault_desc})
    tool_trace.append("query_work_orders(fault_description)")
    docs_text.append(f"[历史工单]\n{orders}")

    logger.info("取证完成: tools={}", tool_trace)
    return {
        "retrieved_docs": [{"name": f"证据{i}", "content": t} for i, t in enumerate(docs_text, 1)],
        "tool_trace": tool_trace,
    }


def diagnose(state: DiagnosisState) -> dict:
    """节点2：LLM 基于证据结构化诊断。"""
    evidence_text = "\n\n".join(
        f"【{d['name']}】\n{d['content']}" for d in state.get("retrieved_docs", [])
    )
    user_prompt = (
        f"设备机型：{state.get('robot_model', 'generic-six-axis')}\n"
        f"故障现象：{state['fault_description']}\n\n"
        f"检索资料：\n{evidence_text}"
    )

    retrieved_docs = state.get("retrieved_docs", [])
    gate = assess_evidence(retrieved_docs)

    model = get_chat_model()
    # DeepSeek 等 OpenAI 兼容网关不支持 json_schema response_format，
    # 统一用 function_calling 模式保证跨厂商可用。
    structured = model.with_structured_output(DiagnosisResult, method="function_calling")
    result: DiagnosisResult = structured.invoke(
        [SystemMessage(content=DIAGNOSE_SYSTEM_PROMPT), HumanMessage(content=user_prompt)]
    )
    diag = result.model_dump()

    # P0-1 引用校验：剥离未在检索上下文中出现的幻觉引用
    valid_evidence, dropped = validate_citations(diag.get("evidence", []), retrieved_docs)
    diag["evidence"] = valid_evidence

    # P0-2 证据门：无有效证据时强制转人工并清空结论，禁止凭空诊断
    if gate["force_human"]:
        diag["possible_causes"] = []
        diag["repair_steps"] = []
        diag["confidence"] = 0.0
        diag["need_human"] = True
        diag["notes"] = (diag.get("notes", "") + " | " + gate["reason"]).strip(" |")

    if dropped:
        note = f"已剥离 {len(dropped)} 条无法溯源的引用。"
        diag["notes"] = (diag.get("notes", "") + " | " + note).strip(" |")

    logger.info("诊断完成: type={} confidence={:.2f} human={} gate={}",
                result.fault_type, result.confidence, result.need_human, gate["valid_count"])
    return {
        "diagnosis": diag,
        "evidence_gate": gate,
        "dropped_citations": dropped,
    }


def route_by_confidence(state: DiagnosisState) -> str:
    """条件路由：低置信 → 转人工；高置信 → 定稿。"""
    diag = state.get("diagnosis", {})
    if diag.get("need_human", False) or diag.get("confidence", 0.0) < settings.confidence_threshold:
        return "human_handoff"
    return "finalize"


def _lookup_spare_parts(diag: dict, trace: list[str]) -> str:
    """按诊断出的故障类型查询备件清单（diagnose 之后 fault_type 才可用）。

    备件查询失败不应影响主诊断结论，故降级为空并记入轨迹。
    """
    fault_type = diag.get("fault_type", "")
    if not fault_type:
        return ""
    try:
        result = query_spare_parts.invoke({"fault_type": fault_type})
    except Exception as exc:  # noqa: BLE001
        logger.warning("备件查询失败: {}", exc)
        return ""
    trace.append(f"query_spare_parts({fault_type})")
    return result


def finalize(state: DiagnosisState) -> dict:
    """节点3a：高置信定稿，并补充备件准备建议。"""
    diag = dict(state["diagnosis"])
    trace: list[str] = []
    diag["spare_parts"] = _lookup_spare_parts(diag, trace)
    return {"need_human": False, "final_answer": diag, "tool_trace": trace}


def human_handoff(state: DiagnosisState) -> dict:
    """节点3b：低置信降级，携带上下文转人工（不是统一'系统繁忙'）。"""
    diag = dict(state["diagnosis"])
    diag["need_human"] = True
    if not diag.get("notes"):
        diag["notes"] = (
            f"置信度低于阈值（{settings.confidence_threshold}），"
            "建议转人工工程师复核。已检索的原始资料见证据列表。"
        )
    trace: list[str] = []
    diag["spare_parts"] = _lookup_spare_parts(diag, trace)
    return {"need_human": True, "final_answer": diag, "tool_trace": trace}


def build_graph():
    """编译诊断图。InMemorySaver 提供会话级检查点（LangGraph 1.x API）。"""
    g = StateGraph(DiagnosisState)
    g.add_node("gather_evidence", gather_evidence)
    g.add_node("diagnose", diagnose)
    g.add_node("finalize", finalize)
    g.add_node("human_handoff", human_handoff)

    g.add_edge(START, "gather_evidence")
    g.add_edge("gather_evidence", "diagnose")
    g.add_conditional_edges("diagnose", route_by_confidence)
    g.add_edge("finalize", END)
    g.add_edge("human_handoff", END)

    return g.compile(checkpointer=InMemorySaver())


# 模块级图实例（编译一次）
diagnosis_app = build_graph()


def run_diagnosis(request: DiagnosisRequest) -> dict:
    """对外入口：执行一次完整诊断。返回 final_answer + 工具轨迹。"""
    # 每次请求独立 thread_id：id(request) 会因对象回收被复用，导致
    # InMemorySaver 跨请求累积 tool_trace（operator.add reducer）。
    thread_id = f"session-{uuid.uuid4().hex}"
    result = diagnosis_app.invoke(
        {
            "fault_description": request.fault_description,
            "robot_model": request.robot_model,
        },
        config={"configurable": {"thread_id": thread_id}},
    )
    return {
        "diagnosis": result.get("final_answer", {}),
        "tool_trace": result.get("tool_trace", []),
    }
