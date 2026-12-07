"""回归测试：覆盖逻辑审查发现的 3 处修复 + 1 处健壮性降级。

全部离线运行，不调用真实模型 API。
"""

import os

os.environ.setdefault("OPENAI_API_KEY", "sk-test-placeholder")

from unittest.mock import MagicMock, patch  # noqa: E402

import pytest  # noqa: E402

from src.agent import graph as graph_mod  # noqa: E402
from src.agent.tools import (  # noqa: E402
    _get_retriever_with_corpus,
    query_work_orders,
)
from src.config import is_key_ready  # noqa: E402
from src.schemas import DiagnosisRequest, DiagnosisResult, Evidence  # noqa: E402


# ---------- 修复1：工单检索 + 语料统一 ----------
def test_bm25_corpus_has_doc_type():
    """BM25 语料必须带完整 doc_type，否则按类型过滤的工具失效。"""
    corpus = _get_retriever_with_corpus().corpus
    assert corpus, "语料不应为空"
    assert all("doc_type" in d.metadata for d in corpus)
    types = {d.metadata["doc_type"] for d in corpus}
    assert {"manual", "fault_code", "work_order"}.issubset(types)


def test_query_work_orders_hits_real_order():
    """历史工单检索应返回真实工单，而非"（无相似历史工单）"。"""
    out = query_work_orders.invoke(
        {"fault_description": "3号关节周期性异响，重载时加剧"}
    )
    assert "历史工单" in out
    assert "无相似历史工单" not in out


# ---------- 修复2：密钥就绪判断 ----------
@pytest.mark.parametrize(
    "key,expected",
    [
        ("", False),
        ("   ", False),
        ("sk-xxxxxxxxxxxxxxxx", False),
        ("sk-xxxx", False),
        ("sk-real-key-123", True),
    ],
)
def test_is_key_ready(key, expected):
    assert is_key_ready(key) is expected


# ---------- 修复3：备件工具接入主图 ----------
def _fake_diagnosis() -> DiagnosisResult:
    return DiagnosisResult(
        fault_type="机械",
        possible_causes=["减速器齿轮磨损"],
        confidence=0.85,
        repair_steps=["停机断电", "更换RV减速器"],
        evidence=[],
    )


def _run_with_mock():
    model = MagicMock()
    model.with_structured_output.return_value.invoke.return_value = _fake_diagnosis()
    with patch.object(graph_mod, "get_chat_model", return_value=model):
        return graph_mod.run_diagnosis(
            DiagnosisRequest(fault_description="3号关节异响")
        )


def test_spare_parts_attached_to_result():
    """diagnose 之后应补充 spare_parts 字段。"""
    result = _run_with_mock()
    assert result["diagnosis"].get("spare_parts")
    assert "RV减速器" in result["diagnosis"]["spare_parts"]


def test_spare_parts_tool_in_trace():
    """备件查询应记入 tool_trace。"""
    result = _run_with_mock()
    assert any("query_spare_parts" in t for t in result["tool_trace"])


def test_high_confidence_still_finalizes():
    """接入备件查询不应改变原有置信度路由。"""
    result = _run_with_mock()
    assert result["diagnosis"].get("need_human", False) is False


# ---------- 真实网关兼容性：结构化输出方法 ----------
def test_structured_output_uses_function_calling():
    """DeepSeek 兼容网关不支持 json_schema，必须显式指定 function_calling。"""
    model = MagicMock()
    model.with_structured_output.return_value.invoke.return_value = _fake_diagnosis()
    with patch.object(graph_mod, "get_chat_model", return_value=model):
        # 直接调用 diagnose，观察 with_structured_output 的调用参数
        state = {
            "fault_description": "关节异响",
            "robot_model": "generic-six-axis",
            "retrieved_docs": [],
        }
        graph_mod.diagnose(state)
    _, kwargs = model.with_structured_output.call_args
    assert kwargs.get("method") == "function_calling"


# ---------- 跨请求状态隔离 ----------
def test_no_cross_request_trace_leak():
    """连续两次诊断的 tool_trace 不应相互累加。"""
    first = _run_with_mock()
    second = _run_with_mock()
    assert first["tool_trace"] == second["tool_trace"]
    assert len(first["tool_trace"]) == len(set(first["tool_trace"]))


# ---------- 证据章节号契约 ----------
@pytest.mark.parametrize("page", [None, 3, "第4节 备件储备建议", "WO-2026-008"])
def test_evidence_page_accepts_int_or_section(page):
    """页码/章节号允许整数或字符串（真实 LLM 会填章节号）。"""
    ev = Evidence(quote="原文片段", source_doc="manual.md", page=page)
    assert ev.page == page


# ---------- P0-1 引用校验 ----------
def test_validate_citations_drops_hallucinated_quote():
    """越界引用必须被剥离，真实引用保留。"""
    from src.rag.evidence_gate import validate_citations

    docs = [{"content": "故障码 E1003：关节运行异响，周期性噪声，重载时加剧"}]
    evidence = [
        {"quote": "关节运行异响，周期性噪声，重载时加剧", "source_doc": "fault_codes.json"},
        {"quote": "这是模型编造的不存在内容xyz123", "source_doc": "幻想文档.md"},
    ]
    valid, dropped = validate_citations(evidence, docs)
    assert len(valid) == 1
    assert len(dropped) == 1
    assert "编造" in dropped[0]


# ---------- P0-2 证据门 ----------
def test_assess_evidence_no_result_forces_human():
    """检索无有效证据时必须强制转人工。"""
    from src.rag.evidence_gate import assess_evidence

    gate = assess_evidence([
        {"content": "（知识库中未检索到相关资料）"},
        {"content": "（无相似历史工单）"},
    ])
    assert gate["sufficient"] is False
    assert gate["force_human"] is True
    assert gate["valid_count"] == 0


def test_assess_evidence_with_valid_docs():
    from src.rag.evidence_gate import assess_evidence

    gate = assess_evidence([{"content": "故障码 E1003：关节异响"}])
    assert gate["sufficient"] is True
    assert gate["force_human"] is False
    assert gate["valid_count"] == 1
