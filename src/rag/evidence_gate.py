"""证据门与引用校验（对标 P0-1/P0-2）。

- validate_citations: 生成后逐条校验 evidence.quote 是否真实出现在检索上下文中，
  越界的引用整条剥离，防止 LLM 幻觉溯源。
- assess_evidence: 检索阶段判断证据充分度，输出结构化标记供置信度路由使用；
  无有效证据时强制转人工，而不是让 LLM 凭空诊断。

设计原则：宽松匹配（归一化空白/标点）避免误杀合理改写，但要求引用主体
（至少 12 字或 60% 字符）在原文中连续出现。
"""

import re
from typing import Any

from loguru import logger

# 检索工具返回的"无结果"标记，不计入有效证据
_NO_EVIDENCE_MARKERS = (
    "未检索到相关资料",
    "无相似历史工单",
    "未加载",
    "未找到故障码",
)


def _normalize(text: str) -> str:
    """归一化：去空白与常见标点，保留中文/字母/数字主体。"""
    return re.sub(r"[\s，。、；：（）()\[\]【】\"'《》,.;:\-—_/\\]", "", text or "")


def _quote_in_context(quote: str, context: str) -> bool:
    """判断引用是否真实来自上下文（连续子串匹配）。"""
    q, c = _normalize(quote), _normalize(context)
    if not q:
        return False
    if q in c:
        return True
    # 长引用允许 LLM 截断：取前 24 字做锚点匹配
    if len(q) >= 24 and q[:24] in c:
        return True
    # 短引用要求至少 12 字主体，避免"是""的"这类噪声命中
    return len(q) >= 12 and q[:12] in c


def validate_citations(
    evidence: list[dict], retrieved_docs: list[dict]
) -> tuple[list[dict], list[str]]:
    """校验并剥离越界引用。

    Returns:
        (有效证据列表, 被剥离引用的原文片段列表)
    """
    context = "\n".join(str(d.get("content", "")) for d in retrieved_docs or [])
    valid: list[dict] = []
    dropped: list[str] = []
    for ev in evidence or []:
        quote = str(ev.get("quote", ""))
        if _quote_in_context(quote, context):
            valid.append(ev)
        else:
            dropped.append(quote)
    if dropped:
        logger.warning("引用校验剥离 {} 条越界证据", len(dropped))
    return valid, dropped


def assess_evidence(retrieved_docs: list[dict]) -> dict[str, Any]:
    """评估检索证据充分度。

    Returns:
        {
          "sufficient": bool,        # 是否有有效证据
          "valid_count": int,        # 有效资料块数
          "force_human": bool,       # 是否应强制转人工
          "reason": str,             # 判定说明
        }
    """
    valid_docs = [
        d for d in (retrieved_docs or [])
        if not any(m in str(d.get("content", "")) for m in _NO_EVIDENCE_MARKERS)
    ]
    count = len(valid_docs)
    result = {
        "sufficient": count > 0,
        "valid_count": count,
        "force_human": count == 0,
        "reason": (
            f"检索到 {count} 份有效资料"
            if count > 0
            else "检索无有效证据，禁止 LLM 凭空诊断，强制转人工"
        ),
    }
    if result["force_human"]:
        logger.warning("证据门触发: {}", result["reason"])
    return result
