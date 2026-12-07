"""LangGraph 状态定义（PRD 第九章状态机）。"""

import operator
from typing import Annotated, TypedDict


class DiagnosisState(TypedDict, total=False):
    """诊断会话状态。tool_trace 用 reducer 累积工具调用轨迹（PRD FR-04/12）。"""

    fault_description: str
    robot_model: str
    retrieved_docs: list[dict]
    tool_trace: Annotated[list[str], operator.add]
    diagnosis: dict
    need_human: bool
    final_answer: dict
    evidence_gate: dict  # 证据充分度评估（证据门 P0-2）
    dropped_citations: list[str]  # 被剥离的越界引用（引用校验 P0-1）
