"""离线冒烟测试：不调用真实模型 API，验证骨架可装配、契约可校验。"""

import os

os.environ.setdefault("OPENAI_API_KEY", "sk-test-placeholder")

import pytest  # noqa: E402

from src.agent.graph import build_graph  # noqa: E402
from src.evals.dataset import REQUIRED_CATEGORIES, load_eval_set, validate_eval_set  # noqa: E402
from src.rag.retriever import _tokenize_zh  # noqa: E402
from src.schemas import DiagnosisResult, Evidence  # noqa: E402


def test_diagnosis_result_contract():
    """结构化输出契约：字段完整 + 置信度边界校验（PRD FR-05）。"""
    result = DiagnosisResult(
        fault_type="机械",
        possible_causes=["减速器齿轮磨损"],
        confidence=0.85,
        repair_steps=["更换减速器后零点标定"],
        evidence=[Evidence(quote="关节运行异响…", source_doc="fault_codes.json")],
    )
    assert result.confidence == 0.85
    assert result.need_human is False


def test_diagnosis_result_rejects_invalid_confidence():
    with pytest.raises(ValueError):
        DiagnosisResult(
            fault_type="机械",
            possible_causes=["x"],
            confidence=1.5,
            repair_steps=[],
            evidence=[],
        )


def test_graph_compiles():
    """LangGraph 诊断图可编译（不触发 LLM 调用）。"""
    app = build_graph()
    assert app is not None


def test_eval_set_loads_and_covers_categories():
    """评测集加载 + 五类覆盖（PRD FR-09）。"""
    data = load_eval_set()
    stats = validate_eval_set(data)
    assert stats["total"] >= 10
    assert REQUIRED_CATEGORIES.issubset(set(stats["by_category"]))


def test_tokenizer_covers_chars_and_bigrams():
    tokens = _tokenize_zh("关节异响")
    assert "关" in tokens
    assert "关节" in tokens
